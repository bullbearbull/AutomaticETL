"""PDF 레이아웃·텍스트 추출 8차 점검 — 캡션 문장, Td 점프, 수평 축척 점프 거리.

모든 값은 지어낸 합성 값이다. 각 테스트는 수정 이전 코드에서 실패한다.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from autoetl.parser.pdf.extractor import extract_pdf_document
from autoetl.parser.pdf.geometry import RawPageData, RawTextSpan
from tests.test_parser_pdf import _build_pdf_bytes, _PdfPageSpec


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


def _page(spans: list[RawTextSpan]) -> RawPageData:
    return RawPageData(
        page=1,
        width=595.0,
        height=842.0,
        rotation=0,
        spans=spans,
        lines=[],
        rects=[],
        curves=[],
        images=[],
    )


def test_td_jump_splits_before_a_multi_word_cell(tmp_path: Path) -> None:
    """Td로 옮긴 자리의 셀이 여러 낱말이어도 셀 앞에서 나눠 제자리에 둔다."""
    page = _PdfPageSpec()
    page.ops.append("BT /F1 10 Tf 1 0 0 1 60 700 Tm (Total) Tj 140 0 Td (Net sales) Tj ET")
    path = tmp_path / "td_jump_words.pdf"
    path.write_bytes(_build_pdf_bytes([page]))

    raw = extract_pdf_document(path).pages[0]

    assert [(span.text, round(span.x0)) for span in raw.spans] == [
        ("Total", 60),
        ("Net sales", 200),
    ]


def test_two_td_jumps_keep_each_cell_at_its_position(tmp_path: Path) -> None:
    """한 줄에서 Td로 두 번 옮겨 그린 세 셀도 모두 제자리에서 나뉜다."""
    page = _PdfPageSpec()
    page.ops.append(
        "BT /F1 10 Tf 1 0 0 1 60 700 Tm (Left) Tj 120 0 Td (Mid two) Tj 130 0 Td (Right) Tj ET"
    )
    path = tmp_path / "two_td_jumps.pdf"
    path.write_bytes(_build_pdf_bytes([page]))

    raw = extract_pdf_document(path).pages[0]

    assert [(span.text, round(span.x0)) for span in raw.spans] == [
        ("Left", 60),
        ("Mid two", 180),
        ("Right", 310),
    ]


@pytest.mark.parametrize(("horizontal_scale", "expected_gap"), [(50, 45.0), (200, 180.0)])
def test_tj_jump_distance_follows_horizontal_scale(
    tmp_path: Path, horizontal_scale: int, expected_gap: float
) -> None:
    """Tz(수평 축척)를 바꾸면 TJ 대간격의 이동 거리도 함께 바뀐다."""
    page = _PdfPageSpec()
    page.ops.append(f"BT /F1 10 Tf {horizontal_scale} Tz 1 0 0 1 60 700 Tm [(AB) -9000 (CD)] TJ ET")
    path = tmp_path / f"tz_{horizontal_scale}.pdf"
    path.write_bytes(_build_pdf_bytes([page]))

    raw = extract_pdf_document(path).pages[0]
    spans = raw.spans

    assert [span.text for span in spans] == ["AB", "CD"]
    assert spans[1].x0 - spans[0].x1 == pytest.approx(expected_gap, abs=0.5)
