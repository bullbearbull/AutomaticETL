"""PDF 시각 영역 탐지 10차 점검 — 글자가 많은 막대그래프와 글 상자 구분."""

from __future__ import annotations

from autoetl.parser.contracts import ElementKind
from autoetl.parser.pdf.geometry import (
    RawPageData,
    RawTextSpan,
    RawVectorLine,
    RawVectorRect,
)
from autoetl.parser.pdf.visuals import analyze_text_quality, detect_page_visuals


def _span(text: str, x0: float, top: float, width: float, size: float = 9.0) -> RawTextSpan:
    return RawTextSpan(
        text=text,
        x0=x0,
        top=top,
        x1=x0 + width,
        bottom=top + size,
        font_name="F1",
        font_size=size,
        is_bold=False,
        is_italic=False,
    )


def test_bar_chart_with_many_data_labels_stays_a_vector_diagram() -> None:
    """숫자 데이터 레이블이 55자를 넘는 12개 막대그래프를 글 상자로 보고 버리지 않는다."""
    lines = [
        RawVectorLine(x0=80.0, top=420.0, x1=520.0, bottom=420.0),  # x축
        RawVectorLine(x0=80.0, top=140.0, x1=80.0, bottom=420.0),  # y축
        RawVectorLine(x0=80.0, top=200.0, x1=520.0, bottom=200.0),
        RawVectorLine(x0=80.0, top=270.0, x1=520.0, bottom=270.0),
        RawVectorLine(x0=80.0, top=340.0, x1=520.0, bottom=340.0),
    ]
    rects: list[RawVectorRect] = []
    spans: list[RawTextSpan] = []
    heights = [90.0, 120.0, 150.0, 135.0, 170.0, 190.0, 210.0, 180.0, 160.0, 155.0, 200.0, 230.0]
    for index, height in enumerate(heights):
        x0 = 95.0 + index * 35.0
        top = 420.0 - height
        rects.append(
            RawVectorRect(
                x0=x0,
                top=top,
                x1=x0 + 24.0,
                bottom=420.0,
                is_stroked=False,
                is_filled=True,
                fill_color=(0.2, 0.4, 0.8),
            )
        )
        spans.append(_span("1,200", x0 + 1.0, top + 5.0, 22.0, 7.0))
    page = RawPageData(
        page=1,
        width=595.0,
        height=842.0,
        rotation=0,
        spans=spans,
        lines=lines,
        rects=rects,
    )

    result = detect_page_visuals(
        page,
        text_quality=analyze_text_quality(page),
        table_boxes=(),
        excluded_span_indices=frozenset(),
    )

    [region] = result.visual_regions
    assert region.element_kind is ElementKind.VECTOR_DIAGRAM
    assert region.embedded_text_hints.count("1,200") == 12


def test_text_box_with_long_prose_is_still_not_a_vector_diagram() -> None:
    """배경 사각형 하나와 테두리 선으로 된 긴 안내 문구 상자는 지금처럼 도식으로 보지 않는다."""
    spans = [
        _span(
            "이 상자는 가상의 안내 문구를 여러 줄로 적어 둔 것으로 실제 도식이나 차트가 아닙니다.",
            120.0,
            250.0,
            300.0,
        ),
        _span(
            "참고용 설명이 길게 이어지며 문의가 있으면 담당자에게 연락하면 됩니다.",
            120.0,
            275.0,
            280.0,
        ),
    ]
    rects = [
        RawVectorRect(
            x0=100.0,
            top=200.0,
            x1=420.0,
            bottom=340.0,
            is_stroked=False,
            is_filled=True,
            fill_color=(0.95, 0.95, 0.95),
        )
    ]
    lines = [
        RawVectorLine(x0=100.0, top=200.0, x1=420.0, bottom=200.0),
        RawVectorLine(x0=100.0, top=340.0, x1=420.0, bottom=340.0),
        RawVectorLine(x0=100.0, top=200.0, x1=100.0, bottom=340.0),
        RawVectorLine(x0=420.0, top=200.0, x1=420.0, bottom=340.0),
    ]
    page = RawPageData(
        page=1,
        width=595.0,
        height=842.0,
        rotation=0,
        spans=spans,
        lines=lines,
        rects=rects,
    )

    result = detect_page_visuals(
        page,
        text_quality=analyze_text_quality(page),
        table_boxes=(),
        excluded_span_indices=frozenset(),
    )

    assert result.visual_regions == []
