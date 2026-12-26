"""거꾸로 적힌 페이지 박스가 쪽지를 1pt 쪽지로 줄이는 문제를 보는 6차 점검.

일부 작성기는 MediaBox·CropBox를 [오른쪽 위 왼쪽 아래] 순서로 적는다. pypdf는 두 짝을
그대로 넘기므로, 네 값이 뒤바뀐 쪽지는 너비와 높이가 1pt로 굳고 자리값이 모두 음수가 된다.
"""

from __future__ import annotations

import io

import pypdf
import pytest

from autoetl.parser.pdf.extractor import extract_page_primitives
from autoetl.parser.pdf.geometry import PageCoordTransform, RawPageData

_OPS = "\n".join(
    [
        "1.5 w",
        "60 640 m 360 640 l S",
        "60 560 m 360 560 l S",
        "60 640 m 60 560 l S",
        "360 640 m 360 560 l S",
        "BT /F1 16 Tf 60 700 Td (Kang Trading 4120) Tj ET",
        "BT /F1 11 Tf 70 610 Td (Deposit) Tj ET",
        "BT /F1 11 Tf 250 610 Td (8,750) Tj ET",
    ]
)


def _page(page_head: str) -> pypdf.PageObject:
    """쪽지 머리 문자열 하나로 한 쪽짜리 PDF를 만들어 첫 쪽을 돌려준다."""
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        f"<< /Type /Page /Parent 2 0 R {page_head} /Contents 4 0 R "
        "/Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(_OPS)} >>\nstream\n{_OPS}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    data = "%PDF-1.4\n"
    offsets: list[int] = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(data))
        data += f"{number} 0 obj\n{body}\nendobj\n"
    xref = len(data)
    data += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n"
    data += "".join(f"{offset:010d} 00000 n \n" for offset in offsets)
    data += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n"
    return pypdf.PdfReader(io.BytesIO(data.encode("latin-1"))).pages[0]


def _placed(raw: RawPageData) -> list[tuple[str, float, float, float, float]]:
    """비교하기 좋게 글자 조각의 글자와 자리를 묶어 돌려준다."""
    return [(sp.text, sp.x0, sp.top, sp.x1, sp.bottom) for sp in raw.spans]


def test_reversed_crop_box_keeps_the_page_size() -> None:
    flipped = PageCoordTransform(400.0, 620.0, 70.0, 60.0)
    assert (flipped.raw_w, flipped.raw_h) == (330.0, 560.0)
    assert (flipped.page_w, flipped.page_h) == (330.0, 560.0)
    # 왼쪽 아래 모서리는 정규 좌표로 (0, 560)에 있어야 한다.
    assert flipped.point(70.0, 60.0) == (0.0, 560.0)
    assert flipped.point(400.0, 620.0) == (330.0, 0.0)


def test_one_axis_reversed_crop_box_keeps_that_axis() -> None:
    flipped = PageCoordTransform(400.0, 60.0, 70.0, 620.0)
    assert (flipped.raw_w, flipped.raw_h) == (330.0, 560.0)
    assert flipped.point(70.0, 60.0) == (0.0, 560.0)
    assert flipped.point(400.0, 620.0) == (330.0, 0.0)


@pytest.mark.parametrize(
    ("rotation", "expected_size"),
    [(0, (330.0, 560.0)), (90, (560.0, 330.0)), (180, (330.0, 560.0)), (270, (560.0, 330.0))],
)
def test_reversed_crop_box_maps_like_ordered_box(
    rotation: int, expected_size: tuple[float, float]
) -> None:
    flipped = PageCoordTransform(400.0, 620.0, 70.0, 60.0, rotation=rotation)
    ordered = PageCoordTransform(70.0, 60.0, 400.0, 620.0, rotation=rotation)
    corners = [(70.0, 60.0), (400.0, 620.0), (235.0, 340.0)]
    assert (flipped.page_w, flipped.page_h) == expected_size
    mapped = [flipped.point(*corner) for corner in corners]
    expected = [ordered.point(*corner) for corner in corners]
    assert mapped == expected
    mapped_rect = flipped.rect_from_points(corners)
    expected_rect = ordered.rect_from_points(corners)
    assert mapped_rect == expected_rect


def test_reversed_mediabox_page_is_not_a_one_point_slip() -> None:
    ordered = extract_page_primitives(_page("/MediaBox [0 0 420 760]"), 1)
    flipped = extract_page_primitives(_page("/MediaBox [420 760 0 0]"), 1)
    assert (flipped.width, flipped.height) == (420.0, 760.0)
    assert _placed(flipped) == _placed(ordered)
    assert all(sp.x0 >= 0.0 and sp.top >= 0.0 for sp in flipped.spans)


def test_reversed_cropbox_keeps_the_crop_size() -> None:
    ordered = extract_page_primitives(_page("/MediaBox [0 0 420 760] /CropBox [70 60 400 620]"), 1)
    flipped = extract_page_primitives(_page("/MediaBox [0 0 420 760] /CropBox [400 620 70 60]"), 1)
    assert (flipped.width, flipped.height) == (330.0, 560.0)
    assert _placed(flipped) == _placed(ordered)


@pytest.mark.parametrize("rotation", [90, 180, 270])
def test_reversed_mediabox_under_rotation_lands_like_ordered_page(rotation: int) -> None:
    ordered = extract_page_primitives(_page(f"/MediaBox [0 0 420 760] /Rotate {rotation}"), 1)
    flipped = extract_page_primitives(_page(f"/MediaBox [420 760 0 0] /Rotate {rotation}"), 1)
    assert (flipped.width, flipped.height) == (ordered.width, ordered.height)
    assert _placed(flipped) == _placed(ordered)
