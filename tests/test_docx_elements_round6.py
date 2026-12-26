"""DOCX 본문 추출에서 중첩 표·삭제 행·겹친 필드의 회귀를 검증한다."""

from __future__ import annotations

import zipfile
from pathlib import Path

from autoetl.parser.docx.elements import (
    RawDocxParagraph,
    RawDocxTableItem,
    extract_docx_pages,
)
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
    """본문 조각 하나로 최소 DOCX 패키지를 만든다."""
    parts = {
        "_rels/.rels": _ROOT_RELS,
        "word/document.xml": f"<w:document {_NS}><w:body>{body}</w:body></w:document>",
        "word/_rels/document.xml.rels": (
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            "</Relationships>"
        ),
    }
    path = tmp_path / "round6.docx"
    with zipfile.ZipFile(path, "w") as archive:
        for part_name, text in parts.items():
            archive.writestr(part_name, text)
    return DocxPackage(path)


def _cell(text: str) -> str:
    """글 하나가 든 표 칸을 만든다."""
    return f"<w:tc><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:tc>"


def test_nested_single_row_table_has_no_invented_header(tmp_path: Path) -> None:
    """한 행뿐인 안쪽 표를 펼칠 때 지어낸 열 이름이 끼지 않는다."""
    body = (
        "<w:tbl><w:tr><w:tc>"
        "<w:p><w:r><w:t>바깥글</w:t></w:r></w:p>"
        f"<w:tbl><w:tr>{_cell('안칸')}{_cell('옆칸')}</w:tr></w:tbl>"
        "</w:tc></w:tr></w:tbl>"
    )
    pages = extract_docx_pages(_package(tmp_path, body))
    tables = [it for page in pages for it in page.items if isinstance(it, RawDocxTableItem)]
    assert len(tables) == 1
    assert tables[0].table.rows == [["바깥글 / 안칸 | 옆칸"]]


def test_tracked_deleted_table_row_is_removed(tmp_path: Path) -> None:
    """변경 추적으로 지운 표 행은 빈 행으로 남지 않는다."""
    body = (
        "<w:tbl>"
        f"<w:tr>{_cell('머리칸')}</w:tr>"
        "<w:tr><w:trPr>"
        '<w:del w:id="3" w:author="검토자" w:date="2026-01-02T00:00:00Z"/>'
        "</w:trPr><w:tc><w:p><w:del>"
        "<w:r><w:delText>지운행</w:delText></w:r>"
        "</w:del></w:p></w:tc></w:tr>"
        f"<w:tr>{_cell('남은행')}</w:tr>"
        "</w:tbl>"
    )
    pages = extract_docx_pages(_package(tmp_path, body))
    tables = [it for page in pages for it in page.items if isinstance(it, RawDocxTableItem)]
    assert len(tables) == 1
    assert tables[0].table.headers == ["머리칸"]
    assert tables[0].table.rows == [["남은행"]]


def test_nested_field_without_result_keeps_outer_result(tmp_path: Path) -> None:
    """결과 없는 안쪽 필드가 끝나도 바깥 필드 결과의 뒤쪽이 사라지지 않는다."""
    body = (
        "<w:p>"
        '<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
        "<w:r><w:instrText> IF 1 </w:instrText></w:r>"
        '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
        "<w:r><w:t>앞결과 </w:t></w:r>"
        '<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
        "<w:r><w:instrText> MERGEFIELD 이름 </w:instrText></w:r>"
        '<w:r><w:fldChar w:fldCharType="end"/></w:r>'
        "<w:r><w:t>뒤결과</w:t></w:r>"
        '<w:r><w:fldChar w:fldCharType="end"/></w:r>'
        "<w:r><w:t> 끝</w:t></w:r>"
        "</w:p>"
    )
    pages = extract_docx_pages(_package(tmp_path, body))
    texts = [it.text for page in pages for it in page.items if isinstance(it, RawDocxParagraph)]
    assert texts == ["앞결과 뒤결과 끝"]
