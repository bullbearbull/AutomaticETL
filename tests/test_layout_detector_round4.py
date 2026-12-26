"""레이아웃 탐지의 중첩 캡션·2단 순서·투명 이미지 회귀 테스트."""

from __future__ import annotations

from autoetl.parser.adapters import DetectedLayoutBox, LayoutDetectionInput
from autoetl.parser.contracts import ElementKind, ParseStrategy
from autoetl.parser.image_io import encode_png
from autoetl.parser.layout_detector import (
    HeuristicRasterLayoutDetector,
    apply_layout_nms,
    sort_layout_boxes_reading_order,
)


def _box(
    label: str,
    kind: ElementKind,
    bbox: tuple[float, float, float, float],
    score: float = 0.9,
) -> DetectedLayoutBox:
    """시험용 검출 박스 하나를 만든다."""
    return DetectedLayoutBox(
        raw_label=label,
        element_kind=kind,
        recommended_strategy=ParseStrategy.EMBEDDED_IMAGE_OCR,
        bbox_px=bbox,
        score=score,
    )


def test_nms_keeps_caption_inside_figure() -> None:
    """그림 상자 안에 들어간 캡션은 그림과 다른 영역이라 남아야 한다."""
    chart = _box("chart", ElementKind.FIGURE_IMAGE, (0.0, 0.0, 200.0, 200.0), 0.9)
    caption = _box("figure_title", ElementKind.CAPTION, (10.0, 170.0, 190.0, 195.0), 0.8)

    kept = apply_layout_nms([chart, caption])

    assert [box.raw_label for box in kept] == ["chart", "figure_title"]


def test_reading_order_title_over_one_tall_column() -> None:
    """제목 아래 왼쪽 단이 한 상자뿐이어도 오른쪽 단과 섞이면 안 된다."""
    boxes = [
        _box("title", ElementKind.HEADING, (50.0, 40.0, 950.0, 100.0)),
        _box("left", ElementKind.PARAGRAPH, (50.0, 160.0, 460.0, 600.0)),
        _box("right1", ElementKind.PARAGRAPH, (530.0, 150.0, 950.0, 300.0)),
        _box("right2", ElementKind.PARAGRAPH, (530.0, 330.0, 950.0, 600.0)),
    ]

    ordered = sort_layout_boxes_reading_order(boxes, page_width_px=1000.0)

    assert [box.raw_label for box in ordered] == ["title", "left", "right1", "right2"]


def test_reading_order_title_over_unequal_columns() -> None:
    """넓은 본문 단과 좁은 옆 단도 단별로 읽어야 한다."""
    boxes = [
        _box("title", ElementKind.HEADING, (50.0, 40.0, 950.0, 100.0)),
        _box("main1", ElementKind.PARAGRAPH, (50.0, 160.0, 680.0, 300.0)),
        _box("main2", ElementKind.PARAGRAPH, (50.0, 330.0, 680.0, 500.0)),
        _box("side1", ElementKind.PARAGRAPH, (710.0, 160.0, 950.0, 300.0)),
        _box("side2", ElementKind.PARAGRAPH, (710.0, 330.0, 950.0, 500.0)),
    ]

    ordered = sort_layout_boxes_reading_order(boxes, page_width_px=1000.0)

    assert [box.raw_label for box in ordered] == ["title", "main1", "main2", "side1", "side2"]


def test_heuristic_detector_ignores_transparent_pixels() -> None:
    """투명한 검정 배경은 잉크가 아니므로 글줄만 찾아야 한다."""
    width = height = 300
    rgba = bytearray()
    for _ in range(width * height):
        rgba.extend((0, 0, 0, 0))
    for line_y in (100, 120, 140):
        for glyph_x in range(40, 200, 20):
            for y in range(line_y, line_y + 6):
                for x in range(glyph_x, glyph_x + 8):
                    offset = (y * width + x) * 4
                    rgba[offset : offset + 4] = bytes((0, 0, 0, 255))
    png = encode_png(bytes(rgba), width, height, channels=4)
    inp = LayoutDetectionInput(
        page=1,
        image_bytes=png,
        image_extension=".png",
        image_width_px=width,
        image_height_px=height,
        page_width_pt=595.0,
        page_height_pt=842.0,
    )

    boxes = HeuristicRasterLayoutDetector().detect(inp)

    assert boxes
    assert all(box.raw_label == "text" for box in boxes)
    assert all(box.bbox_px[2] < width for box in boxes)
