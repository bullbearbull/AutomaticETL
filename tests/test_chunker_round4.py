"""문서 청킹 회귀 테스트 — 가상의 문서만 사용한다."""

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
    chunk_document,
)


def _code_document(text: str) -> ParsedDocument:
    bbox = BBox(x0=0, top=0, x1=10, bottom=10, norm_x0=0, norm_top=0, norm_x1=1, norm_bottom=1)
    metadata = DocumentMetadata(
        source_path="가상.docx",
        format=SourceFormat.DOCX,
        file_size_bytes=0,
        sha256="a" * 64,
        page_count=1,
    )
    route = PageRouteDecision(
        page=1,
        category=PageCategory.DIGITAL_TEXT,
        primary_strategy=ParseStrategy.NATIVE_TEXT,
        confidence=1.0,
        metrics=PageMetrics(page=1, width_pt=10, height_pt=10, aspect_ratio=1.0),
    )
    block = DocumentBlock(
        block_id="b1",
        page=1,
        reading_order=1,
        kind=ElementKind.FORMULA_OR_CODE,
        strategy=ParseStrategy.NATIVE_TEXT,
        bbox=bbox,
        text=text,
    )
    page = ParsedPage(page=1, route=route, blocks=[block])
    return ParsedDocument(
        document=metadata,
        routing_plan=RoutingPlan(
            document=metadata,
            summary=RoutingSummary(total_pages=1, analyzed_pages=1),
            pages=[route],
        ),
        pages=[page],
    )


def test_code_fence_is_longer_than_backticks_inside_the_code() -> None:
    doc = _code_document("before\n```\nafter")

    chunks = chunk_document(doc, options=ChunkOptions(include_section_header=False))

    assert chunks[0].text == "````\nbefore\n```\nafter\n````"
