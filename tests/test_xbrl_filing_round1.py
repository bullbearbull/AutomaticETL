"""공시 값을 합칠 때 서로 다른 값이 섞이거나 같은 값이 갈라지지 않는지 본다."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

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
