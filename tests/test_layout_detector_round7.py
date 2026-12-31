"""레이아웃 탐지기(layout_detector) 7차 회귀 테스트 — 큰 스캔의 1px 격자선과 밀집 문단."""

from __future__ import annotations

from autoetl.parser.adapters import DetectedLayoutBox, LayoutDetectionInput
from autoetl.parser.contracts import ElementKind
from autoetl.parser.image_io import encode_png
from autoetl.parser.layout_detector import HeuristicRasterLayoutDetector


def _detect(png: bytes, width: int, height: int) -> list[DetectedLayoutBox]:
    inp = LayoutDetectionInput(
        page=1,
        image_bytes=png,
        image_extension=".png",
        image_width_px=width,
        image_height_px=height,
        page_width_pt=595.0,
        page_height_pt=842.0,
    )
    return HeuristicRasterLayoutDetector().detect(inp)


def _fill_gray(
    buf: bytearray, width: int, height: int, x0: int, y0: int, x1: int, y1: int, value: int
) -> None:
    for y in range(max(0, y0), min(height, y1)):
        row = y * width
        for x in range(max(0, x0), min(width, x1)):
            buf[row + x] = value


def _draw_text_line_rgb(
    buf: bytearray, width: int, height: int, x0: int, y0: int, x1: int, line_h: int
) -> None:
    """실제 글줄처럼 띄엄띄엄한 글자 획을 RGB 캔버스에 그린다."""
    x = x0
    toggle = 0
    while x < x1 - 4:
        glyph_w = 5 if (toggle % 3) != 0 else 8
        x_end = min(x1, x + glyph_w)
        for y in range(y0, y0 + line_h):
            row = y * width * 3
            for px_x in range(x, x_end):
                off = row + px_x * 3
                buf[off] = 20
                buf[off + 1] = 20
                buf[off + 2] = 20
        x += glyph_w + (6 if (toggle % 4) == 3 else 3)
        toggle += 1


def test_heuristic_detector_keeps_dense_body_paragraph_as_text() -> None:
    """줄이 4줄 이상인 촘촘한 본문 문단이 그림(figure)으로 잘못 분류되면 안 된다."""
    width, height = 600, 840
    buf = bytearray([255] * (width * height * 3))
    for line_idx in range(4):
        _draw_text_line_rgb(buf, width, height, 60, 120 + line_idx * 20, 520, 10)
    png = encode_png(bytes(buf), width, height, channels=3)

    boxes = _detect(png, width, height)

    assert len(boxes) == 1
    assert boxes[0].raw_label == "text"
    assert boxes[0].element_kind == ElementKind.PARAGRAPH


def test_heuristic_detector_keeps_borderless_bar_chart_as_figure() -> None:
    """축선 없이 가로 막대만 있는 그래프는 글 블록으로 바뀌지 않는다."""
    width, height = 600, 840
    buf = bytearray([255] * (width * height))
    for index, length in enumerate((400, 320, 120, 240, 200)):
        y0 = 200 + index * 30
        _fill_gray(buf, width, height, 100, y0, 100 + length, y0 + 20, 0)
    png = encode_png(bytes(buf), width, height, channels=1)

    boxes = _detect(png, width, height)

    assert [box.raw_label for box in boxes] == ["figure"]
