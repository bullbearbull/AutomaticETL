"""autoetl.docindex.tokenizer 검색 토큰 규칙 테스트(합성 값만 사용)."""

from __future__ import annotations

import pytest

from autoetl.docindex.tokenizer import (
    build_fts5_match_expr,
    compute_outline_overlap,
    extract_index_tokens,
    extract_query_terms,
    index_text_for_fts,
)


def test_empty_text_has_no_tokens() -> None:
    assert extract_index_tokens("") == []


def test_hangul_compound_is_indexed_with_bigrams() -> None:
    # 원본 단어 뒤에 겹친 2-gram이 순서대로 붙는다.
    assert extract_index_tokens("개인정보") == ["개인정보", "개인", "인정", "정보"]


@pytest.mark.parametrize(
    ("raw", "whole", "parts"),
    [
        ("ORD-2026-KR", "ord-2026-kr", ["ord", "2026", "kr"]),
        ("bulletin_note", "bulletin_note", ["bulletin", "note"]),
        ("alpha.beta", "alpha.beta", ["alpha", "beta"]),
        ("alpha/beta", "alpha/beta", ["alpha", "beta"]),
    ],
)
def test_code_fragments_keep_the_whole_token_and_its_parts(
    raw: str, whole: str, parts: list[str]
) -> None:
    assert extract_index_tokens(raw) == [whole, *parts]


def test_ascii_letters_are_lowercased() -> None:
    assert extract_index_tokens("CustomerName") == ["customername"]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("API연동", ["api연동", "api", "연동"]),
        ("2026년", ["2026년", "2026"]),
        ("100만원", ["100만원", "100", "만원"]),
        ("A연", ["a연"]),
    ],
)
def test_ascii_runs_next_to_hangul_are_indexed(raw: str, expected: list[str]) -> None:
    assert extract_index_tokens(raw) == expected


@pytest.mark.parametrize("raw", ["ABC123", "\uff21\uff22\uff23\uff11\uff12\uff13"])
def test_nfkc_normalizes_fullwidth_ascii(raw: str) -> None:
    assert extract_index_tokens(raw) == ["abc123"]
    assert extract_query_terms(raw) == ["abc123"]


def test_nfkc_normalizes_fullwidth_ascii_next_to_hangul() -> None:
    assert extract_index_tokens("\uff21\uff30\uff29연동") == ["api연동", "api", "연동"]
    assert extract_query_terms("\uff21\uff30\uff29") == ["api"]


def test_ascii_run_is_not_added_twice_for_a_code_word() -> None:
    assert extract_index_tokens("API-2026") == ["api-2026", "api", "2026"]


def test_single_letter_stopword_is_dropped() -> None:
    tokens = extract_index_tokens("의 매출")
    assert "의" not in tokens
    # 두 글자 한글 단어는 2-gram이 자기 자신과 같아 두 번 들어간다.
    assert tokens == ["매출", "매출"]


def test_index_text_joins_tokens_with_one_space() -> None:
    text = index_text_for_fts("개인 정보")
    assert text == " ".join(extract_index_tokens("개인 정보"))
    assert "  " not in text
    assert not text.startswith(" ")
    assert not text.endswith(" ")
    assert index_text_for_fts("") == ""


@pytest.mark.parametrize("query", ["", " ", " \t\n "])
def test_blank_query_has_no_terms(query: str) -> None:
    assert extract_query_terms(query) == []


def test_query_terms_are_deduped_in_first_seen_order() -> None:
    assert extract_query_terms("주문 매출 주문") == ["주문", "매출"]


def test_query_terms_drop_stopwords() -> None:
    assert extract_query_terms("the 주문 에서") == ["주문"]
    assert extract_query_terms("the order") == ["order"]


def test_match_expression_of_no_terms_is_empty() -> None:
    assert build_fts5_match_expr([]) == ""


def test_match_expression_strips_quotes_and_blank_items() -> None:
    # 빈 항목은 빠지고, 큰따옴표는 지운 뒤 다시 감싼다.
    assert build_fts5_match_expr(['매"출', "   ", '"', "주문"]) == '"매출" OR "주문"'


def test_match_expression_cuts_at_max_terms() -> None:
    assert build_fts5_match_expr(["a", "b", "c"], max_terms=2) == '"a" OR "b"'
    assert build_fts5_match_expr(["a", "b"], max_terms=0) == ""


def test_outline_overlap_without_terms_or_heading() -> None:
    assert compute_outline_overlap([], "매출 보고서", ["1장"]) == 0.0
    assert compute_outline_overlap(["매출"], "", []) == 0.0
    assert compute_outline_overlap(["매출"], "", ["", " "]) == 0.0


def test_outline_overlap_counts_only_matching_terms() -> None:
    assert compute_outline_overlap(["매출", "주문"], "매출 보고서", []) == 0.5
    assert compute_outline_overlap(["매출", "주문"], "바람 보고서", ["1장 매출"]) == 0.5


def test_outline_overlap_never_exceeds_one() -> None:
    assert compute_outline_overlap(["매출", "매출"], "매출", []) == 1.0
    assert compute_outline_overlap(["매출"], "매출 보고서", ["1장 매출"]) == 1.0
