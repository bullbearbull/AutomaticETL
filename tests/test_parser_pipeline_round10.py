"""페이지 선택 상한 회귀 테스트 — 전부 지어낸 숫자다."""

from __future__ import annotations

import pytest

from autoetl.parser.adapters import ParserInputError
from autoetl.parser.pipeline import parse_page_selection

_LIMIT = 1_000_000


def test_overlapping_ranges_are_not_counted_twice() -> None:
    """겹치는 두 범위라도 고른 쪽은 상한과 같은 수이므로 거절하지 않고 한 번씩만 담는다."""
    pages = parse_page_selection("1-500000,250001-1000000")
    assert len(pages) == _LIMIT
    assert pages[0] == 1
    assert pages[-1] == _LIMIT


def test_single_pages_count_toward_the_limit() -> None:
    """범위에 이어 붙인 단일 쪽 번호도 상한에 합산해 상한을 넘으면 입력 오류로 거절한다."""
    with pytest.raises(ParserInputError, match="페이지 수가 너무 많다"):
        parse_page_selection("1-1000000,1000001")
