"""PPTX OOXML 리더 7차 점검 — 레이아웃 콘텐츠 placeholder가 마스터의 다른 글꼴을 물려받던 문제."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from autoetl.parser.pptx.elements import extract_slide_data
from autoetl.parser.pptx.ooxml import EMU_PER_PT, PptxPackage

_NS_P = "http://schemas.openxmlformats.org/presentationml/2006/main"
_NS_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
_NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_NS_REL = "http://schemas.openxmlformats.org/package/2006/relationships"

_REL_SLIDE = f"{_NS_R}/slide"
_REL_LAYOUT = f"{_NS_R}/slideLayout"
_REL_MASTER = f"{_NS_R}/slideMaster"


def _emu(pt: float) -> int:
    return round(pt * EMU_PER_PT)


def _rels_xml(entries: list[tuple[str, str, str]]) -> str:
    items = "".join(
        f'<Relationship Id="{rid}" Type="{rtype}" Target="{target}"/>'
        for rid, rtype, target in entries
    )
    return f'<Relationships xmlns="{_NS_REL}">{items}</Relationships>'


def _xfrm(x: float, y: float, w: float, h: float) -> str:
    return (
        f'<a:xfrm><a:off x="{_emu(x)}" y="{_emu(y)}"/>'
        f'<a:ext cx="{_emu(w)}" cy="{_emu(h)}"/></a:xfrm>'
    )


def _placeholder_sp(
    shape_id: int,
    name: str,
    ph_attrs: str,
    *,
    xfrm_pt: tuple[float, float, float, float] | None,
    font_pt: float | None = None,
    text: str = "",
) -> str:
    """플레이스홀더 도형 하나. `font_pt`가 없으면 lstStyle에 글자 크기를 적지 않는다."""
    sp_pr = f"<p:spPr>{_xfrm(*xfrm_pt)}</p:spPr>" if xfrm_pt is not None else "<p:spPr/>"
    if font_pt is None:
        lst = "<a:lstStyle/>"
    else:
        lst = (
            f'<a:lstStyle><a:lvl1pPr><a:defRPr sz="{round(font_pt * 100)}"/>'
            "</a:lvl1pPr></a:lstStyle>"
        )
    para = f"<a:p><a:r><a:t>{text}</a:t></a:r></a:p>" if text else "<a:p/>"
    return (
        f'<p:sp><p:nvSpPr><p:cNvPr id="{shape_id}" name="{name}"/><p:cNvSpPr/>'
        f"<p:nvPr><p:ph {ph_attrs}/></p:nvPr></p:nvSpPr>"
        f"{sp_pr}<p:txBody><a:bodyPr/>{lst}{para}</p:txBody></p:sp>"
    )


def _master_xml() -> str:
    """마스터에는 body(idx=1)와 날짜·바닥글·쪽번호(idx=2·3·4, 12pt) placeholder가 있다."""
    return (
        f'<p:sldMaster xmlns:p="{_NS_P}" xmlns:a="{_NS_A}">'
        "<p:cSld><p:spTree>"
        + _placeholder_sp(2, "Title", 'type="title"', xfrm_pt=(40, 20, 640, 80))
        + _placeholder_sp(3, "Body", 'type="body" idx="1"', xfrm_pt=(40, 120, 680, 460))
        + _placeholder_sp(4, "Date", 'type="dt" idx="2"', xfrm_pt=(40, 490, 160, 20), font_pt=12)
        + _placeholder_sp(
            5, "Footer", 'type="ftr" idx="3"', xfrm_pt=(240, 490, 240, 20), font_pt=12
        )
        + _placeholder_sp(
            6, "SlideNo", 'type="sldNum" idx="4"', xfrm_pt=(600, 490, 80, 20), font_pt=12
        )
        + "</p:spTree></p:cSld>"
        "<p:txStyles>"
        '<p:titleStyle><a:lvl1pPr><a:defRPr sz="4400"/></a:lvl1pPr></p:titleStyle>'
        '<p:bodyStyle><a:lvl1pPr><a:defRPr sz="3200"/></a:lvl1pPr></p:bodyStyle>'
        "</p:txStyles></p:sldMaster>"
    )


def _write_deck(path: Path, *, layout_phs: str, slide_phs: str) -> Path:
    """단일 슬라이드와 레이아웃·마스터를 담은 최소 .pptx를 만든다."""
    layout = (
        f'<p:sldLayout xmlns:p="{_NS_P}" xmlns:a="{_NS_A}">'
        f"<p:cSld><p:spTree>{layout_phs}</p:spTree></p:cSld></p:sldLayout>"
    )
    slide = (
        f'<p:sld xmlns:p="{_NS_P}" xmlns:a="{_NS_A}">'
        f"<p:cSld><p:spTree>{slide_phs}</p:spTree></p:cSld></p:sld>"
    )
    presentation = (
        f'<p:presentation xmlns:p="{_NS_P}" xmlns:r="{_NS_R}">'
        '<p:sldIdLst><p:sldId id="256" r:id="rIdSlide1"/></p:sldIdLst>'
        f'<p:sldSz cx="{_emu(720)}" cy="{_emu(540)}"/></p:presentation>'
    )
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("ppt/presentation.xml", presentation)
        zf.writestr(
            "ppt/_rels/presentation.xml.rels",
            _rels_xml([("rIdSlide1", _REL_SLIDE, "slides/slide1.xml")]),
        )
        zf.writestr("ppt/slides/slide1.xml", slide)
        zf.writestr(
            "ppt/slides/_rels/slide1.xml.rels",
            _rels_xml([("rIdLayout1", _REL_LAYOUT, "../slideLayouts/slideLayout1.xml")]),
        )
        zf.writestr("ppt/slideLayouts/slideLayout1.xml", layout)
        zf.writestr(
            "ppt/slideLayouts/_rels/slideLayout1.xml.rels",
            _rels_xml([("rIdMaster1", _REL_MASTER, "../slideMasters/slideMaster1.xml")]),
        )
        zf.writestr("ppt/slideMasters/slideMaster1.xml", _master_xml())
    return path


@pytest.mark.parametrize("content_idx", ["2", "4"])
def test_second_content_placeholder_ignores_master_date_or_slide_number_font(
    tmp_path: Path, content_idx: str
) -> None:
    """콘텐츠 placeholder idx가 마스터 날짜(2)·쪽번호(4) idx와 겹쳐도 12pt를 물려받지 않는다."""
    layout_phs = (
        _placeholder_sp(2, "Layout Title", 'type="title"', xfrm_pt=(40, 20, 640, 80))
        + _placeholder_sp(3, "Left Content", 'idx="1"', xfrm_pt=(40, 120, 300, 330))
        + _placeholder_sp(4, "Right Content", f'idx="{content_idx}"', xfrm_pt=(380, 120, 300, 330))
    )
    slide_phs = (
        _placeholder_sp(2, "Slide Title", 'type="title"', xfrm_pt=None, text="두 단 제목")
        + _placeholder_sp(3, "Left Text", 'idx="1"', xfrm_pt=None, text="왼쪽 본문")
        + _placeholder_sp(4, "Right Text", f'idx="{content_idx}"', xfrm_pt=None, text="오른쪽 본문")
    )
    deck = _write_deck(
        tmp_path / f"two_content_idx{content_idx}.pptx",
        layout_phs=layout_phs,
        slide_phs=slide_phs,
    )

    with PptxPackage(deck) as pkg:
        lookup = pkg.resolve_placeholder_lookup("ppt/slides/slide1.xml")
        rect, font = lookup.resolve(None, content_idx)
        slide_data = extract_slide_data(
            pkg,
            slide_number=1,
            slide_id="256",
            part_path="ppt/slides/slide1.xml",
            width_pt=720.0,
            height_pt=540.0,
        )

    # 위치는 레이아웃의 같은 idx placeholder에서 오고, 글자 크기는 마스터 body 기본값(32pt)이다.
    assert rect == (380.0, 120.0, 680.0, 450.0)
    assert font == 32.0
    by_name = {shape.name: shape for shape in slide_data.shapes}
    assert by_name["Left Text"].paragraphs[0].font_size == 32.0
    assert by_name["Right Text"].paragraphs[0].font_size == 32.0
    assert by_name["Right Text"].rect_pt == (380.0, 120.0, 680.0, 450.0)
