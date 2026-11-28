"""parse_page_selection의 비십진 숫자 문자 처리 회귀 테스트.

위첨자(²)·원문자(①)처럼 isdigit()은 통과하지만 int()가 거부하는 문자는
ValueError가 아니라 ParserInputError로 차단해야 한다. 전각 숫자(U+FF11 등)는
기존처럼 변환되어야 한다. 입력은 전부 지어낸 합성 문자열이다.
"""

from __future__ import annotations

import pytest

from autoetl.parser.adapters import ParserInputError
from autoetl.parser.pipeline import parse_page_selection


@pytest.mark.parametrize("spec", ["²", "1-²", "²-3", "①", "①-2", "1-①", "½"])
def test_non_decimal_digits_raise_parser_input_error(spec: str) -> None:
    with pytest.raises(ParserInputError):
        parse_page_selection(spec)


def test_fullwidth_digits_still_parse() -> None:
    # 전각 숫자(U+FF11, U+FF13)는 int()가 변환할 수 있어야 한다.
    assert parse_page_selection("\uff11,2") == (1, 2)
    assert parse_page_selection("\uff11-\uff13") == (1, 2, 3)


def test_ascii_digits_behavior_unchanged() -> None:
    assert parse_page_selection("1,3-5,2") == (1, 3, 4, 5, 2)
    assert parse_page_selection(" 2 , 1-3 , 2 ") == (2, 1, 3)
