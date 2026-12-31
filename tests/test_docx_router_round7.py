"""DOCX 라우터의 번호가 이어지는 캡션·문장 판정 회귀 테스트."""

from __future__ import annotations

from autoetl.parser.contracts import ElementKind, ExtractedTable, ParseStrategy
from autoetl.parser.docx.elements import (
    RawDocxBodyItem,
    RawDocxPage,
    RawDocxParagraph,
    RawDocxTableItem,
)
from autoetl.parser.docx.ooxml import make_bbox
from autoetl.parser.docx.router import (
    AnalyzedDocxPage,
    analyze_docx_page,
)
from autoetl.parser.pptx.elements import RawPptxImage


def _page(items: list[RawDocxBodyItem], *, number: int = 1) -> RawDocxPage:
    return RawDocxPage(
        page_number=number,
        width_pt=595.0,
        height_pt=842.0,
        margin_top_pt=50.0,
        margin_bottom_pt=50.0,
        margin_left_pt=50.0,
        margin_right_pt=50.0,
        column_count=1,
        column_space_pt=18.0,
        items=items,
    )


def _logo(shape_id: str) -> RawPptxImage:
    return RawPptxImage(
        shape_id=shape_id,
        name="로고",
        alt_text="",
        media_part="word/media/logo.png",
        extension=".png",
        rect_pt=(50.0, 20.0, 110.0, 50.0),
        raw_bytes=b"logo",
        pixel_width=60,
        pixel_height=30,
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
            headers=["값"],
            rows=[["1"]],
        ),
        raw_width_pt=450.0,
        raw_height_pt=100.0,
    )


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


def _analyze(items: list[RawDocxBodyItem]) -> AnalyzedDocxPage:
    return analyze_docx_page(_page(items), doc_body_font_size=11.0, repeating_logos=set())


def test_sentence_starting_with_dotted_or_listed_table_number_is_not_a_caption() -> None:
    """`표 1.1은`, `표 1, 2는`처럼 번호가 이어지는 문장은 표 캡션이 아니다."""
    for sentence in ("표 1.1은 부문별 실적을 정리한 것이다.", "표 1, 2는 같은 기준을 쓴다."):
        result = _analyze([RawDocxParagraph(sentence), _table()])

        assert result.tables[0].caption is None
        assert result.blocks[0].kind == ElementKind.PARAGRAPH


def test_sentence_with_dotted_figure_number_does_not_take_the_figure_caption() -> None:
    """그림을 소개하는 문장이 먼저 와도 아래에 적힌 진짜 그림 캡션이 붙는다."""
    result = _analyze(
        [
            RawDocxParagraph("그림 1.2에서 보이듯 화면 구성이 바뀐다."),
            _image("dashboard"),
            RawDocxParagraph("그림 1.2. 대시보드 화면"),
        ]
    )

    assert result.visuals[0].caption == "그림 1.2. 대시보드 화면"
    assert result.blocks[0].kind == ElementKind.PARAGRAPH


def test_dotted_number_caption_is_still_linked() -> None:
    """번호 뒤에 붙는 점이 캡션의 일부인 경우(`표 1.1. 제목`)는 그대로 캡션이다."""
    for caption in ("표 1.1. 분기별 실적", "표 1.2 분기별 실적", "표 1. 2024년 실적"):
        result = _analyze([RawDocxParagraph(caption), _table()])

        assert result.tables[0].caption == caption


def test_caption_with_lettered_sub_number_is_still_linked() -> None:
    """`그림 1.2a. 제목`처럼 번호 뒤에 글자가 붙은 캡션은 그대로 캡션이다."""
    result = _analyze([_image("dashboard"), RawDocxParagraph("그림 1.2a. 대시보드 화면")])

    assert result.visuals[0].caption == "그림 1.2a. 대시보드 화면"


def test_chapter_numbered_caption_does_not_count_as_table_order() -> None:
    """`표 1.2`의 `1`은 장 번호이므로 첫 번째 표로 끌어가지 않는다."""
    result = _analyze(
        [
            RawDocxParagraph("표 1.1은 부문별 실적을 정리한 것이다."),
            _table(),
            RawDocxParagraph("표 1.2. 비용 현황"),
            _table(),
        ]
    )

    assert [t.caption for t in result.tables] == [None, "표 1.2. 비용 현황"]
