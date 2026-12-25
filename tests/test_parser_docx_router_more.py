"""DOCX 라우터의 캡션 연결 회귀 테스트."""

from __future__ import annotations

from autoetl.parser.contracts import ElementKind, ExtractedTable, ParseStrategy
from autoetl.parser.docx.elements import RawDocxPage, RawDocxParagraph, RawDocxTableItem
from autoetl.parser.docx.ooxml import make_bbox
from autoetl.parser.docx.router import AnalyzedDocxPage, analyze_docx_page
from autoetl.parser.pptx.elements import RawPptxImage


def _page(items: list[object]) -> RawDocxPage:
    return RawDocxPage(
        page_number=1,
        width_pt=595.0,
        height_pt=842.0,
        margin_top_pt=50.0,
        margin_bottom_pt=50.0,
        margin_left_pt=50.0,
        margin_right_pt=50.0,
        column_count=1,
        column_space_pt=18.0,
        items=items,  # type: ignore[arg-type]
    )


def _table(caption: str | None = None) -> RawDocxTableItem:
    return RawDocxTableItem(
        table=ExtractedTable(
            table_id="old",
            page=1,
            bbox=make_bbox(50.0, 50.0, 500.0, 150.0, 595.0, 842.0),
            strategy=ParseStrategy.RULED_TABLE,
            confidence=0.9,
            row_count=1,
            col_count=1,
            headers=["값"],
            rows=[["1"]],
            caption=caption,
        ),
        raw_width_pt=450.0,
        raw_height_pt=100.0,
    )


def _analyze(items: list[object]) -> AnalyzedDocxPage:
    return analyze_docx_page(_page(items), doc_body_font_size=11.0, repeating_logos=set())


def test_caption_between_two_tables_stays_with_previous_table() -> None:
    result = _analyze(
        [
            _table(),
            RawDocxParagraph("표 1. 첫 번째 표"),
            _table(),
            RawDocxParagraph("표 2. 두 번째 표"),
        ]
    )

    assert result.tables[0].caption == "표 1. 첫 번째 표"
    assert result.tables[1].caption == "표 2. 두 번째 표"


def test_sentence_starting_with_table_number_is_not_a_caption() -> None:
    result = _analyze([RawDocxParagraph("표 1은 다음과 같다."), _table()])

    assert result.tables[0].caption is None
    assert result.blocks[0].kind == ElementKind.PARAGRAPH


def test_caption_separated_by_empty_paragraph_is_linked() -> None:
    result = _analyze(
        [
            RawDocxParagraph("표 1. 제목"),
            RawDocxParagraph("   "),
            _table(),
        ]
    )

    assert result.tables[0].caption == "표 1. 제목"


def test_caption_followed_by_bracket_is_still_a_caption() -> None:
    for caption in ("표 1(단위: 원)", "표 1「요율」"):
        result = _analyze([RawDocxParagraph(caption), _table()])

        assert result.tables[0].caption == caption


def _image(name: str) -> RawPptxImage:
    return RawPptxImage(
        shape_id=name,
        name=name,
        alt_text="",
        media_part=f"word/media/{name}.png",
        extension=".png",
        rect_pt=(50.0, 50.0, 300.0, 250.0),
        raw_bytes=b"x",
        pixel_width=100,
        pixel_height=80,
    )


def test_caption_numbers_continue_from_earlier_pages() -> None:
    items = [
        _image("second"),
        RawDocxParagraph("그림 2. 둘째"),
        _image("third"),
        RawDocxParagraph("그림 3. 셋째"),
    ]
    result = analyze_docx_page(
        _page(items), doc_body_font_size=11.0, repeating_logos=set(), prior_items=[_image("first")]
    )

    assert [visual.caption for visual in result.visuals] == ["그림 2. 둘째", "그림 3. 셋째"]
