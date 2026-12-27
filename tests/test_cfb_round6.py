"""CFB 리더의 TIFF BLIP·많은 스트림·코어 헤더 DIB 경계 테스트."""

from __future__ import annotations

import struct
from pathlib import Path

from autoetl.parser.legacy.cfb import CfbFile, extract_officeart_blips
from tests._parser_test_helpers import _write_cfb_v3


def _blip_record(rec_type: int, inst: int, img: bytes) -> bytes:
    """1-UID OfficeArt BLIP 레코드를 만든다."""
    payload = b"\xab" * 16 + b"\xff" + img
    return struct.pack("<HHI", inst << 4, rec_type, len(payload)) + payload


def _tiff(width: int, height: int, *, big_endian: bool = False) -> bytes:
    """너비·높이 태그만 있는 최소 TIFF를 만든다."""
    if big_endian:
        entries = b"".join(
            struct.pack(">HHIHH", tag, 3, 1, value, 0)
            for tag, value in ((256, width), (257, height))
        )
        return (
            b"MM\x00*"
            + struct.pack(">I", 8)
            + struct.pack(">H", 2)
            + entries
            + struct.pack(">I", 0)
        )
    entries = b"".join(
        struct.pack("<HHII", tag, 4, 1, value) for tag, value in ((256, width), (257, height))
    )
    return b"II*\x00" + struct.pack("<I", 8) + struct.pack("<H", 2) + entries + struct.pack("<I", 0)


def test_tiff_blip_is_extracted_with_tiff_extension() -> None:
    """TIFF BLIP(0xF029)이 버려지지 않고 TIFF 확장자와 크기로 나온다."""
    little = _tiff(32, 24)
    big = _tiff(40, 30, big_endian=True)
    blob = _blip_record(0xF029, 0x6E2, little) + _blip_record(0xF029, 0x6E2, big)

    blips = extract_officeart_blips(blob)

    assert [b.extension for b in blips] == [".tiff", ".tiff"]
    assert [(b.pixel_width, b.pixel_height) for b in blips] == [(32, 24), (40, 30)]
    assert blips[0].raw_bytes == little
    assert blips[1].raw_bytes == big


def test_many_streams_do_not_overflow_directory_walk(tmp_path: Path) -> None:
    """형제 링크로 길게 이어진 스트림이 많아도 파일이 열리고 끝 스트림을 읽는다."""
    streams = {f"조각{i:04d}": f"값{i}".encode() for i in range(2000)}
    path = _write_cfb_v3(tmp_path / "many.ole", streams)

    with CfbFile(path) as cfb:
        assert len(cfb.list_streams()) == 2000
        assert cfb.read_stream("조각0000") == "값0".encode()
        assert cfb.read_stream("조각1999") == "값1999".encode()


def _core_dib(width: int, height: int, bit_count: int) -> tuple[bytes, bytes, bytes]:
    """BITMAPCOREHEADER(12바이트) DIB와 팔레트·픽셀 바이트를 만든다."""
    palette = b""
    if bit_count <= 8:
        palette = b"".join(bytes((i, i, i)) for i in range(1 << bit_count))
    pixels = bytes((i * 7) % 256 for i in range(width * height * max(1, bit_count // 8)))
    header = struct.pack("<IHHHH", 12, width, height, 1, bit_count)
    return header + palette + pixels, palette, pixels


def test_core_header_dib_blip_becomes_valid_bmp() -> None:
    """코어 헤더 DIB가 올바른 크기와 픽셀 위치를 가진 BMP로 바뀐다."""
    dib24, _palette24, pixels24 = _core_dib(20, 10, 24)
    dib8, palette8, pixels8 = _core_dib(16, 16, 8)
    blob = _blip_record(0xF01F, 0x7A8, dib24) + _blip_record(0xF01F, 0x7A8, dib8)

    blips = extract_officeart_blips(blob)

    assert [b.extension for b in blips] == [".bmp", ".bmp"]
    assert [(b.pixel_width, b.pixel_height) for b in blips] == [(20, 10), (16, 16)]
    offset24 = struct.unpack_from("<I", blips[0].raw_bytes, 10)[0]
    assert blips[0].raw_bytes[offset24:] == pixels24
    offset8 = struct.unpack_from("<I", blips[1].raw_bytes, 10)[0]
    assert offset8 == 14 + 40 + 256 * 4
    assert blips[1].raw_bytes[offset8:] == pixels8
    # 팔레트 첫 항목은 3바이트에서 4바이트(BGR+0)로 넓어진다.
    assert blips[1].raw_bytes[54:58] == palette8[:3] + b"\x00"
    assert blips[1].raw_bytes[54 + 255 * 4 : 54 + 256 * 4] == palette8[-3:] + b"\x00"
