"""PDF 기하 7차 점검: 뒤집힌 CropBox·모서리 순서·결합 문자 폭."""

from __future__ import annotations

import pytest

from autoetl.parser.pdf.geometry import (
    PageCoordTransform,
    bbox_iou,
    estimate_text_width,
    rect_contains_center,
    union_area,
)


def test_page_coord_transform_accepts_swapped_crop_corners() -> None:
    # CropBox는 대각선 두 모서리를 어느 순서로 적어도 같은 페이지이다.
    normal = PageCoordTransform(10.0, 20.0, 110.0, 220.0, rotation=90)
    swapped = PageCoordTransform(110.0, 220.0, 10.0, 20.0, rotation=90)

    assert (swapped.page_w, swapped.page_h) == (normal.page_w, normal.page_h)
    assert swapped.point(10.0, 20.0) == normal.point(10.0, 20.0)
    assert swapped.point(110.0, 220.0) == normal.point(110.0, 220.0)


def test_box_helpers_accept_swapped_corners() -> None:
    # make_bbox처럼 모서리 순서가 뒤집힌 상자도 같은 상자로 본다.
    swapped = (10.0, 10.0, 0.0, 0.0)
    assert bbox_iou(swapped, swapped) == 1.0
    assert bbox_iou(swapped, (5.0, 0.0, 15.0, 10.0)) == pytest.approx(1.0 / 3.0)
    assert union_area([swapped, (5.0, 5.0, 15.0, 15.0)]) == 175.0
    assert rect_contains_center(swapped, (4.0, 4.0, 6.0, 6.0)) is True


def test_estimate_text_width_combining_marks_add_no_width() -> None:
    # 결합 악센트·모음 기호는 앞 글자 위에 겹쳐 그려져 폭을 더하지 않는다.
    assert estimate_text_width("e\u0301", 10.0) == estimate_text_width("e", 10.0)
    assert estimate_text_width("a\u0300\u0301", 10.0) == estimate_text_width("a", 10.0)
