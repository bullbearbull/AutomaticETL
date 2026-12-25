"""PPTX 자동 번호 목록이 Markdown에 한 번만 나타나는지 검증한다."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from autoetl.parser import ParseOptions, parse_document
from autoetl.parser.exporters import render_document_markdown
from autoetl.parser.pptx.elements import _format_auto_number

_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
_P = "http://schemas.openxmlformats.org/presentationml/2006/main"
_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def _p(
    text: str,
    *,
    level: int = 0,
    auto: str | None = None,
    start: int | None = None,
    bullet: bool = False,
) -> str:
    ppr = ""
    if auto or bullet or level:
        attrs = f' lvl="{level}"' if level else ""
        inner = ""
        if auto:
            start_attr = f' startAt="{start}"' if start is not None else ""
            inner = f'<a:buAutoNum type="{auto}"{start_attr}/>'
        elif bullet:
            inner = '<a:buChar char="•"/>'
        ppr = f"<a:pPr{attrs}>{inner}</a:pPr>"
    run = f"<a:r><a:t>{text}</a:t></a:r>" if text else ""
    return f"<a:p>{ppr}{run}</a:p>"


def _shape(shape_id: int, paragraphs: list[str]) -> str:
    return (
        f'<p:sp><p:nvSpPr><p:cNvPr id="{shape_id}" name="Shape {shape_id}"/>'
        '<p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>'
        '<p:spPr><a:xfrm><a:off x="914400" y="914400"/>'
        '<a:ext cx="7315200" cy="4114800"/></a:xfrm></p:spPr>'
        f"<p:txBody><a:bodyPr/><a:lstStyle/>{''.join(paragraphs)}</p:txBody></p:sp>"
    )


def _make_pptx(path: Path, shapes: list[str]) -> Path:
    slide = (
        f'<p:sld xmlns:a="{_A}" xmlns:p="{_P}" xmlns:r="{_R}">'
        "<p:cSld><p:spTree>"
        '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
        f"<p:grpSpPr/>{''.join(shapes)}</p:spTree></p:cSld></p:sld>"
    )
    presentation = (
        f'<p:presentation xmlns:a="{_A}" xmlns:p="{_P}" xmlns:r="{_R}">'
        '<p:sldMasterIdLst><p:sldMasterId id="1" r:id="rId1"/></p:sldMasterIdLst>'
        '<p:sldIdLst><p:sldId id="256" r:id="rId1"/></p:sldIdLst>'
        '<p:sldSz cx="9144000" cy="5143500"/></p:presentation>'
    )
    root_rels = (
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="ppt/presentation.xml"/></Relationships>'
    )
    pres_rels = (
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" '
        'Target="slides/slide1.xml"/></Relationships>'
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("ppt/presentation.xml", presentation)
        zf.writestr("ppt/_rels/presentation.xml.rels", pres_rels)
        zf.writestr("ppt/slides/slide1.xml", slide)
    return path


def test_parse_document_keeps_auto_numbers_once_and_resets_lists(tmp_path: Path) -> None:
    paragraphs = [
        _p("첫째", auto="arabicPeriod", start=3),
        _p("깊게", level=1, auto="arabicParenR"),
        _p("둘째", auto="arabicPeriod", start=3),
        _p("", auto="arabicPeriod", start=3),
        _p("일반"),
        _p("셋째", auto="arabicPeriod", start=3),
        _p("다섯", auto="arabicParenBoth", start=5),
        _p("불릿", bullet=True),
    ]
    path = _make_pptx(tmp_path / "numbers.pptx", [_shape(2, paragraphs)])
    markdown = render_document_markdown(
        parse_document(path, options=ParseOptions(extract_crops=False))
    )

    assert "3. 첫째" in markdown
    assert "1) 깊게" in markdown
    assert "4. 둘째" in markdown
    assert "3. 셋째" in markdown
    assert "(5) 다섯" in markdown
    assert "- 불릿" in markdown
    assert "3. 3." not in markdown
    assert "- 3." not in markdown


def test_each_text_box_starts_its_own_list(tmp_path: Path) -> None:
    shapes = [
        _shape(2, [_p("가", auto="arabicPeriod"), _p("나", auto="arabicPeriod")]),
        _shape(3, [_p("다", auto="arabicPeriod")]),
    ]
    path = _make_pptx(tmp_path / "boxes.pptx", shapes)
    markdown = render_document_markdown(
        parse_document(path, options=ParseOptions(extract_crops=False))
    )
    assert "1. 가" in markdown
    assert "2. 나" in markdown
    assert "1. 다" in markdown


@pytest.mark.parametrize(
    ("number_type", "expected"),
    [
        ("arabicPeriod", "2."),
        ("arabicParenR", "2)"),
        ("arabicParenBoth", "(2)"),
        ("arabicPlain", "2"),
        ("alphaLcPeriod", "b."),
        ("alphaUcParenR", "B)"),
        ("romanLcPeriod", "ii."),
        ("romanUcParenBoth", "(II)"),
        ("circleNumDbPlain", "②"),
        ("circleNumWdWhitePlain", "②"),
        ("unknown", "2."),
    ],
)
def test_auto_number_formats(number_type: str, expected: str) -> None:
    assert _format_auto_number(2, number_type) == expected


def test_a_huge_start_number_does_not_grow_the_roman_marker() -> None:
    assert len(_format_auto_number(10**12, "romanLcPeriod")) < 20


def test_circle_number_after_twenty_is_plain_digits() -> None:
    assert _format_auto_number(20, "circleNumDbPlain") == "⑳"
    assert _format_auto_number(21, "circleNumDbPlain") == "21"


def test_text_box_list_style_numbers_its_paragraphs(tmp_path: Path) -> None:
    """글상자 `lstStyle`의 자동 번호를 따르되, 문단에 직접 적힌 글머리가 먼저다."""
    list_style = (
        '<a:lstStyle><a:lvl1pPr><a:buAutoNum type="arabicPeriod" startAt="4"/></a:lvl1pPr>'
        '<a:lvl2pPr><a:buChar char="•"/></a:lvl2pPr></a:lstStyle>'
    )
    no_bullet = "<a:p><a:pPr><a:buNone/></a:pPr><a:r><a:t>설명</a:t></a:r></a:p>"
    own_number = _p("다", auto="alphaLcParenR")
    shape = _shape(2, [_p("가"), _p("나"), no_bullet, own_number])
    path = _make_pptx(tmp_path / "list-style.pptx", [shape.replace("<a:lstStyle/>", list_style)])

    markdown = render_document_markdown(
        parse_document(path, options=ParseOptions(extract_crops=False))
    )

    assert "4. 가" in markdown
    assert "5. 나" in markdown
    assert "6. " not in markdown
    assert "a) 다" in markdown
