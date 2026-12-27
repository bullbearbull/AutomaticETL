"""PPTX OOXML 리더 5차 점검 — 레이아웃에 위치가 없는 바닥글·날짜·쪽번호 상속."""

from __future__ import annotations

import zipfile
from pathlib import Path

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
    ph_attrs: str,
    *,
    xfrm_pt: tuple[float, float, float, float] | None = None,
    font_pt: float | None = None,
    text: str | None = None,
) -> str:
    sp_pr = f"<p:spPr>{_xfrm(*xfrm_pt)}</p:spPr>" if xfrm_pt is not None else "<p:spPr/>"
    lst = (
        f'<a:lstStyle><a:lvl1pPr><a:defRPr sz="{round(font_pt * 100)}"/></a:lvl1pPr></a:lstStyle>'
        if font_pt is not None
        else "<a:lstStyle/>"
    )
    para = f"<a:p><a:r><a:t>{text}</a:t></a:r></a:p>" if text is not None else "<a:p/>"
    return (
        f'<p:sp><p:nvSpPr><p:cNvPr id="2" name="Placeholder"/><p:cNvSpPr/>'
        f"<p:nvPr><p:ph {ph_attrs}/></p:nvPr></p:nvSpPr>"
        f"{sp_pr}<p:txBody><a:bodyPr/>{lst}{para}</p:txBody></p:sp>"
    )


def _write_deck(
    path: Path,
    *,
    master: str,
    layout: str,
    slide: str,
) -> Path:
    """단일 슬라이드와 마스터·레이아웃을 담은 최소 .pptx를 만든다."""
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
        zf.writestr("ppt/slideMasters/slideMaster1.xml", master)
    return path


def _deck_with_bottom_placeholders(path: Path) -> Path:
    """파워포인트 기본 서식처럼 바닥글·쪽번호·날짜를 마스터에만 위치를 적은 덱."""
    # 마스터: 날짜(idx=2) · 바닥글(idx=3) · 쪽번호(idx=4)가 자기 위치와 12pt 글꼴을 가진다.
    master = (
        f'<p:sldMaster xmlns:p="{_NS_P}" xmlns:a="{_NS_A}"><p:cSld><p:spTree>'
        + _placeholder_sp('type="dt" sz="half" idx="2"', xfrm_pt=(30, 500, 170, 20), font_pt=12)
        + _placeholder_sp(
            'type="ftr" sz="quarter" idx="3"', xfrm_pt=(240, 500, 230, 20), font_pt=12
        )
        + _placeholder_sp(
            'type="sldNum" sz="quarter" idx="4"', xfrm_pt=(520, 500, 140, 20), font_pt=12
        )
        + "</p:spTree></p:cSld>"
        '<p:txStyles><p:titleStyle><a:lvl1pPr><a:defRPr sz="4400"/></a:lvl1pPr>'
        '</p:titleStyle><p:bodyStyle><a:lvl1pPr><a:defRPr sz="3200"/></a:lvl1pPr>'
        "</p:bodyStyle></p:txStyles></p:sldMaster>"
    )
    # 레이아웃: 같은 placeholder들이지만 idx가 10·11·12이고 자기 위치는 없다(마스터에서 물려받는다).
    layout = (
        f'<p:sldLayout xmlns:p="{_NS_P}" xmlns:a="{_NS_A}"><p:cSld><p:spTree>'
        + _placeholder_sp('type="dt" sz="half" idx="10"')
        + _placeholder_sp('type="ftr" sz="quarter" idx="11"')
        + _placeholder_sp('type="sldNum" sz="quarter" idx="12"')
        + "</p:spTree></p:cSld></p:sldLayout>"
    )
    # 슬라이드: 파워포인트가 쪽번호를 넣을 때처럼 위치 없이 레이아웃의 idx를 그대로 쓴다.
    slide = (
        f'<p:sld xmlns:p="{_NS_P}" xmlns:a="{_NS_A}"><p:cSld><p:spTree>'
        + _placeholder_sp('type="ftr" sz="quarter" idx="11"', text="사내 대외비")
        + _placeholder_sp('type="sldNum" sz="quarter" idx="12"', text="2")
        + _placeholder_sp('type="dt" sz="half" idx="10"', text="2026-12-26")
        + "</p:spTree></p:cSld></p:sld>"
    )
    return _write_deck(path, master=master, layout=layout, slide=slide)


def test_bottom_placeholders_inherit_master_position_and_font(tmp_path: Path) -> None:
    """idx가 마스터와 다른 바닥글·쪽번호·날짜 placeholder도 마스터의 같은 type 위치·글꼴을 쓴다."""
    deck = _deck_with_bottom_placeholders(tmp_path / "bottom_placeholders.pptx")

    with PptxPackage(deck) as pkg:
        lookup = pkg.resolve_placeholder_lookup("ppt/slides/slide1.xml")
        footer = lookup.resolve("ftr", "11")
        slide_num = lookup.resolve("sldNum", "12")
        date = lookup.resolve("dt", "10")

    assert footer == ((240.0, 500.0, 470.0, 520.0), 12.0)
    assert slide_num == ((520.0, 500.0, 660.0, 520.0), 12.0)
    assert date == ((30.0, 500.0, 200.0, 520.0), 12.0)


def test_slide_bottom_placeholders_get_master_rect_not_the_whole_slide(tmp_path: Path) -> None:
    """위치 없는 슬라이드 바닥글·쪽번호·날짜 도형이 슬라이드 전체가 아니라 마스터 위치를 받는다."""
    deck = _deck_with_bottom_placeholders(tmp_path / "bottom_shapes.pptx")

    with PptxPackage(deck) as pkg:
        slide = extract_slide_data(
            pkg,
            slide_number=1,
            slide_id="256",
            part_path="ppt/slides/slide1.xml",
            width_pt=720.0,
            height_pt=540.0,
        )

    rects = {shape.ph_type: shape.rect_pt for shape in slide.shapes}
    fonts = {shape.ph_type: shape.paragraphs[0].font_size for shape in slide.shapes}
    assert rects == {
        "ftr": (240.0, 500.0, 470.0, 520.0),
        "sldNum": (520.0, 500.0, 660.0, 520.0),
        "dt": (30.0, 500.0, 200.0, 520.0),
    }
    assert fonts == {"ftr": 12.0, "sldNum": 12.0, "dt": 12.0}
