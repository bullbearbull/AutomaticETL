"""MS-CFB 리더(`autoetl.parser.legacy.cfb`)의 요약 문자열과 안쪽 BLIP 보강 테스트.

16비트 코드페이지(UTF-16)로 적힌 VT_LPSTR 제목·작성자와, OfficeArtFBSE 레코드
안에 들어 있는 BLIP 이미지를 지어낸 합성 입력으로 확인한다.
"""

from __future__ import annotations

import struct
from pathlib import Path

from autoetl.parser.legacy.cfb import (
    CfbFile,
    extract_officeart_blips,
    read_ole_summary_info,
)
from tests._parser_test_helpers import _write_cfb_v3


def _make_codepage_summary_stream(code_page: int, texts: dict[int, str], encoding: str) -> bytes:
    """지정한 코드페이지로 VT_LPSTR 속성을 담은 요약 속성셋 바이너리를 만든다."""
    props: list[tuple[int, bytes]] = [(1, struct.pack("<IH", 2, code_page) + b"\x00\x00")]
    terminator = b"\x00\x00" if encoding.startswith("utf-16") else b"\x00"
    for pid, text in texts.items():
        raw = text.encode(encoding) + terminator
        pad = (4 - (len(raw) % 4)) % 4
        props.append((pid, struct.pack("<II", 30, len(raw)) + raw + b"\x00" * pad))

    sec_hdr = 8 + len(props) * 8
    blobs = bytearray()
    offsets: list[int] = []
    for _pid, blob in props:
        offsets.append(sec_hdr + len(blobs))
        blobs.extend(blob)
    sec = bytearray(struct.pack("<II", sec_hdr + len(blobs), len(props)))
    for (pid, _blob), off in zip(props, offsets, strict=True):
        sec.extend(struct.pack("<II", pid, off))
    sec.extend(blobs)

    hdr = bytearray(48)
    struct.pack_into("<HHI", hdr, 0, 0xFFFE, 0, 0x00020501)
    struct.pack_into("<I", hdr, 24, 1)
    struct.pack_into("<I", hdr, 44, 48)
    return bytes(hdr) + bytes(sec)


def test_summary_info_reads_utf16_codepage_strings(tmp_path: Path) -> None:
    """코드페이지 1200·1201의 VT_LPSTR 제목과 작성자를 끝까지 읽는다."""
    for code_page, encoding in ((1200, "utf-16le"), (1201, "utf-16be")):
        stream = _make_codepage_summary_stream(code_page, {2: "가정통신문", 4: "홍길동"}, encoding)
        path = _write_cfb_v3(
            tmp_path / f"utf16_{code_page}.ole", {"\x05SummaryInformation": stream}
        )
        with CfbFile(path) as cfb:
            info = read_ole_summary_info(cfb)
        assert info.title == "가정통신문"
        assert info.author == "홍길동"


def _fake_jpeg(width: int = 96, height: int = 64) -> bytes:
    sof = b"\xff\xc0" + struct.pack(">H", 8) + b"\x08" + struct.pack(">HH", height, width) + b"\x01"
    return b"\xff\xd8" + sof + b"\xff\xd9"


def _dib(width: int = 24, height: int = 12) -> bytes:
    dib = bytearray(40)
    struct.pack_into("<I", dib, 0, 40)
    struct.pack_into("<i", dib, 4, width)
    struct.pack_into("<i", dib, 8, height)
    struct.pack_into("<H", dib, 12, 1)
    struct.pack_into("<H", dib, 14, 24)
    dib += b"\x00" * (width * height * 3)
    return bytes(dib)


def _blip_record(rec_type: int, inst: int, img: bytes) -> bytes:
    payload = b"\xab" * 16 + b"\xff" + img
    return struct.pack("<HHI", inst << 4, rec_type, len(payload)) + payload


def _fbse_record(inner: bytes, name: str, blip_type: int = 5, pad: int = 0) -> bytes:
    """OfficeArtFBSE(0xF007): 36바이트 머리 + 이름 + 안쪽 BLIP 레코드."""
    name_bytes = (name + "\x00").encode("utf-16le")
    head = bytearray(36)
    head[0] = blip_type
    head[1] = blip_type
    head[2:18] = b"\x11" * 16
    struct.pack_into("<H", head, 18, 0x00FF)
    struct.pack_into("<I", head, 20, len(inner))
    struct.pack_into("<I", head, 24, 1)
    struct.pack_into("<I", head, 28, 0xFFFFFFFF)
    head[33] = len(name_bytes)
    payload = bytes(head) + name_bytes + inner + b"\x00" * pad
    return struct.pack("<HHI", (blip_type << 4) | 0x2, 0xF007, len(payload)) + payload


def test_blips_inside_officeart_fbse() -> None:
    """OfficeArtBStoreContainer 안의 OfficeArtFBSE에 든 JPEG·DIB BLIP을 꺼낸다."""
    jpeg = _fake_jpeg(96, 64)
    dib = _dib(24, 12)
    fbse_blobs = _fbse_record(
        _blip_record(0xF01D, 0x46A, jpeg), "그림 하나", 5, pad=2
    ) + _fbse_record(_blip_record(0xF01F, 0x7A8, dib), "그림 둘", 7)
    container = struct.pack("<HHI", 0x000F, 0xF001, len(fbse_blobs)) + fbse_blobs

    blips = extract_officeart_blips(container)
    assert [b.extension for b in blips] == [".jpg", ".bmp"]
    assert (blips[0].pixel_width, blips[0].pixel_height) == (96, 64)
    assert blips[0].raw_bytes == jpeg
    assert blips[1].raw_bytes.startswith(b"BM")
    assert (blips[1].pixel_width, blips[1].pixel_height) == (24, 12)
