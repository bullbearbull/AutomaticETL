"""글에서 조각을 떼는 규칙을 적고 다시 읽는 모듈의 검사."""

from __future__ import annotations

import re

import duckdb
import pytest

from autoetl.core.split_rules import SplitRule, is_split_rule, read_rule
from autoetl.core.string_pattern import analyze_string_pattern

_HANGUL = "[가-힣ㄱ-ㅎㅏ-ㅣ]"

# 전략마다 다른 모양의 규칙이 나오도록 지어낸 값들.
_SAMPLES = {
    "branch-code": [f"TX-BR0{i % 3 + 1}-{i:04d}" for i in range(1, 41)],
    "year-and-branch": [f"ORD-2026-{b}-{i:03d}" for i, b in enumerate(["SEL", "BUS", "DGU"] * 9)],
    "one-letter-prefix": [f"M{i:03d}" for i in range(1, 31)],
    "varying-length": [f"SKU-{i * 37}" for i in range(1, 31)],
    "letters-then-digits": [f"{b}2026{i:03d}" for i, b in enumerate(["KR", "US", "JP"] * 9)],
    "fixed-width-digits": [f"202604{i % 28 + 1:02d}{i:04d}" for i in range(1, 41)],
    "date-inside": [f"R-202604{i % 28 + 1:02d}-{i:02d}" for i in range(1, 41)],
    "month-inside": [f"R-2026{i % 12 + 1:02d}-{i:02d}" for i in range(1, 41)],
    "address": [f"서울시 {g} {i}번지" for i, g in enumerate(["강남구", "중구", "마포구"] * 9, 1)],
    "mixed-case": [f"{c}_{i:03d}" for i, c in enumerate(["aB", "Cd", "eF"] * 9)],
    "symbols": [f"A#{i:02d}(가)-{c}" for i, c in enumerate(["x!1", "y?2", "z!3"] * 9)],
    "quote": [f"O'N-{b}-{i:02d}" for i, b in enumerate(["AA", "BB", "CC"] * 9)],
    "double-delimiter": [f"{b} - {i:02d}" for i, b in enumerate(["AA", "BB", "CC"] * 9)],
}


def _rules(name: str) -> list[SplitRule]:
    pattern = analyze_string_pattern(_SAMPLES[name])
    assert pattern is not None
    hints = [segment.extract_sql_hint for segment in pattern.segments if segment.extract_sql_hint]
    rules = [read_rule(hint) for hint in hints]
    assert [rule.text for rule in rules if rule] == hints
    assert hints
    return [rule for rule in rules if rule]


def _split(rule: SplitRule, value: str) -> str | None:
    found = re.search(rule.regex, value)
    return found[rule.group] if found else None


@pytest.mark.parametrize("name", _SAMPLES)
@pytest.mark.parametrize("keep_length", [False, True])
def test_widened_rule_takes_the_same_piece_from_values_it_already_split(
    name: str, keep_length: bool
) -> None:
    for rule in _rules(name):
        wide = rule.widened(keep_length=keep_length)
        assert wide is not None
        assert [_split(wide, value) for value in _SAMPLES[name]] == [
            _split(rule, value) for value in _SAMPLES[name]
        ]
        assert wide.place == rule.place
        assert wide.widened(keep_length=keep_length) == wide


@pytest.mark.parametrize("name", _SAMPLES)
def test_duckdb_reads_the_written_rule_like_python_does(name: str) -> None:
    values = [*_SAMPLES[name], "", "-", "가나다", "TX-BR1000-00001", "ORD-2027-SELX-1000", "M1000"]
    with duckdb.connect() as con:
        con.execute("CREATE TABLE cells AS SELECT unnest(?) AS col", [values])
        for rule in _rules(name):
            wide = rule.widened(keep_length=False)
            assert wide is not None
            rows = con.execute(f"SELECT col, {rule.text}, {wide.text} FROM cells").fetchall()
            assert len(rows) == len(values)
            for value, piece, wide_piece in rows:
                assert (piece, wide_piece) == (_split(rule, value), _split(wide, value))


@pytest.mark.parametrize(
    ("regex", "group", "wide"),
    [
        pytest.param(r"^M([0-9]{3})$", 1, r"^[A-Z]+([0-9]+)$", id="longer-number"),
        pytest.param(
            r"^ORD\-([0-9]{4})\-([A-Z]{3})$", 2, r"^[A-Z]+\-([0-9]+)\-([A-Z]+)$", id="constant"
        ),
        pytest.param(
            r"^([0-9]{6})([0-9]{2})([0-9]{2,4})$",
            3,
            r"^([0-9]{6})([0-9]{2})([0-9]+)$",
            id="only-length-tells-them-apart",
        ),
        pytest.param(
            r"^([A-Za-z0-9]{2})가나([A-Z]{1})$",
            1,
            rf"^([A-Za-z0-9]+){_HANGUL}+([A-Z]+)$",
            id="other-letters-between",
        ),
        pytest.param(
            r"^([^-_/:.| ]{2})\#([0-9]{2})$",
            2,
            r"^([^-_/:.| ]{2})\#([0-9]+)$",
            id="symbol",
        ),
        pytest.param(r"^2026([0-9]{2})$", 1, r"^[0-9]{4}([0-9]+)$", id="constant-digits-overlap"),
        pytest.param(r"^([A-Z]+)\-([0-9]{2})$", 2, r"^([A-Z]+)\-([0-9]+)$", id="already-wide"),
    ],
)
def test_widening_frees_only_the_lengths_that_do_not_decide_the_split(
    regex: str, group: int, wide: str
) -> None:
    assert SplitRule(regex, group).widened(keep_length=False) == SplitRule(wide, group)


def test_rule_whose_split_depends_on_the_whole_length_is_used_as_it_is() -> None:
    rule = SplitRule(r"^ORD\-([0-9]{2,3})([0-9]{2})$", 2)

    assert rule.widened(keep_length=False) == rule


def test_piece_with_a_set_length_keeps_it() -> None:
    rule = SplitRule(r"^R\-([0-9]{8})\-([0-9]{2})$", 1).widened(keep_length=True)

    assert rule == SplitRule(r"^[A-Z]+\-([0-9]{8})\-([0-9]+)$", 1)
    assert _split(rule, "RX-20260401-100") == "20260401"
    assert _split(rule, "R-2026041-01") is None


@pytest.mark.parametrize(
    ("regex", "group", "place"),
    [
        pytest.param(r"^M([0-9]{3})$", 1, ("", 0, 1), id="after-a-constant"),
        pytest.param(r"^([A-Z]{1})([0-9]{4})$", 2, ("", 0, 1), id="after-a-varying-part"),
        pytest.param(r"^([A-Z]{4})\-([A-Z]{1})\-([0-9]{3})$", 2, (r"\-\-", 1, 0), id="middle"),
        pytest.param(r"^FOOD\-([A-Z]{1})\-([0-9]{3})$", 1, (r"\-\-", 1, 0), id="same-middle"),
        pytest.param(r"^([A-Z]{2})\ \-\ ([0-9]{2})$", 2, (r"\ \-\ ", 3, 0), id="long-delimiter"),
        pytest.param(r"^A\#([0-9]{2})_([a-z]{1})$", 2, ("_", 1, 0), id="symbol-is-no-delimiter"),
    ],
)
def test_place_does_not_depend_on_lengths_or_constants(
    regex: str, group: int, place: tuple[str, int, int]
) -> None:
    assert SplitRule(regex, group).place == place


@pytest.mark.parametrize(
    "regex",
    [
        r"[0-9]{3}$",
        r"^[0-9]{3}",
        r"^([0-9]{3}$",
        r"^([0-9]{3})?$",
        r"^([0-9]*)$",
        r"^([0-9]{0,3})$",
        r"^([0-9a-f]{3})$",
        r"^(\d+)$",
        r"^(a|b)$",
        r"^([0-9]{3})\$",
        r"^M[0-9]{3}$",
        r"M([0-9]{3})$",
        r"^([0-9]{3})M",
    ],
)
def test_other_shapes_are_not_guessed(regex: str) -> None:
    rule = SplitRule(regex, 1)

    assert rule.place is None
    assert rule.widened(keep_length=False) is None


@pytest.mark.parametrize("group", [0, 2])
def test_missing_group_is_not_guessed(group: int) -> None:
    rule = SplitRule(r"^M([0-9]{3})$", group)

    assert rule.place is None
    assert rule.widened(keep_length=False) is None


@pytest.mark.parametrize(
    ("transform", "is_rule"),
    [
        ("trim(col)", False),
        ("identity", False),
        ("NULLIF(regexp_extract(code, '^(zz-lit)-(.+)$', 2), '')", True),
        ("NULLIF(regexp_extract(col, '^(a)$', x), '')", True),
        ("NULLIF(regexp_extract(col, '^(a)$'), '')", True),
        ("NULLIF(regexp_extract(col, '^(a)$', 1), '') || '!'", True),
    ],
)
def test_other_transforms_are_not_read_as_rules(transform: str, is_rule: bool) -> None:
    assert read_rule(transform) is None
    assert is_split_rule(transform) is is_rule
