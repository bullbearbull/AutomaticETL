"""PDF 가로선 표 탐지 라운드 5 회귀 시험."""

from __future__ import annotations

from autoetl.parser import ParseStrategy
from autoetl.parser.pdf.geometry import (
    RawPageData,
    RawTextSpan,
    RawVectorLine,
    rect_contains_center,
)
from autoetl.parser.pdf.tables import extract_ruled_tables


def _span(
    text: str,
    x0: float,
    top: float,
    x1: float,
    bottom: float,
    *,
    size: float = 10.0,
) -> RawTextSpan:
    return RawTextSpan(
        text=text,
        x0=x0,
        top=top,
        x1=x1,
        bottom=bottom,
        font_name="Helvetica",
        font_size=size,
        is_bold=False,
        is_italic=False,
    )


def _page(spans: list[RawTextSpan], lines: list[RawVectorLine]) -> RawPageData:
    return RawPageData(
        page=1,
        width=595.0,
        height=842.0,
        rotation=0,
        spans=spans,
        lines=lines,
        rects=[],
        curves=[],
        images=[],
    )


def test_side_text_outside_table_does_not_merge_stacked_tables() -> None:
    """표 폭 밖 여백 글자가 두 표 사이 빈 간격 판정을 막지 않아야 한다."""
    page = _page(
        [
            _span("Item", 70, 105, 110, 115),
            _span("Count", 250, 105, 285, 115),
            _span("Pen", 70, 135, 100, 145),
            _span("5", 250, 135, 260, 145),
            _span("Name", 70, 225, 110, 235),
            _span("Qty", 250, 225, 280, 235),
            _span("Book", 70, 255, 105, 265),
            _span("7", 250, 255, 260, 265),
            _span("Side note beside tables", 450, 185, 540, 195),
        ],
        [RawVectorLine(60, y, 340, y) for y in (100, 130, 160, 220, 250, 280)],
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


def test_stacked_header_above_rule_tables_are_split_by_blank_gap() -> None:
    """첫 선 위 머리글을 둔 2선 표끼리 빈 간격으로 떨어지면 따로 추출돼야 한다."""
    page = _page(
        [
            _span("Item", 70, 76, 110, 86),
            _span("Count", 250, 76, 285, 86),
            _span("Pen", 70, 110, 100, 120),
            _span("5", 250, 110, 260, 120),
            _span("Name", 70, 296, 110, 306),
            _span("Qty", 250, 296, 280, 306),
            _span("Book", 70, 330, 105, 340),
            _span("7", 250, 330, 260, 340),
        ],
        [RawVectorLine(60, y, 340, y) for y in (100, 130, 320, 350)],
    )

    tables = extract_ruled_tables(page).tables

    assert len(tables) == 2
    assert [table.strategy for table in tables] == [
        ParseStrategy.HORIZONTAL_RULED_TABLE,
        ParseStrategy.HORIZONTAL_RULED_TABLE,
    ]
    assert [(table.bbox.top, table.bbox.bottom) for table in tables] == [
        (76.0, 130.0),
        (296.0, 350.0),
    ]
    assert [table.headers for table in tables] == [
        ["Item", "Count"],
        ["Name", "Qty"],
    ]
    assert [table.rows for table in tables] == [
        [["Pen", "5"]],
        [["Book", "7"]],
    ]


def test_far_apart_numeric_header_cells_do_not_merge_guard_across_page_number() -> None:
    """멀리 떨어진 정수 머리글 칸 보호 상자가 합쳐져 가운데 쪽번호를 덮으면 안 된다."""
    page = _page(
        [
            _span("2024", 70, 52, 94, 62),
            _span("2025", 400, 51, 422, 60, size=9.0),
            _span("3", 282, 54, 288, 64),
            _span("Alpha", 70, 77, 98, 87),
            _span("100", 250, 77, 268, 87),
            _span("300", 400, 77, 418, 87),
            _span("Beta", 70, 95, 95, 105),
            _span("200", 250, 95, 268, 105),
            _span("400", 400, 95, 418, 105),
        ],
        [RawVectorLine(60, y, 460, y) for y in (70, 110)],
    )

    ruled = extract_ruled_tables(page, excluded_span_indices={0, 1, 2})

    assert len(ruled.tables) == 1
    for index in (0, 1):
        cell = page.spans[index]
        assert any(
            rect_contains_center(box, (cell.x0, cell.top, cell.x1, cell.bottom), margin=2.0)
            for box in ruled.consumed_table_boxes
        ), "표 열과 정렬된 정수 머리글 칸은 보호돼야 한다"
    page_number = page.spans[2]
    assert not any(
        rect_contains_center(
            box,
            (page_number.x0, page_number.top, page_number.x1, page_number.bottom),
            margin=2.0,
        )
        for box in ruled.consumed_table_boxes
    ), "가운데 정렬 쪽번호는 보호 상자에 덮이면 안 된다"
