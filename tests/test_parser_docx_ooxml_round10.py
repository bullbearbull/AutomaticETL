"""DOCX OOXML 리더의 스타일 판정·본문 파트 발견 회귀 테스트.

이름에 우연히 든 글자, 스타일에 적힌 개요 수준, 퍼센트 인코딩된 관계 대상을
코드 안에서 작게 만든 `.docx` 입력으로 검증한다.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from autoetl.parser import ElementKind, ParseOptions, parse_document
from autoetl.parser.docx.ooxml import NS_W, DocxPackage, StyleCatalog

_REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"


def _style(style_id: str, name: str, extra: str = "") -> str:
    return (
        f'<w:style w:type="paragraph" w:styleId="{style_id}">'
        f'<w:name w:val="{name}"/>{extra}</w:style>'
    )


def _catalog(*styles: str) -> StyleCatalog:
    root = ET.fromstring(f'<w:styles xmlns:w="{NS_W}">{"".join(styles)}</w:styles>')
    return StyleCatalog.from_xml(root)


def test_style_names_containing_code_or_list_are_not_code_or_list(tmp_path: Path) -> None:
    """`Barcode`·`Playlist`처럼 글자만 겹친 스타일 이름은 코드·목록으로 보지 않는다."""
    catalog = _catalog(
        _style("BarcodeLabel", "Barcode Label"),
        _style("Playlist", "Playlist"),
        _style("SourceCode", "Source Code"),
        _style("ListParagraph", "List Paragraph"),
    )
    barcode = catalog.resolve("BarcodeLabel")
    assert barcode is not None
    assert not barcode.is_code_style
    playlist = catalog.resolve("Playlist")
    assert playlist is not None
    assert not playlist.is_list_style
    source = catalog.resolve("SourceCode")
    assert source is not None
    assert source.is_code_style
    listing = catalog.resolve("ListParagraph")
    assert listing is not None
    assert listing.is_list_style

    styles = (
        f'<w:styles xmlns:w="{NS_W}">'
        + _style("BarcodeLabel", "Barcode Label")
        + _style("Playlist", "Playlist")
        + "</w:styles>"
    )
    body = (
        '<w:p><w:pPr><w:pStyle w:val="BarcodeLabel"/></w:pPr>'
        "<w:r><w:t>8801234567890</w:t></w:r></w:p>"
        '<w:p><w:pPr><w:pStyle w:val="Playlist"/></w:pPr>'
        "<w:r><w:t>봄 노래 모음</w:t></w:r></w:p>"
    )
    path = tmp_path / "names.docx"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(
            "_rels/.rels",
            f'<Relationships xmlns="{_PKG_REL_NS}">'
            f'<Relationship Id="rId1" Type="{_REL_NS}/officeDocument" '
            'Target="word/document.xml"/></Relationships>',
        )
        zf.writestr(
            "word/document.xml",
            f'<w:document xmlns:w="{NS_W}"><w:body>{body}</w:body></w:document>',
        )
        zf.writestr("word/styles.xml", styles)
    doc = parse_document(path, options=ParseOptions(extract_crops=False))
    blocks = [block for page in doc.pages for block in page.blocks]
    assert [block.kind for block in blocks] == [ElementKind.PARAGRAPH, ElementKind.PARAGRAPH]


def test_style_outline_level_wins_over_heading_name() -> None:
    """스타일에 적힌 개요 수준이 이름에서 짐작한 제목 수준보다 앞선다."""
    catalog = _catalog(
        _style("Heading1", "heading 1", '<w:pPr><w:outlineLvl w:val="2"/></w:pPr>'),
        _style("MyTitle", "제목 1", '<w:pPr><w:outlineLvl w:val="9"/></w:pPr>'),
        _style("PlainHeading", "heading 2"),
    )
    lowered = catalog.resolve("Heading1")
    assert lowered is not None
    assert lowered.heading_level == 3
    body_text = catalog.resolve("MyTitle")
    assert body_text is not None
    assert body_text.heading_level is None
    plain = catalog.resolve("PlainHeading")
    assert plain is not None
    assert plain.heading_level == 2


def test_percent_encoded_main_document_target_is_found(tmp_path: Path) -> None:
    """한글 본문 파트 이름을 퍼센트 인코딩한 관계 대상도 실제 파트로 찾는다."""
    path = tmp_path / "encoded_main.docx"
    body = "<w:p><w:r><w:t>인코딩된 본문</w:t></w:r></w:p>"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(
            "_rels/.rels",
            f'<Relationships xmlns="{_PKG_REL_NS}">'
            f'<Relationship Id="rId1" Type="{_REL_NS}/officeDocument" '
            'Target="word/%EB%AC%B8%EC%84%9C.xml"/></Relationships>',
        )
        zf.writestr(
            "word/문서.xml",
            f'<w:document xmlns:w="{NS_W}"><w:body>{body}</w:body></w:document>',
        )
    with DocxPackage(path) as pkg:
        assert pkg.main_document_part == "word/문서.xml"
    doc = parse_document(path, options=ParseOptions(extract_crops=False))
    texts = [block.text for page in doc.pages for block in page.blocks]
    assert texts == ["인코딩된 본문"]
