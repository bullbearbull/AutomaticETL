"""PDF 라우팅 10차 점검 — 깨진 텍스트, 표 캡션, 크롭 저장 실패."""

from __future__ import annotations

from pathlib import Path

from autoetl.parser.adapters import ParseOptions
from autoetl.parser.contracts import (
    CropStatus,
    ElementKind,
    PageCategory,
    ParseStrategy,
    VisualRegion,
)
from autoetl.parser.image_io import EncodedImage
from autoetl.parser.pdf.adapter import _extract_crop_for_visual
from autoetl.parser.pdf.geometry import RawPageData, make_bbox
from autoetl.parser.pdf.layout import PageLayoutResult
from autoetl.parser.pdf.router import build_page_route_decision
from autoetl.parser.pdf.tables import TableDetectionResult
from autoetl.parser.pdf.visuals import TextQualityStats, VisualDetectionResult


def test_broken_text_page_is_not_blank() -> None:
    """글자가 깨진 페이지는 빈 페이지로 건너뛰지 않고 전체 재추출로 보낸다."""
    page = RawPageData(page=1, width=595.0, height=842.0, rotation=0)
    route = build_page_route_decision(
        page,
        text_quality=TextQualityStats(
            total_chars=200,
            usable_chars=2,
            garbage_chars=198,
            usable_ratio=0.01,
            garbage_ratio=0.99,
        ),
        tables_res=TableDetectionResult(
            tables=[], consumed_span_indices=frozenset(), consumed_table_boxes=()
        ),
        visuals_res=VisualDetectionResult(
            visual_regions=[],
            region_images={},
            consumed_span_indices=frozenset(),
            non_decorative_image_count=0,
            image_coverage=0.0,
            non_table_vector_count=0,
            is_full_page_scan=False,
        ),
        layout_res=PageLayoutResult(
            text_blocks=[],
            header_footer_blocks=[],
            column_count=1,
            column_gutters_x=[],
            line_count=20,
            median_font_size=11.0,
            max_font_size=11.0,
        ),
        tables=[],
        visuals=[],
    )

    assert route.category == PageCategory.SCANNED_IMAGE
    assert route.primary_strategy == ParseStrategy.VLM_FULL_PAGE
    assert route.requires_vision is True


class _FakeRenderer:
    available = True

    def render_region(self, *args: object, **kwargs: object) -> EncodedImage:
        return EncodedImage(data=b"png", extension=".png", width=10, height=10)


def test_crop_save_failure_does_not_lose_region(tmp_path: Path) -> None:
    """크롭을 저장하지 못해도 영역과 이미지는 남고 상태만 실패가 된다."""
    not_a_dir = tmp_path / "crops"
    not_a_dir.write_text("파일", encoding="utf-8")
    region = VisualRegion(
        region_id="p001_v01",
        page=1,
        element_kind=ElementKind.FIGURE_IMAGE,
        recommended_strategy=ParseStrategy.VLM_REGION,
        bbox=make_bbox(50.0, 100.0, 300.0, 300.0, 595.0, 842.0),
        reason="그림",
        confidence=0.9,
    )

    updated, encoded = _extract_crop_for_visual(
        tmp_path / "문서.pdf",
        region,
        None,
        options=ParseOptions(extract_crops=True, crop_dir=not_a_dir),
        renderer=_FakeRenderer(),  # type: ignore[arg-type]
    )

    assert updated.crop_status == CropStatus.FAILED
    assert updated.crop_path is None
    assert encoded is not None
