"""PDF 페이지 라우팅 회귀 테스트."""

from __future__ import annotations

from autoetl.parser.contracts import ElementKind, PageCategory, ParseStrategy, VisualRegion
from autoetl.parser.pdf.geometry import RawPageData, make_bbox
from autoetl.parser.pdf.layout import PageLayoutResult
from autoetl.parser.pdf.router import build_page_route_decision
from autoetl.parser.pdf.tables import TableDetectionResult
from autoetl.parser.pdf.visuals import TextQualityStats, VisualDetectionResult


def test_large_picture_does_not_make_a_small_vector_diagram_page_diagram_heavy() -> None:
    page = RawPageData(page=1, width=595.0, height=842.0, rotation=0)
    text_quality = TextQualityStats(
        total_chars=100,
        usable_chars=100,
        garbage_chars=0,
        usable_ratio=1.0,
        garbage_ratio=0.0,
    )
    visuals = [
        VisualRegion(
            region_id="p001_v01",
            page=1,
            element_kind=ElementKind.FIGURE_IMAGE,
            recommended_strategy=ParseStrategy.EMBEDDED_IMAGE_OCR,
            bbox=make_bbox(50.0, 100.0, 500.0, 500.0, page.width, page.height),
            reason="큰 그림",
            confidence=0.9,
        ),
        VisualRegion(
            region_id="p001_v02",
            page=1,
            element_kind=ElementKind.VECTOR_DIAGRAM,
            recommended_strategy=ParseStrategy.VLM_REGION,
            bbox=make_bbox(50.0, 550.0, 150.0, 650.0, page.width, page.height),
            reason="작은 도식",
            confidence=0.8,
        ),
    ]
    visuals_res = VisualDetectionResult(
        visual_regions=visuals,
        region_images={},
        consumed_span_indices=frozenset(),
        non_decorative_image_count=1,
        image_coverage=0.4,
        non_table_vector_count=4,
        is_full_page_scan=False,
    )
    layout_res = PageLayoutResult(
        text_blocks=[],
        header_footer_blocks=[],
        column_count=1,
        column_gutters_x=[],
        line_count=10,
        median_font_size=11.0,
        max_font_size=12.0,
    )

    route = build_page_route_decision(
        page,
        text_quality=text_quality,
        tables_res=TableDetectionResult(
            tables=[], consumed_span_indices=frozenset(), consumed_table_boxes=()
        ),
        visuals_res=visuals_res,
        layout_res=layout_res,
        tables=[],
        visuals=visuals,
    )

    assert route.category == PageCategory.HYBRID_TEXT_IMAGE
    assert route.primary_strategy == ParseStrategy.NATIVE_TEXT
