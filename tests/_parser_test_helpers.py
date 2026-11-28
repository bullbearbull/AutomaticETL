"""파서 엣지 테스트 공용 헬퍼(전부 지어낸 합성 값).

여러 테스트 파일에 동일하게 중복돼 있던 작은 조립 함수만 모은다.
시그니처·기본값·결과가 서로 다른 헬퍼(예: 파일별 `_png`, 매개변수화 `_bbox`)는
각 테스트 파일에 그대로 둔다.

MS-CFB v3 합성 라이터(`_write_cfb_v3`)는 스토리지 시작 섹터를 0으로,
미사용 디렉터리 항목의 형제 링크를 NOSTREAM으로 쓰는 MS-CFB 준수 버전 하나만 둔다.
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

from autoetl.parser import BBox
from autoetl.parser.image_io import encode_png


def _chunk(ctype: bytes, payload: bytes) -> bytes:
    """PNG 청크 조립: 길이 + 타입 + 페이로드 + CRC32."""
    crc = zlib.crc32(payload, zlib.crc32(ctype)) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + ctype + payload + struct.pack(">I", crc)


def _bbox() -> BBox:
    return BBox(
        x0=10.0,
        top=20.0,
        x1=110.0,
        bottom=120.0,
        norm_x0=0.05,
        norm_top=0.05,
        norm_x1=0.55,
        norm_bottom=0.55,
    )


def _png_bytes() -> bytes:
    return encode_png(bytes([200, 210, 220] * 4), 2, 2, channels=3)


# ---------------------------------------------------------------------------
# 순수 Python MS-CFB v3 합성 라이터 (FAT + MiniFAT + 중첩 스토리지 지원)
# ---------------------------------------------------------------------------

_ENDOFCHAIN = 0xFFFFFFFE
_FREESECT = 0xFFFFFFFF
_FATSECT = 0xFFFFFFFD
_DIFSECT = 0xFFFFFFFC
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
    buf[67] = 1  # black node
    struct.pack_into("<III", buf, 68, left_id, right_id, child_id)
    struct.pack_into("<IQ", buf, 116, start_sector, stream_size)
    return bytes(buf)


def _write_cfb_v3(path: Path, streams: dict[str, bytes]) -> Path:
    """스트림 맵으로 유효한 OLE2 CFB v3 파일을 생성하는 자체 합성 라이터.

    MS-CFB 준수: 스토리지(type 1) 시작 섹터는 0, 미사용 디렉터리 항목의
    형제 링크는 NOSTREAM으로 쓴다.
    """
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
        # 스토리지(type 1) 항목의 시작 섹터는 0이어야 한다. 빈 스트림은 ENDOFCHAIN 유지.
        start_sec = 0 if obj_t == 1 else start_sec_map.get(nid, _ENDOFCHAIN)
        dir_entries_bytes.extend(
            _pack_dir_entry(
                str(nd["name"]),
                obj_t,
                left_id=left_map.get(nid, _NOSTREAM),
                right_id=right_map.get(nid, _NOSTREAM),
                child_id=child_map.get(nid, _NOSTREAM),
                start_sector=start_sec,
                stream_size=size_map.get(nid, 0),
            )
        )
    # 미사용 디렉터리 항목: 형제 링크는 모두 NOSTREAM, 나머지 필드는 0.
    free_dir_entry = bytearray(128)
    struct.pack_into("<III", free_dir_entry, 68, _NOSTREAM, _NOSTREAM, _NOSTREAM)
    while len(dir_entries_bytes) % _SECTOR_SIZE != 0:
        dir_entries_bytes.extend(free_dir_entry)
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
# SummaryInformation 속성셋 빌더
# ---------------------------------------------------------------------------


def _make_ole_summary_stream(
    *,
    title: str = "",
    author: str = "",
    creator: str = "",
) -> bytes:
    """`\\x05SummaryInformation` / `\\x05HwpSummaryInformation` 속성셋 바이너리를 생성한다."""
    props: list[tuple[int, bytes]] = []
    # CodePage (PID 1) = UTF-8 (65001)
    props.append((1, struct.pack("<IH", 2, 65001) + b"\x00\x00"))
    for pid, val in ((2, title), (4, author), (18, creator)):
        if val:
            enc = val.encode("utf-8") + b"\x00"
            pad = (4 - (len(enc) % 4)) % 4
            props.append((pid, struct.pack("<II", 30, len(enc)) + enc + b"\x00" * pad))

    # PropertySetStream header (48 bytes) + Section
    sec_off = 48
    sec_hdr_size = 8 + len(props) * 8
    prop_offsets: list[int] = []
    prop_blobs = bytearray()
    for _pid, blob in props:
        prop_offsets.append(sec_hdr_size + len(prop_blobs))
        prop_blobs.extend(blob)

    sec_size = sec_hdr_size + len(prop_blobs)
    sec = bytearray()
    sec.extend(struct.pack("<II", sec_size, len(props)))
    for (pid, _blob), off in zip(props, prop_offsets, strict=True):
        sec.extend(struct.pack("<II", pid, off))
    sec.extend(prop_blobs)

    hdr = bytearray(48)
    struct.pack_into("<HHI", hdr, 0, 0xFFFE, 0, 0x00020501)
    struct.pack_into("<I", hdr, 24, 1)  # 1 section
    # FMTID_SummaryInformation
    hdr[28:44] = b"\xe0\x85\x9f\xf2\xf9\x4f\x68\x10\xab\x91\x08\x00\x2b\x27\xb3\xd9"
    struct.pack_into("<I", hdr, 44, sec_off)
    return bytes(hdr) + bytes(sec)


def _make_summary_stream(title: str = "", author: str = "") -> bytes:
    """제목·작성자만 담는 속성셋. `creator` 없는 버전과 바이트가 같도록 위임한다."""
    return _make_ole_summary_stream(title=title, author=author)
