"""HWP/HWPX 어댑터(`autoetl.parser.hwp.adapter`) 오류·빈 입력·경계 값 엣지 테스트.

합성 HWP 5.0 바이너리·HWPX ZIP과 가짜 `rhwp` 모듈/IR로 컨테이너 검증·섹션 스캔·
페이지 렌더 캐시·시각 영역 후처리·라우팅 분류의 드문 분기를 검증한다.
"""

from __future__ import annotations

import struct
import zipfile
import zlib
from pathlib import Path
from typing import Any

import pytest

from autoetl.parser.adapters import (
    DetectedLayoutBox,
    LayoutDetectionInput,
    ParseOptions,
    ParserInputError,
    VisionRequest,
    VisionResult,
)
from autoetl.parser.contracts import BBox, CropStatus, ElementKind, ParseStrategy, VisionStatus
from autoetl.parser.hwp import adapter as hwp_adapter
from autoetl.parser.hwp._loader import load_rhwp_nodes
from autoetl.parser.hwp.adapter import (
    HwpDocumentAdapter,
    HwpxDocumentAdapter,
    RhwpPageRenderer,
    _build_picture_artifacts,
    _collect_nested_pictures,
    _convert_table_block,
    _extract_hwpx_opf_metadata,
    _flatten_block_text,
    _flatten_blocks_text,
    _infer_heading_level,
    _join_inlines,
    _looks_like_heading,
    _make_slot_bbox,
    _mime_to_extension,
    _PageRenderCache,
    _render_page_or_region,
    _resolve_prov_page,
    _resolve_section_furniture,
    _scan_hwp_section_records,
    _scan_hwpx_sections,
    _section_sort_key,
    _validate_hwp_container,
    _validate_hwpx_container,
)
from autoetl.parser.image_io import EncodedImage, encode_png
from autoetl.parser.pptx.ooxml import make_bbox
from tests._parser_test_helpers import _make_summary_stream as _summary_stream
from tests._parser_test_helpers import _write_cfb_v3


def _nodes() -> Any:
    """rhwp IR 노드 모듈을 지연 로드한다(모듈 임포트 시점이 아니라 첫 사용 시점에 로드)."""
    return load_rhwp_nodes()


# ---------------------------------------------------------------------------
# 공통 합성 헬퍼
# ---------------------------------------------------------------------------


def _make_solid_png(
    width: int = 96, height: int = 64, rgb: tuple[int, int, int] = (35, 120, 200)
) -> bytes:
    return encode_png(bytes(rgb) * (width * height), width, height)


def _make_fake_jpeg(width: int = 320, height: int = 240) -> bytes:
    """치수 프로브만 가능한 최소 JPEG(SOI+SOF0) 바이트."""
    sof_payload = b"\x08" + struct.pack(">HH", height, width) + b"\x03" + b"\x00" * 9
    return b"\xff\xd8" + b"\xff\xc0" + struct.pack(">H", len(sof_payload) + 2) + sof_payload


def _prov(
    section_idx: int = 0, para_idx: int = 0, page_range: tuple[int, int] | None = None
) -> Any:
    return _nodes().Provenance(section_idx=section_idx, para_idx=para_idx, page_range=page_range)


def _para(text: str, para_idx: int = 0, section_idx: int = 0) -> Any:
    return _nodes().ParagraphBlock(text=text, prov=_prov(section_idx, para_idx))


def _hwp_rec(tag_id: int, level: int, payload: bytes) -> bytes:
    size = len(payload)
    if size < 0xFFF:
        hdr = (tag_id & 0x3FF) | ((level & 0x3FF) << 10) | ((size & 0xFFF) << 20)
        return struct.pack("<I", hdr) + payload
    hdr = (tag_id & 0x3FF) | ((level & 0x3FF) << 10) | (0xFFF << 20)
    return struct.pack("<II", hdr, size) + payload


def _para_header(col_div: int = 0) -> bytes:
    buf = bytearray(22)
    buf[11] = col_div
    return bytes(buf)


def _page_def(w_hu: int, h_hu: int, attr: int = 0) -> bytes:
    buf = bytearray(40)
    struct.pack_into("<II", buf, 0, w_hu, h_hu)
    struct.pack_into("<I", buf, 36, attr)
    return bytes(buf)


def _deflate_raw(data: bytes) -> bytes:
    comp = zlib.compressobj(level=6, wbits=-15)
    return comp.compress(data) + comp.flush()


def _file_header(flags: int) -> bytes:
    fh = bytearray(256)
    fh[0:17] = b"HWP Document File"
    struct.pack_into("<I", fh, 36, flags)
    return bytes(fh)


def _write_hwpx(path: Path, parts: dict[str, str | bytes]) -> Path:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, payload in parts.items():
            zf.writestr(name, payload)
    return path


def _minimal_hwpx(path: Path, *, page_break: bool = False) -> Path:
    second = '<p pageBreak="1"/>' if page_break else ""
    return _write_hwpx(path, {"Contents/section0.xml": f"<sec><p/>{second}</sec>"})


# ---------------------------------------------------------------------------
# 가짜 rhwp 모듈·문서·어댑터
# ---------------------------------------------------------------------------


class _FakeDoc:
    """`rhwp.Document` 대체: IR·페이지 수·렌더링·이미지 바이트를 제어한다."""

    def __init__(
        self,
        ir: Any,
        *,
        page_count: int = 1,
        png: bytes | None = None,
        image_bytes: bytes = b"",
        render_error: bool = False,
        bytes_error: bool = False,
    ) -> None:
        self._ir = ir
        self.page_count = page_count
        self._png = png if png is not None else _make_solid_png(120, 90)
        self._image_bytes = image_bytes
        self._render_error = render_error
        self._bytes_error = bytes_error

    def to_ir(self) -> Any:
        return self._ir

    def render_png(self, page_idx: int, *, scale: float, dpi: float) -> bytes:
        if self._render_error:
            raise RuntimeError("렌더링 실패")
        return self._png

    def bytes_for_image(self, pic: Any) -> bytes:
        if self._bytes_error:
            raise ValueError("이미지 없음")
        return self._image_bytes


class _FakeRhwpModule:
    def __init__(self, doc: _FakeDoc | None = None, parse_error: Exception | None = None) -> None:
        self._doc = doc
        self._parse_error = parse_error

    def parse(self, path: str) -> _FakeDoc:
        if self._parse_error is not None:
            raise self._parse_error
        assert self._doc is not None
        return self._doc

    def rhwp_core_version(self) -> str:
        return "0.0-test"

    def version(self) -> str:
        return "0.0-test"


class _FakeVision:
    name = "fake-vision"

    def __init__(self, mode: str) -> None:
        self._mode = mode

    def parse_region(self, request: VisionRequest) -> VisionResult:
        if self._mode == "raise":
            raise RuntimeError("비전 어댑터 예외")
        if self._mode == "fail":
            return VisionResult(
                adapter_name=self.name, succeeded=False, error="denied", metadata={"k": "v"}
            )
        return VisionResult(
            adapter_name=self.name, succeeded=True, text="인식 텍스트", markdown="**인식**"
        )


class _FakeDetector:
    name = "fake-det"

    def __init__(self) -> None:
        self.inputs: list[LayoutDetectionInput] = []

    @property
    def available(self) -> bool:
        return True

    def detect(self, inp: LayoutDetectionInput) -> list[DetectedLayoutBox]:
        self.inputs.append(inp)
        return [
            DetectedLayoutBox(
                raw_label="table",
                element_kind=ElementKind.TABLE,
                recommended_strategy=ParseStrategy.RULED_TABLE,
                bbox_px=(10.0, 20.0, 200.0, 160.0),
                score=0.9,
                reason="합성 영역",
            )
        ]


class _FakeRenderer:
    """외부 페이지 렌더러 대체."""

    def __init__(self, *, available: bool = True, image: EncodedImage | None = None) -> None:
        self._available = available
        self._image = image
        self.calls: list[tuple[int, BBox | None]] = []

    @property
    def name(self) -> str:
        return "fake-renderer"

    @property
    def available(self) -> bool:
        return self._available

    def render_region(
        self, source_path: Path, page_number: int, bbox: BBox | None, *, dpi: int = 150
    ) -> EncodedImage | None:
        self.calls.append((page_number, bbox))
        return self._image


def _install_fake_rhwp(monkeypatch: pytest.MonkeyPatch, mod: _FakeRhwpModule) -> None:
    monkeypatch.setattr(hwp_adapter, "load_rhwp", lambda: mod)


def _empty_ir() -> Any:
    return _nodes().HwpDocument(sections=[_nodes().Section(section_idx=0)])


# ---------------------------------------------------------------------------
# 작은 순수 헬퍼
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("mime", "expected"),
    [
        ("image/jpeg", ".jpg"),
        ("image/jpg", ".jpg"),
        ("image/gif", ".gif"),
        ("image/bmp", ".bmp"),
        ("image/webp", ".webp"),
        ("image/svg+xml", ".svg"),
        ("image/emf", ".emf"),
        ("image/x-wmf", ".wmf"),
        ("image/png", ".png"),
        (None, ".png"),
        ("", ".png"),
    ],
)
def test_mime_to_extension(mime: str | None, expected: str) -> None:
    assert _mime_to_extension(mime) == expected


def test_section_sort_key_numeric_order() -> None:
    names = ["Section10", "Section2", "Section0", "misc"]
    assert sorted(names, key=_section_sort_key) == ["Section0", "misc", "Section2", "Section10"]
    assert _section_sort_key("nodigits") == (0, "nodigits")


def test_join_inlines_ruby_href_and_fallback() -> None:
    assert _join_inlines([], "  대체  ") == "대체"
    run_plain = _nodes().InlineRun(text="본문")
    run_ruby = _nodes().InlineRun(text="漢字", ruby="한자")
    run_href = _nodes().InlineRun(text="링크", href="https://a.kr")
    run_href_only = _nodes().InlineRun(text="", href="https://b.kr")
    assert _join_inlines([run_plain], "무시") == "본문"
    assert _join_inlines([run_ruby], "무시") == "漢字(한자)"
    assert _join_inlines([run_href], "무시") == "링크 (https://a.kr)"
    assert _join_inlines([run_href_only], "무시") == "https://b.kr"
    # 이미 텍스트에 포함된 ruby/href는 중복 부가하지 않는다
    run_dup = _nodes().InlineRun(text="한자 included", ruby="한자", href="https://a.kr")
    assert _join_inlines([run_dup], "무시") == "한자 included (https://a.kr)"
    # 모든 런이 비면 폴백 텍스트
    assert _join_inlines([_nodes().InlineRun(text="  ")], " 폴백 ") == "폴백"


def test_flatten_block_text_all_kinds() -> None:
    assert _flatten_block_text(_para("문단")) == "문단"
    li = _nodes().ListItemBlock(text="항목", marker="•", prov=_prov())
    assert _flatten_block_text(li) == "• 항목"
    li_prefixed = _nodes().ListItemBlock(text="1. 이미번호", marker="•", prov=_prov())
    assert _flatten_block_text(li_prefixed) == "1. 이미번호"
    li_empty = _nodes().ListItemBlock(text="  ", marker="•", prov=_prov())
    assert _flatten_block_text(li_empty) == ""
    formula = _nodes().FormulaBlock(script="a+b", text_alt="에이 더하기 비", prov=_prov())
    assert _flatten_block_text(formula) == "에이 더하기 비"
    formula_no_alt = _nodes().FormulaBlock(script=" a+b ", prov=_prov())
    assert _flatten_block_text(formula_no_alt) == "a+b"
    tbl = _nodes().TableBlock(rows=1, cols=1, text=" 표텍스트 ", prov=_prov())
    assert _flatten_block_text(tbl) == "표텍스트"
    pic_desc = _nodes().PictureBlock(description=" 설명 ", prov=_prov())
    assert _flatten_block_text(pic_desc) == "설명"
    pic_cap = _nodes().PictureBlock(
        caption=_nodes().CaptionBlock(blocks=[_para("캡션")], prov=_prov()), prov=_prov()
    )
    assert _flatten_block_text(pic_cap) == "캡션"
    assert _flatten_block_text(_nodes().PictureBlock(prov=_prov())) == ""
    cap = _nodes().CaptionBlock(blocks=[_para("캡션본문")], prov=_prov())
    assert _flatten_block_text(cap) == "캡션본문"
    fn = _nodes().FootnoteBlock(number=1, blocks=[_para("각주")], marker_prov=_prov(), prov=_prov())
    assert _flatten_block_text(fn) == "각주"
    en = _nodes().EndnoteBlock(number=1, blocks=[_para("미주")], marker_prov=_prov(), prov=_prov())
    assert _flatten_block_text(en) == "미주"
    toc = _nodes().TocBlock(
        entries=[
            _nodes().TocEntryBlock(text=" 항목1 ", prov=_prov()),
            _nodes().TocEntryBlock(text="   ", prov=_prov()),
        ],
        prov=_prov(),
    )
    assert _flatten_block_text(toc) == "항목1"
    unknown = _nodes().UnknownBlock(kind="unknown", prov=_prov())
    assert _flatten_block_text(unknown) == ""


def test_flatten_block_text_field_variants() -> None:
    memo = _nodes().FieldBlock(field_kind="memo", cached_value=" 메모 ", prov=_prov())
    assert _flatten_block_text(memo, include_comments=True) == "[문서 주석] 메모"
    assert _flatten_block_text(memo, include_comments=False) == ""
    assert _flatten_block_text(_nodes().FieldBlock(field_kind="memo", prov=_prov())) == ""
    hlk = _nodes().FieldBlock(
        field_kind="hyperlink", cached_value="사이트", raw_instruction="https://a.kr", prov=_prov()
    )
    assert _flatten_block_text(hlk) == "사이트 (https://a.kr)"
    hlk_dup = _nodes().FieldBlock(
        field_kind="hyperlink",
        cached_value="https://a.kr",
        raw_instruction="https://a.kr",
        prov=_prov(),
    )
    assert _flatten_block_text(hlk_dup) == "https://a.kr"
    date_f = _nodes().FieldBlock(field_kind="date", cached_value=" 2026 ", prov=_prov())
    assert _flatten_block_text(date_f) == "2026"
    raw_only = _nodes().FieldBlock(field_kind="calc", raw_instruction=" =1+1 ", prov=_prov())
    assert _flatten_block_text(raw_only) == "=1+1"
    assert _flatten_block_text(_nodes().FieldBlock(field_kind="unknown", prov=_prov())) == ""


def test_flatten_blocks_text_joins_and_strips() -> None:
    blocks = [_para("가"), _nodes().PictureBlock(prov=_prov()), _para("나")]
    assert _flatten_blocks_text(blocks) == "가 나"
    assert _flatten_blocks_text([]) == ""


def test_collect_nested_pictures_recurses_containers() -> None:
    pic = _nodes().PictureBlock(prov=_prov())
    cell = _nodes().TableCell(row=0, col=0, grid_index=0, blocks=[pic])
    cap_pic = _nodes().PictureBlock(prov=_prov())
    tbl = _nodes().TableBlock(
        rows=1,
        cols=1,
        cells=[cell],
        caption_block=_nodes().CaptionBlock(blocks=[cap_pic], prov=_prov()),
        prov=_prov(),
    )
    fn_pic = _nodes().PictureBlock(prov=_prov())
    fn = _nodes().FootnoteBlock(number=1, blocks=[fn_pic], marker_prov=_prov(), prov=_prov())
    en_pic = _nodes().PictureBlock(prov=_prov())
    en = _nodes().EndnoteBlock(number=1, blocks=[en_pic], marker_prov=_prov(), prov=_prov())
    cap = _nodes().CaptionBlock(blocks=[_nodes().PictureBlock(prov=_prov())], prov=_prov())
    out = _collect_nested_pictures([tbl, fn, en, cap, _para("무시")])
    assert out == [pic, cap_pic, fn_pic, en_pic, cap.blocks[0]]


def test_looks_like_heading_boundaries() -> None:
    assert _looks_like_heading("", all_bold=True, is_list=False, level=0) is False
    assert _looks_like_heading("가" * 91, all_bold=True, is_list=False, level=0) is False
    assert _looks_like_heading("1. 제목", all_bold=False, is_list=False, level=0) is True
    assert _looks_like_heading("제2장 항목", all_bold=False, is_list=False, level=0) is True
    assert _looks_like_heading("1.1 항목", all_bold=False, is_list=True, level=2) is True
    assert _looks_like_heading("1.1 항목", all_bold=False, is_list=True, level=3) is False
    assert _looks_like_heading("굵은제목", all_bold=True, is_list=False, level=0) is True
    assert _looks_like_heading("문장입니다.", all_bold=True, is_list=False, level=0) is False
    assert _looks_like_heading("문장입니다다.", all_bold=True, is_list=False, level=0) is False
    assert _looks_like_heading("목록제목", all_bold=True, is_list=True, level=0) is False


def test_infer_heading_level_clamps() -> None:
    assert _infer_heading_level("1.2.3 세부") == 3
    assert _infer_heading_level("1.2.3.4.5.6.7.8 세부") == 6
    assert _infer_heading_level("2 항목") == 1
    assert _infer_heading_level("제목", default_level=0) == 1
    assert _infer_heading_level("제목", default_level=9) == 6


@pytest.mark.parametrize(
    ("heading", "expected"),
    [("1.2.제목", 2), ("  \uff11.\u0662.3\t제목  ", 3), ("1: 제목", 5), ("1", 5)],
)
def test_infer_heading_level_keeps_dot_and_whitespace_boundaries(
    heading: str, expected: int
) -> None:
    assert _infer_heading_level(heading, default_level=5) == expected


def test_make_slot_bbox_zero_slots_and_overflow() -> None:
    bbox0 = _make_slot_bbox(0, 0)
    assert bbox0.norm_top >= 0.02
    bbox_big = _make_slot_bbox(100, 1)
    assert bbox_big.norm_bottom <= 0.98
    assert bbox_big.norm_x0 == pytest.approx(0.08, abs=1e-3)


def test_resolve_prov_page_priority() -> None:
    meta = hwp_adapter._ContainerMetadata(para_to_page={(0, 5): 3}, section_start_page={0: 2, 1: 7})
    prov_range = _prov(0, 5, page_range=(4, 6))
    assert _resolve_prov_page(prov_range, meta, use_ir_page_ranges=True) == 5
    assert _resolve_prov_page(prov_range, meta, use_ir_page_ranges=False) == 3
    assert _resolve_prov_page(_prov(1, 99), meta, use_ir_page_ranges=False) == 7
    assert _resolve_prov_page(_prov(9, 99), meta, use_ir_page_ranges=False) == 10


def test_resolve_section_furniture_inheritance() -> None:
    by_section = {0: ["머리글0"], 2: ["머리글2"]}
    assert _resolve_section_furniture(by_section, 2) == ["머리글2"]
    assert _resolve_section_furniture(by_section, 3) == ["머리글2"]
    assert _resolve_section_furniture(by_section, 1) == ["머리글0"]
    assert _resolve_section_furniture({}, 0) == []
    assert _resolve_section_furniture({5: ["늦은정의"]}, 0) == []


# ---------------------------------------------------------------------------
# HWP 5.0 섹션 바이너리 스캔
# ---------------------------------------------------------------------------


def test_scan_hwp_section_records_pages_sizes_columns() -> None:
    recs = b"".join(
        [
            _hwp_rec(0x42, 0, _para_header()),
            _hwp_rec(0x49, 0, _page_def(59528, 84188)),
            _hwp_rec(0x47, 0, b"dloc" + struct.pack("<H", 2 << 2) + b"\x00" * 2),
            _hwp_rec(0x42, 0, _para_header(col_div=0x04)),
            _hwp_rec(0x49, 0, _page_def(59528, 84188, attr=1)),
            _hwp_rec(0x42, 0, _para_header()),
        ]
    )
    p2p: dict[tuple[int, int], int] = {}
    p2s: dict[int, int] = {}
    sizes: dict[int, tuple[float, float]] = {}
    cols: dict[int, int] = {}
    cur = _scan_hwp_section_records(
        recs,
        0,
        start_page=1,
        para_to_page=p2p,
        page_to_section=p2s,
        page_size_pt=sizes,
        page_columns=cols,
    )
    assert cur == 2
    assert p2p == {(0, 0): 1, (0, 1): 2, (0, 2): 2}
    assert p2s == {1: 0, 2: 0}
    assert sizes[1] == (595.28, 841.88)
    # 가로 방향(attr bit0)은 폭/높이를 교환한다
    assert sizes[2] == (841.88, 595.28)
    assert cols == {1: 2, 2: 2}


def test_scan_hwp_section_records_extended_size_and_truncation() -> None:
    # 각 케이스는 독립된 맵으로 시작해야 집계 결과가 서로 오염되지 않는다.
    def scan(
        data: bytes,
    ) -> tuple[
        int,
        dict[tuple[int, int], int],
        dict[int, int],
        dict[int, tuple[float, float]],
        dict[int, int],
    ]:
        p2p: dict[tuple[int, int], int] = {}
        p2s: dict[int, int] = {}
        sizes: dict[int, tuple[float, float]] = {}
        cols: dict[int, int] = {}
        cur = _scan_hwp_section_records(
            data,
            0,
            start_page=1,
            para_to_page=p2p,
            page_to_section=p2s,
            page_size_pt=sizes,
            page_columns=cols,
        )
        return cur, p2p, p2s, sizes, cols

    # 확장 크기(0xFFF) 레코드는 다음 4바이트에서 실제 크기를 읽는다
    big = _hwp_rec(0x43, 1, b"\x00" * 0xFFF) + _hwp_rec(0x42, 0, _para_header())
    cur, p2p, _p2s, _sizes, _cols = scan(big)
    assert cur == 1
    assert p2p == {(0, 0): 1}
    # 확장 크기 헤더만 있고 크기 필드가 없으면 중단
    cur, p2p, _p2s, _sizes, _cols = scan(struct.pack("<I", 0x43 | (0xFFF << 20)))
    assert cur == 1
    assert p2p == {}
    # 페이로드가 잘리면 중단: 정상 문단 뒤의 잘린 0x42(페이지 나눔 비트)는 집계되지 않는다.
    # 선언 크기(22)보다 실제 페이로드(12)가 짧으며, 길이 검사가 없으면 페이지 나눔이 잘못 일어난다.
    trunc = (
        _hwp_rec(0x42, 0, _para_header())
        + struct.pack("<I", 0x42 | (22 << 20))
        + _para_header(col_div=0x04)[:12]
    )
    cur, p2p, _p2s, _sizes, _cols = scan(trunc)
    assert cur == 1
    assert p2p == {(0, 0): 1}
    # 짧은 페이로드의 페이지/다단 레코드는 무시되지만 문단은 집계된다
    short = b"".join(
        [
            _hwp_rec(0x49, 0, b"\x00" * 10),
            _hwp_rec(0x47, 0, b"dloc"),
            _hwp_rec(0x42, 0, b"\x00" * 4),
            _hwp_rec(0x49, 0, _page_def(0, 84188)),
            _hwp_rec(0x47, 0, b"dloc" + struct.pack("<H", 0) + b"\x00" * 2),
        ]
    )
    cur, p2p, _p2s, _sizes, cols = scan(short)
    assert cur == 1
    assert p2p == {(0, 0): 1}
    assert cols[1] == 1


def test_validate_hwp_container_unreadable_and_empty_sections(tmp_path: Path) -> None:
    with pytest.raises(ParserInputError, match="읽을 수 없다"):
        _validate_hwp_container(tmp_path)  # 디렉터리는 읽을 수 없다

    # 빈 섹션 스트림은 건너뛴다
    p1 = _write_cfb_v3(
        tmp_path / "empty_sec.hwp",
        {"FileHeader": _file_header(0x01), "BodyText/Section0": b""},
    )
    meta1 = _validate_hwp_container(p1)
    assert meta1.total_pages == 1
    assert meta1.para_to_page == {}

    # 압축 해제 실패 섹션도 건너뛴다
    p2 = _write_cfb_v3(
        tmp_path / "bad_zlib.hwp",
        {"FileHeader": _file_header(0x01), "BodyText/Section0": b"\x00\x01not-zlib"},
    )
    meta2 = _validate_hwp_container(p2)
    assert meta2.total_pages == 1
    assert meta2.para_to_page == {}


def test_validate_hwp_container_multi_section_order_and_summary(tmp_path: Path) -> None:
    sec0 = _hwp_rec(0x42, 0, _para_header())
    sec2 = _hwp_rec(0x42, 0, _para_header()) + _hwp_rec(0x42, 0, _para_header(col_div=0x04))
    sec10 = _hwp_rec(0x42, 0, _para_header())
    streams = {
        "FileHeader": _file_header(0x00),
        "BodyText/Section10": sec10,
        "BodyText/Section0": sec0,
        "BodyText/Section2": sec2,
        "\x05HwpSummaryInformation": _summary_stream(title="합성 HWP", author="작성자"),
    }
    p = _write_cfb_v3(tmp_path / "multi.hwp", streams)
    meta = _validate_hwp_container(p)
    assert meta.title == "합성 HWP"
    assert meta.author == "작성자"
    # 섹션은 이름순(0,10,2)이 아니라 번호순(0,2,10)으로 정렬된다.
    # 이름순이었다면 Section10이 sec_idx1, Section2가 sec_idx2가 되어 아래 매핑이 달라진다.
    assert meta.section_start_page == {0: 1, 1: 2, 2: 4}
    assert meta.para_to_page[(1, 1)] == 3
    assert meta.para_to_page[(2, 0)] == 4
    assert meta.total_pages == 4


def test_validate_hwp_container_compressed_section_scan(tmp_path: Path) -> None:
    sec = _hwp_rec(0x42, 0, _para_header()) + _hwp_rec(0x42, 0, _para_header(col_div=0x04))
    p = _write_cfb_v3(
        tmp_path / "compressed.hwp",
        {"FileHeader": _file_header(0x01), "BodyText/Section0": _deflate_raw(sec)},
    )
    meta = _validate_hwp_container(p)
    assert meta.para_to_page == {(0, 0): 1, (0, 1): 2}
    assert meta.total_pages == 2


def test_validate_hwp_container_zip_redirect(tmp_path: Path) -> None:
    p = _minimal_hwpx(tmp_path / "disguised.hwp")
    meta = _validate_hwp_container(p)
    assert meta.total_pages == 1


# ---------------------------------------------------------------------------
# HWPX 컨테이너·OPF·섹션 스캔
# ---------------------------------------------------------------------------


def test_validate_hwpx_container_unreadable(tmp_path: Path) -> None:
    with pytest.raises(ParserInputError, match="읽을 수 없다"):
        _validate_hwpx_container(tmp_path)


def test_validate_hwpx_container_encrypted_flag_bits(tmp_path: Path) -> None:
    p = _minimal_hwpx(tmp_path / "enc_flag.hwpx")
    data = bytearray(p.read_bytes())
    cd_off = data.find(b"PK\x01\x02")
    assert cd_off >= 0
    data[cd_off + 8] |= 0x01  # central directory flag bit 0 (encrypted)
    p.write_bytes(bytes(data))
    with pytest.raises(ParserInputError, match="암호화"):
        _validate_hwpx_container(p)


def test_validate_hwpx_container_open_oserror(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    p = _minimal_hwpx(tmp_path / "oserror.hwpx")

    def fake_zipfile(*args: Any, **kwargs: Any) -> Any:
        raise OSError("디스크 오류")

    monkeypatch.setattr(zipfile, "ZipFile", fake_zipfile)
    with pytest.raises(ParserInputError, match="열 수 없다"):
        _validate_hwpx_container(p)


# ---------------------------------------------------------------------------
# HWPX 메타데이터(`Contents/content.hpf`) 손상 경고
# ---------------------------------------------------------------------------

_HWPX_METADATA_DAMAGED_WARNING = (
    "HWPX 메타데이터(Contents/content.hpf)를 읽을 수 없어 그 안의 제목·작성자 정보는 쓰지 않았다."
)


def _patch_central_directory_crc(path: Path, member_name: str) -> Path:
    """중앙 디렉터리 항목의 CRC 값만 덮어써 멤버 CRC 불일치 손상을 만든다."""
    raw = bytearray(path.read_bytes())
    eocd = raw.rfind(b"PK\x05\x06")
    offset = struct.unpack("<I", raw[eocd + 16 : eocd + 20])[0]
    while raw[offset : offset + 4] == b"PK\x01\x02":
        name_len, extra_len, comment_len = struct.unpack("<HHH", raw[offset + 28 : offset + 34])
        name = bytes(raw[offset + 46 : offset + 46 + name_len])
        if name == member_name.encode("utf-8"):
            raw[offset + 16 : offset + 20] = b"\xde\xad\xbe\xef"
            path.write_bytes(bytes(raw))
            return path
        offset += 46 + name_len + extra_len + comment_len
    raise AssertionError(f"ZIP 중앙 디렉터리에 멤버가 없다: {member_name}")


def test_extract_hwpx_opf_metadata_warnings(tmp_path: Path) -> None:
    """OPF 부재는 경고 없이, 손상(CRC·XML)은 경고와 함께 `(None, None)`으로 낮춘다."""
    p = _minimal_hwpx(tmp_path / "no_opf.hwpx")
    with zipfile.ZipFile(p) as zf:
        lower = {i.filename.lower(): i for i in zf.infolist()}
        assert _extract_hwpx_opf_metadata(zf, lower) == (None, None, ())

    p2 = _write_hwpx(tmp_path / "bad_opf.hwpx", {"Contents/content.hpf": "<package>"})
    with zipfile.ZipFile(p2) as zf:
        lower = {i.filename.lower(): i for i in zf.infolist()}
        assert _extract_hwpx_opf_metadata(zf, lower) == (
            None,
            None,
            (_HWPX_METADATA_DAMAGED_WARNING,),
        )

    p3 = _write_hwpx(
        tmp_path / "crc_opf.hwpx",
        {"Contents/content.hpf": "<package><metadata><title>제목</title></metadata></package>"},
    )
    _patch_central_directory_crc(p3, "Contents/content.hpf")
    with zipfile.ZipFile(p3) as zf:
        lower = {i.filename.lower(): i for i in zf.infolist()}
        assert _extract_hwpx_opf_metadata(zf, lower) == (
            None,
            None,
            (_HWPX_METADATA_DAMAGED_WARNING,),
        )


def test_parse_hwpx_damaged_metadata_merges_document_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """메타데이터 손상 시 문서 경고 목록에 손상 경고를 병합하고 본문은 그대로 처리한다."""
    body = [
        _nodes().ParagraphBlock(text="본문 첫째", prov=_prov(0, 0)),
        _nodes().ParagraphBlock(text="본문 둘째", prov=_prov(0, 1)),
    ]
    ir = _nodes().HwpDocument(
        metadata=_nodes().DocumentMetadata(title="IR 제목", author="IR 작성자"),
        sections=[_nodes().Section(section_idx=0)],
        body=body,
    )
    _install_fake_rhwp(monkeypatch, _FakeRhwpModule(_FakeDoc(ir, page_count=1)))
    opf = "<package><metadata><title>제목</title></metadata></package>"
    p = _write_hwpx(
        tmp_path / "crc_opf_parse.hwpx",
        {"Contents/content.hpf": opf, "Contents/section0.xml": "<sec><p/></sec>"},
    )
    _patch_central_directory_crc(p, "Contents/content.hpf")
    adapter = HwpxDocumentAdapter()

    parsed = adapter.parse(p, options=ParseOptions(extract_crops=False))

    assert parsed.document.title == "IR 제목"
    assert _HWPX_METADATA_DAMAGED_WARNING in parsed.warnings
    assert [b.text for b in parsed.pages[0].blocks] == ["본문 첫째", "본문 둘째"]

    valid = _write_hwpx(
        tmp_path / "valid_opf.hwpx",
        {"Contents/content.hpf": opf, "Contents/section0.xml": "<sec><p/></sec>"},
    )
    clean = adapter.parse(valid, options=ParseOptions(extract_crops=False))
    assert _HWPX_METADATA_DAMAGED_WARNING not in clean.warnings


def test_extract_hwpx_opf_metadata_creator_and_lastsaveby(tmp_path: Path) -> None:
    hpf = (
        "<package><metadata><title>  제목  </title>"
        '<meta name="creator" content="text">대체작성자</meta>'
        '<meta name="lastsaveby" content="최종저자"/>'
        "</metadata></package>"
    )
    p = _write_hwpx(tmp_path / "opf.hwpx", {"Contents/content.hpf": hpf})
    with zipfile.ZipFile(p) as zf:
        lower = {i.filename.lower(): i for i in zf.infolist()}
        title, author, opf_warnings = _extract_hwpx_opf_metadata(zf, lower)
    assert title == "제목"
    assert opf_warnings == ()
    # creator content가 "text"면 요소 텍스트를 폴백으로 사용한다
    assert author == "대체작성자"

    hpf2 = (
        '<package><metadata><meta name="creator" content="text"/>'
        '<meta name="lastsaveby" content="최종저자"/></metadata></package>'
    )
    p2 = _write_hwpx(tmp_path / "opf2.hwpx", {"Contents/content.hpf": hpf2})
    with zipfile.ZipFile(p2) as zf:
        lower = {i.filename.lower(): i for i in zf.infolist()}
        assert _extract_hwpx_opf_metadata(zf, lower) == (None, "최종저자", ())


def test_scan_hwpx_sections_unparsable_xml_and_non_p_children(tmp_path: Path) -> None:
    p = _write_hwpx(
        tmp_path / "scan.hwpx",
        {"Contents/section0.xml": "", "Contents/section1.xml": "<sec><notP/></sec>"},
    )
    with zipfile.ZipFile(p) as zf:
        infos = sorted(zf.infolist(), key=lambda i: _section_sort_key(i.filename))
        p2p, sec_start, _p2s, sizes, cols, total = _scan_hwpx_sections(zf, infos, p)
    assert total == 2
    assert p2p == {}
    assert sec_start == {0: 1, 1: 2}
    assert sizes[1] == (595.28, 841.89)
    assert cols == {}


def test_scan_hwpx_sections_page_break_sizes_columns(tmp_path: Path) -> None:
    sec = (
        "<sec>"
        '<p><pagePr width="59528" height="84188" landscape="NARROWLY"/>'
        '<colPr colCount="2"/></p>'
        '<p pageBreak="true"><pagePr width="abc" height="84188"/><colPr colCount="abc"/></p>'
        "</sec>"
    )
    p = _write_hwpx(tmp_path / "scan2.hwpx", {"Contents/section0.xml": sec})
    with zipfile.ZipFile(p) as zf:
        infos = list(zf.infolist())
        p2p, _sec_start, p2s, sizes, cols, total = _scan_hwpx_sections(zf, infos, p)
    assert total == 2
    assert p2p == {(0, 0): 1, (0, 1): 2}
    assert p2s == {1: 0, 2: 0}
    # NARROWLY 가로 방향은 폭/높이 교환
    assert sizes[1] == (841.88, 595.28)
    # 페이지 나눔 시점의 섹션 기본 크기가 새 페이지에 상속된다
    assert sizes[2] == (841.88, 595.28)
    # 잘못된 colCount("abc")는 1로 처리되어 페이지 나눔으로 상속된 2쪽 다단 정보를 제거한다
    assert cols == {1: 2}
    assert 2 not in cols


def test_scan_hwpx_sections_colcount_one_clears_inherited_columns(tmp_path: Path) -> None:
    # 2단 레이아웃에서 시작해 페이지 나눔으로 2쪽이 2단을 상속한 뒤 colCount=1로 제거되는지 검증.
    sec = '<sec><p><colPr colCount="2"/></p><p pageBreak="true"><colPr colCount="1"/></p></sec>'
    p = _write_hwpx(tmp_path / "scan_cols.hwpx", {"Contents/section0.xml": sec})
    with zipfile.ZipFile(p) as zf:
        p2p, _sec_start, _p2s, _sizes, cols, total = _scan_hwpx_sections(zf, list(zf.infolist()), p)
    assert total == 2
    assert p2p == {(0, 0): 1, (0, 1): 2}
    # colCount=1은 상속된 2쪽 다단 정보를 제거한다
    assert cols == {1: 2}
    assert 2 not in cols


def test_scan_hwpx_sections_landscape_keyword(tmp_path: Path) -> None:
    sec = '<sec><p><pagePr width="59528" height="84188" landscape="LANDSCAPE"/></p></sec>'
    p = _write_hwpx(tmp_path / "scan3.hwpx", {"Contents/section0.xml": sec})
    with zipfile.ZipFile(p) as zf:
        _p2p, _s, _p2s, sizes, _c, _t = _scan_hwpx_sections(zf, list(zf.infolist()), p)
    assert sizes[1] == (841.88, 595.28)


# ---------------------------------------------------------------------------
# 표 블록 변환
# ---------------------------------------------------------------------------


def _bbox() -> BBox:
    return make_bbox(0, 0, 100, 50, 595.28, 841.89)


def test_convert_table_block_ghost_column_trim_and_roles() -> None:
    cells = [
        _nodes().TableCell(
            row=0, col=0, grid_index=0, role="column_header", blocks=[_para("이름")]
        ),
        _nodes().TableCell(row=0, col=1, grid_index=1, blocks=[_para("값")]),
        _nodes().TableCell(row=1, col=0, grid_index=2, blocks=[_para("항목")]),
        _nodes().TableCell(row=1, col=1, grid_index=3, blocks=[_para("10")]),
    ]
    tbl = _nodes().TableBlock(rows=2, cols=4, cells=cells, prov=_prov())
    ext, pics = _convert_table_block(tbl, table_id="t1", page=1, bbox=_bbox())
    assert pics == []
    # 완전 빈 고스트 열(2,3)은 압축된다
    assert ext.col_count == 2
    assert ext.headers == ["이름", "값"]
    assert ext.rows == [["항목", "10"]]
    assert ext.has_merged_cells is False
    assert ext.header_row_count == 1
    assert all(c.col < 2 for c in ext.cells)


def test_convert_table_block_merged_span_and_caption_block() -> None:
    cells = [
        _nodes().TableCell(row=0, col=0, grid_index=0, col_span=2, blocks=[_para("병합헤더")]),
        _nodes().TableCell(row=1, col=0, grid_index=1, blocks=[_para("A")]),
        _nodes().TableCell(row=1, col=1, grid_index=2, blocks=[_para("B")]),
    ]
    tbl = _nodes().TableBlock(
        rows=1,
        cols=1,
        cells=cells,
        caption_block=_nodes().CaptionBlock(blocks=[_para("표 캡션")], prov=_prov()),
        prov=_prov(),
    )
    ext, _pics = _convert_table_block(tbl, table_id="t2", page=1, bbox=_bbox())
    # rows/cols는 셀 범위에서 보정된다
    assert ext.row_count == 2
    assert ext.col_count == 2
    assert ext.has_merged_cells is True
    assert ext.caption == "표 캡션"
    assert ext.cells[0].col_span == 2


def test_convert_table_block_out_of_range_cell_and_single_row() -> None:
    cells = [
        _nodes().TableCell(row=-1, col=-2, grid_index=0, blocks=[_para("음수")]),
        _nodes().TableCell(row=5, col=5, grid_index=1, blocks=[_para("범위밖")]),
    ]
    tbl = _nodes().TableBlock(rows=1, cols=1, cells=cells, caption="  ", prov=_prov())
    ext, _pics = _convert_table_block(tbl, table_id="t3", page=1, bbox=_bbox())
    assert ext.row_count == 6
    assert ext.col_count == 6
    assert ext.caption is None
    # 음수 좌표는 0으로 클램프된다
    assert ext.cells[0].row == 0
    assert ext.cells[0].col == 0
    # 음수 좌표 셀은 그리드에 기록되지 않아야 한다. (-1,-2)는 파이썬 음수 인덱싱 시
    # 마지막 본문 행의 뒤에서 두 번째 칸에 해당하므로, 그 칸이 비어있음으로 유출을 검증한다.
    assert ext.rows[-1][-2] == ""
    single = _nodes().TableBlock(
        rows=1,
        cols=1,
        cells=[_nodes().TableCell(row=0, col=0, grid_index=0, blocks=[_para("혼자")])],
        prov=_prov(),
    )
    ext_single, _ = _convert_table_block(single, table_id="t4", page=1, bbox=_bbox())
    assert ext_single.header_row_count == 0
    assert ext_single.rows == []


def test_convert_table_block_nested_picture_collection() -> None:
    pic = _nodes().PictureBlock(prov=_prov())
    cells = [_nodes().TableCell(row=0, col=0, grid_index=0, blocks=[pic])]
    tbl = _nodes().TableBlock(rows=1, cols=1, cells=cells, prov=_prov())
    _ext, pics = _convert_table_block(tbl, table_id="t5", page=1, bbox=_bbox())
    assert pics == [pic]


# ---------------------------------------------------------------------------
# 페이지 렌더러·렌더 캐시
# ---------------------------------------------------------------------------


def test_rhwp_page_renderer_name_and_available() -> None:
    renderer = RhwpPageRenderer()
    assert renderer.name == "rhwp"
    assert renderer.available is True


def test_render_document_region_page_bounds_and_errors() -> None:
    doc: Any = _FakeDoc(_empty_ir(), page_count=2)
    assert RhwpPageRenderer.render_document_region(doc, 0, None) is None
    assert RhwpPageRenderer.render_document_region(doc, 3, None) is None
    err_doc: Any = _FakeDoc(_empty_ir(), render_error=True)
    assert RhwpPageRenderer.render_document_region(err_doc, 1, None) is None
    bad_png_doc: Any = _FakeDoc(_empty_ir(), png=b"not-a-png")
    assert RhwpPageRenderer.render_document_region(bad_png_doc, 1, None) is None


def test_render_document_region_full_and_crop() -> None:
    png = _make_solid_png(100, 80)
    doc: Any = _FakeDoc(_empty_ir(), png=png)
    full = RhwpPageRenderer.render_document_region(doc, 1, None)
    assert full is not None
    assert full.width == 100
    assert full.height == 80
    bbox = make_bbox(10, 10, 60, 50, 100, 80)
    cropped = RhwpPageRenderer.render_document_region(doc, 1, bbox)
    assert cropped is not None
    assert cropped.width == 50
    assert cropped.height == 40


def test_render_region_missing_file_and_parse_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    renderer = RhwpPageRenderer()
    assert renderer.render_region(tmp_path / "missing.hwp", 1, None) is None

    p = _minimal_hwpx(tmp_path / "real.hwpx")
    monkeypatch.setattr(hwp_adapter, "load_rhwp", lambda: _raise_import())
    assert renderer.render_region(p, 1, None) is None

    _install_fake_rhwp(monkeypatch, _FakeRhwpModule(parse_error=ValueError("파싱 실패")))
    assert renderer.render_region(p, 1, None) is None

    _install_fake_rhwp(monkeypatch, _FakeRhwpModule(_FakeDoc(_empty_ir())))
    out = renderer.render_region(p, 1, None)
    assert out is not None
    assert out.extension == ".png"


def _raise_import() -> Any:
    raise ImportError("rhwp 없음")


def test_render_page_or_region_external_renderer(tmp_path: Path) -> None:
    doc: Any = _FakeDoc(_empty_ir())
    img = EncodedImage(data=_make_solid_png(40, 30), extension=".png", width=40, height=30)
    available = _FakeRenderer(available=True, image=img)
    out = _render_page_or_region(
        doc, tmp_path / "x.hwpx", 1, None, dpi=150, page_renderer=available
    )
    assert out is img
    assert available.calls == [(1, None)]
    unavailable = _FakeRenderer(available=False)
    assert (
        _render_page_or_region(
            doc, tmp_path / "x.hwpx", 1, None, dpi=150, page_renderer=unavailable
        )
        is None
    )
    # 렌더러가 없거나 RhwpPageRenderer면 기존 doc을 재사용한다
    assert _render_page_or_region(doc, tmp_path / "x.hwpx", 1, None, dpi=150, page_renderer=None)
    assert _render_page_or_region(
        doc, tmp_path / "x.hwpx", 1, None, dpi=150, page_renderer=RhwpPageRenderer()
    )


def _make_cache(
    doc: Any,
    tmp_path: Path,
    *,
    render_page_num: int | None,
    renderer: Any = None,
    warnings: list[str] | None = None,
) -> _PageRenderCache:
    return _PageRenderCache(
        doc=doc,
        source_path=tmp_path / "doc.hwpx",
        page_num=2,
        render_page_num=render_page_num,
        dpi=150,
        page_renderer=renderer,
        total_logical_pages=3,
        layout_page_count=1,
        warnings=warnings if warnings is not None else [],
    )


def test_page_render_cache_mismatch_warns_once(tmp_path: Path) -> None:
    warnings: list[str] = []
    cache = _make_cache(_FakeDoc(_empty_ir()), tmp_path, render_page_num=None, warnings=warnings)
    assert cache.get_full_page() is None
    assert cache.get_region(None) is None
    assert len(warnings) == 1
    assert "페이지 2" in warnings[0]
    assert "건너뛰었다" in warnings[0]


def test_page_render_cache_full_and_region_crop(tmp_path: Path) -> None:
    doc: Any = _FakeDoc(_empty_ir(), png=_make_solid_png(100, 80))
    cache = _make_cache(doc, tmp_path, render_page_num=1)
    full = cache.get_full_page()
    assert full is not None
    assert cache.get_full_page() is full  # 1회만 렌더링
    bbox = make_bbox(0, 0, 50, 40, 100, 80)
    region = cache.get_region(bbox)
    assert region is not None
    assert region.width == 50
    assert region.height == 40
    assert cache.get_region(None) is full


def test_page_render_cache_non_png_fallback_and_none(tmp_path: Path) -> None:
    jpg = EncodedImage(data=b"\xff\xd8fake", extension=".jpg", width=10, height=10)
    renderer = _FakeRenderer(available=True, image=jpg)
    cache = _make_cache(_FakeDoc(_empty_ir()), tmp_path, render_page_num=1, renderer=renderer)
    bbox = make_bbox(0, 0, 5, 5, 10, 10)
    region = cache.get_region(bbox)
    assert region is jpg
    # PNG가 아니면 디코딩 캐시 없이 외부 렌더러에 bbox를 다시 전달한다
    assert renderer.calls[-1] == (1, bbox)

    none_renderer = _FakeRenderer(available=True, image=None)
    cache2 = _make_cache(_FakeDoc(_empty_ir()), tmp_path, render_page_num=1, renderer=none_renderer)
    assert cache2.get_region(bbox) is None


# ---------------------------------------------------------------------------
# 그림 아티팩트
# ---------------------------------------------------------------------------


def test_build_picture_artifacts_caption_fallback_and_vector() -> None:
    pic = _nodes().PictureBlock(
        image=_nodes().ImageRef(uri="BinData/x.svg", mime_type="image/svg+xml"),
        caption=_nodes().CaptionBlock(blocks=[_para("벡터 캡션")], prov=_prov()),
        prov=_prov(),
    )
    doc: Any = _FakeDoc(_empty_ir(), image_bytes=b"<svg/>")
    vis, blk, route, raw = _build_picture_artifacts(
        doc,
        pic,
        reg_id="v1",
        page_num=1,
        reading_order=1,
        slot_idx=0,
        slot_total=1,
        page_w_pt=595.28,
        page_h_pt=841.89,
        include_comments=False,
    )
    assert vis.element_kind == ElementKind.VECTOR_DIAGRAM
    assert vis.recommended_strategy == ParseStrategy.VLM_REGION
    assert vis.caption == "벡터 캡션"
    assert blk.text == "벡터 캡션"
    assert route.requires_vision is True
    assert raw is not None
    assert raw[1] == ".svg"


def test_build_picture_artifacts_bytes_error_and_description() -> None:
    pic = _nodes().PictureBlock(
        image=_nodes().ImageRef(uri="BinData/x.png", mime_type="image/png"),
        description="  설명 텍스트  ",
        prov=_prov(),
    )
    doc: Any = _FakeDoc(_empty_ir(), bytes_error=True)
    vis, blk, _route, raw = _build_picture_artifacts(
        doc,
        pic,
        reg_id="v2",
        page_num=1,
        reading_order=1,
        slot_idx=0,
        slot_total=1,
        page_w_pt=595.28,
        page_h_pt=841.89,
        include_comments=False,
    )
    assert raw is None
    assert vis.crop_status == CropStatus.SKIPPED
    assert vis.caption == "설명 텍스트"
    assert blk.text == "설명 텍스트"
    assert vis.element_kind == ElementKind.FIGURE_IMAGE


def test_build_picture_artifacts_raster_dimensions() -> None:
    png = _make_solid_png(60, 40)
    pic = _nodes().PictureBlock(
        image=_nodes().ImageRef(uri="BinData/x.png", mime_type="image/png"), prov=_prov()
    )
    doc: Any = _FakeDoc(_empty_ir(), image_bytes=png)
    vis, _blk, _route, raw = _build_picture_artifacts(
        doc,
        pic,
        reg_id="v3",
        page_num=1,
        reading_order=1,
        slot_idx=0,
        slot_total=1,
        page_w_pt=595.28,
        page_h_pt=841.89,
        include_comments=False,
    )
    assert vis.image_width_px == 60
    assert vis.image_height_px == 40
    assert vis.crop_status == CropStatus.EMBEDDED_EXTRACTED
    assert raw == (png, ".png", 60, 40)
    assert vis.caption is None


# ---------------------------------------------------------------------------
# 어댑터 엔드투엔드 (가짜 rhwp + 합성 HWPX 컨테이너)
# ---------------------------------------------------------------------------


def test_adapter_extensions_and_format() -> None:
    assert HwpDocumentAdapter().extensions == (".hwp",)
    assert HwpxDocumentAdapter().extensions == (".hwpx",)
    assert HwpDocumentAdapter().format.value == "hwp"


def test_parse_missing_file_raises(tmp_path: Path) -> None:
    adapter = HwpxDocumentAdapter()
    with pytest.raises(ParserInputError, match="존재하지 않는다"):
        adapter.parse(tmp_path / "missing.hwpx", options=ParseOptions())


def test_parse_ir_page_ranges_and_creator_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    p = _minimal_hwpx(tmp_path / "ranges.hwpx")
    ir = _nodes().HwpDocument(
        metadata=_nodes().DocumentMetadata(title="IR 제목", author="IR 작성자"),
        sections=[_nodes().Section(section_idx=0)],
        body=[_nodes().ParagraphBlock(text="본문", prov=_prov(0, 0, page_range=(0, 0)))],
    )
    _install_fake_rhwp(monkeypatch, _FakeRhwpModule(_FakeDoc(ir, page_count=1)))
    parsed = HwpxDocumentAdapter().parse(p, options=ParseOptions(extract_crops=False))
    assert parsed.document.title == "IR 제목"
    assert parsed.document.author == "IR 작성자"
    assert parsed.document.creator == "rhwp/0.0-test"
    assert parsed.document.producer == "rhwp-python/0.0-test"
    assert parsed.document.page_count == 1
    assert parsed.pages[0].blocks[0].text == "본문"


def test_parse_field_memo_hyperlink_toc_and_empty_blocks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    p = _minimal_hwpx(tmp_path / "fields.hwpx")
    body = [
        _nodes().FieldBlock(field_kind="memo", cached_value="숨은메모", prov=_prov(0, 0)),
        _nodes().FieldBlock(
            field_kind="hyperlink",
            cached_value="사이트",
            raw_instruction="https://a.kr",
            prov=_prov(0, 1),
        ),
        _nodes().FieldBlock(field_kind="date", cached_value="2026-01-01", prov=_prov(0, 2)),
        _nodes().TocBlock(
            entries=[_nodes().TocEntryBlock(text="목차1", prov=_prov())], prov=_prov(0, 3)
        ),
        _nodes().ListItemBlock(text="  ", marker="-", prov=_prov(0, 4)),
        _nodes().FormulaBlock(script="   ", prov=_prov(0, 5)),
    ]
    ir = _nodes().HwpDocument(sections=[_nodes().Section(section_idx=0)], body=body)
    _install_fake_rhwp(monkeypatch, _FakeRhwpModule(_FakeDoc(ir)))

    adapter = HwpxDocumentAdapter()
    without = adapter.parse(p, options=ParseOptions(extract_crops=False, include_comments=False))
    texts_without = [b.text for b in without.pages[0].blocks]
    assert "숨은메모" not in " ".join(texts_without)
    assert "사이트 (https://a.kr)" in texts_without
    assert "2026-01-01" in texts_without
    assert "목차1" in texts_without

    with_comments = adapter.parse(
        p, options=ParseOptions(extract_crops=False, include_comments=True)
    )
    texts_with = [b.text for b in with_comments.pages[0].blocks]
    assert "[문서 주석] 숨은메모" in texts_with
    # 빈 목록/수식 블록은 출력에서 제외된다
    assert len(texts_with) == 4


def test_parse_blank_page_category(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = _minimal_hwpx(tmp_path / "blank.hwpx", page_break=True)
    ir = _nodes().HwpDocument(
        sections=[_nodes().Section(section_idx=0)],
        body=[_nodes().ParagraphBlock(text="1쪽 본문", prov=_prov(0, 0, page_range=(0, 0)))],
    )
    _install_fake_rhwp(monkeypatch, _FakeRhwpModule(_FakeDoc(ir, page_count=2)))
    parsed = HwpxDocumentAdapter().parse(p, options=ParseOptions(extract_crops=False))
    assert parsed.document.page_count == 2
    assert parsed.pages[1].route.category.value == "blank"
    assert parsed.pages[1].route.primary_strategy == ParseStrategy.SKIP_DECORATIVE


@pytest.mark.parametrize(
    ("mode", "expected_status"),
    [("ok", VisionStatus.COMPLETED), ("fail", VisionStatus.FAILED), ("raise", VisionStatus.FAILED)],
)
def test_parse_vision_adapter_outcomes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str, expected_status: VisionStatus
) -> None:
    p = _minimal_hwpx(tmp_path / "vision.hwpx")
    pic = _nodes().PictureBlock(
        image=_nodes().ImageRef(uri="BinData/i.png", mime_type="image/png"), prov=_prov(0, 0)
    )
    ir = _nodes().HwpDocument(sections=[_nodes().Section(section_idx=0)], body=[pic])
    doc: Any = _FakeDoc(ir, image_bytes=_make_solid_png(60, 40))
    _install_fake_rhwp(monkeypatch, _FakeRhwpModule(doc))
    parsed = HwpxDocumentAdapter().parse(
        p, options=ParseOptions(extract_crops=False), vision_adapter=_FakeVision(mode)
    )
    vis = parsed.pages[0].visual_regions[0]
    assert vis.vision_status == expected_status
    if mode == "ok":
        assert vis.vision_markdown == "**인식**"
        assert parsed.pages[0].blocks[0].text == "**인식**"
    elif mode == "fail":
        assert vis.vision_metadata.get("vision_error") == "denied"
    else:
        assert vis.vision_metadata.get("vision_error") == "adapter_exception"


def test_parse_skipped_picture_renders_full_page_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    p = _minimal_hwpx(tmp_path / "skip.hwpx")
    pic = _nodes().PictureBlock(prov=_prov(0, 0))  # image 없음 → SKIPPED
    ir = _nodes().HwpDocument(sections=[_nodes().Section(section_idx=0)], body=[pic])
    _install_fake_rhwp(monkeypatch, _FakeRhwpModule(_FakeDoc(ir)))
    parsed = HwpxDocumentAdapter().parse(
        p, options=ParseOptions(extract_crops=True, crop_dir=tmp_path / "crops")
    )
    vis = parsed.pages[0].visual_regions[0]
    assert vis.crop_status == CropStatus.SAVED
    assert "페이지 전체 렌더링 폴백" in vis.reason
    assert vis.crop_path is not None
    assert Path(vis.crop_path).is_file()


def test_parse_scan_page_detector_uses_full_page_raster(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    p = _minimal_hwpx(tmp_path / "scan.hwpx")
    pic = _nodes().PictureBlock(
        image=_nodes().ImageRef(uri="BinData/i.jpg", mime_type="image/jpeg"), prov=_prov(0, 0)
    )
    ir = _nodes().HwpDocument(
        sections=[_nodes().Section(section_idx=0)],
        body=[_nodes().ParagraphBlock(text="짧은글", prov=_prov(0, 1)), pic],
    )
    full_page_png = _make_solid_png(360, 480)
    doc: Any = _FakeDoc(ir, image_bytes=_make_fake_jpeg(320, 240), png=full_page_png)
    _install_fake_rhwp(monkeypatch, _FakeRhwpModule(doc))
    detector = _FakeDetector()
    parsed = HwpxDocumentAdapter().parse(
        p,
        options=ParseOptions(extract_crops=False),
        layout_detector=detector,
    )
    page = parsed.pages[0]
    assert page.route.category.value == "scanned_image"
    assert any("레이아웃 탐지(fake-det)" in r for r in page.route.reasons)
    # 대형 JPEG 스캔 영역은 전체 페이지 래스터에서 세분화된 영역으로 교체된다
    assert len(page.visual_regions) == 1
    assert page.visual_regions[0].crop_status == CropStatus.SAVED
    # 탐지기는 임베디드 JPEG(320x240)이 아니라 전체 페이지 PNG(360x480)를 받아야 한다
    assert len(detector.inputs) == 1
    det_input = detector.inputs[0]
    assert det_input.image_bytes == full_page_png
    assert det_input.image_extension == ".png"
    assert det_input.image_width_px == 360
    assert det_input.image_height_px == 480


def test_parse_layout_mismatch_skips_render_with_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    p = _minimal_hwpx(tmp_path / "mismatch.hwpx", page_break=True)
    pic = _nodes().PictureBlock(prov=_prov(0, 1))  # 2쪽, image 없음
    ir = _nodes().HwpDocument(sections=[_nodes().Section(section_idx=0)], body=[pic])
    # 조판 페이지 수(1) < 논리 페이지 수(2) → 2쪽 렌더링 건너뜀
    _install_fake_rhwp(monkeypatch, _FakeRhwpModule(_FakeDoc(ir, page_count=1)))
    renderer = _FakeRenderer(available=True)
    parsed = HwpxDocumentAdapter().parse(
        p, options=ParseOptions(extract_crops=True), page_renderer=renderer
    )
    # 페이지 수 불일치 시 2쪽에 대한 렌더 요청 자체가 발생하지 않아야 한다
    assert all(page != 2 for page, _bbox in renderer.calls)
    assert any("페이지 2" in w and "건너뛰었다" in w for w in parsed.warnings)
    vis = parsed.pages[1].visual_regions[0]
    assert vis.crop_status == CropStatus.SKIPPED


def test_open_rhwp_document_parse_errors_wrapped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    p = _minimal_hwpx(tmp_path / "parse_err.hwpx")
    adapter = HwpxDocumentAdapter()
    _install_fake_rhwp(monkeypatch, _FakeRhwpModule(parse_error=ValueError("손상")))
    with pytest.raises(ParserInputError, match="파싱할 수 없다"):
        adapter.parse(p, options=ParseOptions())
    _install_fake_rhwp(monkeypatch, _FakeRhwpModule(parse_error=ParserInputError("직접 오류")))
    with pytest.raises(ParserInputError, match="직접 오류"):
        adapter.parse(p, options=ParseOptions())


def test_open_rhwp_document_load_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = _minimal_hwpx(tmp_path / "load_err.hwpx")

    def fail_load() -> Any:
        raise ImportError("libfreetype 없음")

    monkeypatch.setattr(hwp_adapter, "load_rhwp", fail_load)
    adapter = HwpxDocumentAdapter()
    with pytest.raises(ParserInputError, match="런타임을 로드할 수 없다"):
        adapter.parse(p, options=ParseOptions())


def test_parse_invalid_page_selection_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    p = _minimal_hwpx(tmp_path / "sel.hwpx")
    _install_fake_rhwp(monkeypatch, _FakeRhwpModule(_FakeDoc(_empty_ir())))
    adapter = HwpxDocumentAdapter()
    with pytest.raises(ParserInputError, match="범위"):
        adapter.parse(p, options=ParseOptions(pages=(99,)))


def test_inspect_returns_plan_without_crops(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    p = _minimal_hwpx(tmp_path / "inspect.hwpx")
    ir = _nodes().HwpDocument(sections=[_nodes().Section(section_idx=0)], body=[_para("진단 본문")])
    _install_fake_rhwp(monkeypatch, _FakeRhwpModule(_FakeDoc(ir)))
    plan = HwpxDocumentAdapter().inspect(
        p, options=ParseOptions(extract_crops=True, crop_dir=tmp_path / "crops")
    )
    assert plan.document.page_count == 1
    assert plan.summary.analyzed_pages == 1
    assert not (tmp_path / "crops").exists()
