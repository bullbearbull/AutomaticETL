"""OfficeArt의 JPEG 두 번째 레코드 형식도 그림으로 읽는지 확인한다."""

from __future__ import annotations

import struct

from autoetl.parser.legacy.cfb import extract_officeart_blips


def _fake_jpeg(width: int = 96, height: int = 64) -> bytes:
    sof = b"\xff\xc0" + struct.pack(">H", 8) + b"\x08" + struct.pack(">HH", height, width) + b"\x01"
    return b"\xff\xd8" + sof + b"\xff\xd9"


def test_jpeg2_blip_record_is_extracted() -> None:
    jpeg = _fake_jpeg()
    payload = b"\xab" * 16 + b"\xff" + jpeg
    record = struct.pack("<HHI", 0x46A << 4, 0xF02A, len(payload)) + payload

    blips = extract_officeart_blips(record)

    assert len(blips) == 1
    assert blips[0].extension == ".jpg"
    assert blips[0].raw_bytes == jpeg
    assert (blips[0].pixel_width, blips[0].pixel_height) == (96, 64)
