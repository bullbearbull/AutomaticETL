"""PPTX 도형의 회전 좌표와 중첩 그룹 변환을 검증한다."""

from __future__ import annotations

import zipfile
from pathlib import Path

from autoetl.parser.pptx.elements import extract_slide_data
from autoetl.parser.pptx.ooxml import EMU_PER_PT, PptxPackage

_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
_P = "http://schemas.openxmlformats.org/presentationml/2006/main"
_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_REL = "http://schemas.openxmlformats.org/package/2006/relationships"


def _emu(pt: float) -> int:
    return round(pt * EMU_PER_PT)


def _group(group_id: int, children: str, *, xfrm: str) -> str:
    return (
        f'<p:grpSp><p:nvGrpSpPr><p:cNvPr id="{group_id}" name="Group {group_id}"/>'
        f"<p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr>{xfrm}</p:grpSpPr>"
        f"{children}</p:grpSp>"
    )


def _write_rotated_nested_deck(path: Path) -> Path:
    shape = (
        '<p:sp><p:nvSpPr><p:cNvPr id="4" name="Rotated shape"/><p:cNvSpPr txBox="1"/>'
        "<p:nvPr/></p:nvSpPr>"
        '<p:spPr><a:xfrm rot="5400000"><a:off x="127000" y="254000"/>'
        '<a:ext cx="508000" cy="254000"/></a:xfrm></p:spPr>'
        "<p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:t>회전 도형</a:t></a:r></a:p>"
        "</p:txBody></p:sp>"
    )
    inner = _group(
        3,
        shape,
        xfrm=(
            '<a:xfrm><a:off x="254000" y="381000"/><a:ext cx="1270000" cy="1270000"/>'
            '<a:chOff x="0" y="0"/><a:chExt cx="2540000" cy="1270000"/></a:xfrm>'
        ),
    )
    outer = _group(
        2,
        inner,
        xfrm=(
            '<a:xfrm><a:off x="1270000" y="1270000"/><a:ext cx="2540000" cy="2540000"/>'
            '<a:chOff x="0" y="0"/><a:chExt cx="2540000" cy="2540000"/></a:xfrm>'
        ),
    )
    slide = (
        f'<p:sld xmlns:a="{_A}" xmlns:p="{_P}" xmlns:r="{_R}">'
        f"<p:cSld><p:spTree>{outer}</p:spTree></p:cSld></p:sld>"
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
    return path


def test_rotated_shape_inside_nested_groups_uses_rotated_bounds(tmp_path: Path) -> None:
    deck = _write_rotated_nested_deck(tmp_path / "rotated_nested.pptx")
    with PptxPackage(deck) as pkg:
        slide = extract_slide_data(
            pkg,
            slide_number=1,
            slide_id="256",
            part_path="ppt/slides/slide1.xml",
            width_pt=960.0,
            height_pt=540.0,
        )

    assert len(slide.shapes) == 1
    assert slide.shapes[0].rect_pt == (130.0, 140.0, 140.0, 180.0)
