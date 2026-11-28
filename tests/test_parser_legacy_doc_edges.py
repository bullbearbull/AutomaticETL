"""구형 MS-DOC 파서(`autoetl.parser.legacy.doc`) 오류·빈 입력·경계 값 엣지 테스트.

합성 CFB/FIB/피스 테이블 바이너리와 직접 호출로 필드 해제·피스 복원·표 분리·페이지
나눔의 드문 분기와 어댑터 폴백/승격 경로를 검증한다. LibreOffice는 가짜 객체로 대체한다.
"""

from __future__ import annotations

import struct
import zipfile
from pathlib import Path
from typing import Any

import pytest

from autoetl.parser.adapters import (
    DetectedLayoutBox,
    LayoutDetectionInput,
    ParseOptions,
    ParserInputError,
)
from autoetl.parser.contracts import ElementKind, ParseStrategy, SourceFormat
from autoetl.parser.image_io import encode_png
from autoetl.parser.legacy.cfb import CfbFile
from autoetl.parser.legacy.doc import (
    DocDocumentAdapter,
    _build_doc_table_item,
    _clean_doc_fields,
    _decode_piece_table,
    _parse_doc_body_stream,
    _split_nonempty_chunks,
    extract_doc_pages,
)

# ---------------------------------------------------------------------------
# 순수 Python MS-CFB v3 합성 라이터 (자체 포함)
# ---------------------------------------------------------------------------

_ENDOFCHAIN = 0xFFFFFFFE
_FREESECT = 0xFFFFFFFF
_FATSECT = 0xFFFFFFFD
_NOSTREAM = 0xFFFFFFFF
_SECTOR_SIZE = 512
_MINI_SECTOR_SIZE = 64
_MINI_CUTOFF = 4096


def _pack_dir_entry(
    name: str,
    obj_type: int,
    *,
    left_id: int = _NOSTREAM,
    right_id: int = _NOSTREAM,
    child_id: int = _NOSTREAM,
    start_sector: int = _ENDOFCHAIN,
    stream_size: int = 0,
) -> bytes:
    encoded = (name + "\x00").encode("utf-16le")
    name_len = min(64, len(encoded))
    name_field = encoded[:64].ljust(64, b"\x00")
    buf = bytearray(128)
    buf[0:64] = name_field
    struct.pack_into("<H", buf, 64, name_len)
    buf[66] = obj_type
    buf[67] = 1
    struct.pack_into("<III", buf, 68, left_id, right_id, child_id)
    struct.pack_into("<IQ", buf, 116, start_sector, stream_size)
    return bytes(buf)


def _write_cfb_v3(path: Path, streams: dict[str, bytes]) -> Path:
    """스트림 맵으로 유효한 OLE2 CFB v3 파일을 생성하는 자체 합성 라이터."""
    root_children: dict[str, dict[str, object]] = {}
    for full_path, data in streams.items():
        parts = full_path.split("/")
        cur = root_children
        for seg in parts[:-1]:
            if seg not in cur:
                cur[seg] = {"type": 1, "children": {}, "data": b""}
            cur = cur[seg]["children"]  # type: ignore[assignment]
        cur[parts[-1]] = {"type": 2, "children": {}, "data": data}

    nodes: list[dict[str, object]] = [
        {"name": "Root Entry", "type": 5, "children_map": root_children, "data": b""}
    ]

    def _assign_ids(children_map: dict[str, dict[str, object]]) -> list[int]:
        ids: list[int] = []
        for name, info in children_map.items():
            nid = len(nodes)
            nodes.append(
                {
                    "name": name,
                    "type": info["type"],
                    "children_map": info["children"],
                    "data": info["data"],
                }
            )
            ids.append(nid)
            if info["type"] == 1:
                info["child_ids"] = _assign_ids(info["children"])  # type: ignore[arg-type]
        return ids

    root_child_ids = _assign_ids(root_children)

    left_map: dict[int, int] = {}
    right_map: dict[int, int] = {}
    child_map: dict[int, int] = {}

    def _link_siblings(parent_id: int, sib_ids: list[int]) -> None:
        if not sib_ids:
            return
        child_map[parent_id] = sib_ids[0]
        for idx, nid in enumerate(sib_ids):
            if idx + 1 < len(sib_ids):
                right_map[nid] = sib_ids[idx + 1]

    _link_siblings(0, root_child_ids)
    for nid, nd in enumerate(nodes):
        if nid > 0 and nd["type"] == 1:
            cmap = nd["children_map"]
            assert isinstance(cmap, dict)
            sibs: list[int] = []
            for cname, cinfo in cmap.items():
                for cid, cand in enumerate(nodes):
                    if (
                        cid > 0
                        and cand["name"] == cname
                        and cand["type"] == cinfo["type"]
                        and cand["children_map"] is cinfo["children"]
                    ):
                        sibs.append(cid)
                        break
            _link_siblings(nid, sibs)

    sectors: list[bytes] = []
    fat: list[int] = []

    def _alloc_chain(raw: bytes) -> int:
        if not raw:
            return _ENDOFCHAIN
        start = len(sectors)
        n_sec = (len(raw) + _SECTOR_SIZE - 1) // _SECTOR_SIZE
        for i in range(n_sec):
            chunk = raw[i * _SECTOR_SIZE : (i + 1) * _SECTOR_SIZE].ljust(_SECTOR_SIZE, b"\x00")
            sectors.append(chunk)
            fat.append(start + i + 1 if i + 1 < n_sec else _ENDOFCHAIN)
        return start

    mini_stream_chunks: list[bytes] = []
    mini_fat: list[int] = []

    def _alloc_mini_chain(raw: bytes) -> int:
        if not raw:
            return _ENDOFCHAIN
        start = len(mini_stream_chunks)
        n_msec = (len(raw) + _MINI_SECTOR_SIZE - 1) // _MINI_SECTOR_SIZE
        for i in range(n_msec):
            chunk = raw[i * _MINI_SECTOR_SIZE : (i + 1) * _MINI_SECTOR_SIZE].ljust(
                _MINI_SECTOR_SIZE, b"\x00"
            )
            mini_stream_chunks.append(chunk)
            mini_fat.append(start + i + 1 if i + 1 < n_msec else _ENDOFCHAIN)
        return start

    start_sec_map: dict[int, int] = {}
    size_map: dict[int, int] = {}
    for nid, nd in enumerate(nodes):
        if nd["type"] == 2:
            raw = nd["data"]
            assert isinstance(raw, bytes)
            size_map[nid] = len(raw)
            if len(raw) == 0:
                start_sec_map[nid] = _ENDOFCHAIN
            elif len(raw) < _MINI_CUTOFF:
                start_sec_map[nid] = _alloc_mini_chain(raw)
            else:
                start_sec_map[nid] = _alloc_chain(raw)

    mini_container_bytes = b"".join(mini_stream_chunks)
    if mini_container_bytes:
        start_sec_map[0] = _alloc_chain(mini_container_bytes)
        size_map[0] = len(mini_container_bytes)
    else:
        start_sec_map[0] = _ENDOFCHAIN
        size_map[0] = 0

    first_minifat_sec = _ENDOFCHAIN
    num_minifat_secs = 0
    if mini_fat:
        mf_bytes = b"".join(struct.pack("<I", v) for v in mini_fat)
        rem = len(mf_bytes) % _SECTOR_SIZE
        if rem:
            mf_bytes += struct.pack("<I", _FREESECT) * ((_SECTOR_SIZE - rem) // 4)
        first_minifat_sec = _alloc_chain(mf_bytes)
        num_minifat_secs = len(mf_bytes) // _SECTOR_SIZE

    dir_entries_bytes = bytearray()
    for nid, nd in enumerate(nodes):
        obj_t = nd["type"]
        assert isinstance(obj_t, int)
        dir_entries_bytes.extend(
            _pack_dir_entry(
                str(nd["name"]),
                obj_t,
                left_id=left_map.get(nid, _NOSTREAM),
                right_id=right_map.get(nid, _NOSTREAM),
                child_id=child_map.get(nid, _NOSTREAM),
                start_sector=start_sec_map.get(nid, _ENDOFCHAIN),
                stream_size=size_map.get(nid, 0),
            )
        )
    while len(dir_entries_bytes) % _SECTOR_SIZE != 0:
        dir_entries_bytes.extend(b"\x00" * 128)
    first_dir_sec = _alloc_chain(bytes(dir_entries_bytes))

    entries_per_fat_sec = _SECTOR_SIZE // 4
    num_fat_secs = 1
    while (len(fat) + num_fat_secs) > num_fat_secs * entries_per_fat_sec:
        num_fat_secs += 1
    assert num_fat_secs <= 109

    fat_sec_ids: list[int] = []
    for _ in range(num_fat_secs):
        fat_sec_ids.append(len(fat))
        fat.append(_FATSECT)

    fat_padded = list(fat)
    while len(fat_padded) < num_fat_secs * entries_per_fat_sec:
        fat_padded.append(_FREESECT)

    for i in range(num_fat_secs):
        chunk_entries = fat_padded[i * entries_per_fat_sec : (i + 1) * entries_per_fat_sec]
        sectors.append(b"".join(struct.pack("<I", v) for v in chunk_entries))

    header = bytearray(512)
    header[0:8] = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
    struct.pack_into("<HH", header, 24, 0x003E, 0x0003)
    struct.pack_into("<H", header, 28, 0xFFFE)
    struct.pack_into("<HH", header, 30, 9, 6)
    struct.pack_into("<I", header, 44, num_fat_secs)
    struct.pack_into("<I", header, 48, first_dir_sec)
    struct.pack_into("<I", header, 56, _MINI_CUTOFF)
    struct.pack_into("<I", header, 60, first_minifat_sec)
    struct.pack_into("<I", header, 64, num_minifat_secs)
    struct.pack_into("<I", header, 68, _ENDOFCHAIN)
    struct.pack_into("<I", header, 72, 0)
    for i in range(109):
        val = fat_sec_ids[i] if i < len(fat_sec_ids) else _FREESECT
        struct.pack_into("<I", header, 76 + i * 4, val)

    path.write_bytes(bytes(header) + b"".join(sectors))
    return path


# ---------------------------------------------------------------------------
# MS-DOC FIB/피스 테이블 합성 헬퍼
# ---------------------------------------------------------------------------


def _make_solid_png(
    width: int = 96, height: int = 64, rgb: tuple[int, int, int] = (35, 120, 200)
) -> bytes:
    return encode_png(bytes(rgb) * (width * height), width, height)


def _wrap_officeart_png_blip(png_bytes: bytes) -> bytes:
    ver_inst = (0x6E0 << 4) | 0x0
    payload = b"\xab" * 16 + b"\xff" + png_bytes
    return struct.pack("<HHI", ver_inst, 0xF01E, len(payload)) + payload


def _build_doc_streams(
    body: str = "",
    *,
    ftn: str = "",
    hdd: str = "",
    mcr: str = "",
    atn: str = "",
    edn: str = "",
    txbx: str = "",
    compressed: bool = False,
    flags: int = 0x0200,
    w_ident: int = 0xA5EC,
    csw: int = 14,
    cslw: int = 22,
    cb_fclcb: int = 93,
    include_table: bool = True,
    blip_png: bytes | None = None,
) -> dict[str, bytes]:
    """단일 피스(UTF-16LE 또는 CP1252) MS-DOC 스트림 맵을 생성한다."""
    full = body + ftn + hdd + mcr + atn + edn + txbx
    text_offset = 1024
    word_doc = bytearray(text_offset)
    struct.pack_into("<H", word_doc, 0, w_ident)
    struct.pack_into("<H", word_doc, 10, flags)
    struct.pack_into("<H", word_doc, 32, csw)
    cslw_off = 34 + csw * 2
    if cslw_off + 2 <= len(word_doc):
        struct.pack_into("<H", word_doc, cslw_off, cslw)
    lw_base = cslw_off + 2
    ccps = (len(body), len(ftn), len(hdd), len(mcr), len(atn), len(edn), len(txbx))
    for idx, val in zip((3, 4, 5, 6, 7, 8, 9), ccps, strict=True):
        if lw_base + (idx + 1) * 4 <= len(word_doc):
            struct.pack_into("<i", word_doc, lw_base + idx * 4, val)
    fclcb_cnt_off = lw_base + cslw * 4
    if fclcb_cnt_off + 2 <= len(word_doc):
        struct.pack_into("<H", word_doc, fclcb_cnt_off, cb_fclcb)
    fclcb_base = fclcb_cnt_off + 2

    piece_bytes = full.encode("cp1252") if compressed else full.encode("utf-16le")
    word_doc.extend(piece_bytes)

    cp_arr = struct.pack("<2I", 0, len(full))
    fc = (text_offset * 2) | 0x40000000 if compressed else text_offset
    pcd = struct.pack("<HIH", 0, fc, 0)
    plc_pcd = cp_arr + pcd
    clx = b"\x02" + struct.pack("<I", len(plc_pcd)) + plc_pcd
    if fclcb_base + 33 * 8 + 8 <= len(word_doc):
        struct.pack_into("<II", word_doc, fclcb_base + 33 * 8, 0, len(clx))

    streams: dict[str, bytes] = {"WordDocument": bytes(word_doc)}
    if include_table:
        tbl_name = "1Table" if (flags & 0x0200) else "0Table"
        streams[tbl_name] = clx
    if blip_png is not None:
        streams["Data"] = _wrap_officeart_png_blip(blip_png)
    return streams


def _make_summary_stream(title: str = "", author: str = "") -> bytes:
    props: list[tuple[int, bytes]] = [(1, struct.pack("<IH", 2, 65001) + b"\x00\x00")]
    for pid, val in ((2, title), (4, author)):
        if val:
            enc = val.encode("utf-8") + b"\x00"
            pad = (4 - (len(enc) % 4)) % 4
            props.append((pid, struct.pack("<II", 30, len(enc)) + enc + b"\x00" * pad))
    sec_off = 48
    sec_hdr_size = 8 + len(props) * 8
    prop_offsets: list[int] = []
    prop_blobs = bytearray()
    for _pid, blob in props:
        prop_offsets.append(sec_hdr_size + len(prop_blobs))
        prop_blobs.extend(blob)
    sec = bytearray()
    sec.extend(struct.pack("<II", sec_hdr_size + len(prop_blobs), len(props)))
    for (pid, _blob), off in zip(props, prop_offsets, strict=True):
        sec.extend(struct.pack("<II", pid, off))
    sec.extend(prop_blobs)
    hdr = bytearray(48)
    struct.pack_into("<HHI", hdr, 0, 0xFFFE, 0, 0x00020501)
    struct.pack_into("<I", hdr, 24, 1)
    hdr[28:44] = b"\xe0\x85\x9f\xf2\xf9\x4f\x68\x10\xab\x91\x08\x00\x2b\x27\xb3\xd9"
    struct.pack_into("<I", hdr, 44, sec_off)
    return bytes(hdr) + bytes(sec)


class _FixedBoxDetector:
    """고정 픽셀 영역 하나를 반환하는 가짜 레이아웃 탐지기."""

    @property
    def name(self) -> str:
        return "fixed-box"

    @property
    def available(self) -> bool:
        return True

    def detect(self, inp: LayoutDetectionInput) -> list[DetectedLayoutBox]:
        return [
            DetectedLayoutBox(
                raw_label="table",
                element_kind=ElementKind.TABLE,
                recommended_strategy=ParseStrategy.RULED_TABLE,
                bbox_px=(20.0, 40.0, 300.0, 220.0),
                score=0.9,
                reason="합성 탐지 영역",
            )
        ]


# ---------------------------------------------------------------------------
# 필드 제어문자 해제
# ---------------------------------------------------------------------------


def test_clean_doc_fields_hyperlink_variants() -> None:
    assert _clean_doc_fields('\x13 HYPERLINK "https://a.kr" \x14링크\x15') == (
        "링크 (https://a.kr)"
    )
    # 표시 텍스트에 URL이 이미 포함되면 중복 부가하지 않는다
    assert _clean_doc_fields('\x13 HYPERLINK "https://a.kr" \x14https://a.kr\x15') == (
        "https://a.kr"
    )
    # 표시 텍스트가 없으면 URL만 남는다
    assert _clean_doc_fields('\x13 HYPERLINK "https://a.kr" \x14\x15') == "https://a.kr"
    # 하이퍼링크가 아닌 필드는 표시 텍스트만 남는다
    assert _clean_doc_fields("\x13 DATE \x142026-01-01\x15") == "2026-01-01"
    # 표시 텍스트 없는 비하이퍼링크 필드는 빈 문자열
    assert _clean_doc_fields("\x13 DATE \x14\x15") == ""


def test_clean_doc_fields_nested_and_unterminated() -> None:
    nested = "\x13 REF \x13 DATE \x14내부\x15\x14외부\x15"
    assert _clean_doc_fields(nested) == "외부"
    # 종료 문자 없는 필드는 남은 표시 텍스트를 복원한다
    assert _clean_doc_fields('\x13 HYPERLINK "https://a.kr" \x14표시') == ("표시 (https://a.kr)")


def test_clean_doc_fields_control_chars_and_vertical_tab() -> None:
    raw = "a\x01b\x02c\x03d\x04e\x05f\x08g\x16h\x1ei\x1fj"
    assert _clean_doc_fields(raw) == "abcdefghij"
    assert _clean_doc_fields("줄1\x0b줄2") == "줄1\n줄2"
    assert _clean_doc_fields("고아\x14제어\x15문자") == "고아제어문자"
    assert _clean_doc_fields("") == ""


# ---------------------------------------------------------------------------
# 피스 테이블 복원
# ---------------------------------------------------------------------------


def _plc_pcd(cps: list[int], fcs: list[int]) -> bytes:
    return struct.pack(f"<{len(cps)}I", *cps) + b"".join(
        struct.pack("<HIH", 0, fc, 0) for fc in fcs
    )


def test_decode_piece_table_empty_and_out_of_range_clx() -> None:
    assert _decode_piece_table(b"abc", b"", 0, 0) == ""
    assert _decode_piece_table(b"abc", b"\x02", 0, 99) == ""


def test_decode_piece_table_prc_skip_and_truncated() -> None:
    plc = _plc_pcd([0, 3], [0])
    pcdt = b"\x02" + struct.pack("<I", len(plc)) + plc
    word = "가나다".encode("utf-16le")
    # Prc(0x01) 건너뛰기 후 Pcdt 발견
    prc = b"\x01" + struct.pack("<H", 2) + b"\x00\x00"
    assert _decode_piece_table(word, prc + pcdt, 0, len(prc) + len(pcdt)) == "가나다"
    # 잘린 Prc 헤더
    assert _decode_piece_table(word, b"\x01\x00", 0, 2) == ""
    # 알 수 없는 Clx 태그
    assert _decode_piece_table(word, b"\x03rest", 0, 5) == ""
    # Pcdt 길이 필드 부족
    assert _decode_piece_table(word, b"\x02\x00\x00", 0, 3) == ""
    # PlcPcd가 최소 크기(16B) 미만
    short = b"\x02" + struct.pack("<I", 8) + b"\x00" * 8
    assert _decode_piece_table(word, short, 0, len(short)) == ""


def test_decode_piece_table_zero_length_piece_and_bad_offsets() -> None:
    word = "AB".encode("utf-16le")
    # cp_len=0 피스는 건너뛴다
    plc = _plc_pcd([0, 0, 2], [0, 0])
    clx = b"\x02" + struct.pack("<I", len(plc)) + plc
    assert _decode_piece_table(word, clx, 0, len(clx)) == "AB"
    # 압축 피스 오프셋이 WordDocument 밖이면 건너뛴다
    plc_c = _plc_pcd([0, 2], [(9999 * 2) | 0x40000000])
    clx_c = b"\x02" + struct.pack("<I", len(plc_c)) + plc_c
    assert _decode_piece_table(word, clx_c, 0, len(clx_c)) == ""
    # 유니코드 피스 오프셋이 밖이면 건너뛴다
    plc_u = _plc_pcd([0, 2], [9999])
    clx_u = b"\x02" + struct.pack("<I", len(plc_u)) + plc_u
    assert _decode_piece_table(word, clx_u, 0, len(clx_u)) == ""


def test_decode_piece_table_odd_utf16_slice_and_cp1252() -> None:
    # 홀수 바이트 슬라이스는 마지막 바이트를 버린다
    word = "AB".encode("utf-16le") + b"\x00"
    plc = _plc_pcd([0, 3], [0])
    clx = b"\x02" + struct.pack("<I", len(plc)) + plc
    assert _decode_piece_table(word, clx, 0, len(clx)) == "AB"
    # CP1252 압축 피스
    word_c = b"caf\xe9"
    plc_c = _plc_pcd([0, 4], [0 | 0x40000000])
    clx_c = b"\x02" + struct.pack("<I", len(plc_c)) + plc_c
    assert _decode_piece_table(word_c, clx_c, 0, len(clx_c)) == "café"


# ---------------------------------------------------------------------------
# 본문 스트림 분리·표 구성
# ---------------------------------------------------------------------------


def test_split_nonempty_chunks_dedup_and_clean() -> None:
    assert _split_nonempty_chunks("a\ra\r\x07b\x0c") == ["a", "b"]
    assert _split_nonempty_chunks("") == []
    assert _split_nonempty_chunks("\x13 DATE \x14\x15\r") == []


def test_build_doc_table_item_empty_inputs() -> None:
    seq = [0]
    assert _build_doc_table_item([], seq) is None
    assert _build_doc_table_item([[]], seq) is None
    assert _build_doc_table_item([["", " "], ["\t"]], seq) is None
    assert seq == [0]


def test_build_doc_table_item_ragged_rows_and_single_row() -> None:
    seq = [0]
    item = _build_doc_table_item([["헤더1", "헤더2"], ["값"]], seq)
    assert item is not None
    assert item.table.col_count == 2
    assert item.table.row_count == 2
    assert item.table.headers == ["헤더1", "헤더2"]
    assert item.table.rows == [["값", ""]]
    assert seq == [1]
    single = _build_doc_table_item([["만"]], seq)
    assert single is not None
    assert single.table.rows == []
    assert single.table.header_row_count == 1


def test_parse_doc_body_stream_empty_and_plain_paragraphs() -> None:
    assert _parse_doc_body_stream("", [0]) == []
    assert _parse_doc_body_stream("\r\r", [0]) == []
    results = _parse_doc_body_stream("첫 문단\r둘째 문단\r", [0])
    assert len(results) == 1
    items, break_before = results[0]
    assert break_before is False
    assert [it.text for it in items] == ["첫 문단", "둘째 문단"]  # type: ignore[union-attr]
    # 마지막 문단 종료 \r가 없어도 남은 버퍼를 문단으로 내보낸다
    tail = _parse_doc_body_stream("끝 문단", [0])
    assert tail[0][0][0].text == "끝 문단"  # type: ignore[union-attr]


def test_parse_doc_body_stream_heading_and_bullet() -> None:
    items, _ = _parse_doc_body_stream("1. 개요\r- 항목\r제2장 세부\r", [0])[0]
    assert items[0].heading_level == 1  # type: ignore[union-attr]
    assert items[1].is_list_item is True  # type: ignore[union-attr]
    assert items[2].heading_level == 1  # type: ignore[union-attr]


def test_parse_doc_body_stream_table_markers() -> None:
    seq = [0]
    results = _parse_doc_body_stream("A\x07B\x07\x07C\x07D\x07\x07", seq)
    items, _ = results[0]
    assert len(items) == 1
    assert items[0].table.headers == ["A", "B"]  # type: ignore[union-attr]
    assert items[0].table.rows == [["C", "D"]]  # type: ignore[union-attr]
    # 빈 셀+빈 행 끝 마커는 무시된다
    assert _parse_doc_body_stream("\x07\x07", [0]) == []


def test_parse_doc_body_stream_cr_inside_cell_and_after_table() -> None:
    # 셀 내부 \r은 줄바꿈으로 유지된다(단일 행 표 → 헤더로 수집)
    items, _ = _parse_doc_body_stream("A\x07줄1\r줄2\x07\x07", [0])[0]
    assert items[0].table.headers == ["A", "줄1 / 줄2"]  # type: ignore[union-attr]
    assert items[0].table.rows == []  # type: ignore[union-attr]
    # 표 종료 후 빈 버퍼 \r은 표만 플러시한다
    items2, _ = _parse_doc_body_stream("A\x07\x07\r본문\r", [0])[0]
    assert len(items2) == 2
    assert items2[1].text == "본문"  # type: ignore[union-attr]


def test_parse_doc_body_stream_leftover_buffer_joins_table() -> None:
    items, _ = _parse_doc_body_stream("A\x07B\x07꼬리", [0])[0]
    assert items[0].table.rows == []  # type: ignore[union-attr]
    assert items[0].table.headers == ["A", "B", "꼬리"]  # type: ignore[union-attr]


def test_parse_doc_body_stream_page_break_segments() -> None:
    results = _parse_doc_body_stream("1쪽\r\x0c2쪽\r", [0])
    assert len(results) == 2
    assert results[0][1] is False
    assert results[1][1] is True
    assert results[1][0][0].text == "2쪽"  # type: ignore[union-attr]


# ---------------------------------------------------------------------------
# extract_doc_pages 오류 가드
# ---------------------------------------------------------------------------


def test_extract_doc_pages_missing_or_short_word_stream(tmp_path: Path) -> None:
    p1 = _write_cfb_v3(tmp_path / "no_wd.doc", {"0Table": b"x"})
    with CfbFile(p1) as cfb, pytest.raises(ParserInputError, match="WordDocument"):
        extract_doc_pages(cfb)
    p2 = _write_cfb_v3(tmp_path / "short_wd.doc", {"WordDocument": b"\xec\xa5" + b"\x00" * 100})
    with CfbFile(p2) as cfb, pytest.raises(ParserInputError, match="WordDocument"):
        extract_doc_pages(cfb)


def test_extract_doc_pages_bad_signature(tmp_path: Path) -> None:
    streams = _build_doc_streams("본문\r", w_ident=0x1234)
    p = _write_cfb_v3(tmp_path / "bad_sig.doc", streams)
    with CfbFile(p) as cfb, pytest.raises(ParserInputError, match="0x1234"):
        extract_doc_pages(cfb)


def test_extract_doc_pages_missing_table_stream(tmp_path: Path) -> None:
    streams = _build_doc_streams("본문\r", include_table=False)
    p = _write_cfb_v3(tmp_path / "no_tbl.doc", streams)
    with CfbFile(p) as cfb, pytest.raises(ParserInputError, match="테이블 스트림"):
        extract_doc_pages(cfb)


def test_extract_doc_pages_corrupt_fib_guards(tmp_path: Path) -> None:
    # csw 과대 → cslw 오프셋 범위 초과
    s1 = _build_doc_streams("본문\r", csw=0xFFFF)
    p1 = _write_cfb_v3(tmp_path / "bad_csw.doc", s1)
    with CfbFile(p1) as cfb, pytest.raises(ParserInputError, match="FIB 구조"):
        extract_doc_pages(cfb)
    # cslw 과대 → FibRgLw 범위 초과
    s2 = _build_doc_streams("본문\r", cslw=0xFFFF)
    p2 = _write_cfb_v3(tmp_path / "bad_cslw.doc", s2)
    with CfbFile(p2) as cfb, pytest.raises(ParserInputError, match="FibRgLw"):
        extract_doc_pages(cfb)
    # cbFcLcb ≤ 33 → fcClx 쌍 없음
    s3 = _build_doc_streams("본문\r", cb_fclcb=10)
    p3 = _write_cfb_v3(tmp_path / "bad_fclcb.doc", s3)
    with CfbFile(p3) as cfb, pytest.raises(ParserInputError, match="fcClx"):
        extract_doc_pages(cfb)


def test_extract_doc_pages_small_cslw_falls_back_to_full_text(tmp_path: Path) -> None:
    """cslw가 작아 ccp 값을 못 읽으면 전체 텍스트를 본문으로 사용한다."""
    streams = _build_doc_streams("전체 본문\r", cslw=2)
    p = _write_cfb_v3(tmp_path / "small_cslw.doc", streams)
    with CfbFile(p) as cfb:
        pages, _summary = extract_doc_pages(cfb)
    assert len(pages) == 1
    assert pages[0].items[0].text == "전체 본문"  # type: ignore[union-attr]


def test_extract_doc_pages_textbox_endnotes_comments(tmp_path: Path) -> None:
    streams = _build_doc_streams(
        "본문\r",
        txbx="상자 텍스트\r",
        edn="미주 내용\r",
        atn="검토 주석\r",
    )
    p = _write_cfb_v3(tmp_path / "subdocs.doc", streams)
    with CfbFile(p) as cfb:
        pages, _summary = extract_doc_pages(cfb)
    assert len(pages) == 1
    texts = [it.text for it in pages[0].items]  # type: ignore[union-attr]
    assert "상자 텍스트" in texts
    assert pages[-1].endnotes == [("1", "미주 내용")]
    assert pages[-1].comments[0].text == "검토 주석"


def test_extract_doc_pages_textbox_only_creates_page(tmp_path: Path) -> None:
    streams = _build_doc_streams("", txbx="상자만\r")
    p = _write_cfb_v3(tmp_path / "txbx_only.doc", streams)
    with CfbFile(p) as cfb:
        pages, _summary = extract_doc_pages(cfb)
    assert len(pages) == 1
    assert pages[0].items[0].text == "상자만"  # type: ignore[union-attr]


def test_extract_doc_pages_textbox_appends_new_segment_when_body_empty(tmp_path: Path) -> None:
    """본문이 빈 문단뿐이면 텍스트 상자 항목이 새 세그먼트(페이지)를 만든다."""
    streams = _build_doc_streams("\r", txbx="상자만\r")
    p = _write_cfb_v3(tmp_path / "txbx_new_seg.doc", streams)
    with CfbFile(p) as cfb:
        pages, _summary = extract_doc_pages(cfb)
    assert len(pages) == 1
    assert [it.text for it in pages[0].items] == ["상자만"]  # type: ignore[union-attr]


def test_extract_doc_pages_explicit_and_implicit_breaks(tmp_path: Path) -> None:
    explicit = _build_doc_streams("1쪽\r\x0c2쪽\r")
    p1 = _write_cfb_v3(tmp_path / "explicit.doc", explicit)
    with CfbFile(p1) as cfb:
        pages1, _ = extract_doc_pages(cfb)
    assert len(pages1) == 2
    assert pages1[1].items[0].text == "2쪽"  # type: ignore[union-attr]

    # 명시적 나눔 없이 누적 높이가 페이지를 넘으면 자동 페이지 나눔
    long_body = "".join(
        f"{i:03d} 번째 긴 문단 텍스트입니다 가나다라마바사아자차카타파하\r" for i in range(60)
    )
    implicit = _build_doc_streams(long_body)
    p2 = _write_cfb_v3(tmp_path / "implicit.doc", implicit)
    with CfbFile(p2) as cfb:
        pages2, _ = extract_doc_pages(cfb)
    assert len(pages2) >= 2
    assert pages2[0].page_number == 1
    assert pages2[1].page_number == 2


def test_extract_doc_pages_compressed_piece_and_summary(tmp_path: Path) -> None:
    streams = _build_doc_streams("ASCII body\r", compressed=True, flags=0x0000)
    streams["\x05SummaryInformation"] = _make_summary_stream(title="합성 제목", author="작성자")
    p = _write_cfb_v3(tmp_path / "cp1252.doc", streams)
    with CfbFile(p) as cfb:
        pages, summary = extract_doc_pages(cfb)
    assert pages[0].items[0].text == "ASCII body"  # type: ignore[union-attr]
    assert summary.title == "합성 제목"
    assert summary.author == "작성자"


# ---------------------------------------------------------------------------
# DocDocumentAdapter 폴백·승격·선택 경로
# ---------------------------------------------------------------------------


def test_adapter_format_and_extensions() -> None:
    adapter = DocDocumentAdapter(use_libreoffice=False)
    assert adapter.format == SourceFormat.DOC
    assert adapter.extensions == (".doc",)


def test_adapter_conversion_failure_falls_back_to_native(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """LibreOffice 변환이 실패해도 Tier-2 네이티브 파싱으로 폴백한다."""
    streams = _build_doc_streams("네이티브 폴백 본문\r")
    p = _write_cfb_v3(tmp_path / "fallback.doc", streams)

    def fake_convert(*args: Any, **kwargs: Any) -> Path:
        raise ParserInputError("변환 실패")

    monkeypatch.setattr(
        "autoetl.parser.legacy.doc.find_libreoffice_binary", lambda _b: "/fake/soffice"
    )
    monkeypatch.setattr("autoetl.parser.legacy.doc.convert_legacy_office_document", fake_convert)
    adapter = DocDocumentAdapter(use_libreoffice=True)
    parsed = adapter.parse(p, options=ParseOptions(extract_crops=False))
    assert parsed.document.format == SourceFormat.DOC
    assert any("네이티브 폴백 본문" in b.text for b in parsed.pages[0].blocks)


def _fake_docx_convert(source_path: Path, target_ext: str, out_dir: Path, **kwargs: Any) -> Path:
    out_docx = out_dir / f"{source_path.stem}.docx"
    with zipfile.ZipFile(out_docx, "w") as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="xml" ContentType="application/xml"/>'
            "</Types>",
        )
        zf.writestr(
            "word/document.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:t>승격된 본문</w:t></w:r></w:p></w:body>"
            "</w:document>",
        )
    return out_docx


def test_adapter_inspect_uses_converted_docx_and_restamps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import hashlib

    streams = _build_doc_streams("원본 본문\r")
    p = _write_cfb_v3(tmp_path / "inspect_up.doc", streams)
    orig_sha = hashlib.sha256(p.read_bytes()).hexdigest()
    monkeypatch.setattr(
        "autoetl.parser.legacy.doc.find_libreoffice_binary", lambda _b: "/fake/soffice"
    )
    monkeypatch.setattr(
        "autoetl.parser.legacy.doc.convert_legacy_office_document", _fake_docx_convert
    )
    adapter = DocDocumentAdapter(use_libreoffice=True)
    plan = adapter.inspect(p, options=ParseOptions())
    assert plan.document.format == SourceFormat.DOC
    assert plan.document.source_path == "inspect_up.doc"
    assert plan.document.sha256 == orig_sha


def test_adapter_page_selection_and_invalid_range(tmp_path: Path) -> None:
    streams = _build_doc_streams("1쪽\r\x0c2쪽\r")
    p = _write_cfb_v3(tmp_path / "select.doc", streams)
    adapter = DocDocumentAdapter(use_libreoffice=False)
    parsed = adapter.parse(p, options=ParseOptions(pages=(2,), extract_crops=False))
    assert [pg.page for pg in parsed.pages] == [2]
    with pytest.raises(ParserInputError, match="범위"):
        adapter.parse(p, options=ParseOptions(pages=(0, 3)))


def test_adapter_title_fallback_from_first_block(tmp_path: Path) -> None:
    streams = _build_doc_streams("제목 없는 문서의 첫 문단\r")
    p = _write_cfb_v3(tmp_path / "notitle.doc", streams)
    adapter = DocDocumentAdapter(use_libreoffice=False)
    parsed = adapter.parse(p, options=ParseOptions(extract_crops=False))
    assert parsed.document.title == "제목 없는 문서의 첫 문단"


def test_adapter_scan_page_layout_detection_and_crop_decode(tmp_path: Path) -> None:
    """전체 스캔 .doc 페이지에 레이아웃 탐지를 적용하면 PNG 크롭 좌표로 디코딩한다."""
    png = _make_solid_png(640, 600, (200, 200, 205))
    streams = _build_doc_streams("", blip_png=png)
    p = _write_cfb_v3(tmp_path / "scan.doc", streams)
    adapter = DocDocumentAdapter(use_libreoffice=False)
    detector = _FixedBoxDetector()

    plan = adapter.inspect(p, options=ParseOptions(), layout_detector=detector)
    assert any("레이아웃 탐지(fixed-box)" in r for r in plan.pages[0].reasons)

    parsed = adapter.parse(
        p,
        options=ParseOptions(extract_crops=True, crop_dir=tmp_path / "crops"),
        layout_detector=detector,
    )
    visuals = parsed.pages[0].visual_regions
    assert len(visuals) == 1
    assert visuals[0].crop_path is not None
    assert Path(visuals[0].crop_path).is_file()


def test_adapter_noop_detector_is_ignored(tmp_path: Path) -> None:
    from autoetl.parser.adapters import NoopLayoutDetector

    streams = _build_doc_streams("본문\r")
    p = _write_cfb_v3(tmp_path / "noop.doc", streams)
    adapter = DocDocumentAdapter(use_libreoffice=False)
    parsed = adapter.parse(
        p, options=ParseOptions(extract_crops=False), layout_detector=NoopLayoutDetector()
    )
    assert len(parsed.pages) == 1
