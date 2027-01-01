"""PPTX 어댑터 8차 회귀 테스트 — 탐지기 실패·크롭 상태·페이지 선택 오류."""

from __future__ import annotations

import zipfile
from pathlib import Path
from typing import Any

import pytest

from autoetl.parser.adapters import ParseOptions, ParserInputError
from autoetl.parser.contracts import CropStatus
from autoetl.parser.image_io import EncodedImage, encode_png
from autoetl.parser.pptx.adapter import PptxDocumentAdapter

_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
_P = "http://schemas.openxmlformats.org/presentationml/2006/main"
_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_REL = "http://schemas.openxmlformats.org/package/2006/relationships"


def _emu(pt: float) -> int:
    return round(pt * 12700)


def _title(text: str) -> str:
    return (
        '<p:sp><p:nvSpPr><p:cNvPr id="2" name="제목"/><p:cNvSpPr/>'
        '<p:nvPr><p:ph type="title"/></p:nvPr></p:nvSpPr>'
        f'<p:spPr><a:xfrm><a:off x="{_emu(50)}" y="{_emu(20)}"/>'
        f'<a:ext cx="{_emu(800)}" cy="{_emu(50)}"/></a:xfrm></p:spPr>'
        f"<p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:t>{text}</a:t></a:r></a:p>"
        "</p:txBody></p:sp>"
    )


def _pic(rid: str, *, full: bool = False) -> str:
    x, y, w, h = (0, 0, 960, 540) if full else (50, 120, 400, 300)
    return (
        '<p:pic><p:nvPicPr><p:cNvPr id="3" name="사진"/><p:cNvPicPr/><p:nvPr/></p:nvPicPr>'
        f'<p:blipFill><a:blip r:embed="{rid}"/><a:stretch><a:fillRect/></a:stretch></p:blipFill>'
        f'<p:spPr><a:xfrm><a:off x="{_emu(x)}" y="{_emu(y)}"/>'
        f'<a:ext cx="{_emu(w)}" cy="{_emu(h)}"/></a:xfrm></p:spPr></p:pic>'
    )


def _deck(path: Path, inner: str, media_name: str, media: bytes) -> Path:
    """제목과 그림 하나가 있는 작은 덱을 만든다."""
    pres = (
        f'<p:presentation xmlns:p="{_P}" xmlns:r="{_R}">'
        '<p:sldIdLst><p:sldId id="256" r:id="rId1"/></p:sldIdLst>'
        f'<p:sldSz cx="{_emu(960)}" cy="{_emu(540)}"/></p:presentation>'
    )
    rels = (
        f'<Relationships xmlns="{_REL}"><Relationship Id="rId1" '
        f'Type="{_R}/officeDocument" Target="ppt/presentation.xml"/></Relationships>'
    )
    pres_rels = (
        f'<Relationships xmlns="{_REL}"><Relationship Id="rId1" Type="{_R}/slide" '
        'Target="slides/slide1.xml"/></Relationships>'
    )
    slide_rels = (
        f'<Relationships xmlns="{_REL}"><Relationship Id="rId10" Type="{_R}/image" '
        f'Target="../media/{media_name}"/></Relationships>'
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("_rels/.rels", rels)
        zf.writestr("ppt/presentation.xml", pres)
        zf.writestr("ppt/_rels/presentation.xml.rels", pres_rels)
        zf.writestr(
            "ppt/slides/slide1.xml",
            f'<p:sld xmlns:a="{_A}" xmlns:p="{_P}" xmlns:r="{_R}">'
            f"<p:cSld><p:spTree>{inner}</p:spTree></p:cSld></p:sld>",
        )
        zf.writestr("ppt/slides/_rels/slide1.xml.rels", slide_rels)
        zf.writestr(f"ppt/media/{media_name}", media)
    return path


def _png() -> bytes:
    return encode_png(bytes([200, 30, 30]) * 100 * 50, 100, 50, channels=3)


class _BadDetector:
    """항상 예외를 던지는 레이아웃 탐지기다."""

    name = "bad-detector"
    available = True

    def detect(self, request: Any) -> list[Any]:
        raise RuntimeError("탐지 실패")


class _Renderer:
    """고정 PNG를 돌려주는 렌더러다."""

    name = "fake-renderer"
    available = True

    def render_region(self, *args: Any, **kwargs: Any) -> EncodedImage:
        return EncodedImage(data=_png(), extension=".png", width=100, height=50)


def test_layout_detector_failure_does_not_kill_parse(tmp_path: Path) -> None:
    """탐지기가 죽어도 스캔 슬라이드 글과 영역은 그대로 남아야 한다."""
    deck = _deck(tmp_path / "scan.pptx", _pic("rId10", full=True), "scan.png", _png())
    doc = PptxDocumentAdapter().parse(
        deck,
        options=ParseOptions(extract_crops=False),
        layout_detector=_BadDetector(),
    )
    assert len(doc.pages) == 1
    assert len(doc.visual_regions) == 1


def test_rendered_crop_without_dir_is_not_saved(tmp_path: Path) -> None:
    """저장할 폴더가 없으면 렌더링한 크롭을 저장했다고 표시하면 안 된다."""
    deck = _deck(
        tmp_path / "emf.pptx",
        _title("도식 제목") + _pic("rId10"),
        "image1.emf",
        b"\x01\x00\x00\x00fake",
    )
    doc = PptxDocumentAdapter().parse(
        deck,
        options=ParseOptions(extract_crops=True, crop_dir=None),
        page_renderer=_Renderer(),
    )
    assert doc.visual_regions[0].crop_path is None
    assert doc.visual_regions[0].crop_status == CropStatus.SKIPPED


def test_bad_page_selection_message_hides_given_values(tmp_path: Path) -> None:
    """범위를 벗어난 슬라이드 번호를 오류 메시지에 되풀이하면 안 된다."""
    deck = _deck(tmp_path / "pages.pptx", _title("첫째"), "image1.png", _png())
    with pytest.raises(ParserInputError) as excinfo:
        PptxDocumentAdapter().parse(deck, options=ParseOptions(pages=(987654,)))
    assert "987654" not in str(excinfo.value)
