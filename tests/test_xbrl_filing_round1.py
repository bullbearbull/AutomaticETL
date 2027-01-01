"""공시 값을 합칠 때 서로 다른 값이 섞이거나 같은 값이 갈라지지 않는지 본다."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from autoetl.xbrl import open_filing
from tests import _xbrl_helpers as x


def _body(facts: str) -> str:
    return x.context("now", "2099-12-31") + x.unit("usd", "iso4217:USD") + facts


def test_company_account_prefix_does_not_collide_with_standard(tmp_path: Path) -> None:
    standard = x.instance(
        _body('<us-gaap:Assets contextRef="now" unitRef="usd">100</us-gaap:Assets>'),
        {"us-gaap": x.US_GAAP},
    )
    company = x.instance(
        _body('<us-gaap:Assets contextRef="now" unitRef="usd">7</us-gaap:Assets>'),
        {"us-gaap": "http://www.example.com/own"},
    )
    path = x.write_zip(
        tmp_path / f"{x.SEC_ID}.zip",
        {"a_htm.xml": standard, "b_htm.xml": company},
    )
    filing = open_filing(path)
    found = {(fact.account_id, fact.account_origin): fact.value_number for fact in filing.facts}
    assert found == {
        ("us-gaap_Assets", "standard"): Decimal(100),
        ("us-gaap-2_Assets", "company"): Decimal(7),
    }
    assert filing.counts.conflicting == 0


def test_company_number_with_fewer_leading_zeros_is_the_same_company(
    tmp_path: Path,
) -> None:
    body = (
        x.context("now", "2099-12-31")
        + x.context("short", "2099-12-31", entity="9999999")
        + x.unit("usd", "iso4217:USD")
        + '<us-gaap:Assets contextRef="now" unitRef="usd">5</us-gaap:Assets>'
        '<us-gaap:Assets contextRef="short" unitRef="usd">5</us-gaap:Assets>'
        '<us-gaap:Liabilities contextRef="now" unitRef="usd">1</us-gaap:Liabilities>'
    )
    filing = open_filing(x.sec_zip(tmp_path, body))
    assets = [fact for fact in filing.facts if fact.account_id == "us-gaap_Assets"]
    assert len(assets) == 1
    assert assets[0].dimensions is None
    assert filing.counts.merged == 1
    assert filing.info.company_id == x.SEC_COMPANY


def test_language_tag_case_does_not_split_the_same_text(tmp_path: Path) -> None:
    body = _body(
        '<us-gaap:NoteText contextRef="now" xml:lang="EN-us">Note</us-gaap:NoteText>'
        '<us-gaap:NoteText contextRef="now" xml:lang="en-US">Note</us-gaap:NoteText>'
    )
    filing = open_filing(x.sec_zip(tmp_path, body))
    assert len(filing.facts) == 1
    assert filing.facts[0].value_text == "Note"
    assert filing.counts.merged == 1
    assert filing.counts.conflicting == 0


def _own_unit_filing(tmp_path: Path, first: tuple[str, str], second: tuple[str, str]) -> Path:
    files: dict[str, str | bytes] = {}
    for name, (prefix, namespace) in (("a_htm.xml", first), ("b_htm.xml", second)):
        body = (
            x.context("now", "2099-12-31")
            + x.unit("own", f"{prefix}:USD")
            + '<us-gaap:Assets contextRef="now" unitRef="own">100</us-gaap:Assets>'
        )
        files[name] = x.instance(body, {"us-gaap": x.US_GAAP, prefix: namespace})
    return x.write_zip(tmp_path / f"{x.SEC_ID}.zip", files)


def test_own_units_are_told_apart_by_namespace_not_prefix(tmp_path: Path) -> None:
    """접두어가 같아도 이름 공간이 다르면 다른 단위다."""
    path = _own_unit_filing(
        tmp_path, ("acme", "http://example.com/one"), ("acme", "http://example.com/two")
    )
    assert sorted(fact.unit or "" for fact in open_filing(path).facts) == [
        "acme-2:USD",
        "acme:USD",
    ]


def test_own_units_of_one_namespace_are_merged_across_prefixes(tmp_path: Path) -> None:
    path = _own_unit_filing(
        tmp_path, ("acme", "http://example.com/one"), ("own", "http://example.com/one")
    )
    assert [fact.unit for fact in open_filing(path).facts] == ["acme:USD"]


@pytest.mark.parametrize("default_first", [True, False])
def test_own_unit_written_with_a_default_namespace_is_the_same_unit(
    tmp_path: Path, default_first: bool
) -> None:
    """접두어 없이 기본 이름 공간으로 적은 단위도 접두어를 붙인 것과 같은 단위다."""
    namespace = "http://example.com/one"
    plain = x.unit("own", "widget").replace(
        "<xbrli:measure>", f'<xbrli:measure xmlns="{namespace}">'
    )
    assert namespace in plain
    prefixed = x.unit("own", "own:widget")
    units = (plain, prefixed) if default_first else (prefixed, plain)
    files: dict[str, str | bytes] = {}
    for name, unit in zip(("a_htm.xml", "b_htm.xml"), units, strict=True):
        body = (
            x.context("now", "2099-12-31")
            + unit
            + '<us-gaap:Assets contextRef="now" unitRef="own">100</us-gaap:Assets>'
        )
        files[name] = x.instance(body, {"us-gaap": x.US_GAAP, "own": namespace})
    path = x.write_zip(tmp_path / f"{x.SEC_ID}.zip", files)
    assert [fact.unit for fact in open_filing(path).facts] == [
        "widget" if default_first else "own:widget"
    ]
