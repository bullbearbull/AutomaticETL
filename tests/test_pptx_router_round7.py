"""PPTX 슬라이드 라우팅 회귀 테스트(지어낸 슬라이드 자료)."""

from __future__ import annotations

from typing import Any

from autoetl.parser.contracts import PageCategory, ParseStrategy
from autoetl.parser.pptx.elements import RawPptxImage, RawSlideData
from autoetl.parser.pptx.router import AnalyzedSlide, analyze_slide


def _slide(**kwargs: Any) -> RawSlideData:
    """960x540 슬라이드 한 장을 만든다."""
    return RawSlideData(
        slide_number=1,
        slide_id="256",
        part_path="ppt/slides/slide1.xml",
        width_pt=960,
        height_pt=540,
        **kwargs,
    )


def _image(
    shape_id: str,
    rect: tuple[float, float, float, float],
    extension: str = ".png",
) -> RawPptxImage:
    """지정한 자리와 형식을 가진 삽입 이미지를 만든다."""
    return RawPptxImage(
        shape_id=shape_id,
        name=f"그림{shape_id}",
        alt_text="",
        media_part=f"ppt/media/image{shape_id}{extension}",
        extension=extension,
        rect_pt=rect,
        raw_bytes=b"made-up",
        pixel_width=800,
        pixel_height=600,
    )


def _analyze(slide: RawSlideData) -> AnalyzedSlide:
    """기본 설정으로 슬라이드를 분석한다."""
    return analyze_slide(slide, deck_body_font_size=14.0, repeating_logos=set())


def test_notes_only_slide_is_not_blank() -> None:
    """발표자 노트만 있는 슬라이드는 빈 슬라이드로 건너뛰면 안 된다."""
    result = _analyze(_slide(speaker_notes="다음 분기 계획을 설명한다"))

    assert result.route.category != PageCategory.BLANK
    assert result.route.primary_strategy != ParseStrategy.SKIP_DECORATIVE
    assert any("다음 분기 계획" in block.text for block in result.blocks)


def test_full_slide_emf_is_not_sent_to_raster_ocr() -> None:
    """슬라이드 전체를 덮은 EMF 그림은 래스터 OCR이 아니라 VLM으로 보내야 한다."""
    result = _analyze(_slide(images=[_image("1", (0, 0, 960, 540), ".emf")]))

    assert len(result.visuals) == 1
    assert result.visuals[0].recommended_strategy == ParseStrategy.VLM_FULL_PAGE
    assert result.route.primary_strategy == ParseStrategy.VLM_FULL_PAGE


def test_full_slide_tiff_scan_keeps_raster_ocr() -> None:
    """슬라이드 전체를 덮은 TIFF 스캔은 지금처럼 OCR로 읽는다."""
    result = _analyze(_slide(images=[_image("1", (0, 0, 960, 540), ".tiff")]))

    assert result.route.primary_strategy == ParseStrategy.EMBEDDED_IMAGE_OCR
