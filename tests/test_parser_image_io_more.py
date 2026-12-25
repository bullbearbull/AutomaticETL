"""순수 Python 이미지 I/O(`autoetl.parser.image_io`)의 PNG 투명도·PDF 색공간 경계 테스트."""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

from autoetl.parser.image_io import decode_pdf_image_stream, decode_png
from tests._parser_test_helpers import _chunk


def _synthetic_png(
    width: int,
    height: int,
    *,
    bit_depth: int = 8,
    color_type: int = 0,
    scanlines: bytes = b"",
    palette: bytes | None = None,
    trns: bytes | None = None,
) -> bytes:
    """합성 IHDR·PLTE·tRNS·IDAT로 작은 PNG 바이트를 만든다."""
    ihdr = struct.pack(">IIBBBBB", width, height, bit_depth, color_type, 0, 0, 0)
    out = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr)
    if palette is not None:
        out += _chunk(b"PLTE", palette)
    if trns is not None:
        out += _chunk(b"tRNS", trns)
    out += _chunk(b"IDAT", zlib.compress(scanlines))
    out += _chunk(b"IEND", b"")
    return out


def test_decode_png_applies_trns_transparency(tmp_path: Path) -> None:
    """tRNS 투명 키가 있는 팔레트·Gray·RGB PNG도 알파를 보존한다."""
    palette_png = _synthetic_png(
        3,
        1,
        color_type=3,
        palette=bytes([255, 0, 0, 0, 255, 0, 0, 0, 255]),
        trns=bytes([0, 128]),
        scanlines=b"\x00" + bytes([0, 1, 2]),
    )
    palette_path = tmp_path / "palette_trns.png"
    palette_path.write_bytes(palette_png)
    palette_dec = decode_png(palette_path.read_bytes())
    assert palette_dec is not None
    assert palette_dec.channels == 4
    assert palette_dec.pixels == bytes([255, 0, 0, 0, 0, 255, 0, 128, 0, 0, 255, 255])

    gray_png = _synthetic_png(
        3,
        1,
        color_type=0,
        trns=struct.pack(">H", 10),
        scanlines=b"\x00" + bytes([10, 20, 30]),
    )
    gray_path = tmp_path / "gray_trns.png"
    gray_path.write_bytes(gray_png)
    gray_dec = decode_png(gray_path.read_bytes())
    assert gray_dec is not None
    assert gray_dec.channels == 2
    assert gray_dec.pixels == bytes([10, 0, 20, 255, 30, 255])

    rgb_png = _synthetic_png(
        2,
        1,
        color_type=2,
        trns=struct.pack(">HHH", 10, 20, 30),
        scanlines=b"\x00" + bytes([10, 20, 30, 1, 2, 3]),
    )
    rgb_path = tmp_path / "rgb_trns.png"
    rgb_path.write_bytes(rgb_png)
    rgb_dec = decode_png(rgb_path.read_bytes())
    assert rgb_dec is not None
    assert rgb_dec.channels == 4
    assert rgb_dec.pixels == bytes([10, 20, 30, 0, 1, 2, 3, 255])

    onebit_png = _synthetic_png(
        3,
        1,
        bit_depth=1,
        color_type=0,
        trns=struct.pack(">H", 1),
        scanlines=b"\x00" + bytes([0b01100000]),
    )
    onebit_path = tmp_path / "onebit_trns.png"
    onebit_path.write_bytes(onebit_png)
    onebit_dec = decode_png(onebit_path.read_bytes())
    assert onebit_dec is not None
    assert onebit_dec.channels == 2
    assert onebit_dec.pixels == bytes([0, 255, 255, 0, 255, 0])


def test_decode_pdf_image_stream_rejects_indexed_palette(tmp_path: Path) -> None:
    """인덱스 팔레트 PDF 이미지의 팔레트 인덱스를 그레이스케일로 오인하지 않는다."""
    indexed_path = tmp_path / "indexed_palette_stream.bin"
    indexed_path.write_bytes(bytes([0, 1, 2, 3]))
    assert (
        decode_pdf_image_stream(
            indexed_path.read_bytes(),
            filters=["/FlateDecode"],
            color_space="/Indexed",
            width=2,
            height=2,
        )
        is None
    )
