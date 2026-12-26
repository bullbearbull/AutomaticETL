"""DOCX 본문 추출의 실제 입력 경계에서 발견한 회귀를 검증한다."""

from __future__ import annotations

import zipfile
from pathlib import Path

from autoetl.parser.docx.elements import RawDocxParagraph, extract_docx_pages
from autoetl.parser.docx.ooxml import DocxPackage

_NS = (
    'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
    'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
    'xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape" '
    'xmlns:v="urn:schemas-microsoft-com:vml"'
)
_ROOT_RELS = (
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" '
    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
    'Target="word/document.xml"/></Relationships>'
)


def _package(
    tmp_path: Path,
    body: str,
    *,
    rels: str = "",
    extra: dict[str, str] | None = None,
    name: str = "round2.docx",
) -> DocxPackage:
    parts = {
        "_rels/.rels": _ROOT_RELS,
        "word/document.xml": f"<w:document {_NS}><w:body>{body}</w:body></w:document>",
        "word/_rels/document.xml.rels": (
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f"{rels}</Relationships>"
        ),
    }
    parts.update(extra or {})
    path = tmp_path / name
    with zipfile.ZipFile(path, "w") as archive:
        for part_name, text in parts.items():
            archive.writestr(part_name, text)
    return DocxPackage(path)


def _paragraph_texts(pkg: DocxPackage) -> list[str]:
    return [
        item.text
        for page in extract_docx_pages(pkg)
        for item in page.items
        if isinstance(item, RawDocxParagraph)
    ]


def test_textbox_unwraps_inserted_and_content_control_paragraphs(tmp_path: Path) -> None:
    body = (
        '<w:p><w:r><w:drawing><wp:inline><wp:extent cx="1000000" cy="800000"/>'
        "<a:graphic><a:graphicData><wps:wsp><wps:txbx><w:txbxContent>"
        "<w:del><w:p><w:r><w:t>지워진 글</w:t></w:r></w:p></w:del>"
        "<w:ins><w:p><w:r><w:t>삽입된 글</w:t></w:r></w:p></w:ins>"
        "<w:sdt><w:sdtContent><w:p><w:r><w:t>콘텐츠 컨트롤</w:t></w:r></w:p>"
        "</w:sdtContent></w:sdt>"
        "</w:txbxContent></wps:txbx></wps:wsp></a:graphicData></a:graphic>"
        "</wp:inline></w:drawing></w:r></w:p>"
        "<w:p><w:r><w:pict><v:shape><v:textbox><w:txbxContent>"
        "<w:del><w:p><w:r><w:t>지워진 VML 글</w:t></w:r></w:p></w:del>"
        "<w:ins><w:p><w:r><w:t>VML 삽입 글</w:t></w:r></w:p></w:ins>"
        "<w:sdt><w:sdtContent><w:p><w:r><w:t>VML 컨트롤</w:t></w:r></w:p>"
        "</w:sdtContent></w:sdt>"
        "</w:txbxContent></v:textbox></v:shape></w:pict></w:r></w:p>"
    )
    assert _paragraph_texts(_package(tmp_path, body)) == [
        "삽입된 글",
        "콘텐츠 컨트롤",
        "VML 삽입 글",
        "VML 컨트롤",
    ]


def test_footnote_keeps_nonbreaking_hyphen(tmp_path: Path) -> None:
    rels = (
        '<Relationship Id="rId2" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footnotes" '
        'Target="footnotes.xml"/>'
    )
    body = '<w:p><w:r><w:t>본문</w:t><w:footnoteReference w:id="1"/></w:r></w:p>'
    footnotes = (
        f'<w:footnotes {_NS}><w:footnote w:id="1"><w:p><w:r>'
        "<w:t>well</w:t><w:noBreakHyphen/><w:t>known</w:t>"
        "</w:r></w:p></w:footnote></w:footnotes>"
    )
    pages = extract_docx_pages(
        _package(tmp_path, body, rels=rels, extra={"word/footnotes.xml": footnotes})
    )
    assert pages[0].footnotes == [("1", "well-known")]
