"""`autoetl.core.naming` 원본 이름 변환 규칙 테스트(합성 값만 사용)."""

from __future__ import annotations

import pytest

from autoetl.core.naming import MAX_IDENT_BYTES, ascii_lower, original_ident, shorten_identifier


def _utf8_len(text: str) -> int:
    return len(text.encode("utf-8"))


@pytest.mark.parametrize(
    ("raw", "kind", "expected"),
    [
        ("고객 목록", "table", "고객_목록"),
        ("주문 일자", "column", "주문_일자"),
        ("2026 매출", "column", "c_2026_매출"),
        ("2026 매출", "table", "t_2026_매출"),
        ("CustomerName", "column", "customer_name"),
        ("customer_name", "column", "customer_name"),
        ("HTTPServer", "column", "http_server"),
        ("매출액(원)", "column", "매출액_원"),
        ("  주문\t일자  ", "column", "주문_일자"),
        ("a__b---c", "column", "a_b_c"),
        ("매출_2026", "column", "매출_2026"),
    ],
)
def test_original_ident_examples(raw: str, kind: str, expected: str) -> None:
    used: set[str] = set()
    assert (
        original_ident(raw, kind=kind, used=used) == expected  # type: ignore[arg-type]
    )
    # 함수는 `used`를 바꾸지 않는다.
    assert used == set()


def test_hangul_is_kept_as_is() -> None:
    assert original_ident("사업자등록번호", kind="column", used=set()) == "사업자등록번호"


def test_falls_back_when_nothing_remains() -> None:
    used: set[str] = set()
    table_name = original_ident("!!!", kind="table", used=used)
    column_name = original_ident("!!!", kind="column", used=used)
    assert table_name.startswith("table_")
    assert len(table_name) == len("table_") + 6
    assert int(table_name.removeprefix("table_"), 16) >= 0
    assert column_name.startswith("c")
    assert not column_name.startswith("c_")
    assert len(column_name) == 1 + 6
    assert int(column_name[1:], 16) >= 0


def test_fallback_is_deterministic_and_distinct() -> None:
    first = original_ident("***", kind="column", used=set())
    second = original_ident("***", kind="column", used=set())
    other = original_ident("@@@", kind="column", used=set())
    assert first == second
    assert first != other


def test_symbols_and_emoji_are_replaced() -> None:
    used: set[str] = set()
    assert original_ident("매출😀액", kind="column", used=used) == "매출_액"
    assert original_ident("주문:\t수량", kind="column", used=used) == "주문_수량"
    # 이모지만 있는 이름은 대체 이름으로 처리한다.
    emoji_only = original_ident("😀🔥👍", kind="column", used=used)
    assert emoji_only.isascii()
    assert emoji_only.startswith("c")
    assert emoji_only[1:].isalnum()


def test_control_characters_are_stripped() -> None:
    used: set[str] = set()
    assert original_ident("매출\x00액\x07", kind="column", used=used) == "매출_액"
    assert original_ident("\x00\x01\x02", kind="table", used=used).startswith("table_")
    assert original_ident("a\x00b\nc", kind="column", used=used) == "a_b_c"


def test_full_width_characters_are_treated_as_symbols() -> None:
    # U+3000(전각 공백)은 ASCII 글자도 한글도 아니므로 `_`로 바뀐다.
    assert original_ident("매출\u3000액", kind="column", used=set()) == "매출_액"


@pytest.mark.parametrize(
    ("raw", "kind", "prefix"),
    [
        ("2026-01", "table", "t_"),
        ("2026-01", "column", "c_"),
        ("2026", "column", "c_"),
        ("1번 항목", "column", "c_"),
    ],
)
def test_digit_leading_names_get_prefix(raw: str, kind: str, prefix: str) -> None:
    name = original_ident(raw, kind=kind, used=set())  # type: ignore[arg-type]
    assert name.startswith(prefix)
    assert len(name) > len(prefix)
    assert name[len(prefix)].isalnum()


def test_hangul_names_are_truncated_to_63_utf8_bytes() -> None:
    raw = "가" * 22  # 66바이트
    name = original_ident(raw, kind="table", used=set())
    assert _utf8_len(name) == MAX_IDENT_BYTES
    assert name == "가" * 21


def test_truncation_keeps_mixed_text_on_character_boundary() -> None:
    raw = "매출액" * 10  # 90바이트
    name = original_ident(raw, kind="column", used=set())
    assert _utf8_len(name) <= MAX_IDENT_BYTES
    assert name == "매출액" * 7  # 63바이트
    assert name.encode("utf-8").decode("utf-8") == name


def test_long_ascii_names_are_truncated() -> None:
    name = original_ident("column_" + "x" * 100, kind="column", used=set())
    assert _utf8_len(name) == MAX_IDENT_BYTES


def test_collision_appends_suffixes() -> None:
    used: set[str] = {"고객_목록"}
    first = original_ident("고객 목록", kind="table", used=used)
    assert first == "고객_목록_2"
    used.add(first)
    second = original_ident("고객 목록", kind="table", used=used)
    assert second == "고객_목록_3"
    used.add(second)
    assert original_ident("고객 목록", kind="table", used=used) == "고객_목록_4"


def test_collision_ignores_ascii_case_only() -> None:
    assert original_ident("CustomerName", kind="column", used={"CUSTOMER_NAME"}) == (
        "customer_name_2"
    )
    # 비교 키는 ASCII 대문자만 소문자로 바꾸므로 `Å`와 `å`는 서로 다른 이름이다.
    assert ascii_lower("Å") == "Å"
    assert ascii_lower("Ångström") == "Ångström"
    assert ascii_lower("ANGSTROM") == "angstrom"
    assert original_ident("Å", kind="column", used=set()) == "Å"
    assert original_ident("å", kind="column", used={"Å"}) == "å"
    assert original_ident("Ångström", kind="column", used=set()) == "Ångström"
    # lower() leaves ß distinct from ss, unlike casefold().
    assert original_ident("ss", kind="column", used={"ß"}) == "ss"
    # 기본 이름이 비어 있으면 접미사 없이 그대로 쓴다.
    assert original_ident("매출", kind="column", used={"매출_2"}) == "매출"
    assert original_ident("매출 2", kind="column", used={"매출_2"}) == "매출_2_2"


def test_collision_with_existing_suffix_name_advances_suffix() -> None:
    used = {"a", "a_2"}
    assert original_ident("a", kind="column", used=used) == "a_3"


def test_collision_suffix_respects_63_byte_limit() -> None:
    base = "가" * 21  # 63바이트
    used = {base}
    name = original_ident("가" * 30, kind="column", used=used)
    assert _utf8_len(name) <= MAX_IDENT_BYTES
    assert name.endswith("_2")
    # 접미사 앞부분은 글자 경계를 지키며 잘린다.
    assert name == "가" * 20 + "_2"
    assert name.encode("utf-8").decode("utf-8") == name


def test_dedup_sequence_stays_within_limit() -> None:
    used: set[str] = set()
    produced: list[str] = []
    for _ in range(12):
        name = original_ident("매출액" * 10, kind="column", used=used)
        used.add(name)
        produced.append(name)
    assert len(set(produced)) == len(produced)
    assert all(_utf8_len(name) <= MAX_IDENT_BYTES for name in produced)
    assert produced[-1].endswith("_12")


def test_same_input_is_deterministic() -> None:
    used = {"매출"}
    first = original_ident("매출", kind="column", used=used)
    second = original_ident("매출", kind="column", used=used)
    assert first == second == "매출_2"
    assert used == {"매출"}


def test_shorten_identifier_keeps_short_names() -> None:
    assert shorten_identifier("idx_members_email_0") == "idx_members_email_0"


def test_shorten_identifier_uses_utf8_bytes_and_stays_distinct() -> None:
    prefix = "uq_" + "가" * 20  # 63바이트를 넘는 앞부분(3 + 60바이트)
    first = shorten_identifier(f"{prefix}_고객번호")
    second = shorten_identifier(f"{prefix}_이메일")
    assert first != second
    for name in (first, second):
        assert _utf8_len(name) <= MAX_IDENT_BYTES
        assert name.encode("utf-8").decode("utf-8") == name
        assert len(name) > 13  # 해시 접미사만 남지 않도록 글자 경계 앞부분을 보존한다
