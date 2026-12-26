"""텍스트 값 속 규칙 찾기에서 확인한 버그 재현 검사. 값은 모두 지어냈다."""

from __future__ import annotations

import re

from autoetl.contracts import StringSegmentKind
from autoetl.core.string_pattern import analyze_string_pattern


def test_multiple_space_names_are_not_decomposed() -> None:
    """공백이 여러 칸인 두 단어 인명도 규칙 문자열로 쪼개지 않는다."""
    names = [
        "Mina  Park",
        "Joon  Kim",
        "Seojun  Lee",
        "Haneul  Choi",
    ]

    assert analyze_string_pattern(names) is None


def test_two_digit_months_10_to_12_are_named_month() -> None:
    """10~12월도 두 자리 month 슬롯으로 알아본다."""
    codes = [
        "R-2026-10-001",
        "R-2026-11-002",
        "R-2026-12-003",
        "R-2026-10-004",
    ]

    decomp = analyze_string_pattern(codes)

    assert decomp is not None
    slots = [s for s in decomp.segments if s.kind is StringSegmentKind.SLOT]
    assert [s.slot_name for s in slots] == ["year", "month", "seq"]
    assert slots[1].zero_padded is False


def test_pattern_matches_original_values_with_surrounding_spaces() -> None:
    """앞뒤 공백이 있는 원본 값에도 분석한 정규식이 그대로 맞는다."""
    values = [" ORD-2026-001", " ORD-2026-002", " ORD-2027-003"]

    decomp = analyze_string_pattern(values)

    assert decomp is not None
    assert decomp.coverage == 1.0
    pattern = re.compile(decomp.regex_pattern)
    assert [pattern.fullmatch(value) is not None for value in values] == [True] * len(values)
