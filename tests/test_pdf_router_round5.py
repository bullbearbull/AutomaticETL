"""PDF 페이지 라우팅 5차 점검 — 머리글·바닥글뿐인 쪽과 본문 블록 영역 ID."""

from __future__ import annotations

from pathlib import Path

from autoetl.parser import ElementKind, PageCategory, ParseOptions, ParseStrategy, parse_document
from tests.test_parser_pdf import _build_pdf_bytes, _PdfPageSpec


def test_page_with_only_running_header_and_footer_is_blank(tmp_path: Path) -> None:
    """본문 없이 반복 머리글·바닥글만 있는 쪽은 빈 페이지로 판정해야 한다."""
    pages: list[_PdfPageSpec] = []
    for number in range(1, 5):
        page = _PdfPageSpec()
        page.add_text("Hanul Annual Report 2026", 60, 32, size=9.0)
        page.add_text(f"Page {number} / 4", 270, 816, size=9.0)
        if number < 4:
            page.add_text(
                "Revenue grew steadily across all core divisions this year.", 60, 130, size=11.0
            )
            page.add_text(
                "All figures were reconciled against the ledger before release.", 60, 146, size=11.0
            )
        pages.append(page)

    path = tmp_path / "running_furniture.pdf"
    path.write_bytes(_build_pdf_bytes(pages))

    doc = parse_document(path, options=ParseOptions(extract_crops=False))
    last = doc.pages[3]

    assert last.header_footer_blocks
    assert last.blocks == []
    assert last.route.category == PageCategory.BLANK
    assert last.route.primary_strategy == ParseStrategy.SKIP_DECORATIVE


def test_text_region_ids_match_block_ids(tmp_path: Path) -> None:
    """라우팅 계획의 본문 영역 ID는 같은 블록의 block_id와 같아야 한다."""
    page = _PdfPageSpec()
    page.add_text("Overview Heading", 60, 90, font="F2", size=16.0)
    page.add_text("SELECT item, SUM(qty) FROM orders GROUP BY item;", 60, 140, font="F3", size=10.0)
    page.add_text("A short paragraph explains the query above.", 60, 180, size=11.0)
    path = tmp_path / "region_ids.pdf"
    path.write_bytes(_build_pdf_bytes([page]))

    doc = parse_document(path, options=ParseOptions(extract_crops=False))
    text_kinds = {ElementKind.HEADING, ElementKind.PARAGRAPH, ElementKind.FORMULA_OR_CODE}
    block_ids = [b.block_id for b in doc.pages[0].blocks if b.kind in text_kinds]
    region_ids = [r.region_id for r in doc.pages[0].route.regions if r.element_kind in text_kinds]

    assert region_ids == block_ids
