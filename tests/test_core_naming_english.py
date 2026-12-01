"""`autoetl.core.naming_english` 영어 식별자 변환 규칙 테스트(합성 값만 사용)."""

from __future__ import annotations

import re
from typing import Literal

import pytest

from autoetl.core.naming_english import MAX_IDENT_BYTES, SINO_WORDS, english_ident

Kind = Literal["table", "column"]

_IDENT_RE = re.compile(r"^[a-z][a-z0-9_]*$")


def _utf8_len(text: str) -> int:
    return len(text.encode("utf-8"))


def _assert_valid(name: str) -> None:
    assert _IDENT_RE.fullmatch(name), name
    assert _utf8_len(name) <= MAX_IDENT_BYTES, name
    assert b"__" not in name.encode("utf-8"), name
    assert not name.endswith("_"), name


@pytest.mark.parametrize(
    ("raw", "kind", "expected"),
    [
        ("고객명", "column", "customer_name"),
        ("주문일자", "column", "order_date"),
        ("해오름", "column", "haeoreum"),
        ("고객 목록", "table", "customer_list"),
        ("전화번호", "column", "phone_no"),
        ("지점코드", "column", "branch_code"),
        ("제품목록", "table", "product_list"),
        ("수량", "column", "quantity"),
        ("주소", "column", "address"),
        ("이름", "column", "name"),
        ("금액", "column", "amount"),
        ("매출액", "column", "sales_amount"),
    ],
)
def test_issue_examples(raw: str, kind: Kind, expected: str) -> None:
    used: set[str] = set()
    name = english_ident(raw, kind=kind, used=used)
    assert name == expected
    _assert_valid(name)


def test_mixed_english_and_digits() -> None:
    used: set[str] = set()
    assert english_ident("CustomerName", kind="column", used=used) == "customer_name"
    assert english_ident("HTTPServer", kind="column", used=used) == "http_server"
    assert english_ident("고객Name2024", kind="column", used=used) == "customer_name2024"
    assert english_ident("항목-2024", kind="column", used=used) == "hangmok_2024"
    assert english_ident("a__b---c", kind="column", used=used) == "a_b_c"
    for name in ("customer_name", "http_server", "customer_name2024", "hangmok_2024", "a_b_c"):
        _assert_valid(name)


def test_digit_leading_gets_prefix() -> None:
    assert english_ident("2024매출", kind="column", used=set()).startswith("c_")
    assert english_ident("2024매출", kind="table", used=set()).startswith("t_")
    _assert_valid(english_ident("2024매출", kind="column", used=set()))
    _assert_valid(english_ident("2024매출", kind="table", used=set()))


def test_longest_word_first() -> None:
    # 긴 단어 우선이라 ``일자``/``날짜``가 ``일``보다 먼저 매칭된다. ``일자``와
    # ``날짜``는 모두 ``date``로 간다.
    assert english_ident("주문일자", kind="column", used=set()) == "order_date"
    assert english_ident("주문일", kind="column", used=set()) == "order_date"
    assert english_ident("주문날짜", kind="column", used=set()) == "order_date"


def test_dictionary_words_are_ascii_lowercase() -> None:
    for word in SINO_WORDS.values():
        assert _IDENT_RE.fullmatch(word), word
        assert not word.endswith("_"), word


def test_falls_back_to_revised_romanization() -> None:
    used: set[str] = set()
    assert english_ident("해오름", kind="column", used=used) == "haeoreum"
    name = english_ident("브랜드명", kind="column", used=used)
    assert name == "beuraendeu_name"
    _assert_valid(name)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        # 겹받침 연음: 앞 자음은 남고 뒤 자음만 모음으로 넘어간다.
        ("읽어", "ilgeo"),
        ("젊음", "jeolmeum"),
        # 홑받침 ``ㄹ`` + 모음은 ``r``이다(겹받침 규칙에 영향받지 않는다).
        ("해오름", "haeoreum"),
        # 비음화·유음화.
        ("백마", "baengma"),
        ("신라", "silla"),
        ("종로", "jongno"),
        ("독립", "dongnip"),
        # 구개음화.
        ("같이", "gachi"),
        ("굳이", "guji"),
        # ``ㅎ`` 받침.
        ("좋고", "joko"),
        ("놓다", "nota"),
        ("좋아", "joa"),
        # 받침 ``ㄱ``/``ㄷ``/``ㅂ`` + ``ㅎ``의 격음화는 표기에 반영하지 않는다.
        ("묵호", "mukho"),
    ],
)
def test_syllable_boundary_rules(raw: str, expected: str) -> None:
    name = english_ident(raw, kind="column", used=set())
    assert name == expected
    _assert_valid(name)


def test_double_and_single_final_liquid() -> None:
    # 겹받침 ``ㄺ``은 앞 자음 ``l``이 남고 뒤 자음만 넘어간다.
    assert english_ident("읽어", kind="column", used=set()) == "ilgeo"
    # 홑받침 ``ㄹ``은 모음 앞에서 ``r``로 넘어간다.
    assert english_ident("해오름", kind="column", used=set()) == "haeoreum"


def test_dictionary_words_unchanged_by_boundary_rules() -> None:
    # 사전 단어는 음운 규칙보다 먼저 매칭되므로 결과가 그대로여야 한다.
    assert english_ident("고객명", kind="column", used=set()) == "customer_name"
    assert english_ident("주문일자", kind="column", used=set()) == "order_date"


def test_unknown_symbols_fall_back_deterministically() -> None:
    first = english_ident("!!!", kind="column", used=set())
    second = english_ident("!!!", kind="column", used=set())
    assert first == second
    assert first.startswith("c")
    assert english_ident("@@@", kind="column", used=set()) != first
    for name in (
        english_ident("!!!", kind="table", used=set()),
        english_ident("!!!", kind="column", used=set()),
    ):
        _assert_valid(name)


def test_collisions_resolve_and_record_used() -> None:
    used: set[str] = set()
    results = [english_ident("고객", kind="column", used=used) for _ in range(4)]
    assert results == ["customer", "customer_2", "customer_3", "customer_4"]
    assert used == set(results)


def test_collision_against_existing_names() -> None:
    used: set[str] = {"customer", "Customer_2"}
    assert english_ident("고객", kind="column", used=used) == "customer_3"
    assert "customer_3" in used


def test_very_long_names_are_truncated() -> None:
    name = english_ident("가" * 200, kind="column", used=set())
    _assert_valid(name)
    assert _utf8_len(name) == MAX_IDENT_BYTES

    used: set[str] = set()
    first = english_ident("고객" * 100, kind="column", used=used)
    second = english_ident("고객" * 100, kind="column", used=used)
    _assert_valid(first)
    _assert_valid(second)
    assert first != second
    assert _utf8_len(second) <= MAX_IDENT_BYTES


def test_is_deterministic() -> None:
    for raw in ("고객명", "해오름", "주문일자", "001", ""):
        assert english_ident(raw, kind="column", used=set()) == english_ident(
            raw, kind="column", used=set()
        )


PROPERTY_SAMPLES = [
    "고객명",
    "주문일자",
    "해오름",
    "CustomerName",
    "고객Name2024",
    "2024매출",
    "주문 일자(일자)",
    "---",
    "😀",
    "顧客",
    "매출\u0000액",
    "",
    " ",
    "a" * 300,
    "가" * 200,
    "고객목록",
    "HTTP",
    "_",
    "9",
    "Hello, World!",
]


@pytest.mark.parametrize("raw", PROPERTY_SAMPLES)
@pytest.mark.parametrize("kind", ["table", "column"])
def test_outputs_always_satisfy_identifier_rules(raw: str, kind: Kind) -> None:
    used: set[str] = set()
    seen: set[str] = set()
    for _ in range(5):
        name = english_ident(raw, kind=kind, used=used)
        _assert_valid(name)
        assert name not in seen
        seen.add(name)
    assert used == seen
