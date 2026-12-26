"""PPTX 라우터 5차 점검 — 도식 영역 상자, 전체 배경 그림 판정, 반복 문턱."""

from __future__ import annotations

from collections.abc import Sequence

from autoetl.parser.contracts import ElementKind
from autoetl.parser.pptx.elements import (
    RawPptxConnector,
    RawPptxImage,
    RawPptxParagraph,
    RawPptxShape,
    RawSlideData,
)
from autoetl.parser.pptx.router import (
    analyze_slide,
    find_repeating_pptx_headers_footers,
    find_repeating_pptx_logos,
)

_W = 960.0
_H = 540.0


def _slide(
    *,
    shapes: Sequence[RawPptxShape] = (),
    images: Sequence[RawPptxImage] = (),
    connectors: Sequence[RawPptxConnector] = (),
    number: int = 1,
) -> RawSlideData:
    """가상의 슬라이드 한 장을 만든다."""
    return RawSlideData(
        slide_number=number,
        slide_id=str(255 + number),
        part_path=f"ppt/slides/slide{number}.xml",
        width_pt=_W,
        height_pt=_H,
        shapes=list(shapes),
        images=list(images),
        connectors=list(connectors),
    )


def _title(text: str = "가상의 발표 제목") -> RawPptxShape:
    return RawPptxShape(
        shape_id="2",
        name="제목",
        ph_type="title",
        ph_idx=None,
        rect_pt=(40, 20, 920, 70),
        paragraphs=(RawPptxParagraph(text, font_size=28),),
    )


def _box(shape_id: int, rect: tuple[float, float, float, float], text: str) -> RawPptxShape:
    """채우기와 테두리가 있는 보통 사각형 도형."""
    return RawPptxShape(
        shape_id=str(shape_id),
        name=f"사각형{shape_id}",
        ph_type=None,
        ph_idx=None,
        rect_pt=rect,
        paragraphs=(RawPptxParagraph(text, font_size=14),),
        prst_geom="rect",
        has_fill=True,
        has_stroke=True,
        is_text_box=False,
    )


def _label(shape_id: int, rect: tuple[float, float, float, float], text: str) -> RawPptxShape:
    """채우기가 없는 글상자 라벨."""
    return RawPptxShape(
        shape_id=str(shape_id),
        name=f"라벨{shape_id}",
        ph_type=None,
        ph_idx=None,
        rect_pt=rect,
        paragraphs=(RawPptxParagraph(text, font_size=14),),
        is_text_box=True,
    )


def _logo(shape_id: int = 50, media: str = "ppt/media/logo.png") -> RawPptxImage:
    return RawPptxImage(
        shape_id=str(shape_id),
        name="로고",
        alt_text="",
        media_part=media,
        extension=".png",
        rect_pt=(850, 15, 910, 45),
        raw_bytes=b"logo",
        pixel_width=60,
        pixel_height=30,
    )


def _footer(text: str = "가상회사 내부자료") -> RawPptxShape:
    return RawPptxShape(
        shape_id="90",
        name="바닥글",
        ph_type=None,
        ph_idx=None,
        rect_pt=(40, 505, 500, 525),
        paragraphs=(RawPptxParagraph(text, font_size=9),),
        is_text_box=True,
    )


def test_plain_flowchart_boxes_with_unglued_arrow_get_a_diagram_region() -> None:
    """붙이지 않은 화살표로 이은 일반 사각형 도식도 도식 영역으로 잡아야 한다."""
    slide = _slide(
        shapes=[
            _title("업무 처리 절차"),
            _box(11, (60, 200, 240, 300), "접수"),
            _box(12, (300, 200, 480, 300), "검토"),
            _box(13, (540, 200, 720, 300), "승인"),
            _box(14, (780, 200, 920, 300), "지급"),
        ],
        connectors=[RawPptxConnector("91", (240, 250, 300, 250), has_arrow=True)],
    )
    result = analyze_slide(
        slide,
        deck_body_font_size=14.0,
        repeating_logos=set(),
        include_speaker_notes=False,
    )

    assert len(result.visuals) == 1
    region = result.visuals[0]
    assert region.element_kind is ElementKind.VECTOR_DIAGRAM
    assert (region.bbox.x0, region.bbox.top, region.bbox.x1, region.bbox.bottom) == (
        60.0,
        200.0,
        920.0,
        300.0,
    )
    assert region.embedded_text_hints == ["접수", "검토", "승인", "지급"]


def test_axis_aligned_arrows_only_diagram_gets_a_region() -> None:
    """높이나 폭이 0인 곧은 화살표만 모인 도식도 영역 상자를 계산해야 한다."""
    slide = _slide(
        shapes=[
            _title("단계별 흐름"),
            _label(11, (60, 220, 160, 250), "입력"),
            _label(12, (320, 220, 420, 250), "분류"),
            _label(13, (600, 220, 700, 250), "저장"),
            _label(14, (820, 320, 920, 350), "보관"),
        ],
        connectors=[
            RawPptxConnector("91", (180, 250, 300, 250), has_arrow=True),
            RawPptxConnector("92", (440, 250, 560, 250), has_arrow=True),
            RawPptxConnector("93", (720, 250, 800, 250), has_arrow=True),
            RawPptxConnector("94", (860, 250, 860, 300), has_arrow=True),
        ],
    )
    result = analyze_slide(
        slide,
        deck_body_font_size=14.0,
        repeating_logos=set(),
        include_speaker_notes=False,
    )

    assert len(result.visuals) == 1
    region = result.visuals[0]
    assert region.element_kind is ElementKind.VECTOR_DIAGRAM
    assert (region.bbox.x0, region.bbox.top, region.bbox.x1, region.bbox.bottom) == (
        180.0,
        250.0,
        860.0,
        300.0,
    )


def test_large_picture_with_caption_below_stays_a_visual_region() -> None:
    """슬라이드 87%를 채운 캡처 그림도 글자가 그림 밖 아래에 있으면 그림으로 남긴다."""
    caption_text = (
        "그림 1. 상반기 매출 추이를 캡처한 화면이며 오른쪽 표는 지역별 매출과 "
        "전년 대비 성장률을 정리한 자료이다."
    )
    caption = RawPptxShape(
        shape_id="30",
        name="캡션",
        ph_type=None,
        ph_idx=None,
        rect_pt=(40, 480, 920, 520),
        paragraphs=(RawPptxParagraph(caption_text, font_size=12),),
        is_text_box=True,
    )
    picture = RawPptxImage(
        shape_id="20",
        name="그림 1",
        alt_text="상반기 매출 추이 캡처",
        media_part="ppt/media/shot.png",
        extension=".png",
        rect_pt=(0, 0, 960, 468),
        raw_bytes=b"shot",
        pixel_width=960,
        pixel_height=468,
    )
    slide = _slide(shapes=[caption], images=[picture])

    result = analyze_slide(
        slide,
        deck_body_font_size=14.0,
        repeating_logos=set(),
        include_speaker_notes=False,
    )

    assert len(result.visuals) == 1
    region = result.visuals[0]
    assert region.element_kind is ElementKind.FIGURE_IMAGE
    assert (region.bbox.top, region.bbox.bottom) == (0.0, 468.0)
    assert region.caption == caption_text
    assert result.route.metrics.image_coverage >= 0.85


def test_full_bleed_background_under_title_stays_decorative() -> None:
    """전체 슬라이드 배경 그림 위에 제목이 얹힌 표지는 지금처럼 배경으로 거른다."""
    background = RawPptxImage(
        shape_id="20",
        name="배경",
        alt_text="",
        media_part="ppt/media/bg.png",
        extension=".png",
        rect_pt=(0, 0, 960, 540),
        raw_bytes=b"bg",
        pixel_width=960,
        pixel_height=540,
    )
    slide = _slide(shapes=[_title("2026년 데이터 플랫폼 전략 보고서")], images=[background])

    result = analyze_slide(
        slide,
        deck_body_font_size=14.0,
        repeating_logos=set(),
        include_speaker_notes=False,
    )

    assert result.visuals == []
    assert result.route.metrics.image_coverage == 0.0


def test_logo_on_two_of_three_slides_is_repeating() -> None:
    """3장 중 2장(67%)에 나오는 같은 로고는 60% 규칙대로 반복 로고로 본다."""
    slides = [
        _slide(shapes=[_title()], images=[_logo(50)], number=1),
        _slide(shapes=[_title()], images=[_logo(51)], number=2),
        _slide(shapes=[_title()], number=3),
    ]

    assert find_repeating_pptx_logos(slides) == {"ppt/media/logo.png"}


def test_logo_on_half_of_six_slides_is_not_repeating() -> None:
    """6장 중 3장(50%)에 나오는 로고는 60%에 못 미치므로 반복 로고가 아니다."""
    slides = [
        _slide(shapes=[_title()], images=[_logo(50 + idx)], number=idx + 1)
        if idx < 3
        else _slide(shapes=[_title()], number=idx + 1)
        for idx in range(6)
    ]

    assert find_repeating_pptx_logos(slides) == set()


def test_footer_on_two_of_three_slides_is_running_footer() -> None:
    """3장 중 2장(67%)에 같은 바닥글이 있으면 40% 규칙대로 반복 바닥글로 본다."""
    slides = [
        _slide(shapes=[_title(), _footer()], number=1),
        _slide(shapes=[_title(), _footer()], number=2),
        _slide(shapes=[_title()], number=3),
    ]

    headers, footers = find_repeating_pptx_headers_footers(slides, deck_body_font_size=14.0)

    assert headers == set()
    assert footers == {"가상회사 내부자료"}


def test_footer_on_three_of_eight_slides_is_not_running_footer() -> None:
    """8장 중 3장(37.5%)은 40%에 못 미치므로 반복 바닥글로 보지 않는다."""
    slides = [
        _slide(shapes=[_title(), _footer()], number=idx + 1)
        if idx < 3
        else _slide(shapes=[_title()], number=idx + 1)
        for idx in range(8)
    ]

    headers, footers = find_repeating_pptx_headers_footers(slides, deck_body_font_size=14.0)

    assert headers == set()
    assert footers == set()
