"""decode_pdf_image_stream의 CIE Lab 색공간 거부 회귀 테스트."""

from __future__ import annotations

import pytest

from autoetl.parser.image_io import decode_pdf_image_stream


@pytest.mark.parametrize(
    "color_space",
    [
        "/Lab",
        "[/Lab << /WhitePoint [0.9505 1.0 1.089] /Range [-128 127 -128 127] >>]",
    ],
)
def test_decode_pdf_image_stream_returns_none_for_lab_colorspace(color_space: str) -> None:
    """3바이트 Lab 픽셀을 RGB로 저장하면 색이 뒤바뀌므로 렌더러 폴백으로 넘긴다."""
    pixels = bytes([50, 128, 128, 200, 80, 60, 10, 20, 30, 240, 255, 0])
    assert (
        decode_pdf_image_stream(
            pixels,
            filters=["/FlateDecode"],
            color_space=color_space,
            width=2,
            height=2,
            bits_per_component=8,
        )
        is None
    )
