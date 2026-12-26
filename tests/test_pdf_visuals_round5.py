"""PDF 시각 영역 탐지 5차 점검 — 그림 위 텍스트 위치와 3쪽 문서의 반복 로고."""

from __future__ import annotations

from autoetl.parser.contracts import ElementKind
from autoetl.parser.pdf.geometry import RawImagePlacement, RawPageData, RawTextSpan
from autoetl.parser.pdf.visuals import (
    analyze_text_quality,
    detect_page_visuals,
    find_repeating_logo_signatures,
)


def _span(text: str, x0: float, top: float) -> RawTextSpan:
    return RawTextSpan(
        text=text,
        x0=x0,
        top=top,
        x1=x0 + 6.0 * len(text),
        bottom=top + 12.0,
        font_name="F1",
        font_size=10.0,
        is_bold=False,
        is_italic=False,
    )


def _shot() -> RawImagePlacement:
    return RawImagePlacement(
        image_key="shot",
        x0=0.0,
        top=0.0,
        x1=595.0,
        bottom=740.0,
        pixel_width=100,
        pixel_height=120,
        decoded_data=b"made-up-shot",
    )


def _logo() -> RawImagePlacement:
    return RawImagePlacement(
        image_key="logo",
        x0=480.0,
        top=20.0,
        x1=560.0,
        bottom=60.0,
        pixel_width=80,
        pixel_height=40,
        decoded_data=b"made-up-logo",
    )


_BODY = [
    _span(
        "이 화면은 가상의 4분기 매출 현황 화면으로 각 지점의 월별 실적과 "
        "전년 동기 대비 증가율을 요약해 보여주고 있다.",
        30,
        755,
    ),
    _span(
        "상단의 추이는 전체 매출의 흐름을 나타내며 우측의 표는 지점별 목표 달성률과 "
        "남은 과제를 정리한 것이다.",
        30,
        770,
    ),
    _span(
        "자세한 수치는 부록의 표를 참고하되 단위는 백만원 기준으로 회계 기준을 적용하여 "
        "작성하였다. 문의는 기획팀으로 하면 된다.",
        30,
        785,
    ),
]


def test_figure_with_body_text_only_below_it_is_not_a_background() -> None:
    """그림 아래에만 본문이 있고 그림 위에는 글씨가 없으면 배경이 아니라 그림으로 남긴다."""
    page = RawPageData(
        page=1,
        width=595.0,
        height=842.0,
        rotation=0,
        spans=list(_BODY),
        images=[_shot()],
    )

    result = detect_page_visuals(
        page,
        text_quality=analyze_text_quality(page),
        table_boxes=(),
        excluded_span_indices=frozenset(),
    )

    assert result.non_decorative_image_count == 1
    [region] = result.visual_regions
    assert region.element_kind is ElementKind.FIGURE_IMAGE
    assert region.bbox.bottom == 740.0


def test_background_with_text_on_top_stays_decorative() -> None:
    """그림 위에 본문이 얹힌 슬라이드 배경은 지금처럼 장식 이미지로 거른다."""
    page = RawPageData(
        page=1,
        width=595.0,
        height=842.0,
        rotation=0,
        spans=[_span(sp.text, 30, 100 + index * 15) for index, sp in enumerate(_BODY)],
        images=[_shot()],
    )

    result = detect_page_visuals(
        page,
        text_quality=analyze_text_quality(page),
        table_boxes=(),
        excluded_span_indices=frozenset(),
    )

    assert result.visual_regions == []


def test_logo_on_two_of_three_pages_is_repeating_logo() -> None:
    """3쪽 문서에서 2쪽(67%)에 같은 로고가 있으면 60% 규칙대로 반복 로고로 본다."""
    pages = [
        RawPageData(page=1, width=595.0, height=842.0, rotation=0, images=[_logo()]),
        RawPageData(page=2, width=595.0, height=842.0, rotation=0, images=[_logo()]),
        RawPageData(page=3, width=595.0, height=842.0, rotation=0),
    ]

    logo_keys = find_repeating_logo_signatures(pages)
    first_page = pages[0]
    result = detect_page_visuals(
        first_page,
        text_quality=analyze_text_quality(first_page),
        table_boxes=(),
        excluded_span_indices=frozenset(),
        repeating_logo_keys=logo_keys,
    )

    assert len(logo_keys) == 1
    assert result.visual_regions == []
