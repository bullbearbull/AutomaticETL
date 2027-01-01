"""페이지 레이아웃 8차 회귀 테스트 — 겹친·밖으로 나간 상자와 좁은 섹션."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from autoetl.parser.contracts import ElementKind
from autoetl.parser.docx.elements import RawDocxBodyItem, RawDocxPage, RawDocxParagraph
from autoetl.parser.docx.router import analyze_docx_page
from autoetl.parser.layout_detector import OnnxDocLayoutDetector
from autoetl.parser.pptx.elements import RawPptxImage


def _image(name: str, rect: tuple[float, float, float, float]) -> RawPptxImage:
    """시험용 삽입 이미지 하나를 만든다."""
    return RawPptxImage(
        shape_id=name,
        name=name,
        alt_text="",
        media_part=f"word/media/{name}.png",
        extension=".png",
        rect_pt=rect,
        raw_bytes=b"x",
        pixel_width=100,
        pixel_height=80,
    )


def _page(
    items: list[RawDocxBodyItem],
    *,
    width: float = 600.0,
    height: float = 800.0,
    margin: float = 50.0,
    columns: int = 1,
    column_space: float = 18.0,
) -> RawDocxPage:
    """시험용 DOCX 페이지 하나를 만든다."""
    return RawDocxPage(
        page_number=1,
        width_pt=width,
        height_pt=height,
        margin_top_pt=margin,
        margin_bottom_pt=margin,
        margin_left_pt=margin,
        margin_right_pt=margin,
        column_count=columns,
        column_space_pt=column_space,
        items=items,
    )


def test_overlapping_docx_images_do_not_make_a_full_page_scan() -> None:
    """같은 자리에 겹친 이미지 둘은 면적을 두 번 세면 안 된다."""
    rect = (50.0, 50.0, 350.0, 450.0)
    result = analyze_docx_page(
        _page([_image("a", rect), _image("b", rect)]),
        doc_body_font_size=11.0,
        repeating_logos=set(),
    )

    assert result.is_full_page_scan is False
    assert [v.element_kind for v in result.visuals] == [
        ElementKind.FIGURE_IMAGE,
        ElementKind.FIGURE_IMAGE,
    ]


def test_docx_image_mostly_outside_page_is_not_a_full_page_scan() -> None:
    """페이지 밖에 대부분 나가 있는 이미지는 보이는 부분만 센다."""
    result = analyze_docx_page(
        _page([_image("a", (-500.0, 0.0, 100.0, 800.0))]),
        doc_body_font_size=11.0,
        repeating_logos=set(),
    )

    assert result.is_full_page_scan is False
    assert [v.element_kind for v in result.visuals] == [ElementKind.FIGURE_IMAGE]


def test_docx_image_wholly_outside_page_has_no_visual_region() -> None:
    """페이지 밖에 완전히 있는 이미지는 보이지 않으므로 영역을 만들지 않는다."""
    result = analyze_docx_page(
        _page([_image("a", (700.0, 0.0, 1300.0, 800.0)), RawDocxParagraph("본문 " * 20)]),
        doc_body_font_size=11.0,
        repeating_logos=set(),
    )

    assert result.visuals == []


def test_narrow_docx_section_column_gutter_stays_inside_usable_area() -> None:
    """좁은 섹션에서 큰 여백이 있어도 단 사이 경계는 본문 영역 안에 있어야 한다."""
    result = analyze_docx_page(
        _page(
            [RawDocxParagraph("본문 " * 30)],
            width=210.0,
            height=297.0,
            margin=72.0,
            columns=2,
        ),
        doc_body_font_size=11.0,
        repeating_logos=set(),
    )

    # 여백은 페이지 너비의 25%로 제한되므로 본문 영역은 52.5~157.5pt이고
    # 두 단의 경계는 그 한가운데인 105pt여야 한다.
    assert result.route.metrics.column_gutters_x == [105.0]
    assert result.blocks[0].bbox.x0 == 52.5
    assert result.blocks[0].bbox.x1 <= 96.0


def test_onnx_normalized_box_overshooting_page_edge_is_kept() -> None:
    """정규화 좌표가 페이지 가장자리를 넘어도 픽셀 좌표로 오해하면 안 된다."""
    det = OnnxDocLayoutDetector(
        model_path=Path("model.onnx"),
        labels=["doc_title", "table", "chart", "text"],
    )
    outputs = [[[1, 0.9, 0.1, 0.1, 1.2, 0.5], [3, 0.8, 0.1, 0.6, 0.9, 0.9]]]

    parsed = det._parse_outputs(outputs, orig_w=1000, orig_h=1000, target_w=800, target_h=800)

    assert [box.raw_label for box in parsed] == ["table", "text"]
    assert parsed[0].bbox_px == (100.0, 100.0, 1000.0, 500.0)
    assert parsed[1].bbox_px == (100.0, 600.0, 900.0, 900.0)


@pytest.mark.parametrize(
    ("left", "right", "width", "columns", "space", "gutters"),
    [
        (50.0, 250.0, 595.0, 2, 18.0, [197.5]),
        (10.0, 200.0, 600.0, 2, 18.0, [205.0]),
        (50.0, 50.0, 595.0, 3, 200.0, [181.7, 413.3]),
    ],
)
def test_stated_docx_columns_inside_the_body_are_kept(
    left: float, right: float, width: float, columns: int, space: float, gutters: list[float]
) -> None:
    """한쪽 여백이 넓거나 단 간격이 커도 본문 안에 드는 경계는 적힌 그대로다."""
    page = replace(
        _page(
            [RawDocxParagraph(text="본문 문장")], width=width, columns=columns, column_space=space
        ),
        margin_left_pt=left,
        margin_right_pt=right,
    )

    result = analyze_docx_page(page, doc_body_font_size=10.0, repeating_logos=set())

    assert result.route.metrics.column_gutters_x == gutters


@pytest.mark.parametrize("box", [[0, 0, 2, 2], [0, 0, 1.5, 1.5]])
def test_onnx_tiny_pixel_box_is_not_stretched_to_the_page(box: list[float]) -> None:
    det = OnnxDocLayoutDetector(model_path=Path("model.onnx"), labels=["doc_title", "text"])

    parsed = det._parse_outputs(
        [[[1, 0.9, *box]]], orig_w=1000, orig_h=1000, target_w=800, target_h=800
    )

    assert parsed == []


def test_onnx_normalized_full_box_on_a_tiny_image_is_kept() -> None:
    det = OnnxDocLayoutDetector(model_path=Path("model.onnx"), labels=["doc_title", "text"])

    parsed = det._parse_outputs(
        [[[1, 0.9, 0, 0, 1, 1]]], orig_w=4, orig_h=4, target_w=800, target_h=800
    )

    assert [box.bbox_px for box in parsed] == [(0.0, 0.0, 4.0, 4.0)]
