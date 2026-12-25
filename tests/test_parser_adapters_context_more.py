"""PPTX/DOCX 어댑터의 시각 영역 문맥 경계 회귀 테스트."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from autoetl.parser import ParseOptions, parse_document
from autoetl.parser.image_io import encode_png
from autoetl.parser.pptx import adapter as pptx_adapter
from autoetl.parser.pptx.elements import RawSlideData
from autoetl.parser.pptx.router import find_repeating_pptx_logos

_EMU_PER_PT = 12_700


def _xfrm(x: float, y: float, width: float, height: float) -> str:
    return (
        f'<a:xfrm><a:off x="{round(x * _EMU_PER_PT)}" '
        f'y="{round(y * _EMU_PER_PT)}"/>'
        f'<a:ext cx="{round(width * _EMU_PER_PT)}" '
        f'cy="{round(height * _EMU_PER_PT)}"/></a:xfrm>'
    )


def _slide_xml(number: int) -> str:
    return f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"
       xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"
       xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">
  <p:cSld><p:spTree>
    <p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>
    <p:grpSpPr/>
    <p:pic>
      <p:nvPicPr><p:cNvPr id="2" name="Corner logo"/><p:cNvPicPr/><p:nvPr/></p:nvPicPr>
      <p:blipFill><a:blip r:embed="rId1"/><a:stretch><a:fillRect/></a:stretch></p:blipFill>
      <p:spPr>{_xfrm(850, 15, 80, 35)}</p:spPr>
    </p:pic>
    <p:sp>
      <p:nvSpPr><p:cNvPr id="3" name="Title"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>
      <p:spPr>{_xfrm(60, 120, 840, 80)}</p:spPr>
      <p:txBody><a:bodyPr/><a:lstStyle/>
        <a:p><a:r><a:rPr sz="2800" b="1"/><a:t>슬라이드 {number} 제목</a:t></a:r></a:p>
      </p:txBody>
    </p:sp>
  </p:spTree></p:cSld>
</p:sld>"""


def _build_deck_with_repeated_logo(path: Path) -> Path:
    logo = encode_png(bytes((10, 40, 120)) * (48 * 24), 48, 24, channels=3)
    content_types = """<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Default Extension="png" ContentType="image/png"/>
  <Override PartName="/ppt/presentation.xml"
    ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>
  <Override PartName="/ppt/slides/slide1.xml"
    ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>
  <Override PartName="/ppt/slides/slide2.xml"
    ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>
  <Override PartName="/ppt/slides/slide3.xml"
    ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>
</Types>"""
    root_rels = """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1"
    Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"
    Target="ppt/presentation.xml"/>
</Relationships>"""
    presentation = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<p:presentation xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"
                xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"
                xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">
  <p:sldIdLst>
    <p:sldId id="256" r:id="rId1"/>
    <p:sldId id="257" r:id="rId2"/>
    <p:sldId id="258" r:id="rId3"/>
  </p:sldIdLst>
  <p:sldSz cx="12192000" cy="6858000" type="screen16x9"/>
</p:presentation>"""
    presentation_rels = """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1"
    Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide"
    Target="slides/slide1.xml"/>
  <Relationship Id="rId2"
    Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide"
    Target="slides/slide2.xml"/>
  <Relationship Id="rId3"
    Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide"
    Target="slides/slide3.xml"/>
</Relationships>"""
    slide_rels = """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1"
    Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image"
    Target="../media/logo.png"/>
</Relationships>"""

    with zipfile.ZipFile(path, "w") as package:
        package.writestr("[Content_Types].xml", content_types)
        package.writestr("_rels/.rels", root_rels)
        package.writestr("ppt/presentation.xml", presentation)
        package.writestr("ppt/_rels/presentation.xml.rels", presentation_rels)
        package.writestr("ppt/media/logo.png", logo)
        for number in range(1, 4):
            package.writestr(f"ppt/slides/slide{number}.xml", _slide_xml(number))
            package.writestr(f"ppt/slides/_rels/slide{number}.xml.rels", slide_rels)
    return path


def test_selected_pptx_slide_keeps_deck_wide_logo_filtering(tmp_path: Path) -> None:
    """한 슬라이드만 골라도 전체 발표자료에서 반복 확인한 로고는 그림으로 남지 않아야 한다."""
    deck = _build_deck_with_repeated_logo(tmp_path / "logo_deck.pptx")

    document = parse_document(deck, options=ParseOptions(pages=(2,), extract_crops=False))

    assert [page.page for page in document.pages] == [2]
    assert document.pages[0].visual_regions == []


def test_unselected_slides_do_not_keep_picture_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """고르지 않은 슬라이드는 반복 판정에만 쓰므로 그림 바이트를 들고 있지 않는다."""
    deck = _build_deck_with_repeated_logo(tmp_path / "logo_deck.pptx")
    seen: list[RawSlideData] = []

    def _capture(slides: list[RawSlideData]) -> set[str]:
        seen.extend(slides)
        return find_repeating_pptx_logos(slides)

    monkeypatch.setattr(pptx_adapter, "find_repeating_pptx_logos", _capture)
    parse_document(deck, options=ParseOptions(pages=(2,), extract_crops=False))

    kept = {s.slide_number for s in seen for image in s.images if image.raw_bytes is not None}
    assert kept == {2}
