"""PDF 시각 영역 탐지의 추가 회귀 테스트."""

from __future__ import annotations

from autoetl.parser.contracts import ElementKind, ParseStrategy
from autoetl.parser.pdf.geometry import RawImagePlacement, RawPageData
from autoetl.parser.pdf.visuals import (
    analyze_text_quality,
    detect_page_visuals,
    find_repeating_logo_signatures,
    non_decorative_image_coverage,
)


def _image(key: str, data: bytes, *, x1: float = 60.0, bottom: float = 60.0) -> RawImagePlacement:
    return RawImagePlacement(
        image_key=key,
        x0=0.0,
        top=0.0,
        x1=x1,
        bottom=bottom,
        pixel_width=60,
        pixel_height=60,
        decoded_data=data,
    )


def test_repeated_position_with_changing_image_content_is_not_a_logo() -> None:
    pages = [
        RawPageData(
            page=index,
            width=595.0,
            height=842.0,
            rotation=0,
            images=[_image(f"p{index}_chart", f"chart-{index}".encode())],
        )
        for index in range(1, 4)
    ]

    logo_keys = find_repeating_logo_signatures(pages)
    quality = analyze_text_quality(pages[0])

    assert logo_keys == set()
    assert (
        non_decorative_image_coverage(pages[0], text_quality=quality, repeating_logo_keys=logo_keys)
        > 0.0
    )


def test_full_page_scan_with_multiple_tiles_uses_full_page_vision() -> None:
    page = RawPageData(
        page=1,
        width=595.0,
        height=842.0,
        rotation=0,
        images=[
            RawImagePlacement(
                image_key="left",
                x0=0.0,
                top=0.0,
                x1=416.5,
                bottom=842.0,
                pixel_width=100,
                pixel_height=200,
                decoded_data=b"left",
            ),
            RawImagePlacement(
                image_key="right",
                x0=416.5,
                top=0.0,
                x1=595.0,
                bottom=842.0,
                pixel_width=50,
                pixel_height=200,
                decoded_data=b"right",
            ),
        ],
    )

    result = detect_page_visuals(
        page,
        text_quality=analyze_text_quality(page),
        table_boxes=(),
        excluded_span_indices=frozenset(),
    )

    assert result.is_full_page_scan is True
    [region] = result.visual_regions
    assert region.element_kind is ElementKind.SCANNED_PAGE
    assert region.recommended_strategy is ParseStrategy.VLM_FULL_PAGE
    assert result.region_images == {}


def test_stamp_drawn_over_a_scan_keeps_embedded_ocr() -> None:
    page = RawPageData(
        page=1,
        width=595.0,
        height=842.0,
        rotation=0,
        images=[
            _image("scan", b"scan", x1=595.0, bottom=842.0),
            _image("stamp", b"stamp", x1=80.0, bottom=80.0),
        ],
    )

    result = detect_page_visuals(
        page,
        text_quality=analyze_text_quality(page),
        table_boxes=(),
        excluded_span_indices=frozenset(),
    )

    [region] = result.visual_regions
    assert region.recommended_strategy is ParseStrategy.EMBEDDED_IMAGE_OCR
