"""텍스트 값 속 규칙 찾기에서 확인한 버그 재현 검사. 값은 모두 지어냈다."""

from __future__ import annotations

from autoetl.contracts import ColumnRoleCategory, StringSegmentKind
from autoetl.core.string_pattern import analyze_string_pattern


def test_equal_length_title_case_words_are_not_decomposed() -> None:
    """전체 길이가 같은 Title-Case 단어만 있는 칼럼은 글자 위치로 잘라 분해하지 않는다."""
    cities = ["Seoul", "Tokyo", "Paris", "Cairo"]

    assert analyze_string_pattern(cities) is None


def test_equal_length_two_word_names_are_not_decomposed() -> None:
    """전체 길이가 같은 두 단어 인명도 규칙 문자열로 쪼개지 않는다."""
    names = ["Maria Anders", "David Miller", "Sarah Connor", "Peter Parker"]

    assert analyze_string_pattern(names) is None


def test_korean_spaced_names_are_not_cut_into_word_pieces() -> None:
    """띄어쓴 한글 두 단어 인명은 단어 안쪽을 글자 조각으로 잘라 분해하지 않는다."""
    names = ["김 철수", "이 영희", "박 지민", "최 수빈"]

    assert analyze_string_pattern(names) is None


def test_korean_titles_are_not_cut_mid_word() -> None:
    """한글 직함이 붙은 띄어쓴 값은 '영업부'를 '영업'+'부'로 반토막 내지 않는다."""
    people = [
        "김철수 영업부 과장",
        "이영희 인사부 대리",
        "박지민 총무부 사원",
        "최수빈 재무부 부장",
    ]

    assert analyze_string_pattern(people) is None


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
