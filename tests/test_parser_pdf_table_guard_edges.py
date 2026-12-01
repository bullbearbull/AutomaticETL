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
from autoetl.parser.pdf.geometry import (
    RawPageData,
    RawTextSpan,
    RawVectorLine,
    RawVectorRect,
    estimate_text_width,
    rect_contains_center,
)
from autoetl.parser.pdf.tables import (
    TableDetectionResult,
    _clipped_cell_guard_box,
    _collect_axis_segments,
    _group_horizontal_rules,
    _header_digit_guard_boxes,
    _HSeg,
    _is_other_table_cluster,
    _is_rect_box_pair,
    _same_row_extent,
    _split_rule_group_by_provenance,
    _VSeg,
    extract_ruled_tables,
)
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
# `_HF_TABLE_PAGES`가 커져도 IndexError가 나지 않도록 쪽마다 고유한 (숫자 없는) 단어를
# 생성한다. 숫자를 붙이면 정규화 서명이 반복돼 머리글로 제외되므로 문자만 사용한다.
_E1_WORD_POOL = (
    "Alpha",
    "Beta",
    "Gamma",
    "Delta",
    "Epsilon",
    "Zeta",
    "Eta",
    "Theta",
    "Iota",
    "Kappa",
    "Lambda",
    "Mu",
    "Nu",
    "Xi",
    "Omicron",
    "Pi",
    "Rho",
    "Sigma",
    "Tau",
    "Upsilon",
    "Phi",
    "Chi",
    "Psi",
    "Omega",
)


def _e1_labels(p_idx: int) -> tuple[str, str]:
    """쪽 인덱스에 대해 서로 다른 (그리고 쪽 간에도 다른) 레이블 두 개를 만든다."""

    def word(k: int) -> str:
        base = _E1_WORD_POOL[k % len(_E1_WORD_POOL)]
        suffix = k // len(_E1_WORD_POOL)
        # 풀을 넘어서면 숫자 없이 문자 접미사로 고유성을 유지한다.
        return base if suffix == 0 else f"{base}{chr(ord('A') + (suffix - 1) % 26)}"

    return word(2 * p_idx), word(2 * p_idx + 1)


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
        left, right = _e1_labels(p_idx)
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
        left, right = _e1_labels(idx)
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
        left, right = _e1_labels(idx)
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
    assert (60.0, 200.0, 540.0, 336.0) not in ruled.consumed_table_boxes, (
        "아래 표 선 군집이 보이면 전체 폭 보호 상자는 남지 않아야 한다"
    )
    assert (60.0, 200.0, 540.0, 320.0) not in ruled.consumed_table_boxes
    assert (60.0, 200.0, 320.0, 320.0) in ruled.consumed_table_boxes, (
        "제외 스팬이 든 좁힌 왼쪽 날개 보호 상자가 실제로 있어야 한다"
    )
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


# ---------------------------------------------------------------------------
# E-1 후속: 보호 조건을 맨숫자(정수) 칸으로 한정하고 실제 쪽번호와 구분한다
# ---------------------------------------------------------------------------


def _two_rule_page(spans: list[RawTextSpan]) -> RawPageData:
    """첫 가로선 y=70, 하단선 y=110(x 60~340)의 2선 가로선 표 페이지."""
    return RawPageData(
        page=1,
        width=595.0,
        height=842.0,
        rotation=0,
        spans=spans,
        lines=[RawVectorLine(x0=60.0, top=y, x1=340.0, bottom=y) for y in (70, 110)],
        rects=[],
        curves=[],
        images=[],
    )


def _body_spans() -> list[RawTextSpan]:
    return [
        _hf_span("Alpha", 70, 77, 98, 87),
        _hf_span("100", 250, 77, 268, 87),
        _hf_span("Beta", 70, 95, 95, 105),
        _hf_span("200", 250, 95, 268, 105),
    ]


@pytest.mark.parametrize("decorated", ["Page 1", "- 1 -", "1/5", "3 쪽"])
def test_decorated_page_number_above_first_rule_is_not_protected(decorated: str) -> None:
    """꾸민 쪽 번호 표기(`Page 1` 등)는 첫 선 위 헤더 위치라도 보호하지 않는다(1-a).

    수정 전에는 `_PAGE_NUM_ONLY_RE`가 이런 표기까지 일치시켜 보호 영역에 남겨, 쪽번호가
    표 머리글/본문으로 새어 들어왔다. 맨숫자(정수) 칸만 보호해야 한다.
    """
    page = _two_rule_page([_hf_span(decorated, 250, 52, 285, 62), *_body_spans()])

    ruled = extract_ruled_tables(page, excluded_span_indices={0})
    assert len(ruled.tables) == 1
    sp = page.spans[0]
    assert not any(
        rect_contains_center(box, (sp.x0, sp.top, sp.x1, sp.bottom), margin=2.0)
        for box in ruled.consumed_table_boxes
    ), "꾸민 쪽번호 표기는 보호 영역에 남으면 안 된다"


def test_bare_integer_header_cell_above_first_rule_still_protected() -> None:
    """맨숫자 헤더 셀은 계속 보호된다(1-a 회귀 방지)."""
    page = _two_rule_page([_hf_span("2024", 250, 52, 272, 62), *_body_spans()])
    ruled = extract_ruled_tables(page, excluded_span_indices={0})
    assert len(ruled.tables) == 1
    sp = page.spans[0]
    assert any(
        rect_contains_center(box, (sp.x0, sp.top, sp.x1, sp.bottom), margin=2.0)
        for box in ruled.consumed_table_boxes
    )


def _near_rule_page_number_pages() -> list[_PdfPageSpec]:
    """2선 가로선 표 + 첫 선 위 15pt의 실제 쪽번호(가운데 정렬, 열과 무관) + 정수 헤더 셀."""
    pages: list[_PdfPageSpec] = []
    for p_idx in range(_HF_TABLE_PAGES):
        pg = _PdfPageSpec()
        _add_running_header_footer(pg, p_idx + 1)
        pg.add_line(60, 70, 340, 70)
        pg.add_line(60, 110, 340, 110)
        # 정수 헤더 셀: 숫자 열(x=250)과 정렬 → 보호되어 머리글로 남는다.
        pg.add_text("2024", 250, 60, size=10.0)
        # 실제 쪽번호: 첫 선(y=70) 위 ~15pt, 페이지 가운데(x=290) → 열과 무관해 제거돼야 한다.
        pg.add_text(str(p_idx + 1), 290, 55, size=9.0)
        left, right = _e1_labels(p_idx)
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


def test_page_number_just_above_first_rule_is_removed(tmp_path: Path) -> None:
    """첫 선 위 10~20pt의 실제 쪽번호는 보호되지 않고 제거된다(1-b).

    수정 전에는 밴드 안 쪽번호라는 이유만으로 보호돼 표 머리글/본문으로 들어왔다.
    표 열 위치와 맞지 않는(가운데 정렬) 맨숫자 칸은 쪽번호로 제거돼야 한다.
    """
    pdf_path = tmp_path / "near_rule_page_number.pdf"
    pdf_path.write_bytes(_build_pdf_bytes(_near_rule_page_number_pages()))

    doc = parse_document(pdf_path, options=ParseOptions(extract_crops=False))

    for idx, page in enumerate(doc.pages):
        assert len(page.tables) == 1
        table = page.tables[0]
        assert "2024" in table.headers
        left, right = _e1_labels(idx)
        assert table.rows == [[left, "100"], [right, "200"]]
        hf_texts = [b.text for b in page.header_footer_blocks]
        assert str(page.page) in hf_texts, "첫 선 위 실제 쪽번호는 머리글/바닥글로 분리돼야 한다"
        body_text = "\n".join(b.text for b in page.blocks)
        assert "Paragraph line 1 describes" in body_text


def test_merged_header_line_above_first_rule_still_protected() -> None:
    """헤더 칸이 이웃 칸과 한 줄로 합쳐져도 보호된다(1-c).

    수정 전에는 보호 상자가 칸 하나 크기라, 합쳐진 줄의 중심이 상자 밖에 놓여 보호되지
    않았다. 보호 상자를 행 띠(열 구간)로 넓혀 합쳐진 줄도 덮어야 한다.
    """
    # 좁은 정수 칸 `7`(x 250~255.6)이 이웃 레이블 `Total`(x 260~285)과 한 줄로 합쳐진다.
    page = _two_rule_page(
        [
            _hf_span("7", 250, 52, 255.6, 62),
            _hf_span("Total", 260, 52, 285, 62),
            *_body_spans(),
        ]
    )
    ruled = extract_ruled_tables(page, excluded_span_indices={0, 1})
    assert len(ruled.tables) == 1
    merged_line_box = (250.0, 52.0, 285.0, 62.0)
    assert any(
        rect_contains_center(box, merged_line_box, margin=2.0) for box in ruled.consumed_table_boxes
    ), "합쳐진 헤더 줄의 중심이 보호 영역 안에 있어야 한다"


# ---------------------------------------------------------------------------
# E-2 후속: 거절된 열린 격자 보호 영역 좁히기 조건 강화
# ---------------------------------------------------------------------------


def _open_grid_lines(v_xs: tuple[float, ...]) -> list[RawVectorLine]:
    lines = [RawVectorLine(x0=60.0, top=y, x1=540.0, bottom=y) for y in (200, 216, 320)]
    lines += [RawVectorLine(x0=x, top=200.0, x1=x, bottom=320.0) for x in v_xs]
    return lines


def _sandwiched_table_lines() -> list[RawVectorLine]:
    return [RawVectorLine(x0=330.0, top=y, x1=520.0, bottom=y) for y in (240, 290)]


def test_single_stray_line_does_not_narrow_open_grid_guard() -> None:
    """격자 소속이 아닌 가로선 하나만으로는 보호 영역을 좁히지 않는다(2-a).

    수정 전에는 외톨이 가로선(테두리 가장자리·구분선) 하나만 있어도 좁혀져, 가운데 열의
    제외 칸이 보호를 잃고 삭제됐다. 다른 표의 선 묶음(겹치는 x 범위의 2개 이상 가로선)이
    있을 때만 좁혀야 한다.
    """
    lines = _open_grid_lines((320.0, 530.0))
    # 외톨이 가로선 하나(끼인 표가 아님: 세로선과 교차하지 않고 혼자다)
    lines += [RawVectorLine(x0=330.0, top=260.0, x1=520.0, bottom=260.0)]
    page = RawPageData(
        page=1,
        width=595.0,
        height=842.0,
        rotation=0,
        spans=[
            _hf_span("11", 70, 202, 81, 212),  # 왼쪽 날개 제외 칸
            _hf_span("22", 70, 240, 81, 250),  # 왼쪽 날개 제외 칸
            _hf_span("33", 400, 202, 411, 212),  # 가운데 열 제외 칸
        ],
        lines=lines,
        rects=[],
        curves=[],
        images=[],
    )
    ruled = extract_ruled_tables(page, excluded_span_indices={0, 1, 2})
    # 외톨이 선만으로는 좁히지 않으므로 전체 폭 보호가 유지되고 가운데 열 칸도 보호된다
    assert (60.0, 200.0, 540.0, 320.0) in ruled.consumed_table_boxes, (
        "외톨이 선 하나로는 보호 영역을 좁히지 않아야 한다"
    )
    sp = page.spans[2]
    assert any(
        rect_contains_center(box, (sp.x0, sp.top, sp.x1, sp.bottom), margin=2.0)
        for box in ruled.consumed_table_boxes
    ), "가운데 열의 제외 칸이 보호돼야 한다"


def test_narrow_wing_excluded_cell_stays_protected_when_narrowing() -> None:
    """날개 폭이 25pt 미만이어도 그 안의 제외 칸은 보호된다(2-a).

    수정 전에는 좁힐 때 폭>=25pt 날개만 보호 상자로 남겨, 좁은 날개(오른쪽 15pt)의 제외
    칸이 보호 밖으로 빠졌다.
    """
    lines = _open_grid_lines((320.0, 525.0))  # 오른쪽 날개 x 525~540 = 15pt(<25)
    lines += _sandwiched_table_lines()
    page = RawPageData(
        page=1,
        width=595.0,
        height=842.0,
        rotation=0,
        spans=[
            _hf_span("11", 70, 202, 81, 212),  # 왼쪽 날개 제외 칸
            _hf_span("22", 70, 240, 81, 250),  # 왼쪽 날개 제외 칸
            _hf_span("99", 528, 202, 539, 212),  # 좁은 오른쪽 날개 제외 칸
            _hf_span("Gamma", 335, 250, 370, 260),
            _hf_span("300", 480, 250, 498, 260),
            _hf_span("Delta", 335, 270, 367, 280),
            _hf_span("400", 480, 270, 498, 280),
        ],
        lines=lines,
        rects=[],
        curves=[],
        images=[],
    )
    ruled = extract_ruled_tables(page, excluded_span_indices={0, 1, 2})
    sp = page.spans[2]
    assert any(
        rect_contains_center(box, (sp.x0, sp.top, sp.x1, sp.bottom), margin=2.0)
        for box in ruled.consumed_table_boxes
    ), "좁은 날개의 제외 칸도 보호돼야 한다"
    # 끼인 표는 계속 탐지된다
    sandwiched = [t for t in ruled.tables if t.strategy == ParseStrategy.HORIZONTAL_RULED_TABLE]
    assert len(sandwiched) == 1


def test_narrowing_keeps_middle_column_excluded_cell_protected() -> None:
    """날개와 가운데 열 둘 다 제외 칸이 있으면 좁힐 때 가운데 열 칸도 보호한다(2-b).

    수정 전에는 좁히면 날개만 보호에 남아 가운데 열의 제외 숫자 칸이 삭제됐다. 관계없는
    선 묶음 때문에 표 데이터가 지워지면 안 된다.
    """
    lines = _open_grid_lines((320.0, 530.0))
    lines += _sandwiched_table_lines()
    page = RawPageData(
        page=1,
        width=595.0,
        height=842.0,
        rotation=0,
        spans=[
            _hf_span("11", 70, 202, 81, 212),  # 왼쪽 날개 제외 칸
            _hf_span("22", 70, 240, 81, 250),  # 왼쪽 날개 제외 칸
            _hf_span("33", 400, 202, 411, 212),  # 가운데 열 제외 칸(끼인 표 위쪽 행)
            _hf_span("Gamma", 335, 250, 370, 260),
            _hf_span("300", 480, 250, 498, 260),
            _hf_span("Delta", 335, 270, 367, 280),
            _hf_span("400", 480, 270, 498, 280),
        ],
        lines=lines,
        rects=[],
        curves=[],
        images=[],
    )
    ruled = extract_ruled_tables(page, excluded_span_indices={0, 1, 2})
    sp = page.spans[2]
    assert any(
        rect_contains_center(box, (sp.x0, sp.top, sp.x1, sp.bottom), margin=2.0)
        for box in ruled.consumed_table_boxes
    ), "가운데 열의 제외 칸도 보호돼야 한다"
    # 끼인 표는 자체 영역으로 탐지돼야 한다(보호가 끼인 표를 가로막지 않음)
    sandwiched = [t for t in ruled.tables if t.strategy == ParseStrategy.HORIZONTAL_RULED_TABLE]
    assert len(sandwiched) == 1
    assert [cell.text for cell in sandwiched[0].cells] == ["Gamma", "300", "Delta", "400"]


def test_rejected_grid_outer_lines_not_reused_by_inner_table() -> None:
    """거절된 격자의 바깥 가로선은 안쪽 표 선과 묶이지 않는다(2-c).

    세로선 하나를 x=100으로 옮기면 왼쪽 날개가 좁아져, 수정 전에는 격자 바깥 가로선
    (x 60~540)이 가로선 표 후보에 남아 안쪽 표 선과 묶여 안쪽 표가 너무 넓은 영역
    (60,200,540,320)을 받았다. 선 후보 제외와 글자 보호 영역은 따로 판정해야 한다.
    """
    lines = _open_grid_lines((100.0, 530.0))
    lines += _sandwiched_table_lines()
    page = RawPageData(
        page=1,
        width=595.0,
        height=842.0,
        rotation=0,
        spans=[
            _hf_span("11", 70, 202, 81, 212),  # 왼쪽 날개(x 60~100) 제외 칸
            _hf_span("22", 70, 240, 81, 250),
            _hf_span("Gamma", 335, 250, 370, 260),
            _hf_span("300", 480, 250, 498, 260),
            _hf_span("Delta", 335, 270, 367, 280),
            _hf_span("400", 480, 270, 498, 280),
        ],
        lines=lines,
        rects=[],
        curves=[],
        images=[],
    )
    ruled = extract_ruled_tables(page, excluded_span_indices={0, 1})
    sandwiched = [t for t in ruled.tables if t.strategy == ParseStrategy.HORIZONTAL_RULED_TABLE]
    assert len(sandwiched) == 1
    assert sandwiched[0].bbox.x0 == pytest.approx(330.0)
    assert sandwiched[0].bbox.top == pytest.approx(240.0)
    assert sandwiched[0].bbox.x1 == pytest.approx(520.0)
    assert sandwiched[0].bbox.bottom == pytest.approx(290.0)
    assert [cell.text for cell in sandwiched[0].cells] == ["Gamma", "300", "Delta", "400"]


# ---------------------------------------------------------------------------
# 후속: 잘린 칸 보호 상자는 칸이 이웃과 한 줄로 합쳐져도 줄 중심을 덮는다
# ---------------------------------------------------------------------------


def _clipped_cell_page() -> RawPageData:
    """거부된 열린 격자 + 세로로 맞붙은 테두리 사각형 셀로 만든 다른 표 페이지.

    격자: 가로선 y 200·260·336(x 60~540), 세로선 x 200·528. 왼쪽 날개(x 60~200)에 제외
    칸이 있고 가운데 열 `33`이 제외돼 격자가 거부된다. 다른 표는 테두리 사각형 셀 2개를
    세로로 맞붙여 만든 안쪽 표(y 290~330)로, 격자 세로선과 교차하지 않는 별도
    컴포넌트다. 가운데 열 제외 칸 `33`(x 400~411)의 행 띠 아래에 안쪽 표의 위 변(y=290)이
    걸리고, 칸 바로 오른쪽의 넓은 레이블 `North`(같은 행)와 한 줄로 합쳐져 줄 중심이 칸
    오른쪽 끝을 넘는다(전부 지어낸 값).
    """
    return RawPageData(
        page=1,
        width=595.0,
        height=842.0,
        rotation=0,
        spans=[
            _hf_span("11", 70, 202, 81, 212),  # 왼쪽 날개 제외 칸
            _hf_span("22", 70, 240, 81, 250),  # 왼쪽 날개 제외 칸
            _hf_span("33", 400, 260, 411, 270),  # 가운데 열 제외 칸
            _hf_span("North", 430, 260, 465, 270),  # 같은 줄 이웃 레이블(보호 대상 아님)
            _hf_span("Gamma", 340, 292, 375, 302),
            _hf_span("Delta", 340, 316, 373, 326),
        ],
        lines=[
            *(RawVectorLine(x0=60.0, top=y, x1=540.0, bottom=y) for y in (200, 260, 336)),
            RawVectorLine(x0=200.0, top=200.0, x1=200.0, bottom=336.0),
            RawVectorLine(x0=528.0, top=200.0, x1=528.0, bottom=336.0),
        ],
        rects=[
            RawVectorRect(x0=330.0, top=290.0, x1=390.0, bottom=304.0),  # 안쪽 표 1행 셀
            RawVectorRect(x0=390.0, top=290.0, x1=460.0, bottom=304.0),  # 안쪽 표 1행 셀
            RawVectorRect(x0=330.0, top=306.0, x1=460.0, bottom=328.0),  # 안쪽 표 2행 셀
        ],
        curves=[],
        images=[],
    )


def test_clipped_cell_guard_covers_merged_line_center() -> None:
    """잘린 칸 보호 상자는 칸이 이웃과 한 줄로 합쳐져도 합쳐진 줄 중심을 덮는다(2-f).

    수정 전에는 상자의 위·아래가 다른 표 가로선의 y와 같아 `covers_line_center`가 늘 참이었고,
    상자를 칸 하나 크기로 되돌렸다. 칸이 넓은 이웃 레이블과 한 줄로 합쳐지면 줄 중심이 칸
    밖으로 나가 보호를 잃고 칸이 삭제됐다. 가로선 사이 띠는 안쪽으로 줄여 유지하되 칸과
    같은 줄 이웃까지 가로로 넓혀 줄 중심을 덮어야 한다.
    """
    page = _clipped_cell_page()
    # 실제 수집 결과에서 안쪽 표(테두리 사각형 셀 2개)의 가로선 3개를 쓴다
    h_segs, _, _ = _collect_axis_segments(page)
    lines = [h for h in h_segs if h.length < 200.0 and 280.0 <= h.y <= 330.0]
    assert len(lines) == 3, f"안쪽 표 가로선 3개가 필요: {lines}"
    cell = page.spans[2]
    neighbor = page.spans[3]
    cell_box = (400.0, 260.0, 528.0, 336.0)
    box = _clipped_cell_guard_box(cell, cell_box, lines, same_row_spans=page.spans)
    merged_line = (cell.x0, cell.top, neighbor.x1, neighbor.bottom)
    assert (cell.x0 + neighbor.x1) / 2.0 > cell.x1, "줄 중심이 칸 오른쪽 끝을 넘어야 함"
    assert rect_contains_center(box, merged_line, margin=2.0), (
        "칸과 이웃이 합쳐진 줄의 중심이 보호 상자 안에 있어야 한다"
    )
    for h in lines:
        assert not rect_contains_center(box, (h.x0, h.y, h.x1, h.y), margin=0.0), (
            "다른 표 가로선의 중심은 덮지 않아야 한다"
        )
    # 띠는 선 사이로 잘려 칸 원래 상자보다 낮고, 아래 경계는 선 y가 아니라 그 안쪽이다
    assert box[3] < cell_box[3]
    assert all(box[3] < h.y for h in lines if h.y >= cell.y_center)

    # 추출 경로에서도 안쪽 표 선 군집 때문에 전체 폭 보호 상자가 남지 않고, 칸 중심은 보호된다
    ruled = extract_ruled_tables(page, excluded_span_indices={0, 1, 2})
    assert (60.0, 200.0, 540.0, 336.0) not in ruled.consumed_table_boxes
    assert any(
        rect_contains_center(b, (cell.x0, cell.top, cell.x1, cell.bottom), margin=2.0)
        for b in ruled.consumed_table_boxes
    ), "가운데 열 제외 칸의 중심은 보호돼야 한다"
    assert len(ruled.tables) == 1, "안쪽 표(사각형 셀 2개)는 자체 표로 탐지돼야 한다"


def test_clipped_cell_widened_guard_compares_vertical_center() -> None:
    """칸 상자를 넓힐 때 세로 중심을 가로 범위와 비교해 넓히기를 건너뛰면 안 된다(2-h).

    칸(x 400~411, y 260~270)에 오른쪽 레이블(x 418~470)이 한 줄로 붙고, 행 띠를 자르는
    다른 표 가로선 y=252가 있어 칸 상자 끝이 x=420에서 잘린다. 수정 전에는 칸의 세로 중심
    cy(=265)를 가로 범위(`widened[0]`~`widened[2]` = 399~471)와 비교해, 265가 그 밖이라
    넓히기를 건너뛰고 x 400~420 상자를 돌려줬다. 그래서 합쳐진 줄 중심(x~435)이 보호 상자
    밖으로 나갔다.
    """
    cell = _hf_span("7", 400, 260, 411, 270)
    neighbor = _hf_span("Total", 418, 260, 470, 270)
    clip_line = _HSeg(y=252.0, x0=330.0, x1=520.0)
    box = _clipped_cell_guard_box(
        cell, (400.0, 255.0, 420.0, 280.0), [clip_line], same_row_spans=[cell, neighbor]
    )
    merged_line = (cell.x0, cell.top, neighbor.x1, neighbor.bottom)
    assert (cell.x0 + neighbor.x1) / 2.0 > 420.0, "줄 중심이 잘린 칸 상자 끝을 넘어야 함"
    assert rect_contains_center(box, merged_line, margin=2.0), (
        "칸과 이웃이 합쳐진 줄의 중심이 보호 상자 안에 있어야 한다"
    )
    assert not rect_contains_center(box, (clip_line.x0, 252.0, clip_line.x1, 252.0), margin=0.0)


def _wide_open_grid_page(middle_top: float) -> RawPageData:
    """거절되는 넓은 열린 격자 + 안에 세로로 끼인 가로선 표(전부 지어낸 값).

    넓은 페이지(720pt)에서 가로선(y 200·216·320, x 60~640)이 끼인 표(가로선 y 240·290,
    x 330~520)보다 120pt 이상 길어야 가로선 표 후보 조건을 만족한다. `middle_top`은 가운데
    열 제외 칸 `33`의 위쪽 좌표로, 아래 가로선(y=290)이 그 칸의 행 띠(290~320)에 걸린다.
    """
    lines = [RawVectorLine(x0=60.0, top=y, x1=640.0, bottom=y) for y in (200, 216, 320)]
    lines += [RawVectorLine(x0=x, top=200.0, x1=x, bottom=320.0) for x in (320, 620)]
    lines += _sandwiched_table_lines()
    return RawPageData(
        page=1,
        width=720.0,
        height=842.0,
        rotation=0,
        spans=[
            _hf_span("11", 70, 202, 81, 212),  # 왼쪽 날개 제외 칸
            _hf_span("22", 70, 240, 81, 250),  # 왼쪽 날개 제외 칸
            _hf_span("33", 400, middle_top, 411, middle_top + 10),  # 가운데 열 제외 칸
            _hf_span("Gamma", 340, 252, 380, 262),
            _hf_span("300", 425, 252, 443, 262),
            _hf_span("Delta", 340, 270, 380, 280),
            _hf_span("400", 425, 270, 443, 280),
        ],
        lines=lines,
        rects=[],
        curves=[],
        images=[],
    )


def test_middle_cell_in_band_of_horizontal_line_keeps_center_protected() -> None:
    """가운데 열 제외 칸의 행 띠에 다른 표 가로선이 걸려도 칸 중심은 보호된다(2-d).

    `33` 칸의 행 띠(y 290~320)에 끼인 표의 아래 가로선(y=290)이 있으면, 칸 상자를 그대로
    쓰면 가로선 중심을 덮어 끼인 표 탐지를 막게 된다. 수정 전에는 이런 칸 상자를 아예
    건너뛰어 칸 중심(y=305)이 어떤 보호 상자에도 들어가지 않아 지워졌다. 상자를 행 띠
    안에서 가로선 위쪽으로 자르거나 칸 영역만 남겨 칸 중심을 보호하면서, 끼인 표는 여전히
    자기 영역(가로선 y 240~290)으로 탐지돼야 한다.
    """
    page = _wide_open_grid_page(middle_top=300.0)
    ruled = extract_ruled_tables(page, excluded_span_indices={0, 1, 2})
    sp = page.spans[2]
    assert any(
        rect_contains_center(box, (sp.x0, sp.top, sp.x1, sp.bottom), margin=2.0)
        for box in ruled.consumed_table_boxes
    ), "다른 표 가로선과 겹쳐도 가운데 열 제외 칸의 중심은 보호돼야 한다"
    # 끼인 표는 여전히 자기 영역(y 240~290)의 별도 표로 탐지된다
    sandwiched = [t for t in ruled.tables if t.strategy == ParseStrategy.HORIZONTAL_RULED_TABLE]
    assert len(sandwiched) == 1
    assert sandwiched[0].bbox.x0 == pytest.approx(330.0)
    assert sandwiched[0].bbox.top == pytest.approx(240.0)
    assert sandwiched[0].bbox.x1 == pytest.approx(520.0)
    assert sandwiched[0].bbox.bottom == pytest.approx(290.0)
    assert [cell.text for cell in sandwiched[0].cells] == ["Gamma", "300", "Delta", "400"]
    # 칸 중심을 덮는 작은 보호 상자는 어느 다른 표 가로선의 중심도 덮지 않는다
    line_centers = [(330.0, 240.0, 520.0, 240.0), (330.0, 290.0, 520.0, 290.0)]
    for box in ruled.consumed_table_boxes:
        if (sp.x0, sp.top, sp.x1, sp.bottom) != box:
            continue
        for line_box in line_centers:
            assert not rect_contains_center(box, line_box, margin=0.0)


# 넓은 레이블과 한 줄로 합쳐지는 좁은 정수 헤더 칸: 표선이 합쳐진 줄보다 길어야 헤더 줄이
# 표 영역 안에 있다.
_WIDE_LABEL = "Total amount"
_WIDE_LABEL_X1 = 256.0 + estimate_text_width(_WIDE_LABEL, 10.0)


def _wide_merged_header_page(*extra: RawTextSpan) -> RawPageData:
    """첫 가로선 y=70, 하단선 y=110(x 60~460)의 표 + 좁은 `7` 칸과 넓은 레이블 헤더."""
    return RawPageData(
        page=1,
        width=595.0,
        height=842.0,
        rotation=0,
        spans=[
            _hf_span("7", 250, 52, 255.6, 62),
            _hf_span(_WIDE_LABEL, 256.0, 52, _WIDE_LABEL_X1, 62),
            *extra,
            _hf_span("Alpha", 70, 77, 98, 87),
            _hf_span("100", 250, 77, 268, 87),
            _hf_span("300", 420, 77, 438, 87),
            _hf_span("Beta", 70, 95, 95, 105),
            _hf_span("200", 250, 95, 268, 105),
            _hf_span("400", 420, 95, 438, 105),
        ],
        lines=[RawVectorLine(x0=60.0, top=y, x1=460.0, bottom=y) for y in (70, 110)],
        rects=[],
        curves=[],
        images=[],
    )


def test_wide_merged_header_line_above_first_rule_still_protected() -> None:
    """보호 칸과 이웃 레이블이 길어 합쳐진 줄 중심이 열 구간 밖에 있어도 보호된다(1-d).

    좁은 정수 칸 `7`(x 250~255.6)의 열 구간은 오른쪽 끝이 x=269에서 끊긴다. 이웃 레이블
    `Total amount`(x 256~315.8)와 한 줄로 합쳐지면 줄 중심(x~285.9)이 그 끝을 넘는다.
    수정 전에는 상자를 열 구간까지만 넓혀 합쳐진 줄 중심이 상자 오른쪽 끝을 넘어 보호되지
    않았다. 한 줄로 합쳐질 수 있는 같은 행 이웃까지 넓혀야 한다.
    """
    page = _wide_merged_header_page()
    ruled = extract_ruled_tables(page, excluded_span_indices={0, 1})
    assert len(ruled.tables) == 1
    merged_line_box = (250.0, 52.0, _WIDE_LABEL_X1, 62.0)
    line_center = (merged_line_box[0] + merged_line_box[2]) / 2.0
    assert line_center > 269.0, "줄 중심이 열 구간 끝을 넘어야 함"
    assert any(
        rect_contains_center(box, merged_line_box, margin=2.0) for box in ruled.consumed_table_boxes
    ), "넓게 합쳐진 헤더 줄의 중심이 보호 영역 안에 있어야 한다"


@pytest.mark.parametrize("pn_center", [285.0, 292.5, 300.0])
def test_wide_header_label_does_not_protect_centered_page_number(pn_center: float) -> None:
    """넓은 헤더 레이블이 있어도 가운데 정렬 쪽번호는 보호되지 않는다(1-d 회귀 방지).

    이웃을 넓혀 헤더 줄을 보호하더라도, 표 열과 무관한 맨숫자 쪽번호(가운데 정렬 부근,
    이웃 사이 간격 10pt 이상)는 보호 범위에 섞이지 않아야 한다.
    """
    page = _wide_merged_header_page(
        _hf_span("1", pn_center - 2.8, 55, pn_center + 2.8, 65),
    )
    ruled = extract_ruled_tables(page, excluded_span_indices={0, 1, 2})
    assert len(ruled.tables) == 1
    digits = page.spans[0]
    assert any(
        rect_contains_center(box, (digits.x0, digits.top, digits.x1, digits.bottom), margin=2.0)
        for box in ruled.consumed_table_boxes
    ), "표 열과 정렬된 헤더 정수 칸은 보호돼야 한다"
    pn = page.spans[2]
    assert not any(
        rect_contains_center(box, (pn.x0, pn.top, pn.x1, pn.bottom), margin=2.0)
        for box in ruled.consumed_table_boxes
    ), "가운데 정렬 쪽번호는 보호되면 안 된다"


# ---------------------------------------------------------------------------
# 후속: 멀리 떨어진 꾸민 쪽번호는 헤더 칸과 한 줄로 합쳐지지 않는다
# ---------------------------------------------------------------------------

# 같은 행이지만 넓은 헤더 레이블과 30pt 넘게 떨어져 한 줄로 합쳐질 수 없는 꾸민 쪽번호 표기
_FAR_DECORATED_PAGE_NUMBERS = ("Page 1", "- 1 -", "1/5")


def _far_page_number_page(decorated: str, pn_x1: float) -> tuple[RawPageData, RawTextSpan]:
    """넓은 헤더 레이블 + 오른쪽 멀리 꾸민 쪽번호를 가진 2선 가로선 표(전부 지어낸 값).

    `7` 칸(열 구간 x 250~269)의 헤더 레이블 `Total amount`가 x=330 근처에서 끝나므로, 그보다
    오른쪽(`pn_x1` >= 330)의 쪽번호는 한 줄 병합 간격(30pt) 밖이다. `pn_x1` < 330이면 이웃과
    한 줄로 합쳐질 수 있어 보호 범위에 들어가야 한다.
    """
    pn = _hf_span(decorated, pn_x1 - 26.0, 52, pn_x1, 62)
    page = _wide_merged_header_page(pn)
    return page, pn


def _covered(ruled: TableDetectionResult, sp: RawTextSpan) -> bool:
    return any(
        rect_contains_center(box, (sp.x0, sp.top, sp.x1, sp.bottom), margin=2.0)
        for box in ruled.consumed_table_boxes
    )


@pytest.mark.parametrize("decorated", _FAR_DECORATED_PAGE_NUMBERS)
def test_far_decorated_page_number_is_not_pulled_into_header_guard(decorated: str) -> None:
    """같은 행이지만 한 줄로 합쳐질 수 없는 꾸민 쪽번호는 헤더 보호 상자에 끌려오지 않는다(1-e).

    수정 전에는 같은 행 이웃을 세로 거리만으로 골라, 헤더 레이블에서 70pt 넘게 떨어진
    `Page 1`·`- 1 -`·`1/5`까지 보호 범위에 넣어 보호 상자가 x~426까지 늘어났다. 한 줄로
    합쳐질 수 없는 이웃은 줄 범위·줄 중심 계산에서 빼야 한다.
    """
    page, pn = _far_page_number_page(decorated, pn_x1=400.0)
    ruled = extract_ruled_tables(page, excluded_span_indices={0, 1, 2})
    assert len(ruled.tables) == 1
    header_boxes = [box for box in ruled.consumed_table_boxes if box[1] < 70.0]
    assert any(
        box[0] <= page.spans[0].x0 and box[2] <= _WIDE_LABEL_X1 + 2.0 for box in header_boxes
    ), "헤더 보호 상자는 한 줄로 합쳐지는 넓은 레이블까지만 넓혀야 한다"
    assert not _covered(ruled, pn), "한 줄로 합쳐질 수 없는 쪽번호는 보호되면 안 된다"


def test_nearby_same_row_label_keeps_guard_extended() -> None:
    """한 줄로 합쳐질 수 있는(간격 30pt 이내) 같은 행 이웃은 계속 보호 범위에 넣는다(1-e 회귀 방지).

    멀리 떨어진 이웃을 빼면서 가까운 넓은 레이블(`_wide_merged_header_page`) 보호가
    약해지면 안 된다.
    """
    page, _ = _far_page_number_page("Page 1", pn_x1=310.0)
    ruled = extract_ruled_tables(page, excluded_span_indices={0, 1, 2})
    assert len(ruled.tables) == 1
    merged_line = (250.0, 52.0, 310.0, 62.0)
    assert any(
        rect_contains_center(box, merged_line, margin=2.0) for box in ruled.consumed_table_boxes
    ), "가까운 같은 행 이웃까지 넓힌 헤더 줄은 보호돼야 한다"


def test_contiguous_header_labels_are_followed_to_the_tail() -> None:
    """정수 칸 열 구간에서 이어지는 레이블을 차례로 넓혀 꼬리까지 보호한다(2-i).

    정수 `7`(x 250~255.6)의 열 구간은 오른쪽 끝이 x=269에서 끊기고, 헤더 레이블이
    x 256~300, 301~390으로 이어진다. 수정 전에는 이웃을 처음 열 구간만으로 한 번 걸러
    첫 레이블(x 256~300)에서 멈췄고, 보호 상자가 x=300에서 끝나 합쳐진 줄 중심(x~320)이
    상자 밖으로 나갔다. 넓힌 범위에 닿는 이웃을 차례로 받아들여 꼬리까지 덮어야 한다.
    """
    span = _hf_span("7", 250, 52, 255.6, 62)
    label_a = _hf_span("Total", 256, 52, 300, 62)
    label_b = _hf_span("amount", 301, 52, 390, 62)
    merged_line = (span.x0, span.top, label_b.x1, label_b.bottom)
    line_center = (merged_line[0] + merged_line[2]) / 2.0
    assert line_center > 300.0, "합쳐진 줄 중심이 첫 레이블 끝을 넘어야 함"
    boxes = _header_digit_guard_boxes(
        [span], [(250.0, 269.0)], 70.0, [span, label_a, label_b], page_width=595.0
    )
    assert any(rect_contains_center(box, merged_line, margin=2.0) for box in boxes), (
        "이어지는 레이블의 꼬리까지 넓힌 헤더 줄이 보호돼야 한다"
    )


def test_lone_bordered_rectangle_does_not_narrow_open_grid_guard() -> None:
    """테두리 사각형 하나(위·아래 변 2개)만으로는 보호 영역을 좁히지 않는다(2-e).

    `_collect_axis_segments`는 테두리 사각형의 위·아래 변을 가로선 두 개로 내놓아, 수정
    전에는 서명란이나 체크박스 같은 사각형 하나만 날개에 있어도 다른 표의 선 군집으로
    오인해 좁혔다. 그러면 가운데 열 제외 칸이 보호를 잃고 삭제됐다. 한 사각형의 두 변
    쌍은 군집이 아니므로 전체 폭 보호가 유지돼야 한다.
    """
    page = RawPageData(
        page=1,
        width=595.0,
        height=842.0,
        rotation=0,
        spans=[
            _hf_span("11", 70, 202, 81, 212),  # 왼쪽 날개 제외 칸
            _hf_span("22", 70, 240, 81, 250),  # 왼쪽 날개 제외 칸
            _hf_span("33", 300, 202, 311, 212),  # 가운데 열 제외 칸(날개 밖)
        ],
        lines=[
            *_open_grid_lines((250.0, 530.0)),
            # 테두리 사각형의 위·아래 변(y=240·290, x 330~520)만 있는 경우
            RawVectorLine(x0=330.0, top=240.0, x1=520.0, bottom=240.0),
            RawVectorLine(x0=330.0, top=290.0, x1=520.0, bottom=290.0),
        ],
        rects=[RawVectorRect(x0=330.0, top=240.0, x1=520.0, bottom=290.0)],  # 서명란 사각형
        curves=[],
        images=[],
    )
    ruled = extract_ruled_tables(page, excluded_span_indices={0, 1, 2})
    assert (60.0, 200.0, 540.0, 320.0) in ruled.consumed_table_boxes, (
        "한 사각형의 두 변 쌍은 다른 표 선 군집이 아니므로 전체 폭 보호를 유지해야 한다"
    )
    for idx in (0, 1, 2):
        sp = page.spans[idx]
        assert any(
            rect_contains_center(box, (sp.x0, sp.top, sp.x1, sp.bottom), margin=2.0)
            for box in ruled.consumed_table_boxes
        ), f"제외 칸 {idx}가 사각형 하나 때문에 보호를 잃으면 안 된다"


def test_wedged_table_still_narrows_open_grid_guard() -> None:
    """여러 가로선을 가진 끼인 표는 테두리 사각형 예외와 무관하게 계속 좁힌다(2-e 회귀 방지)."""
    page = RawPageData(
        page=1,
        width=595.0,
        height=842.0,
        rotation=0,
        spans=[
            _hf_span("11", 70, 202, 81, 212),
            _hf_span("22", 70, 240, 81, 250),
            _hf_span("33", 400, 202, 411, 212),
            _hf_span("Gamma", 335, 250, 370, 260),
            _hf_span("300", 480, 250, 498, 260),
            _hf_span("Delta", 335, 270, 367, 280),
            _hf_span("400", 480, 270, 498, 280),
        ],
        lines=[*_open_grid_lines((320.0, 530.0)), *_sandwiched_table_lines()],
        rects=[],
        curves=[],
        images=[],
    )
    ruled = extract_ruled_tables(page, excluded_span_indices={0, 1, 2})
    assert (60.0, 200.0, 540.0, 320.0) not in ruled.consumed_table_boxes
    assert (60.0, 200.0, 540.0, 336.0) not in ruled.consumed_table_boxes, (
        "아래 표 선 군집이 보이면 전체 폭 보호 상자는 남지 않아야 한다"
    )
    assert (60.0, 200.0, 320.0, 320.0) in ruled.consumed_table_boxes, (
        "좁힌 뒤에도 제외 칸이 든 왼쪽 날개 보호 상자는 남아야 한다"
    )
    sandwiched = [t for t in ruled.tables if t.strategy == ParseStrategy.HORIZONTAL_RULED_TABLE]
    assert len(sandwiched) == 1
    assert [cell.text for cell in sandwiched[0].cells] == ["Gamma", "300", "Delta", "400"]


# ---------------------------------------------------------------------------
# 후속: 세로로 맞붙은 테두리 사각형 두 개로 만든 안쪽 표도 다른 표 선 군집이다
# ---------------------------------------------------------------------------


def test_inner_table_of_two_stacked_rectangles_narrows_open_grid_guard() -> None:
    """세로로 맞붙은 테두리 사각형 두 개(안쪽 표)면 보호 영역을 좁히고 안쪽 표를 탐지한다(2-g).

    테두리 사각형은 위·아래 변이 모두 `from_rect` 선이라, 두 사각형이 만드는 세 가로선의
    모든 쌍이 `_is_rect_box_pair`의 "테두리 상자 하나" 조건에 걸렸다(수정 전). 그러면 보호
    영역이 전체 폭으로 남아 안쪽 표 가로선이 후보에서 빠지고, 안쪽 표는 복원되지 않았다.
    같은 사각형의 두 변 쌍만 예외로 두고, 너비 있는 사각형이 둘 이상이면 좁혀야 한다.
    """
    page = RawPageData(
        page=1,
        width=595.0,
        height=842.0,
        rotation=0,
        spans=[
            _hf_span("11", 70, 202, 81, 212),  # 왼쪽 날개 제외 칸
            _hf_span("22", 70, 240, 81, 250),  # 왼쪽 날개 제외 칸
            _hf_span("33", 400, 202, 411, 212),  # 가운데 열 제외 칸
            _hf_span("Gamma", 340, 249, 370, 259),
            _hf_span("300", 420, 249, 438, 259),
            _hf_span("Delta", 340, 275, 370, 285),
            _hf_span("400", 420, 275, 438, 285),
        ],
        lines=_open_grid_lines((320.0, 530.0)),
        rects=[
            RawVectorRect(x0=330.0, top=240.0, x1=520.0, bottom=265.0),  # 안쪽 표 1행
            RawVectorRect(x0=330.0, top=265.0, x1=520.0, bottom=290.0),  # 안쪽 표 2행
        ],
        curves=[],
        images=[],
    )
    ruled = extract_ruled_tables(page, excluded_span_indices={0, 1, 2})
    assert (60.0, 200.0, 540.0, 320.0) not in ruled.consumed_table_boxes, (
        "안쪽 표가 있으면 전체 폭 보호 상자는 남지 않아야 한다"
    )
    assert (60.0, 200.0, 320.0, 320.0) in ruled.consumed_table_boxes
    inner = [t for t in ruled.tables if t.strategy == ParseStrategy.HORIZONTAL_RULED_TABLE]
    assert len(inner) == 1, "사각형 두 개로 만든 안쪽 표는 자체 표로 탐지돼야 한다"
    assert inner[0].bbox.x0 == pytest.approx(330.0)
    assert inner[0].bbox.top == pytest.approx(240.0)
    assert inner[0].bbox.x1 == pytest.approx(520.0)
    assert inner[0].bbox.bottom == pytest.approx(290.0)
    assert [cell.text for cell in inner[0].cells] == ["Gamma", "300", "Delta", "400"]


def _hseg(y: float, *, x0: float, x1: float, origin: tuple[float, float, float, float]) -> _HSeg:
    return _HSeg(y=y, x0=x0, x1=x1, from_rect=True, rect_edges=(origin,))


def _box_v_segs(x0: float, x1: float, top: float, bottom: float) -> list[_VSeg]:
    return [_VSeg(x=x0, y0=top, y1=bottom), _VSeg(x=x1, y0=top, y1=bottom)]


def test_rect_box_pair_needs_both_edges_from_the_same_rectangle() -> None:
    """세로로 맞붙은 사각형 두 개는 한 사각형의 위·아래 변 쌍으로 보지 않는다(2-g).

    두 사각형이 세로로 맞붙으면 위 사각형의 아래 변과 아래 사각형의 위 변이 같은 자리의
    하나의 가로선으로 합쳐지고, 그 선에는 두 사각형의 출처가 모두 남는다. 사각형 출처를
    x 범위로만 대조하거나(수정 전 `70fcace`) 쌍을 이루는 변 자리를 사각형 하나에서만
    찾으면, 합쳐진 경계선과 바깥 변의 쌍이 "한 사각형의 위·아래 변"으로 판정돼 다른 표 선
    군집이 사라진다. 세로선·x 범위·세로 간격(8pt)은 모두 같고 오직 두 변의 출처만 다르다.
    """
    upper = (260.0, 280.0, 330.0, 520.0)  # 위 사각형 (위, 아래, x0, x1)
    lower = (280.0, 300.0, 330.0, 520.0)  # 아래 사각형 (위, 아래, x0, x1), 위 사각형과 겹침
    v_segs = _box_v_segs(330.0, 520.0, 260.0, 300.0)

    upper_top = _hseg(260.0, x0=330.0, x1=520.0, origin=upper)
    middle = _HSeg(
        y=280.0, x0=330.0, x1=520.0, from_rect=True, rect_edges=(upper, lower)
    )  # 합쳐진 경계선
    lower_bottom = _hseg(300.0, x0=330.0, x1=520.0, origin=lower)

    assert _is_rect_box_pair(upper_top, lower_bottom, v_segs) is False, (
        "서로 다른 사각형의 변끼리는 테두리 상자 하나로 보면 안 된다"
    )
    assert _is_other_table_cluster([upper_top, middle, lower_bottom], v_segs=v_segs) is True, (
        "합쳐진 경계선과 바깥 변이 한 사각형의 위·아래 변 쌍으로 보이면 안 된다"
    )

    # 같은 사각형의 위·아래 변 쌍(서명란·체크박스 하나)은 계속 예외로 둔다
    lone = (260.0, 300.0, 330.0, 520.0)
    lone_top = _hseg(260.0, x0=330.0, x1=520.0, origin=lone)
    lone_bottom = _hseg(300.0, x0=330.0, x1=520.0, origin=lone)
    lone_v = _box_v_segs(330.0, 520.0, 260.0, 300.0)
    assert _is_rect_box_pair(lone_top, lone_bottom, lone_v) is True
    assert _is_other_table_cluster([lone_top, lone_bottom], v_segs=lone_v) is False

    # 두 선 사이에 낀 선이 있으면(인접하지 않으면) 한 사각형의 위·아래 변 쌍이 아니다
    assert (
        _is_other_table_cluster(
            [lone_top, _hseg(280.0, x0=330.0, x1=520.0, origin=lone), lone_bottom], v_segs=lone_v
        )
        is True
    )


def test_rect_box_pair_matches_edges_with_y_tolerance() -> None:
    """한 사각형의 위·아래 변은 병합 y 값이 2.5pt 안에서 어긋나도 같은 사각형 변 쌍이다(2-g).

    선분 병합은 같은 y 군집의 평균을 쓰므로 사각형 변과 결과 y가 정확히 같지 않을 수 있다.
    수정 전에는 사각형 변 y를 `==`로 비교해, 같은 사각형의 변인데 y가 조금 어긋나면 쌍으로
    인정하지 않아 테두리 상자 하나가 다른 표 선 군집으로 오인됐다. 허용 오차 2.5pt 안이면
    같은 사각형의 변 쌍이고, 그보다 크게 벗어나면 쌍이 아니다.
    """
    lone = (240.0, 290.0, 330.0, 520.0)
    v_segs = _box_v_segs(330.0, 520.0, 240.0, 290.0)
    # 병합 결과 y가 사각형 변에서 1.2pt / 1.8pt 어긋난 경우(둘 다 2.5pt 안)
    top = _hseg(241.2, x0=330.0, x1=520.0, origin=lone)
    bottom = _hseg(291.8, x0=330.0, x1=520.0, origin=lone)
    assert _is_rect_box_pair(top, bottom, v_segs) is True
    # 다른 사각형의 변과 2.5pt 넘게 어긋나면 같은 사각형 변 쌍으로 보지 않는다
    far_top = _hseg(244.0, x0=330.0, x1=520.0, origin=(244.0, 289.0, 330.0, 520.0))
    assert _is_rect_box_pair(far_top, bottom, v_segs) is False
    # x 범위가 다른 사각형의 위·아래 변은 같은 사각형 변 쌍이 아니다
    narrow_top = _hseg(241.2, x0=330.0, x1=430.0, origin=lone)
    assert _is_rect_box_pair(narrow_top, bottom, v_segs) is False


def test_lines_between_box_edges_only_break_pair_when_they_overlap_x() -> None:
    """사이에 낀 선이 a·b의 x 범위 밖이면 한 사각형의 위·아래 변 쌍 판정을 깨지 않는다(2-i).

    테두리 상자 사이에 다른 열의 짧은 선이 끼어 있어도, 그 선이 두 변의 x 범위와 겹치지
    않으면 사각형 사이를 채우지 않으므로 `a`, `b`는 계속 한 사각형의 위·아래 변 쌍이다.
    """
    lone = (260.0, 300.0, 330.0, 520.0)
    top = _hseg(260.0, x0=330.0, x1=520.0, origin=lone)
    bottom = _hseg(300.0, x0=330.0, x1=520.0, origin=lone)
    v_segs = _box_v_segs(330.0, 520.0, 260.0, 300.0)
    outside = _HSeg(y=280.0, x0=80.0, x1=140.0)
    assert _is_other_table_cluster([top, outside, bottom], v_segs=v_segs) is False
    inside = _HSeg(y=280.0, x0=330.0, x1=520.0)
    assert _is_other_table_cluster([top, inside, bottom], v_segs=v_segs) is True


# ---------------------------------------------------------------------------
# 후속: 같은 행 이웃 확장은 이웃 순서와 무관하게 범위가 더 넓어지지 않을 때까지 반복한다
# ---------------------------------------------------------------------------


def test_same_row_extent_is_independent_of_neighbor_order() -> None:
    """같은 행 이웃 확장 결과는 이웃 목록 순서와 무관해야 한다(3-a).

    칸(x 400~411)과 가까운 이웃 A(x 425~450, 간격 14pt), 그 너머의 이웃 B(x 460~700,
    A와 간격 10pt)가 있다. 수정 전에는 이웃을 한 번만 훑어, 먼저 만난 B가 30pt보다 멀어
    범위에 들어오지 못하면 `[B, A]` 순서에서 A에서 멈췄다(400~450). 순서를 바꾸면
    `[A, B]`에서 400~700까지 넓혀져 결과가 순서에 따라 달라졌다. 범위가 더 넓어지지
    않을 때까지 반복해 두 순서 모두 400~700이어야 한다.
    """
    cell = _hf_span("7", 400, 60, 411, 70)
    near = _hf_span("North", 425, 60, 450, 70)
    far = _hf_span("Region", 460, 60, 700, 70)
    far_first = _same_row_extent(cell, cell.x0, cell.x1, [far, near])
    near_first = _same_row_extent(cell, cell.x0, cell.x1, [near, far])
    assert far_first == near_first, "이웃 순서에 따라 확장 범위가 달라지면 안 된다"
    assert far_first == pytest.approx((400.0, 700.0))
    # 다른 행(세로 중심 6pt 차이) 이웃은 순서와 무관하게 제외된다
    other_row = _hf_span("Below", 420, 66, 700, 76)
    assert _same_row_extent(cell, cell.x0, cell.x1, [other_row, near]) == pytest.approx(
        (400.0, 450.0)
    )


def test_clipped_cell_guard_vertically_covers_cell_center() -> None:
    """넓힌 보호 상자는 칸 중심을 세로로 계속 덮는다(3-b).

    넓히기 여부는 합쳐진 줄 중심(가로 범위)만으로 정해진다. 띠의 세로 경계는 넓히기 전후가
    같으므로, 넓힌 상자도 `fits_band`에서 이미 확인한 칸 중심(cy)을 세로로 덮어야 한다.
    """
    cell = _hf_span("7", 400, 260, 411, 270)
    neighbor = _hf_span("Total", 418, 260, 470, 270)
    box = _clipped_cell_guard_box(
        cell, (400.0, 255.0, 420.0, 280.0), [], same_row_spans=[cell, neighbor]
    )
    assert box[2] > 420.0, "같은 행 이웃까지 가로로 넓혀야 함"
    assert box[1] - 1.0 <= cell.y_center <= box[3] + 1.0, "넓힌 상자가 칸 중심을 덮어야 함"


def test_rect_box_pair_survives_y_shift_beyond_cluster_tolerance() -> None:
    """병합 y가 2.5pt 넘게 밀려도 같은 사각형의 두 변이면 한 사각형 변 쌍이다(3-c).

    사각형 위 변 y=260이 같은 y 군집의 다른 선(262·264·266·268)과 합쳐져 y=264가 되면
    사각형 출처 y와 4pt 어긋난다. 수정 전에는 y 허용 오차(2.5pt)로만 판정해 이 사각형의
    위·아래 변 쌍을 인정하지 않았고, 테두리 상자 하나가 다른 표 선 군집으로 오인됐다.
    두 변이 같은 사각형 출처(`rect_edges`)를 공유하면 한 사각형 변 쌍이어야 한다.
    """
    lone = (260.0, 300.0, 330.0, 520.0)
    v_segs = _box_v_segs(330.0, 520.0, 264.0, 300.0)
    shifted_top = _hseg(264.0, x0=330.0, x1=520.0, origin=lone)
    bottom = _hseg(300.0, x0=330.0, x1=520.0, origin=lone)
    assert _is_rect_box_pair(shifted_top, bottom, v_segs) is True
    assert _is_other_table_cluster([shifted_top, bottom], v_segs=v_segs) is False


def test_rect_box_pair_ignores_same_position_edges_from_other_rectangles() -> None:
    """출처가 다른 사각형의 변끼리는 y 지터가 2.5pt 안이어도 한 사각형 변 쌍이 아니다(3-c).

    위 사각형의 아래 변(y=280)과 아래 사각형의 위 변(y=280.8)이 서로 다른 선으로 남아 있는
    경우, 두 선은 y로는 1pt 안이지만 출처가 다른 사각형이다. y 허용 오차로만 판정하면 한
    사각형의 변 쌍으로 오인되므로, 출처가 다른 변끼리는 쌍으로 보지 않아야 한다. 세로로
    맞붙은 사각형 두 개는 계속 다른 표 선 군집으로 판정된다.
    """
    upper = (240.0, 280.0, 330.0, 520.0)
    lower = (280.8, 320.0, 330.0, 520.0)
    v_segs = _box_v_segs(330.0, 520.0, 240.0, 320.0)
    upper_top = _hseg(240.0, x0=330.0, x1=520.0, origin=upper)
    upper_bottom = _hseg(280.0, x0=330.0, x1=520.0, origin=upper)
    lower_top = _hseg(280.8, x0=330.0, x1=520.0, origin=lower)
    lower_bottom = _hseg(320.0, x0=330.0, x1=520.0, origin=lower)
    assert _is_rect_box_pair(upper_bottom, lower_top, v_segs) is False, (
        "출처가 다른 사각형의 변끼리는 한 사각형 변 쌍으로 보면 안 된다"
    )
    assert _is_rect_box_pair(upper_top, lower_bottom, v_segs) is False
    assert _is_other_table_cluster(
        [upper_top, upper_bottom, lower_top, lower_bottom], v_segs=v_segs
    )


def test_short_line_slightly_overlapping_box_edges_breaks_pair() -> None:
    """두 변의 x 범위와 조금만 겹치는 짧은 끼인 선도 한 사각형 변 쌍을 깨뜨린다(3-d).

    기존 사례의 끼인 선은 위 변과 같은 폭(x 330~520)이라, 끼인 선 검사가 없어도 다른 조건에
    걸리지 않으면 테스트가 통과해 버린다. x 510~550짜리 짧은 선은 아래 변의 오른쪽 끝(x 520)
    과 10pt만 겹치고 위 변 범위 밖으로도 뻗는다. 겹치는 구간이 있으면 사각형 사이를 채우므로
    같은 사각형의 위·아래 변 쌍으로 보지 않아야 한다.
    """
    lone = (260.0, 300.0, 330.0, 520.0)
    top = _hseg(260.0, x0=330.0, x1=520.0, origin=lone)
    bottom = _hseg(300.0, x0=330.0, x1=520.0, origin=lone)
    v_segs = _box_v_segs(330.0, 520.0, 260.0, 300.0)
    assert _is_rect_box_pair(top, bottom, v_segs) is True
    short = _HSeg(y=280.0, x0=510.0, x1=550.0)
    assert min(short.x1, top.x1) - max(short.x0, top.x0) == pytest.approx(10.0), (
        "끼인 선은 변과 10pt만 겹쳐야 함"
    )
    assert _is_other_table_cluster([top, short, bottom], v_segs=v_segs) is True
    # x 범위 밖(위 변 왼쪽)의 짧은 선은 사각형 사이를 채우지 않는다
    outside = _HSeg(y=280.0, x0=200.0, x1=240.0)
    assert _is_other_table_cluster([top, outside, bottom], v_segs=v_segs) is False


# ---------------------------------------------------------------------------
# 후속: 가로선 2개뿐인 열린 격자도 가로선 표로 복원된다
# ---------------------------------------------------------------------------


def _two_rule_open_grid_page() -> RawPageData:
    """가로선 2개(y 200·260)와 좌우 날개 세로선만 있는 열린 격자 + 가운데 제외 칸.

    왼쪽 날개(x 60~320)·가운데 열(x 320~530)·오른쪽 날개(x 530~540)로 이루어진 2행 격자다.
    왼쪽 날개와 가운데 열의 정수 칸이 쪽번호 후보로 제외돼 열 복원이 실패하고(n_rows=1),
    격자는 거부된다. 그 자신의 가로선 2개가 그대로 가로선 표 후보에서 빠지면 두 본문 행이
    사라진다(전부 지어낸 값).
    """
    lines = [RawVectorLine(x0=60.0, top=y, x1=540.0, bottom=y) for y in (200, 260)]
    lines += [RawVectorLine(x0=x, top=200.0, x1=x, bottom=260.0) for x in (320, 530)]
    return RawPageData(
        page=1,
        width=595.0,
        height=842.0,
        rotation=0,
        spans=[
            _hf_span("11", 70, 205, 81, 215),  # 왼쪽 날개 제외 칸(1행)
            _hf_span("22", 70, 245, 81, 255),  # 왼쪽 날개 제외 칸(2행)
            _hf_span("33", 400, 205, 411, 215),  # 가운데 열 제외 칸(1행)
            _hf_span("Alpha", 330, 245, 380, 255),  # 2행 본문
        ],
        lines=lines,
        rects=[],
        curves=[],
        images=[],
    )


def test_two_rule_open_grid_keeps_horizontal_lines_for_body_rows() -> None:
    """가로선 2개뿐인 열린 격자도 두 본문 행을 잃지 않는다(3-e).

    `n_rows != 2` 분기에서 거절된 격자의 가로선을 `rejected_h_lines`로 빼면 이 격자의 두
    가로선이 가로선 표 후보에서 사라져 2행이 복원되지 않는다. 날개 보호 상자는 유지하되,
    격자 자신의 가로선만으로 이루어진 영역(다른 표 선이 없음)에서는 그 가로선을 계속
    가로선 표 후보로 남겨, 두 본문 행이 표로 복원돼야 한다.
    """
    page = _two_rule_open_grid_page()
    ruled = extract_ruled_tables(page, excluded_span_indices={0, 1, 2})
    h_tables = [t for t in ruled.tables if t.strategy == ParseStrategy.HORIZONTAL_RULED_TABLE]
    assert len(h_tables) == 1, "2선 열린 격자의 두 본문 행은 가로선 표로 복원돼야 한다"
    table = h_tables[0]
    assert table.bbox.top == pytest.approx(200.0)
    assert table.bbox.bottom == pytest.approx(260.0)
    texts = [cell.text for cell in table.cells]
    assert "Alpha" in texts
    assert not {"11", "22"} & set(texts), "제외된 날개 정수 칸은 본문 표 셀로 새지 않는다"
    # 제외된 날개·가운데 열 칸은 계속 보호된다
    assert (60.0, 200.0, 540.0, 260.0) in ruled.consumed_table_boxes or all(
        _covered(ruled, page.spans[idx]) for idx in (0, 1, 2)
    )


# ---------------------------------------------------------------------------
# 후속: 복원된 두 선 격자의 가로선이 다른 표와 한 그룹으로 묶이지 않는다
# ---------------------------------------------------------------------------


def _two_rule_open_grid_with_neighbor_table_page() -> RawPageData:
    """2선 열린 격자(y 200·260) + 같은 폭의 3선 가로선 표(y 320·360·400, 전부 지어낸 값).

    복원 후보선(격자의 y 200·260)이 이웃 표의 선(y 320·360·400)과 x 범위가 같아 한 그룹으로
    묶이면 표 영역이 y 200~400으로 늘어난다. 복원 후보선은 자기 격자의 선끼리만 묶여야 한다.
    """
    base = _two_rule_open_grid_page()
    lines = [
        *base.lines,
        *(RawVectorLine(x0=60.0, top=y, x1=540.0, bottom=y) for y in (320, 360, 400)),
    ]
    spans = [
        *base.spans,
        _hf_span("Name", 70, 330, 110, 340),
        _hf_span("Qty", 250, 330, 280, 340),
        _hf_span("Pen", 70, 370, 110, 380),
        _hf_span("5", 250, 370, 260, 380),
    ]
    return RawPageData(
        page=1,
        width=base.width,
        height=base.height,
        rotation=0,
        spans=spans,
        lines=lines,
        rects=[],
        curves=[],
        images=[],
    )


def test_two_rule_open_grid_does_not_merge_with_neighbor_table() -> None:
    """복원 후보선이 같은 폭의 이웃 가로선 표와 한 표 영역으로 합쳐지지 않는다.

    수정 전에는 격자의 가로선 y 200·260이 이웃 표의 선 y 320·360·400과 한 그룹이 돼
    표가 y 200~400으로 늘어났다. 이웃 표만 자기 선으로 y 320~400 표로 복원돼야 한다.
    """
    page = _two_rule_open_grid_with_neighbor_table_page()
    ruled = extract_ruled_tables(page, excluded_span_indices={0, 1, 2})
    h_tables = [t for t in ruled.tables if t.strategy == ParseStrategy.HORIZONTAL_RULED_TABLE]
    assert len(h_tables) == 1, "이웃 가로선 표만 별도 표로 복원돼야 한다"
    table = h_tables[0]
    assert table.bbox.top == pytest.approx(320.0)
    assert table.bbox.bottom == pytest.approx(400.0)
    assert [cell.text for cell in table.cells] == ["Name", "Qty", "Pen", "5"]


def _two_two_rule_open_grids_page() -> RawPageData:
    """서로 같은 2선 열린 격자 두 개(y 200~260, y 400~460, 전부 지어낸 값).

    두 격자의 가로선 네 개가 모두 복원 후보가 되고 x 범위가 같아, 한 그룹으로 묶이면
    y 200~460짜리 표 하나가 된다. 각 격자는 자기 선끼리만 묶여 따로 복원돼야 한다.
    """
    lines = [
        *(RawVectorLine(x0=60.0, top=y, x1=540.0, bottom=y) for y in (200, 260, 400, 460)),
        *(
            RawVectorLine(x0=x, top=top, x1=x, bottom=bottom)
            for top, bottom in ((200.0, 260.0), (400.0, 460.0))
            for x in (320.0, 530.0)
        ),
    ]
    return RawPageData(
        page=1,
        width=595.0,
        height=842.0,
        rotation=0,
        spans=[
            _hf_span("11", 70, 205, 81, 215),
            _hf_span("22", 70, 245, 81, 255),
            _hf_span("33", 400, 205, 411, 215),
            _hf_span("Alpha", 330, 245, 380, 255),
            _hf_span("44", 70, 405, 81, 415),
            _hf_span("55", 70, 445, 81, 455),
            _hf_span("66", 400, 405, 411, 415),
            _hf_span("Beta", 330, 445, 380, 455),
        ],
        lines=lines,
        rects=[],
        curves=[],
        images=[],
    )


def test_two_two_rule_open_grids_are_recovered_separately() -> None:
    """같은 폭의 2선 열린 격자 두 개가 한 표로 합쳐지지 않고 각각 복원된다.

    수정 전에는 네 가로선이 모두 한 그룹으로 묶여 y 200~460 표 하나가 됐다. 각 격자의
    가로선만으로 두 표가 따로 복원돼야 한다.
    """
    page = _two_two_rule_open_grids_page()
    ruled = extract_ruled_tables(page, excluded_span_indices={0, 1, 2, 4, 5, 6})
    h_tables = [t for t in ruled.tables if t.strategy == ParseStrategy.HORIZONTAL_RULED_TABLE]
    assert len(h_tables) == 2, "두 2선 열린 격자는 각각 별도 표로 복원돼야 한다"
    ordered = sorted(h_tables, key=lambda t: t.bbox.top)
    assert [(round(t.bbox.top, 3), round(t.bbox.bottom, 3)) for t in ordered] == [
        (200.0, 260.0),
        (400.0, 460.0),
    ]
    assert [cell.text for cell in ordered[0].cells] == ["", "", "", "", "Alpha", ""]
    assert [cell.text for cell in ordered[1].cells] == ["", "", "", "", "Beta", ""]
    texts = {cell.text for table in h_tables for cell in table.cells}
    assert not {"11", "22", "33", "44", "55", "66"} & texts, (
        "제외된 칸은 복원된 표의 본문 셀로 새지 않는다"
    )


# ---------------------------------------------------------------------------
# 후속: 복원 후보선이 끼어도 일반 표 경계선은 한 표로 검증된다
# ---------------------------------------------------------------------------


def _two_rule_open_grid_with_regular_boundary_lines_page() -> RawPageData:
    """2선 열린 격자(y 200·260) 사이를 가로지르는 일반 표 경계선(y 160·300, 전부 지어낸 값).

    경계선 두 개는 같은 폭(60~540)이고 격자의 가로선과 같은 그룹으로 묶인다. 일반 표 선을
    복원 후보선과 따로 한 그룹으로 검증하지 않으면 y 160·300이 각각 한 선짜리 조각이 돼
    표로 검증되지 못하고, y 160~300 표가 통째로 사라진다.
    """
    base = _two_rule_open_grid_page()
    lines = [
        *base.lines,
        *(RawVectorLine(x0=60.0, top=y, x1=540.0, bottom=y) for y in (160, 300)),
    ]
    spans = [
        *base.spans,
        _hf_span("Head", 70, 165, 100, 175),
        _hf_span("Val", 400, 165, 420, 175),
        _hf_span("Foot", 70, 280, 100, 290),
        _hf_span("9", 400, 280, 406, 290),
    ]
    return RawPageData(
        page=1,
        width=base.width,
        height=base.height,
        rotation=0,
        spans=spans,
        lines=lines,
        rects=[],
        curves=[],
        images=[],
    )


def test_regular_boundary_lines_around_recovered_grid_stay_one_table() -> None:
    """복원 후보선이 사이에 끼어도 일반 표 경계선은 하나의 표로 검증된다.

    수정 전에는 출처별로 인접한 선만 이어 붙여 y 160과 y 300이 각각 한 선짜리 부분 그룹이
    됐고, 둘 다 길이 검사에서 버려져 표가 하나도 남지 않았다. 일반 표 선끼리 묶어 검증하면
    y 160~300 표 하나가 복원돼야 한다.
    """
    page = _two_rule_open_grid_with_regular_boundary_lines_page()
    ruled = extract_ruled_tables(page, excluded_span_indices={0, 1, 2})
    h_tables = [t for t in ruled.tables if t.strategy == ParseStrategy.HORIZONTAL_RULED_TABLE]
    assert len(h_tables) == 1, "일반 표 경계선은 복원 후보선과 별개로 한 표가 돼야 한다"
    table = h_tables[0]
    assert table.bbox.top == pytest.approx(160.0)
    assert table.bbox.bottom == pytest.approx(300.0)
    texts = [cell.text for cell in table.cells]
    assert {"Head", "Val", "Foot", "9"} <= set(texts)
    assert not {"11", "22", "33"} & set(texts), "제외된 날개·가운데 열 칸은 본문 셀로 새지 않는다"


# ---------------------------------------------------------------------------
# 후속: 표를 만들지 못하는 외톨이 구분선은 복원을 막지 않는다
# ---------------------------------------------------------------------------


def _two_rule_open_grid_with_lone_separator_page() -> RawPageData:
    """2선 열린 격자(y 200·260) 아래의 외톨이 같은 폭 구분선(y 320, 전부 지어낸 값).

    구분선 하나로는 표를 만들 수 없으므로, 이 선이 그룹에 섞였다는 이유만으로 격자의 두
    본문 행 복원을 막아서는 안 된다.
    """
    base = _two_rule_open_grid_page()
    lines = [*base.lines, RawVectorLine(x0=60.0, top=320.0, x1=540.0, bottom=320.0)]
    return RawPageData(
        page=1,
        width=base.width,
        height=base.height,
        rotation=0,
        spans=list(base.spans),
        lines=lines,
        rects=[],
        curves=[],
        images=[],
    )


def test_lone_separator_line_does_not_block_recovered_grid() -> None:
    """표를 만들지 못하는 외톨이 구분선이 있어도 2선 열린 격자는 복원된다.

    수정 전에는 일반 표 선이 하나라도 섞이면 복원 후보선을 모두 버려 표가 하나도 남지
    않았다. 구분선 하나는 표가 아니므로 격자의 y 200~260 표가 복원돼야 한다.
    """
    page = _two_rule_open_grid_with_lone_separator_page()
    ruled = extract_ruled_tables(page, excluded_span_indices={0, 1, 2})
    h_tables = [t for t in ruled.tables if t.strategy == ParseStrategy.HORIZONTAL_RULED_TABLE]
    assert len(h_tables) == 1, "외톨이 구분선은 2선 열린 격자의 복원을 막지 않는다"
    table = h_tables[0]
    assert table.bbox.top == pytest.approx(200.0)
    assert table.bbox.bottom == pytest.approx(260.0)
    texts = [cell.text for cell in table.cells]
    assert "Alpha" in texts
    assert not {"11", "22"} & set(texts), "제외된 날개 정수 칸은 본문 표 셀로 새지 않는다"


# ---------------------------------------------------------------------------
# 후속: 다른 표가 이미 쓴 스팬은 위쪽 쪽번호 후보로 오인되지 않는다
# ---------------------------------------------------------------------------


def _two_stacked_two_rule_grids_page() -> RawPageData:
    """바로 위 격자(y 150~190)의 마지막 행 스팬(y 중심 185) 아래에 붙은 2선 격자(전부 지어낸 값).

    위 격자는 복원 표가 되고, 그 마지막 행의 제외 스팬(중심 y 185)은 아래 격자의 재검증
    밴드(첫 선 y 200 위 24pt)에 걸친다. 이미 위 표가 쓴 스팬을 실제 쪽번호처럼 세면 아래
    격자의 복원이 막힌다.
    """
    lines = [
        *(RawVectorLine(x0=60.0, top=y, x1=540.0, bottom=y) for y in (150, 190)),
        *(RawVectorLine(x0=x, top=150.0, x1=x, bottom=190.0) for x in (320, 530)),
        *(RawVectorLine(x0=60.0, top=y, x1=540.0, bottom=y) for y in (200, 260)),
        *(RawVectorLine(x0=x, top=200.0, x1=x, bottom=260.0) for x in (320, 530)),
    ]
    return RawPageData(
        page=1,
        width=595.0,
        height=842.0,
        rotation=0,
        spans=[
            _hf_span("44", 70, 155, 81, 165),
            _hf_span("55", 70, 180, 81, 190),
            _hf_span("66", 400, 155, 411, 165),
            _hf_span("Gamma", 330, 180, 380, 190),
            _hf_span("11", 70, 205, 81, 215),
            _hf_span("22", 70, 245, 81, 255),
            _hf_span("33", 400, 205, 411, 215),
            _hf_span("Alpha", 330, 245, 380, 255),
        ],
        lines=lines,
        rects=[],
        curves=[],
        images=[],
    )


def test_consumed_span_from_above_grid_does_not_block_recovery() -> None:
    """위 표가 이미 쓴 제외 스팬은 아래 격자의 쪽번호 후보로 세지 않는다.

    수정 전에는 위 표가 행 구조로 쓴 제외 스팬(중심 y 185)이 사용 목록에 남지 않아 아래
    격자의 밴드에 다시 들어왔고, 첫 선 위의 쪽번호로 오인돼 복원이 막혔다. 두 격자의 표가
    각각 복원돼야 한다.
    """
    page = _two_stacked_two_rule_grids_page()
    ruled = extract_ruled_tables(page, excluded_span_indices={0, 1, 2, 4, 5, 6})
    h_tables = [t for t in ruled.tables if t.strategy == ParseStrategy.HORIZONTAL_RULED_TABLE]
    ordered = sorted(h_tables, key=lambda t: t.bbox.top)
    assert [(round(t.bbox.top, 3), round(t.bbox.bottom, 3)) for t in ordered] == [
        (150.0, 190.0),
        (200.0, 260.0),
    ]
    texts = [cell.text for table in ordered for cell in table.cells]
    assert "Gamma" in texts
    assert "Alpha" in texts
    assert not {"44", "55", "66", "11", "22", "33"} & set(texts), (
        "제외된 칸은 복원된 표의 본문 셀로 새지 않는다"
    )


# ---------------------------------------------------------------------------
# 후속: 첫 가로선 위의 실제 쪽번호는 복원 표 영역에 들어오지 않는다
# ---------------------------------------------------------------------------


def _page_number_above_two_rule_grid_page() -> RawPageData:
    """2선 열린 격자(y 35·80)와 그 첫 선 위의 가운데 정렬 쪽번호(전부 지어낸 값).

    제외 칸은 왼쪽 날개 정수 칸 2개와 가운데 열 정수 칸 1개, 그리고 실제 쪽번호 `1`이다.
    복원 재검증이 첫 선 위 제외 스팬을 밴드에 넣으면 표 영역이 y 16까지 늘어나 쪽번호를
    보호하고, 쪽번호가 표 셀로 새어 들어간다.
    """
    lines = [RawVectorLine(x0=60.0, top=y, x1=540.0, bottom=y) for y in (35, 80)]
    lines += [RawVectorLine(x0=x, top=35.0, x1=x, bottom=80.0) for x in (320, 530)]
    return RawPageData(
        page=1,
        width=595.0,
        height=842.0,
        rotation=0,
        spans=[
            _hf_span("11", 70, 40, 81, 50),
            _hf_span("22", 70, 60, 81, 70),
            _hf_span("33", 400, 40, 411, 50),
            _hf_span("Alpha", 330, 60, 380, 70),
            _hf_span("1", 295, 16, 301, 26),
        ],
        lines=lines,
        rects=[],
        curves=[],
        images=[],
    )


def test_page_number_above_first_rule_is_not_pulled_into_recovered_region() -> None:
    """첫 가로선 위의 실제 쪽번호는 복원 표 영역과 tbox에 들어오지 않는다.

    수정 전에는 재검증 밴드가 쪽번호까지 포함해 표 영역이 y 16까지 늘어났고, 쪽번호가
    보호된 채 12칸 표가 만들어졌다. 표 영역은 격자 선 범위(y 35~80)를 넘지 않아야 한다.
    """
    page = _page_number_above_two_rule_grid_page()
    ruled = extract_ruled_tables(page, excluded_span_indices={0, 1, 2, 4})
    assert ruled.tables == [], "첫 선 위 실제 쪽번호가 밴드에 섞인 격자는 표로 복원하지 않는다"
    assert (60.0, 35.0, 540.0, 80.0) in ruled.consumed_table_boxes
    page_number = page.spans[4]
    assert not _covered(ruled, page_number), "실제 쪽번호는 표 영역에 보호되지 않아야 한다"


# ---------------------------------------------------------------------------
# 후속: 복원 격자 사이에 낀 짧은 일반 가로선은 복원을 막지 않는다
# ---------------------------------------------------------------------------


def _two_rule_open_grid_with_short_interfering_rule_page() -> RawPageData:
    """2선 열린 격자(y 200·260) 사이(y 255)에 낀 짧은 일반 가로선(x 60~300, 전부 지어낸 값).

    짧은 선은 아래 격자선(y 260)과 8pt보다 가까워, 선을 y 순서로만 이어 붙이면 그룹이
    y 200·255 조각과 y 260 조각으로 갈라진다. 두 격자선이 한 그룹으로 남아 두 본문 행이
    복원돼야 한다.
    """
    base = _two_rule_open_grid_page()
    lines = [
        *base.lines,
        RawVectorLine(x0=60.0, top=255.0, x1=300.0, bottom=255.0),
    ]
    return RawPageData(
        page=1,
        width=base.width,
        height=base.height,
        rotation=0,
        spans=list(base.spans),
        lines=lines,
        rects=[],
        curves=[],
        images=[],
    )


def test_short_interfering_rule_between_grid_rules_does_not_block_recovery() -> None:
    """격자선 사이에 낀 짧은 일반 가로선은 2선 열린 격자의 복원을 막지 않는다.

    수정 전에는 짧은 선(y 255)이 아래 격자선(y 260)과 8pt 안쪽으로 붙어 그룹을 갈랐고,
    모든 부분 그룹이 한 선짜리가 돼 표가 복원되지 않았다. 두 격자선만으로 y 200~260
    표가 복원돼야 한다.
    """
    page = _two_rule_open_grid_with_short_interfering_rule_page()
    ruled = extract_ruled_tables(page, excluded_span_indices={0, 1, 2})
    h_tables = [t for t in ruled.tables if t.strategy == ParseStrategy.HORIZONTAL_RULED_TABLE]
    assert len(h_tables) == 1, "짧은 일반 가로선은 2선 열린 격자의 복원을 막지 않는다"
    table = h_tables[0]
    assert table.bbox.top == pytest.approx(200.0)
    assert table.bbox.bottom == pytest.approx(260.0)
    texts = [cell.text for cell in table.cells]
    assert "Alpha" in texts
    assert not {"11", "22"} & set(texts), "제외된 날개 정수 칸은 본문 표 셀로 새지 않는다"


# ---------------------------------------------------------------------------
# 후속: 격자 표가 이미 쓴 스팬도 아래 격자의 쪽번호 후보로 세지 않는다
# ---------------------------------------------------------------------------


def _two_rule_grid_below_ruled_grid_page() -> RawPageData:
    """격자 표(y 150~190) 바로 아래에 붙은 2선 열린 격자(y 200~260, 전부 지어낸 값).

    위 격자 표는 2행x2열로 탐지돼 마지막 행 스팬(중심 y 180)을 소비한다. 그 스팬은 아래
    격자의 재검증 밴드(첫 선 y 200 위 24pt)에 걸리므로, 격자 표가 이미 쓴 스팬을 실제
    쪽번호처럼 세면 아래 격자의 복원이 막힌다.
    """
    lines = [
        *(RawVectorLine(x0=60.0, top=y, x1=540.0, bottom=y) for y in (150, 170, 190)),
        *(RawVectorLine(x0=x, top=150.0, x1=x, bottom=190.0) for x in (60, 320, 540)),
        *(RawVectorLine(x0=60.0, top=y, x1=540.0, bottom=y) for y in (200, 260)),
        *(RawVectorLine(x0=x, top=200.0, x1=x, bottom=260.0) for x in (320, 530)),
    ]
    return RawPageData(
        page=1,
        width=595.0,
        height=842.0,
        rotation=0,
        spans=[
            _hf_span("A1", 70, 155, 90, 165),
            _hf_span("A2", 330, 155, 350, 165),
            _hf_span("B1", 70, 175, 90, 185),
            _hf_span("B2", 330, 175, 350, 185),
            _hf_span("11", 70, 205, 81, 215),
            _hf_span("22", 70, 245, 81, 255),
            _hf_span("33", 400, 205, 411, 215),
            _hf_span("Alpha", 330, 245, 380, 255),
        ],
        lines=lines,
        rects=[],
        curves=[],
        images=[],
    )


def test_grid_consumed_span_from_above_table_does_not_block_recovery() -> None:
    """격자 표가 이미 쓴 스팬은 아래 2선 격자의 쪽번호 후보로 세지 않는다.

    수정 전에는 위 격자 표가 소비한 마지막 행 스팬(중심 y 180)이 아래 격자의 밴드에 다시
    들어왔고, 첫 선 위의 쪽번호로 오인돼 복원이 막혔다. 아래 격자의 두 본문 행이 y 200~260
    표로 복원돼야 한다.
    """
    page = _two_rule_grid_below_ruled_grid_page()
    ruled = extract_ruled_tables(page, excluded_span_indices={4, 5, 6})
    grid_tables = [t for t in ruled.tables if t.strategy == ParseStrategy.RULED_TABLE]
    assert len(grid_tables) == 1, "위 격자 표는 그대로 탐지돼야 한다"
    h_tables = [t for t in ruled.tables if t.strategy == ParseStrategy.HORIZONTAL_RULED_TABLE]
    assert len(h_tables) == 1, "격자 표가 쓴 스팬은 아래 격자의 복원을 막지 않는다"
    table = h_tables[0]
    assert table.bbox.top == pytest.approx(200.0)
    assert table.bbox.bottom == pytest.approx(260.0)
    texts = [cell.text for cell in table.cells]
    assert "Alpha" in texts
    assert not {"11", "22", "33"} & set(texts), "제외된 칸은 복원 표 본문 셀로 새지 않는다"


# ---------------------------------------------------------------------------
# 후속: 복원 후보선을 이어 붙여도 일반 선의 묶음 기준은 마지막 일반 선이다
# ---------------------------------------------------------------------------


def test_recovery_candidate_chaining_keeps_ordinary_rule_group_basis() -> None:
    """복원 후보선(200·260)이 끼어도 일반 선(255·265·280)은 마지막 일반 선과 비교한다.

    복원 후보선을 그룹 끝에 이어 붙이면 일반 선 비교 기준(`grp[-1]`)이 후보선으로 바뀐다.
    그러면 265가 260과 5pt밖에 떨어지지 않아 새 그룹으로 갈라지고, 일반 선 부분 그룹이
    255·280 두 선만 남아 첫 선 위 밴드가 24pt로 넓어진다. 복원 후보선은 같은 격자 출처의
    후보선끼리만 잇고, 일반 선은 계속 마지막 일반 선과 비교해야 한다.
    """
    page = _two_rule_open_grid_page()
    grid = 1
    r200 = _HSeg(y=200.0, x0=60.0, x1=540.0)
    r260 = _HSeg(y=260.0, x0=60.0, x1=540.0)
    ordinary = [_HSeg(y=y, x0=60.0, x1=540.0) for y in (255.0, 265.0, 280.0)]
    recoverable = {r200: grid, r260: grid}
    cand_lines = sorted([r200, r260, *ordinary], key=lambda h: h.y)

    groups = _group_horizontal_rules(cand_lines, recoverable, page.height)

    assert all([seg.y for seg in grp] == sorted(seg.y for seg in grp) for grp in groups), (
        "그룹 안의 선은 y 오름차순을 유지해야 한다"
    )
    ordinary_parts = [
        [seg.y for seg in part]
        for grp in groups
        for part, grid_id in _split_rule_group_by_provenance(grp, recoverable)
        if grid_id is None
    ]
    assert ordinary_parts == [[255.0, 265.0, 280.0]], (
        "복원 후보선을 이어 붙여도 일반 선 부분 그룹은 255·265·280을 유지해야 한다"
    )
    recovery_parts = [
        [seg.y for seg in part]
        for grp in groups
        for part, grid_id in _split_rule_group_by_provenance(grp, recoverable)
        if grid_id is not None
    ]
    assert recovery_parts == [[200.0, 260.0]], (
        "복원 후보선은 같은 격자 출처의 후보선끼리만 이어져야 한다"
    )
