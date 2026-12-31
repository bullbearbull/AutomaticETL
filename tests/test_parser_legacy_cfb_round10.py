"""구형 오피스 컨테이너·변환 라운드10 버그 테스트."""

from __future__ import annotations

import math
import struct
import zlib
from pathlib import Path

import pytest

from autoetl.parser.adapters import ParserInputError
from autoetl.parser.image_io import encode_png
from autoetl.parser.legacy.cfb import extract_officeart_blips
from autoetl.parser.legacy.converter import convert_legacy_office_document


@pytest.mark.parametrize("timeout", [0, -1, math.nan, math.inf, True, "30"])
def test_invalid_timeout_is_rejected_before_converting(tmp_path: Path, timeout: object) -> None:
    src = tmp_path / "문서.doc"
    src.write_bytes(b"fake")
    out_dir = tmp_path / "out"
    with pytest.raises(ParserInputError):
        convert_legacy_office_document(
            src,
            "docx",
            out_dir,
            timeout_seconds=timeout,  # type: ignore[arg-type]
        )
    assert not out_dir.exists()


def test_bitfields_dib_blip_pixel_offset_skips_color_masks() -> None:
    # 16비트 BI_BITFIELDS DIB은 40바이트 헤더 뒤에 색 마스크 12바이트가 붙는다.
    dib = bytearray(40)
    struct.pack_into("<IiiHHI", dib, 0, 40, 20, 10, 1, 16, 3)
    masks = struct.pack("<III", 0xF800, 0x07E0, 0x001F)
    pixels = b"\x00" * (20 * 10 * 2)
    payload = b"\xab" * 16 + b"\xff" + bytes(dib) + masks + pixels
    record = struct.pack("<HHI", 0x7A8 << 4, 0xF01F, len(payload)) + payload
    blips = extract_officeart_blips(record)
    assert len(blips) == 1
    assert blips[0].raw_bytes.startswith(b"BM")
    assert struct.unpack_from("<I", blips[0].raw_bytes, 10)[0] == 14 + 40 + 12
    assert blips[0].raw_bytes[14 + 40 + 12 :] == pixels


def _png_chunk(chunk_type: bytes, payload: bytes) -> bytes:
    crc = zlib.crc32(payload, zlib.crc32(chunk_type)) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + chunk_type + payload + struct.pack(">I", crc)


def test_png_fallback_ignores_iend_inside_text_chunk() -> None:
    png = encode_png(bytes((70, 110, 150)) * 32 * 24, 32, 24)
    text_chunk = _png_chunk(b"tEXt", b"Comment\x00IEND is only a word here")
    # IHDR 청크(8바이트 서명 + 25바이트) 뒤에 글자 청크를 끼운다.
    with_text = png[:33] + text_chunk + png[33:]
    blips = extract_officeart_blips(b"junk-header!" + with_text)
    assert len(blips) == 1
    assert blips[0].raw_bytes == with_text
