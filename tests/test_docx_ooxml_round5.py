"""DOCX OOXML 저수준 리더(`autoetl.parser.docx.ooxml`)의 실제 파일 증상 회귀 테스트.

내부 관계 링크의 퍼센트 인코딩, 고정폭 글꼴로 코드를 나타낸 문단, 목록 수준 덮어쓰기를
코드 안에서 작게 만든 `.docx` 입력으로 검증한다. 외부 프로그램은 쓰지 않는다.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from autoetl.parser import ElementKind, ParseOptions, parse_document
from autoetl.parser.docx.ooxml import NS_W, DocxPackage, NumberingCatalog, StyleCatalog
from autoetl.parser.exporters import render_document_markdown
from autoetl.parser.image_io import encode_png

_REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_NS = (
    f'xmlns:w="{NS_W}" '
    f'xmlns:r="{_REL_NS}" '
    'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
    'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"'
)
_PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
_ROOT_RELS = (
    f'<Relationships xmlns="{_PKG_REL_NS}">'
    f'<Relationship Id="rId1" Type="{_REL_NS}/officeDocument" Target="word/document.xml"/>'
    "</Relationships>"
)
_REL_HEAD = f'<Relationships xmlns="{_PKG_REL_NS}">'
_IMAGE_REL = f'<Relationship Id="rIdImg" Type="{_REL_NS}/image" Target="{{0}}"/>'
_NUMBERING_REL = f'<Relationship Id="rIdN" Type="{_REL_NS}/numbering" Target="numbering.xml"/>'


def _make_docx(
    path: Path,
    *,
    body: str = "",
    rels: str = "",
    numbering: str = "",
    parts: dict[str, str | bytes] | None = None,
) -> Path:
    """본문 조각과 선택 파트만으로 `.docx` 패키지를 만든다."""
    document = f"<w:document {_NS}><w:body>{body}</w:body></w:document>"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("_rels/.rels", _ROOT_RELS)
        zf.writestr("word/document.xml", document)
        zf.writestr("word/_rels/document.xml.rels", f"{_REL_HEAD}{rels}</Relationships>")
        if numbering:
            zf.writestr(
                "word/numbering.xml",
                f'<w:numbering xmlns:w="{NS_W}">{numbering}</w:numbering>',
            )
        for name, payload in (parts or {}).items():
            zf.writestr(name, payload)
    return path


def _picture_png() -> bytes:
    return encode_png(bytes((30, 100, 200)) * (60 * 40), 60, 40)


def _picture_paragraph() -> str:
    return (
        "<w:p><w:r><w:drawing><wp:inline>"
        '<wp:extent cx="1143000" cy="762000"/>'
        '<wp:docPr id="7" name="매출 차트"/>'
        "<a:graphic><a:graphicData "
        'uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
        '<pic:pic><pic:blipFill><a:blip r:embed="rIdImg"/></pic:blipFill></pic:pic>'
        "</a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>"
    )


def test_percent_encoded_media_target_resolves_to_real_part(tmp_path: Path) -> None:
    """공백·한글 파일 이름을 퍼센트 인코딩한 내부 관계 링크도 실제 파트로 해석한다."""
    media = _picture_png()
    docx = _make_docx(
        tmp_path / "encoded_media.docx",
        body=_picture_paragraph(),
        rels=_IMAGE_REL.format("media/%EB%A7%A4%EC%B6%9C%20%EC%B0%A8%ED%8A%B8.png"),
        parts={"word/media/매출 차트.png": media},
    )
    with DocxPackage(docx) as pkg:
        rel = pkg.read_rels("word/document.xml")["rIdImg"]
        assert rel.target == "word/media/매출 차트.png"
        assert pkg.read_bytes(rel.target) == media

    doc = parse_document(docx, options=ParseOptions(extract_crops=False))
    assert len(doc.visual_regions) == 1


def test_part_name_with_literal_percent_is_kept(tmp_path: Path) -> None:
    """이름에 `%`가 그대로 들어간 파트가 실제로 있으면 해독하지 않는다."""
    literal = b"\x89PNG\r\n\x1a\nliteral-part"
    other = b"\x89PNG\r\n\x1a\ndecoded-part"
    docx = _make_docx(
        tmp_path / "literal_percent.docx",
        rels=_IMAGE_REL.format("media/image%20chart.png"),
        parts={
            "word/media/image%20chart.png": literal,
            "word/media/image chart.png": other,
        },
    )
    with DocxPackage(docx) as pkg:
        rel = pkg.read_rels("word/document.xml")["rIdImg"]
        assert rel.target == "word/media/image%20chart.png"
        assert pkg.read_bytes(rel.target) == literal


def test_libreoffice_monospace_fonts_are_treated_as_code(tmp_path: Path) -> None:
    """리브레오피스가 문서에 남기는 기본 고정폭 글꼴도 코드로 본다."""

    def mono_style(style_id: str, family: str) -> str:
        return (
            f'<w:style w:type="paragraph" w:styleId="{style_id}">'
            f'<w:name w:val="Custom {style_id}"/>'
            f'<w:rPr><w:rFonts w:ascii="{family}" w:hAnsi="{family}"/></w:rPr>'
            "</w:style>"
        )

    root = ET.fromstring(
        f'<w:styles xmlns:w="{NS_W}">'
        + mono_style("FixedOne", "Liberation Mono")
        + mono_style("FixedTwo", "DejaVu Sans Mono")
        + mono_style("FixedThree", "Noto Sans Mono")
        + mono_style("Prose", "Liberation Serif")
        + "</w:styles>"
    )
    catalog = StyleCatalog.from_xml(root)
    for style_id in ("FixedOne", "FixedTwo", "FixedThree"):
        resolved = catalog.resolve(style_id)
        assert resolved is not None
        assert resolved.is_code_style, style_id
    prose = catalog.resolve("Prose")
    assert prose is not None
    assert not prose.is_code_style

    body = (
        "<w:p><w:r><w:rPr>"
        '<w:rFonts w:ascii="Liberation Mono" w:hAnsi="Liberation Mono"/>'
        "</w:rPr><w:t>select sum(amt) from ledger;</w:t></w:r></w:p>"
    )
    docx = _make_docx(tmp_path / "mono_runs.docx", body=body)
    doc = parse_document(docx, options=ParseOptions(extract_crops=False))
    blocks = [block for page in doc.pages for block in page.blocks]
    assert [b.kind for b in blocks] == [ElementKind.FORMULA_OR_CODE]


def _lvl(ilvl: int, num_fmt: str, text: str, start: int = 1) -> str:
    return (
        f'<w:lvl w:ilvl="{ilvl}"><w:start w:val="{start}"/>'
        f'<w:numFmt w:val="{num_fmt}"/><w:lvlText w:val="{text}"/></w:lvl>'
    )


def test_numbering_level_override_targets_the_declared_level(tmp_path: Path) -> None:
    """`w:lvlOverride`가 가리킨 수준에 덮어쓰기를 적용하고 다른 수준은 그대로 둔다."""
    levels = _lvl(0, "decimal", "%1.") + _lvl(1, "decimal", "%2.") + _lvl(2, "decimal", "%3.")
    numbering = (
        f'<w:abstractNum w:abstractNumId="0">{levels}</w:abstractNum>'
        '<w:num w:numId="7"><w:abstractNumId w:val="0"/>'
        '<w:lvlOverride w:ilvl="2"><w:lvl><w:start w:val="9"/>'
        '<w:numFmt w:val="upperRoman"/><w:lvlText w:val="%3)"/></w:lvl>'
        "</w:lvlOverride></w:num>"
    )
    catalog = NumberingCatalog.from_xml(
        ET.fromstring(f'<w:numbering xmlns:w="{NS_W}">{numbering}</w:numbering>')
    )
    overridden = catalog.resolve("7", 2)
    assert overridden is not None
    assert (overridden.num_fmt, overridden.start, overridden.lvl_text) == ("upperRoman", 9, "%3)")
    base = catalog.resolve("7", 0)
    assert base is not None
    assert (base.num_fmt, base.start, base.lvl_text) == ("decimal", 1, "%1.")

    def item(text: str, ilvl: int) -> str:
        return (
            f'<w:p><w:pPr><w:numPr><w:ilvl w:val="{ilvl}"/>'
            f'<w:numId w:val="7"/></w:numPr></w:pPr>'
            f"<w:r><w:t>{text}</w:t></w:r></w:p>"
        )

    docx = _make_docx(
        tmp_path / "lvl_override.docx",
        body=item("첫째", 0) + item("셋째", 2),
        rels=_NUMBERING_REL,
        numbering=numbering,
    )
    markdown = render_document_markdown(
        parse_document(docx, options=ParseOptions(extract_crops=False))
    )
    assert "1. 첫째" in markdown
    assert "IX) 셋째" in markdown
