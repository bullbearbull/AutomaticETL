"""PPTX 어댑터의 비전·페이지 선택·크롭 실패 처리를 검증한다."""

from __future__ import annotations

import zipfile
from pathlib import Path
from typing import Any

import pytest

from autoetl.parser.adapters import ParseOptions, ParserInputError, VisionResult
from autoetl.parser.contracts import CropStatus, VisionStatus
from autoetl.parser.image_io import encode_png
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


def _pic(rid: str) -> str:
    return (
        '<p:pic><p:nvPicPr><p:cNvPr id="3" name="사진"/><p:cNvPicPr/><p:nvPr/></p:nvPicPr>'
        f'<p:blipFill><a:blip r:embed="{rid}"/><a:stretch><a:fillRect/></a:stretch></p:blipFill>'
        f'<p:spPr><a:xfrm><a:off x="{_emu(50)}" y="{_emu(120)}"/>'
        f'<a:ext cx="{_emu(400)}" cy="{_emu(300)}"/></a:xfrm></p:spPr></p:pic>'
    )


def _deck(path: Path, slides: list[str], media: list[tuple[str, bytes]] | None = None) -> Path:
    """제목·그림만 있는 작은 덱을 만든다."""
    media = media or []
    sld_ids = "".join(f'<p:sldId id="{256 + i}" r:id="rId{i + 1}"/>' for i in range(len(slides)))
    pres = (
        f'<p:presentation xmlns:p="{_P}" xmlns:r="{_R}"><p:sldIdLst>{sld_ids}</p:sldIdLst>'
        f'<p:sldSz cx="{_emu(960)}" cy="{_emu(540)}"/></p:presentation>'
    )
    rels = (
        f'<Relationships xmlns="{_REL}"><Relationship Id="rId1" '
        f'Type="{_R}/officeDocument" Target="ppt/presentation.xml"/></Relationships>'
    )
    pres_rels = (
        f'<Relationships xmlns="{_REL}">'
        + "".join(
            f'<Relationship Id="rId{i + 1}" Type="{_R}/slide" Target="slides/slide{i + 1}.xml"/>'
            for i in range(len(slides))
        )
        + "</Relationships>"
    )
    slide_rels = (
        f'<Relationships xmlns="{_REL}">'
        + "".join(
            f'<Relationship Id="rId{10 + i}" Type="{_R}/image" Target="../media/{name}"/>'
            for i, (name, _data) in enumerate(media)
        )
        + "</Relationships>"
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("_rels/.rels", rels)
        zf.writestr("ppt/presentation.xml", pres)
        zf.writestr("ppt/_rels/presentation.xml.rels", pres_rels)
        for i, inner in enumerate(slides):
            zf.writestr(
                f"ppt/slides/slide{i + 1}.xml",
                f'<p:sld xmlns:a="{_A}" xmlns:p="{_P}" xmlns:r="{_R}">'
                f"<p:cSld><p:spTree>{inner}</p:spTree></p:cSld></p:sld>",
            )
            if media:
                zf.writestr(f"ppt/slides/_rels/slide{i + 1}.xml.rels", slide_rels)
        for name, data in media:
            zf.writestr(f"ppt/media/{name}", data)
    return path


def _png() -> bytes:
    return encode_png(bytes([200, 30, 30]) * 100 * 50, 100, 50, channels=3)


class _Vision:
    """받은 그림이 있을 때만 글을 돌려주는 비전 어댑터다."""

    name = "fake-vision"

    def __init__(self) -> None:
        self.seen_image = False

    def parse_region(self, request: Any) -> VisionResult:
        self.seen_image = bool(request.image_bytes)
        if not request.image_bytes:
            return VisionResult(
                adapter_name=self.name, succeeded=False, error="missing_image_bytes"
            )
        return VisionResult(adapter_name=self.name, succeeded=True, text="사진 속 글")


class _BadRenderer:
    """항상 예외를 던지는 렌더러다."""

    name = "bad-renderer"
    available = True

    def render_region(self, *args: Any, **kwargs: Any) -> None:
        raise RuntimeError("렌더 실패")


def test_vision_gets_image_even_when_crops_are_off(tmp_path: Path) -> None:
    """크롭 저장을 꺼도 비전 어댑터에는 그림이 가야 한다."""
    deck = _deck(
        tmp_path / "vision.pptx",
        [_title("사진 제목") + _pic("rId10")],
        [("image1.png", _png())],
    )
    vision = _Vision()
    doc = PptxDocumentAdapter().parse(
        deck,
        options=ParseOptions(extract_crops=False, crop_dir=tmp_path / "crops"),
        vision_adapter=vision,
    )
    assert vision.seen_image
    assert doc.visual_regions[0].vision_status == VisionStatus.COMPLETED
    assert doc.visual_regions[0].crop_path is None
    assert not (tmp_path / "crops").exists()
    assert "사진 속 글" in [b.text for b in doc.pages[0].blocks]


@pytest.mark.parametrize("pages", [(), (1.5,), ("1",), (True,)])
def test_bad_page_selection_is_input_error(tmp_path: Path, pages: tuple[Any, ...]) -> None:
    """빈 선택이나 정수가 아닌 슬라이드 번호는 입력 오류로 거절한다."""
    deck = _deck(tmp_path / "pages.pptx", [_title("첫째"), _title("둘째")])
    with pytest.raises(ParserInputError):
        PptxDocumentAdapter().parse(deck, options=ParseOptions(pages=pages))


def test_renderer_failure_does_not_kill_parse(tmp_path: Path) -> None:
    """렌더러가 죽어도 글은 남고 크롭만 실패로 표시한다."""
    deck = _deck(
        tmp_path / "emf.pptx",
        [_title("도식 제목") + _pic("rId10")],
        [("image1.emf", b"\x01\x00\x00\x00fake")],
    )
    doc = PptxDocumentAdapter().parse(deck, options=ParseOptions(), page_renderer=_BadRenderer())
    # 렌더링 대신 내장 미리보기가 남아 크롭은 그쪽으로 표시된다.
    assert doc.visual_regions[0].crop_status == CropStatus.EMBEDDED_EXTRACTED
    assert "도식 제목" in [b.text for b in doc.pages[0].blocks]


def test_crop_save_failure_does_not_kill_parse(tmp_path: Path) -> None:
    """크롭을 저장할 수 없어도 글은 남고 크롭만 실패로 표시한다."""
    deck = _deck(
        tmp_path / "save.pptx",
        [_title("사진 제목") + _pic("rId10")],
        [("image1.png", _png())],
    )
    blocker = tmp_path / "blocker"
    blocker.write_text("파일이다", encoding="utf-8")
    doc = PptxDocumentAdapter().parse(deck, options=ParseOptions(crop_dir=blocker))
    assert doc.visual_regions[0].crop_status == CropStatus.FAILED
    assert doc.visual_regions[0].crop_path is None
    assert "사진 제목" in [b.text for b in doc.pages[0].blocks]
