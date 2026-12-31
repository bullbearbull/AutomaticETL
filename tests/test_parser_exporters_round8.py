"""exporters.py의 Markdown 표 셀 이스케이프 엣지 케이스 테스트."""

from __future__ import annotations

from autoetl.parser.contracts import BBox, ExtractedTable, ParseStrategy
from autoetl.parser.exporters import render_table_markdown


def _sample_table(headers: list[str], rows: list[list[str]]) -> ExtractedTable:
    return ExtractedTable(
        table_id="p001_t01",
        page=1,
        bbox=BBox(x0=0, top=0, x1=1, bottom=1, norm_x0=0, norm_top=0, norm_x1=1, norm_bottom=1),
        strategy=ParseStrategy.RULED_TABLE,
        confidence=1.0,
        row_count=len(rows) + 1,
        col_count=len(headers),
        headers=headers,
        rows=rows,
    )


def test_markdown_cell_crlf_becomes_br_without_extra_space() -> None:
    rendered = render_table_markdown(_sample_table(["항목", "내용"], [["가", "첫줄\r\n둘째줄"]]))
    assert "| 가 | 첫줄<br>둘째줄 |" in rendered.splitlines()


def test_markdown_cell_backslash_before_pipe_keeps_pipe_escaped() -> None:
    rendered = render_table_markdown(_sample_table(["경로", "메모"], [[r"a\|b", r"C:\폴더\파일"]]))
    lines = rendered.splitlines()
    assert lines[2] == r"| a\\\|b | C:\폴더\파일 |"
