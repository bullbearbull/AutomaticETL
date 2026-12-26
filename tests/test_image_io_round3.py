"""순수 Python 이미지 추출(image_io) 추가 회귀 테스트 — Indexed·별색 PDF 이미지."""

from __future__ import annotations

import pytest

from autoetl.parser.image_io import decode_pdf_image_stream


@pytest.mark.parametrize(
    "color_space",
    [
        "/Indexed",
        "[/Indexed /DeviceRGB 255 <000000ff0000>]",
        "[/Indexed /DeviceGray 15 <00ff>]",
        "[/Indexed /DeviceCMYK 255 <00000000>]",
        "[/Separation /Spot1 /DeviceCMYK <...>]",
        "[/DeviceN [/Cyan /Magenta] /DeviceCMYK <...>]",
    ],
)
def test_decode_pdf_image_stream_returns_none_for_indexed_and_spot_colorspaces(
    color_space: str,
) -> None:
    """8비트 팔레트 인덱스·별색 스트림은 길이가 w*h와 같아도 그레이로 저장하면 안 된다."""
    # 픽셀당 1바이트(팔레트 인덱스/잉크 농도)라 len == 2 * 2 == 4.
    pixels = bytes([0, 1, 2, 3])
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
