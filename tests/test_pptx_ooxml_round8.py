"""PPTX OOXML·라우터 8차 점검 — 관계 경로, placeholder 상속, 그림 전용 슬라이드."""

from __future__ import annotations

import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from autoetl.parser.contracts import PageCategory
from autoetl.parser.pptx.elements import RawPptxImage, RawSlideData
from autoetl.parser.pptx.ooxml import (
    EMU_PER_PT,
    PlaceholderLookup,
    PptxPackage,
    _collect_placeholders_from_xml,
)
from autoetl.parser.pptx.router import analyze_slide

_NS_P = "http://schemas.openxmlformats.org/presentationml/2006/main"
_NS_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
_NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_NS_REL = "http://schemas.openxmlformats.org/package/2006/relationships"

_REL_OFFICE_DOCUMENT = f"{_NS_R}/officeDocument"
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
    ph_attrs: str,
    *,
    xfrm_pt: tuple[float, float, float, float] | None = None,
) -> str:
    """위치를 적거나 생략한 placeholder 도형 하나를 만든다."""
    sp_pr = f"<p:spPr>{_xfrm(*xfrm_pt)}</p:spPr>" if xfrm_pt is not None else "<p:spPr/>"
    return (
        f'<p:sp><p:nvSpPr><p:cNvPr id="{shape_id}" name="자리표시자{shape_id}"/>'
        f"<p:cNvSpPr/><p:nvPr><p:ph {ph_attrs}/></p:nvPr></p:nvSpPr>"
        f"{sp_pr}<p:txBody><a:bodyPr/><a:lstStyle/><a:p/></p:txBody></p:sp>"
    )


def _presentation_xml() -> str:
    return (
        f'<p:presentation xmlns:p="{_NS_P}" xmlns:r="{_NS_R}">'
        '<p:sldIdLst><p:sldId id="256" r:id="rIdSlide1"/></p:sldIdLst>'
        f'<p:sldSz cx="{_emu(960)}" cy="{_emu(540)}"/></p:presentation>'
    )


def test_presentation_part_outside_ppt_folder_is_found_via_package_rels(
    tmp_path: Path,
) -> None:
    """프레젠테이션 파트가 ppt 폴더 밖에 있어도 패키지 관계로 찾아 읽어야 한다."""
    deck = tmp_path / "다른경로.pptx"
    slide = f'<p:sld xmlns:p="{_NS_P}" xmlns:a="{_NS_A}"><p:cSld><p:spTree/></p:cSld></p:sld>'
    with zipfile.ZipFile(deck, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "_rels/.rels",
            _rels_xml([("rIdPres1", _REL_OFFICE_DOCUMENT, "발표자료/본문.xml")]),
        )
        zf.writestr("발표자료/본문.xml", _presentation_xml())
        zf.writestr(
            "발표자료/_rels/본문.xml.rels",
            _rels_xml([("rIdSlide1", _REL_SLIDE, "장표/첫장.xml")]),
        )
        zf.writestr("발표자료/장표/첫장.xml", slide)

    with PptxPackage(deck) as pkg:
        _metadata, slide_w, slide_h, slides, _sections = pkg.read_presentation_structure()

    assert (slide_w, slide_h) == (960.0, 540.0)
    assert [item.part_path for item in slides] == ["발표자료/장표/첫장.xml"]


def test_layout_placeholders_inherit_master_title_and_body_areas(tmp_path: Path) -> None:
    """위치 없는 가운데 제목·콘텐츠·그림 placeholder는 마스터 제목·본문 자리를 물려받는다."""
    master = (
        f'<p:sldMaster xmlns:p="{_NS_P}" xmlns:a="{_NS_A}"><p:cSld><p:spTree>'
        + _placeholder_sp(2, 'type="title"', xfrm_pt=(40, 20, 880, 80))
        + _placeholder_sp(3, 'type="body" idx="1"', xfrm_pt=(40, 120, 880, 380))
        + "</p:spTree></p:cSld>"
        "<p:txStyles>"
        '<p:titleStyle><a:lvl1pPr><a:defRPr sz="4400"/></a:lvl1pPr></p:titleStyle>'
        '<p:bodyStyle><a:lvl1pPr><a:defRPr sz="2800"/></a:lvl1pPr></p:bodyStyle>'
        "</p:txStyles></p:sldMaster>"
    )
    layout = (
        f'<p:sldLayout xmlns:p="{_NS_P}" xmlns:a="{_NS_A}"><p:cSld><p:spTree>'
        + _placeholder_sp(2, 'type="ctrTitle"')
        + _placeholder_sp(3, 'type="obj" idx="2"')
        + _placeholder_sp(4, 'type="pic" idx="5"')
        + "</p:spTree></p:cSld></p:sldLayout>"
    )
    slide = f'<p:sld xmlns:p="{_NS_P}" xmlns:a="{_NS_A}"><p:cSld><p:spTree/></p:cSld></p:sld>'
    deck = tmp_path / "상속.pptx"
    with zipfile.ZipFile(deck, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("ppt/presentation.xml", _presentation_xml())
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

    with PptxPackage(deck) as pkg:
        lookup = pkg.resolve_placeholder_lookup("ppt/slides/slide1.xml")

    assert lookup.resolve("ctrTitle", None) == ((40.0, 20.0, 920.0, 100.0), 44.0)
    assert lookup.resolve("obj", "2") == ((40.0, 120.0, 920.0, 500.0), 28.0)
    assert lookup.resolve("pic", "5") == ((40.0, 120.0, 920.0, 500.0), 28.0)


@pytest.mark.parametrize(
    "rect",
    [(460.0, 250.0, 500.0, 290.0), (30.0, 260.0, 930.0, 280.0), (470.0, 0.0, 490.0, 540.0)],
)
def test_picture_only_slide_is_not_blank_when_picture_is_small_or_narrow(
    rect: tuple[float, float, float, float],
) -> None:
    """작거나 길고 좁은 그림 하나만 있는 슬라이드는 빈 슬라이드로 버리면 안 된다."""
    image = RawPptxImage(
        shape_id="7",
        name="안내 그림",
        alt_text="",
        media_part="ppt/media/image7.png",
        extension=".png",
        rect_pt=rect,
        raw_bytes=b"made-up",
        pixel_width=400,
        pixel_height=400,
    )
    slide = RawSlideData(
        slide_number=1,
        slide_id="256",
        part_path="ppt/slides/slide1.xml",
        width_pt=960,
        height_pt=540,
        images=[image],
    )

    result = analyze_slide(slide, deck_body_font_size=14.0, repeating_logos=set())

    assert result.route.category != PageCategory.BLANK
    assert len(result.visuals) == 1
    assert result.visual_images[result.visuals[0].region_id] is image


def test_master_area_is_inherited_whatever_the_order_of_layout_placeholders() -> None:
    """앞선 레이아웃 placeholder의 자리를 마스터 자리로 잘못 물려받지 않는다."""
    master = ET.fromstring(
        f'<p:sldMaster xmlns:p="{_NS_P}" xmlns:a="{_NS_A}"><p:cSld><p:spTree>'
        + _placeholder_sp(3, 'type="body" idx="1"', xfrm_pt=(40, 120, 880, 380))
        + "</p:spTree></p:cSld></p:sldMaster>"
    )
    layout = ET.fromstring(
        f'<p:sldLayout xmlns:p="{_NS_P}" xmlns:a="{_NS_A}"><p:cSld><p:spTree>'
        + _placeholder_sp(3, 'type="body" idx="1"', xfrm_pt=(40, 120, 400, 380))
        + _placeholder_sp(4, 'type="pic" idx="5"')
        + "</p:spTree></p:cSld></p:sldLayout>"
    )
    lookup = PlaceholderLookup()
    _collect_placeholders_from_xml(master, lookup, overwrite=False)
    _collect_placeholders_from_xml(layout, lookup, overwrite=True)

    assert lookup.resolve("pic", "5")[0] == (40.0, 120.0, 920.0, 500.0)


def test_a_repeating_logo_alone_still_leaves_the_slide_blank() -> None:
    image = RawPptxImage(
        shape_id="7",
        name="로고",
        alt_text="",
        media_part="ppt/media/image7.png",
        extension=".png",
        rect_pt=(400.0, 250.0, 500.0, 300.0),
        raw_bytes=b"made-up",
        pixel_width=400,
        pixel_height=200,
    )
    slide = RawSlideData(
        slide_number=1,
        slide_id="256",
        part_path="ppt/slides/slide1.xml",
        width_pt=960,
        height_pt=540,
        images=[image],
    )

    result = analyze_slide(slide, deck_body_font_size=14.0, repeating_logos={image.media_part})

    assert result.route.category == PageCategory.BLANK
    assert result.visuals == []
