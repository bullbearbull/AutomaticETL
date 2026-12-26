"""추가 PDF 표 회귀 시험."""

from __future__ import annotations

from autoetl.parser import ParseStrategy
from autoetl.parser.pdf.geometry import RawPageData, RawTextSpan, RawVectorLine
from autoetl.parser.pdf.tables import extract_ruled_tables


def _span(text: str, x0: float, top: float, x1: float, bottom: float) -> RawTextSpan:
    return RawTextSpan(
        text=text,
        x0=x0,
        top=top,
        x1=x1,
        bottom=bottom,
        font_name="Helvetica",
        font_size=10.0,
        is_bold=False,
        is_italic=False,
    )


def test_separate_horizontal_tables_with_blank_gap_are_not_merged() -> None:
    """같은 폭의 가로선 표 두 개가 빈 간격을 사이에 두고 따로 추출돼야 한다."""
    page = RawPageData(
        page=1,
        width=595.0,
        height=842.0,
        rotation=0,
        spans=[
            _span("Item", 70, 105, 110, 115),
            _span("Count", 250, 105, 285, 115),
            _span("Pen", 70, 135, 100, 145),
            _span("5", 250, 135, 260, 145),
            _span("Name", 70, 225, 110, 235),
            _span("Qty", 250, 225, 280, 235),
            _span("Book", 70, 255, 105, 265),
            _span("7", 250, 255, 260, 265),
        ],
        lines=[
            *(RawVectorLine(60, y, 340, y) for y in (100, 130, 160)),
            *(RawVectorLine(60, y, 340, y) for y in (220, 250, 280)),
        ],
        rects=[],
        curves=[],
        images=[],
    )

    tables = extract_ruled_tables(page).tables

    assert len(tables) == 2
    assert [table.strategy for table in tables] == [
        ParseStrategy.HORIZONTAL_RULED_TABLE,
        ParseStrategy.HORIZONTAL_RULED_TABLE,
    ]
    assert [(table.bbox.top, table.bbox.bottom) for table in tables] == [
        (100.0, 160.0),
        (220.0, 280.0),
    ]
    assert [cell.text for cell in tables[0].cells] == ["Item", "Count", "Pen", "5"]
    assert [cell.text for cell in tables[1].cells] == ["Name", "Qty", "Book", "7"]


def test_tall_row_with_text_stays_in_the_same_table() -> None:
    """행 하나가 높아도 그 안에 글자가 있으면 표를 나누지 않는다."""
    page = RawPageData(
        page=1,
        width=595.0,
        height=842.0,
        rotation=0,
        spans=[
            _span("Item", 70, 105, 110, 115),
            _span("Note", 250, 105, 285, 115),
            _span("Pen", 70, 135, 100, 145),
            _span("Blue", 250, 135, 280, 145),
            _span("Book", 70, 185, 105, 195),
            _span("Long", 250, 185, 285, 195),
        ],
        lines=[RawVectorLine(60, y, 340, y) for y in (100, 130, 160, 220)],
        rects=[],
        curves=[],
        images=[],
    )

    tables = extract_ruled_tables(page).tables

    assert [(table.bbox.top, table.bbox.bottom) for table in tables] == [(100.0, 220.0)]
