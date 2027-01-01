"""PDF 표 탐지 라운드 9 회귀 시험."""

from __future__ import annotations

from autoetl.parser.pdf.geometry import (
    RawPageData,
    RawTextSpan,
    RawVectorLine,
    RawVectorRect,
)
from autoetl.parser.pdf.tables import extract_page_tables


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


def _page(
    spans: list[RawTextSpan],
    lines: list[RawVectorLine],
    rects: list[RawVectorRect] | None = None,
) -> RawPageData:
    return RawPageData(
        page=1,
        width=595.0,
        height=842.0,
        rotation=0,
        spans=spans,
        lines=lines,
        rects=rects or [],
        curves=[],
        images=[],
    )


def _basic_spans() -> list[RawTextSpan]:
    return [
        _span("이름", 70, 110, 100, 120),
        _span("값", 250, 110, 270, 120),
        _span("사과", 70, 140, 100, 150),
        _span("5", 250, 140, 260, 150),
    ]


def test_double_border_lines_do_not_make_phantom_row_or_column() -> None:
    """이중선 테두리(4pt 간격)가 빈 행·빈 열을 만들면 안 된다."""
    vertical = _page(
        _basic_spans(),
        [RawVectorLine(60, y, 340, y) for y in (100, 130, 160)]
        + [RawVectorLine(x, 100, x, 160) for x in (60, 200, 204, 340)],
    )
    horizontal = _page(
        _basic_spans(),
        [RawVectorLine(60, y, 340, y) for y in (100, 130, 134, 160)]
        + [RawVectorLine(x, 100, x, 160) for x in (60, 200, 340)],
    )

    for page in (vertical, horizontal):
        tables = extract_page_tables(page).tables
        assert len(tables) == 1
        assert (tables[0].row_count, tables[0].col_count) == (2, 2)
        assert tables[0].headers == ["이름", "값"]
        assert tables[0].rows == [["사과", "5"]]


def test_span_centered_on_border_is_not_duplicated_in_both_cells() -> None:
    """셀 경계에 중심이 걸친 글자가 양쪽 셀에 겹쳐 들어가면 안 된다."""
    spans = [
        _span("이름", 70, 110, 100, 120),
        _span("값", 250, 110, 270, 120),
        _span("긴설명문구", 170, 140, 230, 150),
        _span("5", 250, 140, 260, 150),
    ]
    page = _page(
        spans,
        [RawVectorLine(60, y, 340, y) for y in (100, 130, 160)]
        + [RawVectorLine(x, 100, x, 160) for x in (60, 200, 340)],
    )

    tables = extract_page_tables(page).tables

    assert len(tables) == 1
    assert sum(cell.text.count("긴설명문구") for cell in tables[0].cells) == 1


def test_fullwidth_numeric_data_row_is_not_promoted_to_header() -> None:
    """전각 숫자와 쉼표로 쓴 데이터 행이 음영 때문에 헤더로 승격되면 안 된다."""
    spans = [
        _span("품목", 70, 110, 100, 120),
        _span("금액", 250, 110, 280, 120),
        _span("사과", 70, 140, 100, 150),
        _span("\uff11\uff0c\uff10\uff10\uff10", 250, 140, 290, 150),
        _span("배", 70, 170, 90, 180),
        _span("2,000", 250, 170, 290, 180),
    ]
    rects = [
        RawVectorRect(
            60, 100, 340, 130, is_stroked=False, is_filled=True, fill_color=(0.8, 0.85, 0.9)
        ),
        RawVectorRect(
            60, 130, 340, 160, is_stroked=False, is_filled=True, fill_color=(0.8, 0.85, 0.9)
        ),
    ]
    page = _page(
        spans,
        [RawVectorLine(60, y, 340, y) for y in (100, 130, 160, 190)]
        + [RawVectorLine(x, 100, x, 190) for x in (60, 200, 340)],
        rects,
    )

    tables = extract_page_tables(page).tables

    assert len(tables) == 1
    assert tables[0].header_row_count == 1
    assert tables[0].rows == [["사과", "\uff11\uff0c\uff10\uff10\uff10"], ["배", "2,000"]]


def test_unusual_space_between_spans_is_kept_in_cell_text() -> None:
    """줄바꿈 없는 공백·전각 공백으로 나뉜 낱말이 셀에서 붙으면 안 된다."""
    spans = [
        _span("구분", 70, 110, 100, 120),
        _span("값", 250, 110, 270, 120),
        _span("가\u00a0", 70, 140, 95, 150),
        _span("나", 96, 140, 106, 150),
        _span("다\u3000", 250, 140, 275, 150),
        _span("라", 276, 140, 286, 150),
    ]
    page = _page(
        spans,
        [RawVectorLine(60, y, 340, y) for y in (100, 130, 160)]
        + [RawVectorLine(x, 100, x, 160) for x in (60, 200, 340)],
    )

    tables = extract_page_tables(page).tables

    assert len(tables) == 1
    assert tables[0].rows == [["가 나", "다 라"]]
