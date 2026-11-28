"""MS-CFB 리더(`autoetl.parser.legacy.cfb`) 오류·빈 입력·경계 값 엣지 테스트.

유효한 합성 CFB를 만든 뒤 헤더/디렉터리 바이트를 고쳐 손상 경로를 검증하고,
PropertySet 메타데이터·OfficeArt BLIP 추출의 드문 분기를 작은 입력으로 확인한다.
"""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

from autoetl.parser.adapters import ParserInputError
from autoetl.parser.image_io import encode_png
from autoetl.parser.legacy.cfb import (
    MAX_CFB_FILE_BYTES,
    CfbFile,
    OleSummaryInfo,
    _decode_ole_prop_string,
    _wrap_dib_as_bmp,
    extract_officeart_blips,
    read_ole_summary_info,
)
from tests._parser_test_helpers import (
    _DIFSECT,
    _ENDOFCHAIN,
    _FREESECT,
    _make_ole_summary_stream,
    _write_cfb_v3,
)


def _wrap_officeart_png_blip(png_bytes: bytes) -> bytes:
    ver_inst = (0x6E0 << 4) | 0x0
    payload = b"\xab" * 16 + b"\xff" + png_bytes
    return struct.pack("<HHI", ver_inst, 0xF01E, len(payload)) + payload


def _png(width: int = 32, height: int = 24) -> bytes:
    return encode_png(bytes((70, 110, 150)) * width * height, width, height)


def _patch(path: Path, offset: int, data: bytes) -> None:
    raw = bytearray(path.read_bytes())
    raw[offset : offset + len(data)] = data
    path.write_bytes(bytes(raw))


# ---------------------------------------------------------------------------
# 열기 가드: 없음 · 디렉터리 · 크기 · 읽기 오류 · 헤더 손상
# ---------------------------------------------------------------------------


def test_cfb_missing_path_and_directory(tmp_path: Path) -> None:
    with pytest.raises(ParserInputError, match="존재하지 않는다"):
        CfbFile(tmp_path / "missing.hwp")
    with pytest.raises(ParserInputError, match="파일이 아니다"):
        CfbFile(tmp_path)


def test_cfb_too_small_and_too_large(tmp_path: Path) -> None:
    small = tmp_path / "small.ole"
    small.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 64)
    with pytest.raises(ParserInputError, match="크기 부족"):
        CfbFile(small)

    big = tmp_path / "big.ole"
    with big.open("wb") as fh:
        fh.truncate(MAX_CFB_FILE_BYTES + 1)
    with pytest.raises(ParserInputError, match="최대 허용 크기"):
        CfbFile(big)


def test_cfb_read_oserror(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = _write_cfb_v3(tmp_path / "ok.ole", {"S": b"data"})

    def _raise(self: Path) -> bytes:
        raise OSError("disk gone")

    monkeypatch.setattr(Path, "read_bytes", _raise)
    with pytest.raises(ParserInputError, match="읽을 수 없다"):
        CfbFile(path)


def test_cfb_bad_byte_order_and_sector_shifts(tmp_path: Path) -> None:
    base = _write_cfb_v3(tmp_path / "base.ole", {"S": b"data"})
    raw = base.read_bytes()

    bad_order = tmp_path / "order.ole"
    bad_order.write_bytes(raw)
    _patch(bad_order, 28, struct.pack("<H", 0x0000))
    with pytest.raises(ParserInputError, match="바이트 순서"):
        CfbFile(bad_order)

    bad_shift = tmp_path / "shift.ole"
    bad_shift.write_bytes(raw)
    _patch(bad_shift, 30, struct.pack("<H", 10))
    with pytest.raises(ParserInputError, match="섹터 크기"):
        CfbFile(bad_shift)

    bad_mini = tmp_path / "mini.ole"
    bad_mini.write_bytes(raw)
    _patch(bad_mini, 32, struct.pack("<H", 13))
    with pytest.raises(ParserInputError, match="섹터 크기"):
        CfbFile(bad_mini)


def test_cfb_root_entry_missing(tmp_path: Path) -> None:
    path = _write_cfb_v3(tmp_path / "root.ole", {"S": b"data"})
    raw = path.read_bytes()
    dir_sec = struct.unpack_from("<I", raw, 48)[0]
    dir_off = (dir_sec + 1) * 512
    _patch(path, dir_off + 66, b"\x00")  # root obj_type -> unknown
    with pytest.raises(ParserInputError, match="루트 디렉터리"):
        CfbFile(path)


def test_cfb_difat_extension_chain(tmp_path: Path) -> None:
    path = _write_cfb_v3(tmp_path / "difat.ole", {"S": b"x" * 5000})
    raw = bytearray(path.read_bytes())
    fat_sec = struct.unpack_from("<I", raw, 76)[0]
    new_sec = (len(raw) - 512) // 512
    entries = [fat_sec] + [_FREESECT] * 126 + [_ENDOFCHAIN]
    raw.extend(struct.pack(f"<{len(entries)}I", *entries))
    struct.pack_into("<I", raw, 68, new_sec)
    struct.pack_into("<I", raw, 72, 1)
    # 헤더 DIFAT 슬롯을 비워 FAT 섹터가 확장 DIFAT 체인으로만 발견되게 한다
    struct.pack_into("<I", raw, 76, _FREESECT)
    # 추가한 DIFAT 섹터를 FAT에 DIFSECT로 표시한다
    struct.pack_into("<I", raw, 512 + fat_sec * 512 + new_sec * 4, _DIFSECT)
    path.write_bytes(bytes(raw))
    with CfbFile(path) as cfb:
        assert cfb.read_stream("S") == b"x" * 5000


# ---------------------------------------------------------------------------
# 스트림 조회 · 체인 가드
# ---------------------------------------------------------------------------


def test_cfb_stream_lookup_case_backslash_and_missing(tmp_path: Path) -> None:
    path = _write_cfb_v3(tmp_path / "lookup.ole", {"BodyText/Section0": b"hello"})
    with CfbFile(path) as cfb:
        assert cfb.resolve_stream_name("bodytext\\section0") == "BodyText/Section0"
        assert cfb.resolve_stream_name("/BodyText/Section0") == "BodyText/Section0"
        assert cfb.has_stream("BODYTEXT/SECTION0")
        assert cfb.read_stream("nope") is None
        assert cfb.read_stream("BodyText/Section0") == b"hello"
        assert cfb.read_stream("BodyText/Section0", max_bytes=2) == b"he"


def test_cfb_empty_stream_and_chain_guards(tmp_path: Path) -> None:
    path = _write_cfb_v3(
        tmp_path / "guards.ole", {"Empty": b"", "Small": b"mini", "Big": b"y" * 5000}
    )
    with CfbFile(path) as cfb:
        assert cfb.read_stream("Empty") == b""
        assert cfb._read_sector(10**9) == b""
        assert cfb._read_fat_chain(_ENDOFCHAIN, max_bytes=100) == b""
        assert cfb._read_mini_chain(_ENDOFCHAIN, max_bytes=100) == b""
        assert cfb._read_fat_chain(10**6, max_bytes=100) == b""
        assert cfb.file_size == path.stat().st_size
        assert len(cfb.sha256) == 64


def test_cfb_close_releases_buffers(tmp_path: Path) -> None:
    path = _write_cfb_v3(tmp_path / "close.ole", {"S": b"data"})
    cfb = CfbFile(path)
    assert cfb.read_stream("S") == b"data"
    cfb.close()
    assert cfb._raw == b""
    assert cfb.read_stream("S") == b""


# ---------------------------------------------------------------------------
# PropertySet 문자열 디코딩 · 요약 메타데이터
# ---------------------------------------------------------------------------


def test_decode_ole_prop_string_empty_and_fallbacks() -> None:
    assert _decode_ole_prop_string(b"", "cp949") == ""
    assert _decode_ole_prop_string(b"abc\x00tail", "cp949") == "abc"
    assert _decode_ole_prop_string("한글".encode("cp949"), "cp949") == "한글"
    # 알 수 없는 인코딩 이름은 LookupError 후 utf-8/cp949/cp1252로 폴백
    assert _decode_ole_prop_string(b"plain", "no-such-codec") == "plain"
    assert _decode_ole_prop_string(b"\xff\xfe\xfd", "no-such-codec") != ""


def test_summary_info_valid_and_empty_stream(tmp_path: Path) -> None:
    path = _write_cfb_v3(
        tmp_path / "sum.ole",
        {
            "\x05SummaryInformation": _make_ole_summary_stream(
                title="제목", author="작성자", creator="App 1.0"
            )
        },
    )
    with CfbFile(path) as cfb:
        info = read_ole_summary_info(cfb)
        assert info.title == "제목"
        assert info.author == "작성자"
        assert info.creator_app == "App 1.0"

    empty = _write_cfb_v3(tmp_path / "empty.ole", {"\x05SummaryInformation": b""})
    with CfbFile(empty) as cfb:
        assert read_ole_summary_info(cfb) == OleSummaryInfo()


def _propset_header(blob: bytearray, **overrides: int) -> bytes:
    for off, val in overrides.items():
        struct.pack_into("<I", blob, int(off), val)
    return bytes(blob)


def test_summary_info_guard_paths(tmp_path: Path) -> None:
    valid = _make_ole_summary_stream(title="T")
    cases: list[bytes] = [
        valid[:40],  # too short
        _propset_header(bytearray(valid), **{"0": 0x0000}),  # bad byte order
        _propset_header(bytearray(valid), **{"24": 0}),  # zero sections
        _propset_header(bytearray(valid), **{"44": 10**6}),  # section offset beyond
    ]
    # num_props = 0 and > 512
    sec_off = struct.unpack_from("<I", valid, 44)[0]
    zero_props = bytearray(valid)
    struct.pack_into("<I", zero_props, sec_off + 4, 0)
    cases.append(bytes(zero_props))
    many_props = bytearray(valid)
    struct.pack_into("<I", many_props, sec_off + 4, 600)
    cases.append(bytes(many_props))

    for i, blob in enumerate(cases):
        p = _write_cfb_v3(tmp_path / f"guard{i}.ole", {"\x05SummaryInformation": blob})
        with CfbFile(p) as cfb:
            assert read_ole_summary_info(cfb) == OleSummaryInfo()


def test_summary_info_wide_string_and_author_fallback(tmp_path: Path) -> None:
    # VT_LPWSTR(31) 제목 + PID 8 작성자 폴백
    title_w = "넓은제목".encode("utf-16le") + b"\x00\x00"
    author = b"fallback" + b"\x00"
    props = [
        (2, struct.pack("<II", 31, len(title_w) // 2) + title_w),
        (8, struct.pack("<II", 30, len(author)) + author),
    ]
    sec_off = 48
    sec_hdr = 8 + len(props) * 8
    blobs = bytearray()
    offsets = []
    for _pid, blob in props:
        offsets.append(sec_hdr + len(blobs))
        blobs.extend(blob)
    sec = bytearray(struct.pack("<II", sec_hdr + len(blobs), len(props)))
    for (pid, _b), off in zip(props, offsets, strict=True):
        sec.extend(struct.pack("<II", pid, off))
    sec.extend(blobs)
    hdr = bytearray(48)
    struct.pack_into("<HHI", hdr, 0, 0xFFFE, 0, 0x00020501)
    struct.pack_into("<I", hdr, 24, 1)
    struct.pack_into("<I", hdr, 44, sec_off)
    blob = bytes(hdr) + bytes(sec)
    p = _write_cfb_v3(tmp_path / "wide.ole", {"\x05SummaryInformation": blob})
    with CfbFile(p) as cfb:
        info = read_ole_summary_info(cfb)
        assert info.title == "넓은제목"
        assert info.author == "fallback"


# ---------------------------------------------------------------------------
# DIB → BMP 래핑 · OfficeArt BLIP 추출
# ---------------------------------------------------------------------------


def _dib(width: int = 20, height: int = 10, bit_count: int = 24) -> bytes:
    dib = bytearray(40)
    struct.pack_into("<I", dib, 0, 40)
    struct.pack_into("<i", dib, 4, width)
    struct.pack_into("<i", dib, 8, height)
    struct.pack_into("<H", dib, 12, 1)
    struct.pack_into("<H", dib, 14, bit_count)
    dib += b"\x00" * (width * height * 3)
    return bytes(dib)


def test_wrap_dib_as_bmp_short_palette_and_truecolor() -> None:
    assert _wrap_dib_as_bmp(b"short") == b"short"
    truecolor = _wrap_dib_as_bmp(_dib(bit_count=24))
    assert truecolor.startswith(b"BM")
    assert struct.unpack_from("<I", truecolor, 10)[0] == 54  # pixel offset
    paletted = _wrap_dib_as_bmp(_dib(width=8, height=8, bit_count=8))
    assert paletted.startswith(b"BM")
    assert struct.unpack_from("<I", paletted, 10)[0] == 14 + 40 + 256 * 4


def _blip_record(rec_type: int, inst: int, img: bytes, *, two_uid: bool = False) -> bytes:
    uid = b"\xab" * 16 + b"\xff"
    if two_uid:
        uid += b"\xcd" * 16
    payload = uid + img
    return struct.pack("<HHI", (inst << 4), rec_type, len(payload)) + payload


def _fake_jpeg(width: int = 48, height: int = 32) -> bytes:
    sof = b"\xff\xc0" + struct.pack(">H", 8) + b"\x08" + struct.pack(">HH", height, width) + b"\x01"
    return b"\xff\xd8" + sof + b"\xff\xd9"


def test_blips_empty_short_and_png() -> None:
    assert extract_officeart_blips(b"") == []
    assert extract_officeart_blips(b"x" * 20) == []
    png = _png()
    blips = extract_officeart_blips(_wrap_officeart_png_blip(png))
    assert len(blips) == 1
    assert blips[0].extension == ".png"
    assert (blips[0].pixel_width, blips[0].pixel_height) == (32, 24)


def test_blips_jpeg_bmp_dib_and_two_uid() -> None:
    jpeg = _blip_record(0xF01D, 0x460, _fake_jpeg())
    bmp = _blip_record(0xF01F, 0x7A8, _wrap_dib_as_bmp(_dib()))
    dib = _blip_record(0xF01F, 0x7A8, _dib(width=24, height=12))
    two_uid = _blip_record(0xF01E, 0x6E1, _png(), two_uid=True)
    blips = extract_officeart_blips(jpeg + bmp + dib + two_uid)
    exts = [b.extension for b in blips]
    assert exts == [".jpg", ".bmp", ".bmp", ".png"]
    assert blips[0].pixel_width == 48
    assert blips[2].raw_bytes.startswith(b"BM")  # DIB이 BMP로 래핑됨


def test_blips_dedup_max_images_and_small_skip() -> None:
    png = _png()
    rec = _wrap_officeart_png_blip(png)
    assert len(extract_officeart_blips(rec + rec)) == 1  # 해시 중복 제거
    # 서로 다른 PNG 두 개로 max_images 제한 자체를 검증한다(중복 제거로는 항상 1개)
    other = _wrap_officeart_png_blip(_png(40, 28))
    assert len(extract_officeart_blips(rec + other)) == 2
    assert len(extract_officeart_blips(rec + other, max_images=1)) == 1
    small = _blip_record(0xF01E, 0x6E0, _png(4, 4))
    assert extract_officeart_blips(small) == []  # 8px 미만 제외


def test_blips_container_descent_and_record_skip() -> None:
    # JPEG은 PNG 시그니처 폴백 스캔으로 구제될 수 없어 레코드 경로만 검증한다
    inner = _blip_record(0xF01D, 0x460, _fake_jpeg())
    container = struct.pack("<HHI", 0x000F, 0xF000, len(inner)) + inner
    blips = extract_officeart_blips(container)
    assert len(blips) == 1
    assert blips[0].extension == ".jpg"
    # 비컨테이너 OfficeArt 레코드는 건너뜀
    skip = struct.pack("<HHI", 0x0000, 0xF001, 4) + b"abcd"
    assert len(extract_officeart_blips(skip + inner)) == 1
    # 알 수 없는 레코드에서 중단
    assert extract_officeart_blips(struct.pack("<HHI", 0, 0x1234, 4) + b"abcd") == []


def test_blips_truncated_payload_breaks() -> None:
    png = _png()
    rec = _wrap_officeart_png_blip(png)
    truncated = rec[:-10]  # payload_end > n
    assert extract_officeart_blips(truncated) == []


def test_blips_png_fallback_scan() -> None:
    png = _png(20, 20)
    blob = b"junk-header-bytes!" + png + b"trailing"
    blips = extract_officeart_blips(blob)
    assert len(blips) == 1
    assert blips[0].raw_bytes == png
    # 16px 미만 PNG는 폴백에서 제외
    assert extract_officeart_blips(b"junk" + _png(8, 8)) == []
    # IEND 없으면 중단
    assert extract_officeart_blips(b"junk" + png[:-8]) == []
