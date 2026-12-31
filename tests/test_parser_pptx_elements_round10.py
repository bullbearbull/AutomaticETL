"""PPTX 도형 번호·차트 제목·글자 모양 추출을 검증한다."""

from __future__ import annotations

import zipfile
from pathlib import Path

from autoetl.parser.pptx.elements import RawSlideData, extract_slide_data
from autoetl.parser.pptx.ooxml import EMU_PER_PT, PptxPackage

_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
_P = "http://schemas.openxmlformats.org/presentationml/2006/main"
_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_C = "http://schemas.openxmlformats.org/drawingml/2006/chart"
_REL = "http://schemas.openxmlformats.org/package/2006/relationships"


def _emu(pt: float) -> int:
    return round(pt * EMU_PER_PT)


def _write_deck(
    path: Path,
    slide_inner: str,
    *,
    extra_parts: dict[str, str] | None = None,
    slide_rels: str = "",
) -> Path:
    """슬라이드 한 장짜리 PPTX를 테스트 안에서 만든다."""
    slide = (
        f'<p:sld xmlns:a="{_A}" xmlns:p="{_P}" xmlns:r="{_R}" xmlns:c="{_C}">'
        f"<p:cSld><p:spTree>{slide_inner}</p:spTree></p:cSld></p:sld>"
    )
    presentation = (
        f'<p:presentation xmlns:p="{_P}" xmlns:r="{_R}">'
        '<p:sldIdLst><p:sldId id="256" r:id="rId1"/></p:sldIdLst>'
        f'<p:sldSz cx="{_emu(960)}" cy="{_emu(540)}"/></p:presentation>'
    )
    rels = (
        f'<Relationships xmlns="{_REL}">'
        f'<Relationship Id="rId1" Type="{_R}/officeDocument" Target="ppt/presentation.xml"/>'
        "</Relationships>"
    )
    pres_rels = (
        f'<Relationships xmlns="{_REL}">'
        f'<Relationship Id="rId1" Type="{_R}/slide" Target="slides/slide1.xml"/>'
        "</Relationships>"
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("_rels/.rels", rels)
        zf.writestr("ppt/presentation.xml", presentation)
        zf.writestr("ppt/_rels/presentation.xml.rels", pres_rels)
        zf.writestr("ppt/slides/slide1.xml", slide)
        if slide_rels:
            zf.writestr(
                "ppt/slides/_rels/slide1.xml.rels",
                f'<Relationships xmlns="{_REL}">{slide_rels}</Relationships>',
            )
        for part, content in (extra_parts or {}).items():
            zf.writestr(part, content)
    return path


def _extract(path: Path) -> RawSlideData:
    with PptxPackage(path) as pkg:
        return extract_slide_data(
            pkg,
            slide_number=1,
            slide_id="256",
            part_path="ppt/slides/slide1.xml",
            width_pt=960.0,
            height_pt=540.0,
        )


def _text_shape(paragraphs: str, *, lst_style: str = "<a:lstStyle/>") -> str:
    return (
        '<p:sp><p:nvSpPr><p:cNvPr id="2" name="TextBox"/>'
        '<p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>'
        f'<p:spPr><a:xfrm><a:off x="{_emu(40)}" y="{_emu(40)}"/>'
        f'<a:ext cx="{_emu(400)}" cy="{_emu(200)}"/></a:xfrm></p:spPr>'
        f"<p:txBody><a:bodyPr/>{lst_style}{paragraphs}</p:txBody></p:sp>"
    )


def test_deleted_chart_title_is_not_extracted(tmp_path: Path) -> None:
    """지운 차트 제목은 파일에 남아 있어도 제목으로 나오면 안 된다."""
    chart = (
        f'<c:chartSpace xmlns:c="{_C}" xmlns:a="{_A}"><c:chart>'
        "<c:title><c:tx><c:rich><a:bodyPr/><a:lstStyle/>"
        "<a:p><a:r><a:t>지운 제목</a:t></a:r></a:p>"
        "</c:rich></c:tx></c:title>"
        '<c:autoTitleDeleted val="1"/>'
        "<c:plotArea><c:barChart>"
        "<c:ser><c:tx><c:v>실적</c:v></c:tx>"
        '<c:val><c:numRef><c:numCache><c:ptCount val="1"/>'
        '<c:pt idx="0"><c:v>10</c:v></c:pt>'
        "</c:numCache></c:numRef></c:val></c:ser>"
        "</c:barChart></c:plotArea></c:chart></c:chartSpace>"
    )
    frame = (
        '<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="2" name="Chart"/>'
        "<p:cNvGraphicFramePr/><p:nvPr/></p:nvGraphicFramePr>"
        f'<p:xfrm><a:off x="{_emu(40)}" y="{_emu(40)}"/>'
        f'<a:ext cx="{_emu(400)}" cy="{_emu(200)}"/></p:xfrm>'
        '<a:graphic><a:graphicData><c:chart r:id="rIdChart"/></a:graphicData></a:graphic>'
        "</p:graphicFrame>"
    )
    deck = _write_deck(
        tmp_path / "chart.pptx",
        frame,
        extra_parts={"ppt/charts/chart1.xml": chart},
        slide_rels=(
            f'<Relationship Id="rIdChart" Type="{_R}/chart" Target="../charts/chart1.xml"/>'
        ),
    )

    slide = _extract(deck)

    assert len(slide.charts) == 1
    assert slide.charts[0].title is None
    assert slide.charts[0].rows == (("Item 1", "10"),)


def test_list_style_bold_and_italic_are_inherited(tmp_path: Path) -> None:
    """lstStyle 기본 글자 모양은 런에 적히지 않아도 문단에 적용돼야 한다."""
    lst_style = '<a:lstStyle><a:lvl1pPr><a:defRPr b="1" i="1"/></a:lvl1pPr></a:lstStyle>'
    paragraphs = (
        "<a:p><a:r><a:t>굵고 기운 글자</a:t></a:r></a:p>"
        '<a:p><a:pPr><a:defRPr b="0"/></a:pPr>'
        "<a:r><a:t>굵기만 끈 글자</a:t></a:r></a:p>"
    )
    deck = _write_deck(
        tmp_path / "style.pptx",
        _text_shape(paragraphs, lst_style=lst_style),
    )

    slide = _extract(deck)

    paras = slide.shapes[0].paragraphs
    assert [(p.is_bold, p.is_italic) for p in paras] == [(True, True), (False, True)]
