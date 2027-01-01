"""chunker.py의 토큰 추정 및 이어진 표 분할 회귀 테스트."""

from __future__ import annotations

from autoetl.parser.chunker import _split_table_markdown_preserving_rows, estimate_token_count
from autoetl.parser.contracts import BBox, ExtractedTable, ParseStrategy


def _continued_table() -> ExtractedTable:
    return ExtractedTable(
        table_id="p002_t01",
        page=2,
        bbox=BBox(x0=0, top=0, x1=100, bottom=50, norm_x0=0, norm_top=0, norm_x1=1, norm_bottom=1),
        strategy=ParseStrategy.RULED_TABLE,
        confidence=1.0,
        row_count=5,
        col_count=2,
        headers=["항목", "설명"],
        rows=[
            ["가", "첫 번째 행의 설명입니다. " * 4],
            ["나", "두 번째 행의 설명입니다. " * 4],
            ["다", "세 번째 행의 설명입니다. " * 4],
            ["라", "네 번째 행의 설명입니다. " * 4],
        ],
        continued_from_table_id="p001_t01",
    )


def test_estimate_token_count_whitespace_only_is_zero() -> None:
    assert estimate_token_count("   \n\t  ") == 0


def test_split_continued_table_preserves_continued_marker() -> None:
    parts = _split_table_markdown_preserving_rows(_continued_table(), max_chars=220)
    assert len(parts) > 1
    marker = "*(이전 페이지 표 `p001_t01`에서 이어짐)*"
    assert all(part.startswith(marker) for part in parts)
