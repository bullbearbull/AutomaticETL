"""PDF 표 보호 영역 가장자리 사례 검증(팔로업 리뷰).

모든 데이터는 지어낸 합성 값이다. 핵심 테스트는 해당 수정 이전 코드에서 실패하도록
설계됐다.
- E-1: 첫 가로선 바로 위(상단 8% 쪽번호 영역)의 정수 전용 헤더 셀이 쪽번호로 제외돼
       가로선 표가 그 셀 없이 검증에 통과하더라도, 셀은 보호 영역에 남아 삭제되지
       않는다. 선에서 멀리 떨어진 실제 쪽번호는 계속 제거된다.
- E-2: 거부된 열린 격자(세로 외곽선 생략)의 보호 영역은 제외 스팬이 든 날개만 남겨,
       격자 안에 세로로 끼인 다른 가로선 표의 탐지를 가로막지 않는다.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from autoetl.parser import ParseOptions, ParseStrategy, parse_document
from autoetl.parser.pdf.geometry import RawPageData, RawVectorLine, rect_contains_center
from autoetl.parser.pdf.tables import extract_ruled_tables
from tests.test_parser_pdf import (
    _HF_TABLE_PAGES,
    _add_running_header_footer,
    _build_pdf_bytes,
    _hf_span,
    _PdfPageSpec,
)

# ---------------------------------------------------------------------------
# E-1. 첫 가로선 바로 위 정수 헤더 셀이 쪽번호로 제외돼도 보호된다
# ---------------------------------------------------------------------------


def _header_digit_above_first_rule_page() -> RawPageData:
    """2선 가로선 표 + 첫 선(y=70) 위 24pt 안의 정수 전용 헤더 셀(전부 지어낸 값).

    헤더 셀 `2024`는 상단 8%(<=67.36pt) 쪽번호 영역에 걸쳐 사전 탐지에서 제외된다.
    나머지 본문 2행만으로 표 검증이 통과하므로, 수정 전에는 표 영역(y>=70)이 헤더 셀을
    덮지 못해 셀이 쪽번호로 삭제됐다.
    """
    return RawPageData(
        page=1,
        width=595.0,
        height=842.0,
        rotation=0,
        spans=[
            _hf_span("2024", 250, 52, 272, 62),  # 정수 전용 헤더 셀(쪽번호 후보로 제외)
            _hf_span("Alpha", 70, 77, 98, 87),
            _hf_span("100", 250, 77, 268, 87),
            _hf_span("Beta", 70, 95, 95, 105),
            _hf_span("200", 250, 95, 268, 105),
            _hf_span("7", 280, 15, 286, 25),  # 선에서 멀리 떨어진 실제 쪽번호
        ],
        lines=[RawVectorLine(x0=60.0, top=y, x1=340.0, bottom=y) for y in (70, 110)],
        rects=[],
        curves=[],
        images=[],
    )


def test_horizontal_ruled_region_protects_excluded_header_digit_above_first_rule() -> None:
    """제외된 정수 헤더 셀 없이 검증이 통과해도 그 셀은 보호 영역에 남아야 한다(단위 검증).

    수정 전에는 통과한 표의 영역이 첫 가로선(y=70)부터 시작해, 선 위 헤더 위치의 제외
    셀(y 중심 57)을 덮지 못했다. 영역 밖의 셀은 머리글/바닥글 판정에서 쪽번호로 삭제된다.
    """
    page = _header_digit_above_first_rule_page()

    # 헤더 셀(인덱스 0)과 먼 쪽번호(인덱스 5) 제외 → 본문 2행만으로 검증 통과
    partial = extract_ruled_tables(page, excluded_span_indices={0, 5})
    assert len(partial.tables) == 1
    header_span = page.spans[0]
    assert any(
        rect_contains_center(
            box,
            (header_span.x0, header_span.top, header_span.x1, header_span.bottom),
            margin=2.0,
        )
        for box in partial.consumed_table_boxes
    ), "첫 선 위 헤더 위치의 제외 셀이 보호 영역에 남아야 한다"

    # 선에서 멀리 떨어진(밴드 밖) 실제 쪽번호는 보호되지 않는다
    far_span = page.spans[5]
    assert not any(
        rect_contains_center(
            box, (far_span.x0, far_span.top, far_span.x1, far_span.bottom), margin=2.0
        )
        for box in partial.consumed_table_boxes
    )

    # 제외가 없으면 헤더 셀이 표에 그대로 포함된다
    full = extract_ruled_tables(page, excluded_span_indices=set())
    assert len(full.tables) == 1
    assert "2024" in full.tables[0].headers


# 페이지마다 다른 레이블: 상단 영역에 같은 서명이 같은 위치로 반복되면 확실한
# 머리글/바닥글로 제외되므로, 본문 레이블을 페이지별로 달리해 쪽번호 제외만 재현한다.
_E1_LABELS = (
    ("Alpha", "Beta"),
    ("Gamma", "Delta"),
    ("Epsilon", "Zeta"),
    ("Eta", "Theta"),
    ("Iota", "Kappa"),
)


def _top_rule_table_pages(*, extra_page_number: bool = False) -> list[_PdfPageSpec]:
    """상단 2선 가로선 표 + 첫 선 위 정수 헤더 셀(전부 지어낸 값)."""
    pages: list[_PdfPageSpec] = []
    for p_idx in range(_HF_TABLE_PAGES):
        pg = _PdfPageSpec()
        _add_running_header_footer(pg, p_idx + 1)
        if extra_page_number:
            # 첫 가로선(y=70)의 24pt 헤더 탐색 범위보다 멀리 위쪽의 실제 쪽번호
            pg.add_text(str(p_idx + 1), 280, 20, size=9.0)
        # 2선 가로선 표: 첫 가로선 y=70, 하단선 y=110
        pg.add_line(60, 70, 340, 70)
        pg.add_line(60, 110, 340, 110)
        # 정수 전용 헤더 셀: 상단 8%(<=67.36pt) 안 + 첫 선 위 24pt 안(기준선 60)
        pg.add_text("2024", 250, 60, size=10.0)
        left, right = _E1_LABELS[p_idx]
        pg.add_text(left, 70, 88, size=10.0)
        pg.add_text("100", 250, 88, size=10.0)
        pg.add_text(right, 70, 106, size=10.0)
        pg.add_text("200", 250, 106, size=10.0)
        pg.add_text("Daily Operations Summary", 60, 140, font="F2", size=14.0)
        for i in range(4):
            pg.add_text(
                f"Paragraph line {i + 1} describes the inventory workflow at site {p_idx + 1}.",
                60,
                180 + i * 30,
                size=10.5,
            )
        pages.append(pg)
    return pages


def test_top_zone_header_digit_above_first_rule_survives(tmp_path: Path) -> None:
    """첫 가로선 바로 위 정수 헤더 셀이 쪽번호 후보로 제외돼도 삭제되지 않는다.

    수정 전에는 셀 없이 통과한 표 영역이 셀을 덮지 못해 `2024`가 쪽번호로 삭제됐다.
    보호 영역이 셀을 덮으면 최종 탐지에서 셀이 표 헤더로 복원돼야 한다.
    """
    pdf_path = tmp_path / "top_rule_header_digit.pdf"
    pdf_path.write_bytes(_build_pdf_bytes(_top_rule_table_pages()))

    doc = parse_document(pdf_path, options=ParseOptions(extract_crops=False))

    for idx, page in enumerate(doc.pages):
        assert len(page.tables) == 1
        table = page.tables[0]
        assert table.strategy == ParseStrategy.HORIZONTAL_RULED_TABLE
        assert "2024" in table.headers
        left, right = _E1_LABELS[idx]
        assert table.rows == [[left, "100"], [right, "200"]]
        # 헤더 셀은 머리글/바닥글로 새지 않고, 실제 머리글·쪽번호는 계속 분리된다
        assert [b.text for b in page.header_footer_blocks] == [
            "Sample Inventory Report 2026",
            f"- {page.page} -",
        ]


def test_page_number_far_from_first_rule_is_still_removed(tmp_path: Path) -> None:
    """표의 선에서 멀리 떨어진 실제 쪽번호는 헤더 셀 보호와 무관하게 계속 제거된다.

    쪽번호는 첫 가로선의 24pt 헤더 탐색 범위(y >= 46) 밖(y 중심 ~17)에 있으므로
    보호 영역에 포함되지 않아야 한다.
    """
    pdf_path = tmp_path / "top_rule_far_page_number.pdf"
    pdf_path.write_bytes(_build_pdf_bytes(_top_rule_table_pages(extra_page_number=True)))

    doc = parse_document(pdf_path, options=ParseOptions(extract_crops=False))

    for idx, page in enumerate(doc.pages):
        assert [b.text for b in page.header_footer_blocks] == [
            str(page.page),
            "Sample Inventory Report 2026",
            f"- {page.page} -",
        ]
        assert len(page.tables) == 1
        assert "2024" in page.tables[0].headers
        left, right = _E1_LABELS[idx]
        assert page.tables[0].rows == [[left, "100"], [right, "200"]]
        body_text = "\n".join(b.text for b in page.blocks)
        assert "Paragraph line 1 describes" in body_text


# ---------------------------------------------------------------------------
# E-2. 거부된 열린 격자는 제외 스팬이 든 날개만 보호에 남긴다
# ---------------------------------------------------------------------------


def _open_grid_with_sandwiched_table_page() -> RawPageData:
    """거부된 열린 격자 + 그 안에 세로로 끼인 가로선 표(전부 지어낸 값).

    열린 격자: 가로선 y 200·216·320(x 60~540), 세로선 x=320·530. 왼쪽 날개(x 60~320)
    정수 셀은 전부 제외돼 열 복원에 실패하고(n_cols=1), 오른쪽 날개는 폭이 10pt뿐이라
    복원 대상이 아니어서 격자는 거부된다. 끼인 가로선 표(y 240·290, x 330~520)는
    세로로 격자 안에 있지만 가로선이 격자 세로선과 교차하지 않아 별도 표다.
    """
    lines = [RawVectorLine(x0=60.0, top=y, x1=540.0, bottom=y) for y in (200, 216, 320)]
    lines += [RawVectorLine(x0=x, top=200.0, x1=x, bottom=320.0) for x in (320, 530)]
    # 끼인 가로선 표의 가로선(격자 세로선 x=320·530과 교차하지 않음)
    lines += [RawVectorLine(x0=330.0, top=y, x1=520.0, bottom=y) for y in (240, 290)]
    return RawPageData(
        page=1,
        width=595.0,
        height=842.0,
        rotation=0,
        spans=[
            _hf_span("11", 70, 202, 81, 212),  # 왼쪽 날개 정수 셀(제외)
            _hf_span("22", 70, 240, 81, 250),  # 왼쪽 날개 정수 셀(제외)
            _hf_span("Gamma", 335, 250, 370, 260),  # 끼인 표 1행
            _hf_span("300", 480, 250, 498, 260),
            _hf_span("Delta", 335, 270, 367, 280),  # 끼인 표 2행
            _hf_span("400", 480, 270, 498, 280),
        ],
        lines=lines,
        rects=[],
        curves=[],
        images=[],
    )


def test_rejected_open_grid_keeps_only_wings_with_excluded_spans() -> None:
    """거부된 열린 격자의 보호 영역은 제외 스팬이 든 날개만 남기고, 끼인 표는 탐지돼야 한다.

    수정 전에는 보호 영역이 전체 폭(x 60~540)이라 그 안의 끼인 가로선 표 가로선이
    후보에서 빠져 표가 탐지되지 않았다. 왼쪽 날개(x 60~320)만 남기면 끼인 표(x 330~520)
    가로선은 후보에 남아 표가 복원된다. 제외된 왼쪽 날개 정수 셀은 계속 보호된다.
    """
    page = _open_grid_with_sandwiched_table_page()

    ruled = extract_ruled_tables(page, excluded_span_indices={0, 1})
    # 거부된 격자의 보호 영역은 전체 폭(x 60~540)이 아니라 제외 스팬이 든 왼쪽 날개만 남는다
    assert (60.0, 200.0, 320.0, 320.0) in ruled.consumed_table_boxes
    assert (60.0, 200.0, 540.0, 320.0) not in ruled.consumed_table_boxes
    for idx in (0, 1):
        sp = page.spans[idx]
        assert any(
            rect_contains_center(box, (sp.x0, sp.top, sp.x1, sp.bottom), margin=2.0)
            for box in ruled.consumed_table_boxes
        ), "제외된 날개 정수 셀은 계속 보호돼야 한다"

    # 끼인 가로선 표는 자체 영역으로 탐지돼야 한다
    sandwiched = [t for t in ruled.tables if t.strategy == ParseStrategy.HORIZONTAL_RULED_TABLE]
    assert len(sandwiched) == 1
    assert [cell.text for cell in sandwiched[0].cells] == ["Gamma", "300", "Delta", "400"]
    assert sandwiched[0].bbox.x0 == pytest.approx(330.0)
    assert sandwiched[0].bbox.top == pytest.approx(240.0)
    assert sandwiched[0].bbox.x1 == pytest.approx(520.0)
    assert sandwiched[0].bbox.bottom == pytest.approx(290.0)
