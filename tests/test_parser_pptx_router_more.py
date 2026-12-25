"""PPTX router regression tests with invented slide data."""

from __future__ import annotations

from autoetl.parser.pptx.elements import (
    RawPptxImage,
    RawPptxParagraph,
    RawPptxShape,
    RawSlideData,
)
from autoetl.parser.pptx.router import analyze_slide


def _slide(*, shapes: list[RawPptxShape], images: list[RawPptxImage]) -> RawSlideData:
    return RawSlideData(
        slide_number=1,
        slide_id="256",
        part_path="ppt/slides/slide1.xml",
        width_pt=960,
        height_pt=540,
        shapes=shapes,
        images=images,
    )


def _image(shape_id: str, x: float) -> RawPptxImage:
    return RawPptxImage(
        shape_id=shape_id,
        name=f"그림{shape_id}",
        alt_text="",
        media_part=f"ppt/media/image{shape_id}.png",
        extension=".png",
        rect_pt=(x, 100, x + 200, 250),
        raw_bytes=None,
        pixel_width=200,
        pixel_height=150,
    )


def _caption() -> RawPptxShape:
    return RawPptxShape(
        shape_id="3",
        name="캡션",
        ph_type=None,
        ph_idx=None,
        rect_pt=(350, 260, 550, 280),
        paragraphs=(RawPptxParagraph("그림 1. 오른쪽 그림", font_size=12),),
        is_text_box=True,
    )


def test_caption_between_two_pictures_uses_horizontal_distance() -> None:
    slide = _slide(shapes=[_caption()], images=[_image("1", 50), _image("2", 350)])

    result = analyze_slide(
        slide,
        deck_body_font_size=14.0,
        repeating_logos=set(),
        include_speaker_notes=False,
    )

    assert result.visuals[0].caption is None
    assert result.visuals[1].caption == "그림 1. 오른쪽 그림"


def test_large_number_at_bottom_is_content_not_a_slide_number() -> None:
    shape = RawPptxShape(
        shape_id="4",
        name="중요 수치",
        ph_type=None,
        ph_idx=None,
        rect_pt=(400, 500, 560, 535),
        paragraphs=(RawPptxParagraph("42", font_size=36),),
        is_text_box=True,
    )

    result = analyze_slide(
        _slide(shapes=[shape], images=[]),
        deck_body_font_size=14.0,
        repeating_logos=set(),
        include_speaker_notes=False,
    )

    assert [block.text for block in result.blocks] == ["42"]
    assert result.header_footer_blocks == []
