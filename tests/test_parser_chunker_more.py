"""Additional regression tests for structured document chunking."""

from __future__ import annotations

from autoetl.parser import (
    BBox,
    ChunkOptions,
    DocumentBlock,
    DocumentMetadata,
    ElementKind,
    PageCategory,
    PageMetrics,
    PageRouteDecision,
    ParsedDocument,
    ParsedPage,
    ParseStrategy,
    RoutingPlan,
    RoutingSummary,
    SourceFormat,
    VisionStatus,
    VisualRegion,
    chunk_document,
)


def _bbox() -> BBox:
    return BBox(
        x0=0.0,
        top=0.0,
        x1=100.0,
        bottom=100.0,
        norm_x0=0.0,
        norm_top=0.0,
        norm_x1=1.0,
        norm_bottom=1.0,
    )


def test_completed_visual_uses_nonblank_text_when_markdown_is_blank() -> None:
    meta = DocumentMetadata(
        source_path="visual.docx",
        format=SourceFormat.DOCX,
        file_size_bytes=128,
        sha256="a" * 64,
        page_count=1,
    )
    route = PageRouteDecision(
        page=1,
        category=PageCategory.HYBRID_TEXT_IMAGE,
        primary_strategy=ParseStrategy.NATIVE_TEXT,
        confidence=0.9,
        metrics=PageMetrics(page=1, width_pt=600.0, height_pt=800.0, aspect_ratio=0.75),
    )
    visual = VisualRegion(
        region_id="p001_v01",
        page=1,
        element_kind=ElementKind.FIGURE_IMAGE,
        recommended_strategy=ParseStrategy.VLM_REGION,
        bbox=_bbox(),
        reason="그림",
        confidence=0.9,
        vision_status=VisionStatus.COMPLETED,
        vision_markdown=" \n\t ",
        vision_text="유효한 시각 영역 설명",
    )
    block = DocumentBlock(
        block_id="p001_v01_blk",
        page=1,
        reading_order=1,
        kind=ElementKind.FIGURE_IMAGE,
        strategy=ParseStrategy.VLM_REGION,
        bbox=_bbox(),
        visual_region_id=visual.region_id,
    )
    page = ParsedPage(page=1, route=route, blocks=[block], visual_regions=[visual])
    doc = ParsedDocument(
        document=meta,
        routing_plan=RoutingPlan(
            document=meta,
            summary=RoutingSummary(total_pages=1, analyzed_pages=1, visual_region_count=1),
            pages=[route],
        ),
        pages=[page],
        visual_regions=[visual],
    )

    chunks = chunk_document(doc, options=ChunkOptions(include_section_header=False))

    assert len(chunks) == 1
    assert chunks[0].text == "유효한 시각 영역 설명"
    assert chunks[0].visual_region_ids == [visual.region_id]
