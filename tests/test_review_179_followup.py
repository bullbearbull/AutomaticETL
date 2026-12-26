"""#179 병합 전 살펴보기에서 나온, main보다 나빠진 곳의 회귀 시험."""

from __future__ import annotations

import os
import struct
from pathlib import Path

import pytest

from autoetl.core.header_rows import is_full_date
from autoetl.docindex.provisions import find_provision_references, parse_provisions
from autoetl.parser import ParseOptions, exporters, parse_batch
from autoetl.parser.legacy.cfb import CfbFile
from autoetl.parser.legacy.doc import extract_doc_pages
from autoetl.parser.legacy.ppt import PptDocumentAdapter
from autoetl.parser.pdf.geometry import RawPageData
from autoetl.parser.pdf.layout import detect_running_headers_footers
from autoetl.parser.pptx.elements import RawPptxImage
from autoetl.parser.xlsx.elements import _extract_sheet_drawings
from autoetl.parser.xlsx.ooxml import XlsxPackage
from tests._parser_test_helpers import _write_cfb_v3
from tests.test_legacy_doc_round2 import _build_doc_streams
from tests.test_legacy_ppt_round2 import _slide_atom, _write_ppt_stream
from tests.test_parser_batch_resume import _write_mini_docx
from tests.test_parser_legacy import _ppt_rec
from tests.test_pdf_layout_round2 import _page, _span
from tests.test_xlsx_elements_round2 import _NS_R, _NS_REL, _png, _write_zip


@pytest.mark.parametrize("atom", [_slide_atom(0), b""], ids=["no-notes-ref", "no-slide-atom"])
def test_notes_without_a_notes_ref_are_matched_by_slide_id(tmp_path: Path, atom: bytes) -> None:
    slides = _ppt_rec(
        0xF,
        0,
        0x0FF0,
        _ppt_rec(0, 0, 0x03F3, struct.pack("<5I", 2, 0, 0, 256, 0))
        + _ppt_rec(0, 0, 0x0F9F, struct.pack("<I", 1))
        + _ppt_rec(0, 0, 0x0FA0, "Only slide".encode("utf-16le")),
    )
    notes = _ppt_rec(
        0xF,
        2,
        0x0FF0,
        _ppt_rec(0, 0, 0x03F3, struct.pack("<5I", 3, 0, 0, 256, 0))
        + _ppt_rec(0, 0, 0x0FA0, "My note".encode("utf-16le")),
    )
    size = _ppt_rec(1, 0, 0x03E9, struct.pack("<ii", 5760, 4320) + b"\x00" * 32)
    doc = _ppt_rec(0xF, 0, 0x03E8, size + slides + notes)
    path = _write_ppt_stream(tmp_path / "notes.ppt", doc, [_ppt_rec(0xF, 0, 0x03EE, atom)])

    parsed = PptDocumentAdapter(use_libreoffice=False).parse(
        path, options=ParseOptions(extract_crops=False)
    )

    assert "[발표자 노트] My note" in "\n".join(b.text for b in parsed.pages[0].blocks)


def test_story_tables_outside_the_subdocument_are_not_trusted(tmp_path: Path) -> None:
    streams = _build_doc_streams(
        "본문\r",
        hdd="머리글 예시\r\r",
        atn="\x05주석 내용\r\r",
        plcf_hdd=(100, 100, 100, 100, 100, 100, 100, 108, 110),
        plcf_and_txt=(100, 108, 999),
    )
    path = _write_cfb_v3(tmp_path / "stale_cps.doc", streams)

    with CfbFile(path) as cfb:
        pages, _summary = extract_doc_pages(cfb)

    assert pages[0].headers == ["머리글 예시"]
    assert [c.text.lstrip("\x05") for c in pages[-1].comments] == ["주석 내용"]


def test_lines_seen_only_in_one_half_are_not_alternating_headers() -> None:
    pages: list[RawPageData] = []
    for number in range(1, 7):
        spans = [_span(f"Body line on page {number}.", 60.0, 200.0, 260.0)]
        if number <= 4:
            title = "Table 1 results" if number <= 2 else "Figure 2 flow"
            spans.append(_span(title, 60.0, 34.0, 190.0))
        pages.append(_page(number, spans))

    hf_map, has_header, _has_footer = detect_running_headers_footers(pages)

    assert has_header is False
    assert not any(hf_map[page.page] for page in pages)


def test_fallback_picture_is_read_when_the_choice_has_nothing_readable(tmp_path: Path) -> None:
    sheet_rels = (
        f'<Relationships xmlns="{_NS_REL}"><Relationship Id="rId1" '
        f'Type="{_NS_R}/drawing" Target="../drawings/drawing1.xml"/></Relationships>'
    )
    drawing = (
        '<xdr:wsDr xmlns:xdr="http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing" '
        f'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="{_NS_R}" '
        'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006">'
        '<mc:AlternateContent><mc:Choice Requires="a14"><xdr:sp/></mc:Choice><mc:Fallback>'
        '<xdr:pic><xdr:nvPicPr><xdr:cNvPr id="2" name="대체 그림"/></xdr:nvPicPr>'
        '<xdr:blipFill><a:blip r:embed="rIdFallback"/></xdr:blipFill></xdr:pic>'
        "</mc:Fallback></mc:AlternateContent></xdr:wsDr>"
    )
    drawing_rels = (
        f'<Relationships xmlns="{_NS_REL}"><Relationship Id="rIdFallback" '
        f'Type="{_NS_R}/image" Target="../media/fallback.png"/></Relationships>'
    )
    path = _write_zip(
        tmp_path / "fallback.xlsx",
        {
            "xl/worksheets/_rels/sheet1.xml.rels": sheet_rels,
            "xl/drawings/drawing1.xml": drawing,
            "xl/drawings/_rels/drawing1.xml.rels": drawing_rels,
            "xl/media/fallback.png": _png(),
        },
    )

    with XlsxPackage(path) as package:
        items = _extract_sheet_drawings(package, "xl/worksheets/sheet1.xml", [0])

    assert [i.name for i in items if isinstance(i, RawPptxImage)] == ["대체 그림"]


@pytest.mark.parametrize(
    "word", ["전항이", "전항으로", "전항만", "전항조차", "전항이라고", "전항 후단에"]
)
def test_previous_paragraph_is_found_before_more_particles(word: str) -> None:
    provisions = parse_provisions(["제1조(목적)", "① 첫째 항이다.", f"② {word} 정한 기준"])

    assert [ref.target_label for ref in find_provision_references(provisions)] == ["제1조제1항"]


@pytest.mark.skipif(os.name == "nt", reason="링크를 만들 권한이 없을 수 있다")
def test_atomic_write_follows_a_symlink(tmp_path: Path) -> None:
    target = tmp_path / "real.json"
    target.write_text("old", encoding="utf-8")
    link = tmp_path / "parsed.json"
    link.symlink_to(target)

    exporters._atomic_write_text(link, "new")

    assert link.is_symlink()
    assert target.read_text(encoding="utf-8") == "new"


def test_atomic_write_leaves_a_read_only_file(tmp_path: Path) -> None:
    path = tmp_path / "parsed.json"
    path.write_text("old", encoding="utf-8")
    path.chmod(0o444)
    try:
        if os.access(path, os.W_OK):
            pytest.skip("관리자 권한에서는 읽기 전용이 쓰기를 막지 않는다")
        with pytest.raises(PermissionError):
            exporters._atomic_write_text(path, "new")
        assert path.read_text(encoding="utf-8") == "old"
    finally:
        path.chmod(0o644)


def test_one_bundle_that_cannot_be_unmarked_does_not_stop_the_batch(tmp_path: Path) -> None:
    in_dir = tmp_path / "in"
    out_dir = tmp_path / "out"
    _write_mini_docx(in_dir / "a.docx", "A")
    _write_mini_docx(in_dir / "b.docx", "B")
    # 표시 자리에 폴더가 있어 지울 수 없는 번들
    (out_dir / "documents" / "a__docx" / ".bundle_complete.json").mkdir(parents=True)

    report = parse_batch(in_dir, out_dir)

    assert [item.status for item in report.items] == ["failed", "ok"]


@pytest.mark.parametrize("text", ["2026-13-45", "2026-02-30", "2026-00-10", "2026-01-00"])
def test_a_day_that_is_not_on_the_calendar_is_not_a_date(text: str) -> None:
    assert not is_full_date(text)
    assert is_full_date("2026-02-28")
