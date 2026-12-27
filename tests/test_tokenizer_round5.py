"""토크나이저·리랭커 숫자 단위와 전각 문자 경계 테스트(지어낸 값만 사용)."""

from __future__ import annotations

from autoetl.docindex.reranker import _slice_windows
from autoetl.docindex.tokenizer import extract_index_tokens, extract_query_terms


def test_decimal_with_unit_is_not_indexed_as_the_fraction_with_unit() -> None:
    # 0.5kg의 소수 부분만 떼어 5kg로 색인하면 다른 무게를 찾는 질의에 걸린다.
    assert extract_index_tokens("0.5kg") == ["0.5kg", "0.5"]
    assert "5kg" not in extract_index_tokens("무게 0.5kg")
    assert "0.5" in extract_index_tokens("무게 0.5kg")
    assert extract_index_tokens("1.5시간") == ["1.5시간", "1.5", "시간"]


def test_thousands_commas_also_give_the_joined_number() -> None:
    # 쉼표 있는 금액과 없는 금액은 같은 토큰으로 찾아져야 한다.
    assert "1000" in extract_index_tokens("1,000원")
    assert "1200000" in extract_query_terms("₩1,200,000")
    # 먼저 만든 색인의 토큰은 그대로 남고, 조 번호 나열은 붙이지 않는다.
    assert "000원" in extract_index_tokens("1,000원")
    assert "123" not in extract_index_tokens("제1,2,3항")


def test_slice_windows_counts_fullwidth_text_in_the_passage() -> None:
    # 질의 토큰은 전각을 반각으로 바꾸므로 본문의 전각 표기도 같은 어휘로 세야 한다.
    text = "가" * 400 + "나" * 400 + "\uff21\uff30\uff29 " * 160
    wins = _slice_windows(text, query="API", max_chars=200, stride=200, max_windows=2)
    assert wins[0] == "가" * 200
    assert "\uff21\uff30\uff29" in wins[1]
