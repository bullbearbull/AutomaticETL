"""DOCX 라우터의 캡션·다단·차트 인접 처리 회귀 테스트."""

from __future__ import annotations

from autoetl.parser.contracts import ElementKind, ExtractedTable, ParseStrategy
from autoetl.parser.docx.elements import (
    RawDocxBodyItem,
    RawDocxPage,
    RawDocxParagraph,
    RawDocxTableItem,
)
from autoetl.parser.docx.ooxml import make_bbox
from autoetl.parser.docx.router import AnalyzedDocxPage, analyze_docx_page
from autoetl.parser.pptx.elements import RawPptxChart


def _page(items: list[RawDocxBodyItem], *, column_count: int = 1) -> RawDocxPage:
    return RawDocxPage(
        page_number=1,
        width_pt=595.0,
        height_pt=842.0,
        margin_top_pt=50.0,
        margin_bottom_pt=50.0,
        margin_left_pt=50.0,
        margin_right_pt=50.0,
        column_count=column_count,
        column_space_pt=18.0,
        items=items,
    )


def _table() -> RawDocxTableItem:
    return RawDocxTableItem(
        table=ExtractedTable(
            table_id="old",
            page=1,
            bbox=make_bbox(50.0, 50.0, 500.0, 150.0, 595.0, 842.0),
            strategy=ParseStrategy.RULED_TABLE,
            confidence=0.9,
            row_count=1,
            col_count=1,
            headers=["항목"],
            rows=[["값"]],
        ),
        raw_width_pt=450.0,
        raw_height_pt=100.0,
    )


def _chart() -> RawPptxChart:
    return RawPptxChart(
        shape_id="chart-1",
        name="차트 1",
        chart_part="word/charts/chart1.xml",
        chart_type="bar",
        chart_type_label="막대형 차트",
        title="분기별 추이",
        headers=("분기", "건수"),
        rows=(("1분기", "10"),),
        rect_pt=(50.0, 50.0, 300.0, 200.0),
    )


def _analyze(items: list[RawDocxBodyItem], *, column_count: int = 1) -> AnalyzedDocxPage:
    return analyze_docx_page(
        _page(items, column_count=column_count),
        doc_body_font_size=11.0,
        repeating_logos=set(),
    )


def test_english_sentence_starting_with_table_number_is_not_a_caption() -> None:
    result = _analyze([RawDocxParagraph("Table 1 shows the quarterly totals."), _table()])

    assert result.tables[0].caption is None
    assert result.blocks[0].kind == ElementKind.PARAGRAPH


def test_six_column_section_keeps_all_columns() -> None:
    result = _analyze([RawDocxParagraph("본문 문장입니다.")], column_count=6)

    assert result.route.metrics.column_count == 6
    assert len(result.route.metrics.column_gutters_x) == 5


def test_chart_before_table_does_not_take_table_caption() -> None:
    result = _analyze([_chart(), RawDocxParagraph("표 1. 첫째 표"), _table()])

    assert result.tables[0].caption == "[막대형 차트] 분기별 추이"
    assert result.tables[1].caption == "표 1. 첫째 표"
