"""내보내기 Markdown의 글머리·코드 블록·표 칸 검사 — 네트워크 없이 합성 IR만 쓴다."""

from __future__ import annotations

import pytest

from autoetl.parser.contracts import (
    BBox,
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
)
from autoetl.parser.exporters import render_document_markdown, render_routing_report_markdown


def _bbox() -> BBox:
    return BBox(
        x0=0.0,
        top=0.0,
        x1=100.0,
        bottom=20.0,
        norm_x0=0.0,
        norm_top=0.0,
        norm_x1=1.0,
        norm_bottom=1.0,
    )


def _block(text: str, kind: ElementKind) -> DocumentBlock:
    return DocumentBlock(
        block_id="b1",
        page=1,
        reading_order=1,
        kind=kind,
        strategy=ParseStrategy.NATIVE_TEXT,
        bbox=_bbox(),
        text=text,
    )


def _document(blocks: list[DocumentBlock]) -> ParsedDocument:
    meta = DocumentMetadata(
        source_path="합성문서.pdf",
        format=SourceFormat.PDF,
        file_size_bytes=1024,
        sha256="0" * 64,
        page_count=1,
    )
    metrics = PageMetrics(page=1, width_pt=612.0, height_pt=792.0, aspect_ratio=612.0 / 792.0)
    route = PageRouteDecision(
        page=1,
        category=PageCategory.DIGITAL_TEXT,
        primary_strategy=ParseStrategy.NATIVE_TEXT,
        confidence=0.9,
        metrics=metrics,
    )
    plan = RoutingPlan(
        document=meta,
        summary=RoutingSummary(total_pages=1, analyzed_pages=1),
        pages=[route],
    )
    page = ParsedPage(page=1, route=route, blocks=blocks)
    return ParsedDocument(document=meta, routing_plan=plan, pages=[page])


def _lines(text: str, kind: ElementKind) -> list[str]:
    return render_document_markdown(_document([_block(text, kind)])).splitlines()


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("• -5% 감소", "- -5% 감소"),
        ("- -1,234원", "- -1,234원"),
        ("-10도 이하에서 보관한다", "- -10도 이하에서 보관한다"),
        ("*표시는 필수", "- *표시는 필수"),
        ("·구분선", "- ·구분선"),
        ("-- 감소", "- -- 감소"),
        ("**중요** 표시", "- **중요** 표시"),
    ],
)
def test_a_sign_that_is_not_a_bullet_stays(given: str, expected: str) -> None:
    assert expected in _lines(given, ElementKind.LIST_ITEM)


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("• 감소합니다", "- 감소합니다"),
        ("- 감소합니다", "- 감소합니다"),
        ("· 구분선", "- 구분선"),
        ("▶ 시작", "- 시작"),
        ("•• 겹친 표시", "- 겹친 표시"),
        ("■ -3%", "- -3%"),
        ("•", "- •"),
        ("-추진 배경", "- 추진 배경"),
    ],
)
def test_a_real_bullet_still_leaves_the_item(given: str, expected: str) -> None:
    assert expected in _lines(given, ElementKind.LIST_ITEM)


def test_an_ordered_item_is_left_alone() -> None:
    assert "1. 첫째" in _lines("1. 첫째", ElementKind.LIST_ITEM)


def test_a_plain_block_keeps_its_text() -> None:
    assert "-5% 감소" in _lines("-5% 감소", ElementKind.PARAGRAPH)


def test_a_code_block_without_backticks_keeps_the_short_fence() -> None:
    lines = _lines("a = 1\nb = 2", ElementKind.FORMULA_OR_CODE)
    assert lines[lines.index("```text") + 1 : lines.index("```")] == ["a = 1", "b = 2"]


def test_a_code_block_with_three_backticks_stays_one_block() -> None:
    body = "예시\n```\ncode\n```\n마침"
    lines = _lines(body, ElementKind.FORMULA_OR_CODE)
    first = lines.index("````text")
    last = lines.index("````")
    assert lines.count("````text") == 1
    assert lines.count("````") == 1
    assert lines[first + 1 : last] == body.splitlines()


def test_a_code_block_fence_is_longer_than_any_run() -> None:
    lines = _lines("따옴표 ```` 가운데", ElementKind.FORMULA_OR_CODE)
    assert lines[lines.index("`````text") + 1] == "따옴표 ```` 가운데"


def _plan(title: str | None) -> RoutingPlan:
    meta = DocumentMetadata(
        source_path="보고서.pdf",
        format=SourceFormat.PDF,
        file_size_bytes=1024,
        sha256="0" * 64,
        page_count=1,
        title=title,
    )
    return RoutingPlan(document=meta, summary=RoutingSummary(total_pages=1, analyzed_pages=1))


def _title_row(plan: RoutingPlan) -> str:
    line = next(
        row for row in render_routing_report_markdown(plan).splitlines() if "제목 메타데이터" in row
    )
    return line


def test_a_bar_in_the_title_does_not_add_a_column() -> None:
    assert _title_row(_plan("A | B 보고서")) == r"| 제목 메타데이터 | A \| B 보고서 |"


def test_a_title_without_a_bar_is_unchanged() -> None:
    assert _title_row(_plan("그대로")) == "| 제목 메타데이터 | 그대로 |"


def test_a_missing_title_is_still_a_dash() -> None:
    assert _title_row(_plan(None)) == "| 제목 메타데이터 | - |"
