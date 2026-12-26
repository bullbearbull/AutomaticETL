"""구형 MS-PPT 노트 귀속·노트 페이지 머리글/바닥글 회귀 시험."""

from __future__ import annotations

import struct
from pathlib import Path

from autoetl.parser import ParseOptions
from autoetl.parser.legacy.ppt import PptDocumentAdapter
from tests._parser_test_helpers import _make_ole_summary_stream, _write_cfb_v3
from tests.test_parser_legacy import _ppt_rec


def _slide_atom(notes_id_ref: int) -> bytes:
    """SlideAtom(0x03EF): 페이로드 16번째 오프셋에 notesIdRef가 있다."""
    return _ppt_rec(
        2,
        0,
        0x03EF,
        struct.pack("<I8sIIHH", 0, b"\x00" * 8, 0, notes_id_ref, 0, 0),
    )


def _write_ppt_stream(path: Path, doc: bytes, slides: list[bytes]) -> Path:
    """DocumentContainer는 0번, 슬라이드는 뒤이어 놓인 합성 .ppt를 만든다."""
    body = doc + b"".join(slides)
    offsets = [0]
    cursor = len(doc)
    for slide in slides:
        offsets.append(cursor)
        cursor += len(slide)
    pdir_off = len(body)
    pdir = _ppt_rec(
        0,
        0,
        0x1772,
        struct.pack(f"<I{len(offsets)}I", (len(offsets) << 20) | 1, *offsets),
    )
    edit_off = pdir_off + len(pdir)
    edit = _ppt_rec(0, 0, 0x0FF5, struct.pack("<IIIIIII", 257, 0, 0, pdir_off, 1, 0, 0))
    cu_atom = struct.pack("<IIIIHH", 20, 0xE391C05F, edit_off, 4, 0x03F4, 0) + b"user"
    cu = _ppt_rec(0, 0, 0x0FF6, cu_atom)
    return _write_cfb_v3(
        path,
        {
            "PowerPoint Document": body + pdir + edit,
            "Current User": cu,
            "\x05SummaryInformation": _make_ole_summary_stream(title="Notes Deck"),
        },
    )


def _build_cross_id_notes_ppt(path: Path) -> Path:
    """슬라이드 ID(256, 257)와 노트 ID(257, 258)가 번호상 겹치는 합성 .ppt."""
    slides_slwt = _ppt_rec(
        0xF,
        0,
        0x0FF0,
        _ppt_rec(0, 0, 0x03F3, struct.pack("<5I", 2, 0, 0, 256, 0))
        + _ppt_rec(0, 0, 0x0F9F, struct.pack("<I", 1))
        + _ppt_rec(0, 0, 0x0FA0, "Slide one".encode("utf-16le"))
        + _ppt_rec(0, 0, 0x03F3, struct.pack("<5I", 3, 0, 0, 257, 0))
        + _ppt_rec(0, 0, 0x0F9F, struct.pack("<I", 1))
        + _ppt_rec(0, 0, 0x0FA0, "Slide two".encode("utf-16le")),
    )
    notes_slwt = _ppt_rec(
        0xF,
        2,
        0x0FF0,
        _ppt_rec(0, 0, 0x03F3, struct.pack("<5I", 4, 0, 0, 257, 0))
        + _ppt_rec(0, 0, 0x0FA0, "Note for slide one".encode("utf-16le"))
        + _ppt_rec(0, 0, 0x03F3, struct.pack("<5I", 5, 0, 0, 258, 0))
        + _ppt_rec(0, 0, 0x0FA0, "Note for slide two".encode("utf-16le")),
    )
    doc = _ppt_rec(
        0xF,
        0,
        0x03E8,
        _ppt_rec(1, 0, 0x03E9, struct.pack("<ii", 5760, 4320) + b"\x00" * 32)
        + slides_slwt
        + notes_slwt,
    )
    slide1 = _ppt_rec(0xF, 0, 0x03EE, _slide_atom(257))
    slide2 = _ppt_rec(0xF, 0, 0x03EE, _slide_atom(258))
    return _write_ppt_stream(path, doc, [slide1, slide2])


def test_notes_are_matched_by_slide_notes_id_ref(tmp_path: Path) -> None:
    """슬라이드 ID와 노트 ID가 겹쳐도 SlideAtom.notesIdRef가 가리키는 노트만 붙어야 한다."""
    ppt_path = _build_cross_id_notes_ppt(tmp_path / "cross_notes.ppt")
    adapter = PptDocumentAdapter(use_libreoffice=False)
    parsed = adapter.parse(ppt_path, options=ParseOptions(extract_crops=False))

    page1_text = "\n".join(b.text for b in parsed.pages[0].blocks)
    page2_text = "\n".join(b.text for b in parsed.pages[1].blocks)
    assert "[발표자 노트] Note for slide one" in page1_text
    assert "[발표자 노트] Note for slide two" in page2_text
    assert "Note for slide one" not in page2_text


def _build_notes_page_hf_ppt(path: Path) -> Path:
    """슬라이드 머리글/바닥글은 없고 노트 페이지에만 바닥글이 있는 합성 .ppt."""
    notes_hf = _ppt_rec(
        0xF,
        4,
        0x0FD9,
        _ppt_rec(0, 0, 0x0FDA, struct.pack("<HH", 0, 0x20))
        + _ppt_rec(0, 2, 0x0FBA, "Notes Page Footer".encode("utf-16le")),
    )
    slides_slwt = _ppt_rec(
        0xF,
        0,
        0x0FF0,
        _ppt_rec(0, 0, 0x03F3, struct.pack("<5I", 2, 0, 0, 256, 0))
        + _ppt_rec(0, 0, 0x0F9F, struct.pack("<I", 1))
        + _ppt_rec(0, 0, 0x0FA0, "Only slide".encode("utf-16le")),
    )
    doc = _ppt_rec(
        0xF,
        0,
        0x03E8,
        _ppt_rec(1, 0, 0x03E9, struct.pack("<ii", 5760, 4320) + b"\x00" * 32)
        + notes_hf
        + slides_slwt,
    )
    slide = _ppt_rec(0xF, 0, 0x03EE, _slide_atom(0))
    return _write_ppt_stream(path, doc, [slide])


def test_notes_page_header_footer_stays_off_slides(tmp_path: Path) -> None:
    """노트 페이지 전용 HeadersFootersContainer(inst=4)는 슬라이드 바닥글로 새면 안 된다."""
    ppt_path = _build_notes_page_hf_ppt(tmp_path / "notes_hf.ppt")
    adapter = PptDocumentAdapter(use_libreoffice=False)
    parsed = adapter.parse(ppt_path, options=ParseOptions(extract_crops=False))

    page1 = parsed.pages[0]
    assert [b.text for b in page1.header_footer_blocks] == []
    assert "Notes Page Footer" not in "\n".join(b.text for b in page1.blocks)
