"""DOCX 표 머리글 토글 회귀 테스트."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from autoetl.parser.docx.elements import RawDocxTableItem, extract_docx_pages
from autoetl.parser.docx.ooxml import DocxPackage

_NS = (
    'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
)
_ROOT_RELS = (
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" '
    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
    'Target="word/document.xml"/></Relationships>'
)


def _package(tmp_path: Path, body: str) -> DocxPackage:
    parts = {
        "_rels/.rels": _ROOT_RELS,
        "word/document.xml": f"<w:document {_NS}><w:body>{body}</w:body></w:document>",
        "word/_rels/document.xml.rels": (
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            "</Relationships>"
        ),
    }
    path = tmp_path / "round10.docx"
    with zipfile.ZipFile(path, "w") as archive:
        for part_name, text in parts.items():
            archive.writestr(part_name, text)
    return DocxPackage(path)


@pytest.mark.parametrize("val", ["0", "false", "off"])
def test_single_row_table_with_disabled_tblheader_has_no_header_cells(
    tmp_path: Path, val: str
) -> None:
    """한 행 표에서 `<w:tblHeader w:val="0"/>` 등이 꺼져 있으면 머리글 셀로 표시하지 않는다."""
    body = (
        "<w:tbl><w:tr>"
        f'<w:trPr><w:tblHeader w:val="{val}"/></w:trPr>'
        "<w:tc><w:p><w:r><w:t>본문칸</w:t></w:r></w:p></w:tc>"
        "</w:tr></w:tbl>"
    )
    pages = extract_docx_pages(_package(tmp_path, body))
    tables = [it for page in pages for it in page.items if isinstance(it, RawDocxTableItem)]
    assert len(tables) == 1
    assert tables[0].table.header_row_count == 0
    assert [cell.is_header for cell in tables[0].table.cells] == [False]
