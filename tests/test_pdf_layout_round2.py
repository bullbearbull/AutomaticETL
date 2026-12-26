"""PDF 레이아웃 후속 수정 검증 — 홀짝 머리글·두 단 전폭 제목.

모든 데이터는 지어낸 합성 값이다. 각 테스트는 수정 이전 코드에서 실패한다.
"""

from __future__ import annotations

from autoetl.parser.pdf.geometry import RawPageData, RawTextSpan
from autoetl.parser.pdf.layout import analyze_page_layout, detect_running_headers_footers


def _span(text: str, x0: float, top: float, x1: float, *, size: float = 10.0) -> RawTextSpan:
    return RawTextSpan(
        text=text,
        x0=x0,
        top=top,
        x1=x1,
        bottom=top + size,
        font_name="Helvetica",
        font_size=size,
        is_bold=False,
        is_italic=False,
    )


def _page(number: int, spans: list[RawTextSpan]) -> RawPageData:
    return RawPageData(
        page=number,
        width=595.0,
        height=842.0,
        rotation=0,
        spans=spans,
        lines=[],
        rects=[],
        curves=[],
        images=[],
    )


def test_centered_short_title_keeps_two_column_order() -> None:
    """두 단 위의 짧은 가운데 제목이 있어도 다단과 읽기 순서를 유지한다."""
    spans = [_span("2025 Report", 257.5, 90.0, 337.5, size=14.0)]
    for idx in range(4):
        top = 140.0 + idx * 20.0
        spans.append(_span(f"Left column sentence {idx + 1}.", 60.0, top, 280.0))
        spans.append(_span(f"Right column sentence {idx + 1}.", 320.0, top, 535.0))
    result = analyze_page_layout(
        _page(1, spans),
        excluded_span_indices=frozenset(),
        header_footer_span_indices=frozenset(),
        body_font_size=10.0,
        outline=[],
    )

    assert result.column_count == 2
    texts = [block.text for block in result.text_blocks]
    assert texts[0] == "2025 Report"
    assert texts[1:5] == [f"Left column sentence {idx + 1}." for idx in range(4)]
    assert texts[5:] == [f"Right column sentence {idx + 1}." for idx in range(4)]


def test_alternating_even_odd_headers_are_all_removed() -> None:
    """홀수·짝수 페이지 머리글이 서로 달라도 다섯 페이지 모두에서 분리한다."""
    pages: list[RawPageData] = []
    for number in range(1, 6):
        header = "Odd Page Header" if number % 2 == 1 else "Even Page Header"
        pages.append(
            _page(
                number,
                [
                    _span(header, 60.0, 34.0, 190.0),
                    _span(f"- {number} -", 280.0, 816.0, 310.0, size=9.0),
                    _span(f"Body line one on page {number}.", 60.0, 200.0, 260.0),
                    _span(f"Body line two on page {number}.", 60.0, 230.0, 260.0),
                ],
            )
        )

    hf_map, has_header, has_footer = detect_running_headers_footers(pages)

    assert has_header is True
    assert has_footer is True
    for page in pages:
        marked = {page.spans[idx].text for idx in hf_map[page.page]}
        expected_header = "Odd Page Header" if page.page % 2 == 1 else "Even Page Header"
        assert expected_header in marked
        assert f"- {page.page} -" in marked
        assert f"Body line one on page {page.page}." not in marked
