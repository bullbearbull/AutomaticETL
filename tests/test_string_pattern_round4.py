"""텍스트 값 속 규칙 찾기에서 확인한 버그 재현 검사. 값은 모두 지어냈다."""

from __future__ import annotations

from autoetl.contracts import ColumnRoleCategory, StringSegmentKind
from autoetl.core.string_pattern import analyze_string_pattern


def test_fixed_width_date_prefix_kept_when_one_value_has_a_letter() -> None:
    """날짜+순번 코드 사이에 글자가 섞인 한 건이 있어도 날짜 접두사는 날짜 슬롯으로 본다."""
    codes = [f"202604{i % 28 + 1:02d}{i:04d}" for i in range(1, 20)] + ["20260401000A"]

    decomp = analyze_string_pattern(codes)

    assert decomp is not None
    slots = [s for s in decomp.segments if s.kind is StringSegmentKind.SLOT]
    assert slots[0].slot_name == "date"
    assert slots[0].slot_category is ColumnRoleCategory.TEMPORAL
    assert decomp.regex_pattern.startswith("^([0-9]{8})")


def test_fixed_width_year_month_prefix_kept_when_one_value_has_a_letter() -> None:
    """연월+순번 코드 사이에 글자가 섞인 한 건이 있어도 연월 접두사는 연월 슬롯으로 본다."""
    codes = [f"202604{i:04d}" for i in range(1, 20)] + ["202604000A"]

    decomp = analyze_string_pattern(codes)

    assert decomp is not None
    slots = [s for s in decomp.segments if s.kind is StringSegmentKind.SLOT]
    assert slots[0].slot_name == "year_month"
    assert slots[0].slot_category is ColumnRoleCategory.TEMPORAL
