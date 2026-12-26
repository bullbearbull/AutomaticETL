"""DOCX 자동 조문 번호가 Markdown에 나타나는지 통합 검증한다."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from autoetl.parser import ParseOptions, parse_document
from autoetl.parser.docx.elements import _format_ordered_list_marker
from autoetl.parser.exporters import render_document_markdown

_NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
_ROOT_RELS = (
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" '
    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
    'Target="word/document.xml"/></Relationships>'
)


def _p(text: str, ilvl: int | None = None, style: str | None = None, outline: bool = False) -> str:
    ppr = ""
    if style or ilvl is not None or outline:
        parts = []
        if style:
            parts.append(f'<w:pStyle w:val="{style}"/>')
        if outline:
            parts.append('<w:outlineLvl w:val="0"/>')
        if ilvl is not None:
            parts.append(f'<w:numPr><w:ilvl w:val="{ilvl}"/><w:numId w:val="7"/></w:numPr>')
        ppr = f"<w:pPr>{''.join(parts)}</w:pPr>"
    return f"<w:p>{ppr}<w:r><w:t>{text}</w:t></w:r></w:p>"


def _make_docx(path: Path, body: str, numbering: str, styles: str = "") -> Path:
    document = f"<w:document {_NS}><w:body>{body}</w:body></w:document>"
    rels = (
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
        'Target="styles.xml"/>'
        '<Relationship Id="rId2" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/numbering" '
        'Target="numbering.xml"/></Relationships>'
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("_rels/.rels", _ROOT_RELS)
        zf.writestr("word/document.xml", document)
        zf.writestr("word/_rels/document.xml.rels", rels)
        zf.writestr("word/styles.xml", f"<w:styles {_NS}>{styles}</w:styles>")
        zf.writestr("word/numbering.xml", f"<w:numbering {_NS}>{numbering}</w:numbering>")
    return path


def _lvl(ilvl: int, fmt: str, text: str, *, start: int = 1, lgl: bool = False) -> str:
    return (
        f'<w:lvl w:ilvl="{ilvl}"><w:start w:val="{start}"/><w:numFmt w:val="{fmt}"/>'
        f'<w:lvlText w:val="{text}"/>{"<w:isLgl/>" if lgl else ""}</w:lvl>'
    )


def _numbering(levels: str) -> str:
    return (
        f'<w:abstractNum w:abstractNumId="0">{levels}</w:abstractNum>'
        '<w:num w:numId="7"><w:abstractNumId w:val="0"/></w:num>'
    )


def test_parse_document_uses_multilevel_templates_and_counts_headings(tmp_path: Path) -> None:
    levels = "".join(
        [
            _lvl(0, "decimal", "제%1조"),
            _lvl(1, "decimal", "%1.%2"),
            _lvl(2, "ganada", "%3)"),
            _lvl(3, "decimalEnclosedCircle", "%4"),
        ]
    )
    styles = (
        '<w:style w:type="paragraph" w:styleId="Normal"><w:name w:val="Normal"/></w:style>'
        '<w:style w:type="paragraph" w:styleId="Article"><w:name w:val="heading 1"/>'
        '<w:basedOn w:val="Normal"/><w:pPr><w:numPr><w:numId w:val="7"/>'
        '<w:ilvl w:val="0"/></w:numPr><w:outlineLvl w:val="0"/></w:pPr></w:style>'
    )
    body = "".join(
        [
            _p("목적", 0),
            _p("하위", 1),
            _p("셋째", 2),
            _p("넷째", 3),
            _p("둘째", 0),
            _p("제목", style="Article"),
            _p("다음", 0),
        ]
    )
    path = _make_docx(tmp_path / "numbering.docx", body, _numbering(levels), styles)
    doc = parse_document(path, options=ParseOptions(extract_crops=False))
    markdown = render_document_markdown(doc)

    assert "제1조 목적" in markdown
    assert "1.1 하위" in markdown
    assert "가) 셋째" in markdown
    assert "① 넷째" in markdown
    assert "제3조 제목" in markdown
    assert "제4조 다음" in markdown


def test_parse_document_is_lgl_uses_digits_for_all_levels(tmp_path: Path) -> None:
    levels = _lvl(0, "lowerLetter", "%1") + _lvl(1, "lowerLetter", "%1.%2", lgl=True)
    body = _p("첫째", 0) + _p("둘째", 1)
    path = _make_docx(tmp_path / "lgl.docx", body, _numbering(levels))
    markdown = render_document_markdown(
        parse_document(path, options=ParseOptions(extract_crops=False))
    )
    assert "1.1 둘째" in markdown


def test_parse_document_is_lgl_can_be_switched_off(tmp_path: Path) -> None:
    levels = _lvl(0, "lowerLetter", "%1") + _lvl(1, "lowerLetter", "%1.%2", lgl=True)
    levels = levels.replace("<w:isLgl/>", '<w:isLgl w:val="0"/>')
    path = _make_docx(tmp_path / "lgl_off.docx", _p("첫째", 0) + _p("둘째", 1), _numbering(levels))
    markdown = render_document_markdown(
        parse_document(path, options=ParseOptions(extract_crops=False))
    )
    assert "a.a 둘째" in markdown


def test_parse_document_empty_template_has_no_marker(tmp_path: Path) -> None:
    path = _make_docx(tmp_path / "empty.docx", _p("글", 0), _numbering(_lvl(0, "decimal", "")))
    markdown = render_document_markdown(
        parse_document(path, options=ParseOptions(extract_crops=False))
    )
    assert "1. 글" not in markdown
    assert "글" in markdown


def test_parse_document_unused_level_uses_start_value(tmp_path: Path) -> None:
    levels = _lvl(0, "decimal", "%1", start=3) + _lvl(1, "decimal", "%1.%2", start=4)
    path = _make_docx(tmp_path / "start.docx", _p("하위", 1), _numbering(levels))
    markdown = render_document_markdown(
        parse_document(path, options=ParseOptions(extract_crops=False))
    )
    assert "3.4 하위" in markdown


def test_parse_document_heading_paragraph_number_counts(tmp_path: Path) -> None:
    path = _make_docx(
        tmp_path / "heading.docx",
        _p("직접", 0, outline=True),
        _numbering(_lvl(0, "decimal", "제%1조")),
    )
    markdown = render_document_markdown(
        parse_document(path, options=ParseOptions(extract_crops=False))
    )
    assert "제1조 직접" in markdown


@pytest.mark.parametrize(
    ("num", "fmt", "expected"),
    [
        (1, "decimalZero", "01."),
        (1, "decimalEnclosedCircle", "①."),
        (21, "decimalEnclosedCircle", "21."),
        (11, "koreanCounting", "십일."),
        (11, "koreanLegal", "열하나."),
        (10, "koreanDigital", "일영."),
        (11, "koreanDigital", "일일."),
        (100, "koreanCounting", "백."),
        (150, "koreanCounting", "백오십."),
        (1234, "koreanCounting", "천이백삼십사."),
        (10000, "koreanCounting", "10000."),
        (27, "lowerLetter", "aa."),
        (28, "lowerLetter", "bb."),
        (53, "upperLetter", "AAA."),
        (10**12, "lowerLetter", "1000000000000."),
        (1, "none", ""),
    ],
)
def test_number_formats(num: int, fmt: str, expected: str) -> None:
    assert _format_ordered_list_marker(num, fmt) == expected
