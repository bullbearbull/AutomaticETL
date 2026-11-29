"""PDF 머리글/바닥글 사전 탐지 리뷰 후속 일괄 수정 검증(D-1~D-4).

모든 데이터는 지어낸 합성 값이다. D-1/D-2 테스트는 해당 수정 이전 코드에서 실패하도록
설계됐다.
- D-1: 정수 셀이 쪽번호 후보로 제외돼 스팬이 부족해진 소형 가로선 표도 보호 영역을
       반환해야 한다. 선 밖의 실제 쪽번호는 계속 제거되어야 한다.
- D-2: 열린 격자(세로 외곽선 생략)의 왼쪽 열 스팬이 전부 제외돼 열 복원에 실패해도
       격자 영역은 보호에 남아야 한다.
- D-3: 모든 표 영역이 선 확인 영역이면 전체 줄 재구성을 생략한다(동작 보존).
- D-4: 사전 탐지의 텍스트 품질·시각 영역 계산은 같은 제외 스팬 조건에서 재사용한다.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, NoReturn

import pytest

from autoetl.parser import ParseOptions, ParseStrategy, parse_document
from autoetl.parser.pdf.geometry import RawPageData, RawVectorLine
from autoetl.parser.pdf.tables import extract_ruled_tables
from tests.test_parser_pdf import (
    _HF_TABLE_PAGES,
    _add_running_header_footer,
    _build_pdf_bytes,
    _hf_span,
    _PdfPageSpec,
)

# ---------------------------------------------------------------------------
# D-1. 정수 셀 제외로 실패한 소형 가로선 표 후보는 보호 영역을 남긴다
# ---------------------------------------------------------------------------


def _add_bottom_horizontal_table(pg: _PdfPageSpec) -> None:
    """페이지 최하단 2행 가로선 표 — 정수 셀이 쪽번호 영역(>=92%)에 걸친다(전부 지어낸 값)."""
    for y in (746, 768, 790):
        pg.add_line(60, y, 340, y)
    pg.add_text("Item", 70, 754, font="F2", size=10.0)
    pg.add_text("Count", 250, 754, font="F2", size=10.0)
    pg.add_text("Total", 70, 776, size=10.0)
    # 정수 전용 셀: 같은 행의 레이블과 가로 간격이 커 별도 줄이 되고, 페이지 하단 92%
    # 영역(>=774.6pt)에 걸려 사전 탐지에서 쪽번호 후보로 제외된다.
    pg.add_text("1234", 250, 776, size=10.0)


def _small_horizontal_table_pages() -> list[_PdfPageSpec]:
    pages: list[_PdfPageSpec] = []
    for p_idx in range(_HF_TABLE_PAGES):
        pg = _PdfPageSpec()
        _add_running_header_footer(pg, p_idx + 1)
        pg.add_text("Daily Operations Summary", 60, 112, font="F2", size=14.0)
        for i in range(4):
            pg.add_text(
                f"Paragraph line {i + 1} describes the inventory workflow at site {p_idx + 1}.",
                60,
                150 + i * 30,
                size=10.5,
            )
        _add_bottom_horizontal_table(pg)
        pages.append(pg)
    return pages


def test_small_horizontal_table_integer_cell_at_page_bottom_survives(tmp_path: Path) -> None:
    """2행 가로선 표의 정수 셀이 페이지 최하단에 있어도 쪽번호로 지워지지 않는다.

    수정 전에는 정수 셀(`1234`)이 사전 탐지에서 쪽번호 후보로 제외돼 밴드 스팬이 4개
    미만이 되고 표 영역 자체가 반환되지 않았다. 영역이 없으면 보호도 없어 그 셀이
    쪽번호로 삭제됐다. 제외 스팬을 포함해 재검증한 보호 영역으로 셀이 살아남아야 한다.
    """
    pdf_path = tmp_path / "small_horizontal_bottom.pdf"
    pdf_path.write_bytes(_build_pdf_bytes(_small_horizontal_table_pages()))

    doc = parse_document(pdf_path, options=ParseOptions(extract_crops=False))

    for page in doc.pages:
        assert len(page.tables) == 1
        assert page.tables[0].strategy == ParseStrategy.HORIZONTAL_RULED_TABLE
        assert page.tables[0].headers == ["Item", "Count"]
        assert page.tables[0].rows == [["Total", "1234"]]
        # 표 셀은 머리글/바닥글로 새지 않고, 실제 머리글·쪽번호는 계속 분리된다
        assert [b.text for b in page.header_footer_blocks] == [
            "Sample Inventory Report 2026",
            f"- {page.page} -",
        ]


def test_page_number_below_small_horizontal_table_is_still_removed(tmp_path: Path) -> None:
    """표 하단선 밖(아래)의 실제 쪽번호는 표 셀 보호와 무관하게 계속 제거된다.

    보호 영역은 가로선 밴드 안의 텍스트로만 결정되므로, 하단선(y=790) 아래에 홀로 있는
    쪽번호는 영역 밖에 있어 제거 대상 그대로여야 한다.
    """
    pages = _small_horizontal_table_pages()
    for p_idx, pg in enumerate(pages):
        # 하단선 아래, 표 밴드(y <= 792) 밖의 실제 쪽번호(전부 지어낸 값)
        pg.add_text(str(p_idx + 1), 280, 800, size=9.0)
    pdf_path = tmp_path / "small_horizontal_page_number.pdf"
    pdf_path.write_bytes(_build_pdf_bytes(pages))

    doc = parse_document(pdf_path, options=ParseOptions(extract_crops=False))

    for page in doc.pages:
        # 선 밖 쪽번호는 제거되고, 선 안 정수 셀은 표에 남는다
        assert [b.text for b in page.header_footer_blocks] == [
            "Sample Inventory Report 2026",
            str(page.page),
            f"- {page.page} -",
        ]
        assert len(page.tables) == 1
        assert page.tables[0].rows == [["Total", "1234"]]
        body_text = "\n".join(b.text for b in page.blocks)
        assert "Paragraph line 1 describes" in body_text


def test_horizontal_ruled_region_kept_when_integer_cell_excluded() -> None:
    """정수 셀 제외로 스팬이 부족해도 가로선 표 보호 영역은 반환돼야 한다(단위 검증).

    수정 전에는 밴드 스팬 < 4가 무조건 `continue`를 촉발해 영역이 consumed_table_boxes에서
    빠졌다. 세로선이 없으므로 격자 경로가 아닌 가로선 경로의 복원만 검증한다.
    """
    page = RawPageData(
        page=1,
        width=595.0,
        height=842.0,
        rotation=0,
        spans=[
            _hf_span("Item", 70, 745.8, 90, 755.8),
            _hf_span("Count", 250, 745.8, 276, 755.8),
            _hf_span("Total", 70, 767.8, 92, 777.8),
            _hf_span("1234", 250, 767.8, 272, 777.8),  # 쪽번호 후보로 제외되는 정수 셀
        ],
        lines=[RawVectorLine(x0=60.0, top=y, x1=340.0, bottom=y) for y in (746, 768, 790)],
        rects=[],
        curves=[],
        images=[],
    )

    # 정수 셀(인덱스 3) 제외 → 남은 스팬 3개(< 4) → 표는 못 만들지만 영역은 남아야 한다
    partial = extract_ruled_tables(page, excluded_span_indices={3})
    assert partial.tables == []
    assert partial.consumed_table_boxes != ()

    # 제외가 없으면 표가 정상 생성된다
    full = extract_ruled_tables(page, excluded_span_indices=set())
    assert len(full.tables) == 1
    assert full.tables[0].rows == [["Total", "1234"]]


# ---------------------------------------------------------------------------
# D-2. 왼쪽 열 스팬이 전부 제외된 열린 격자도 영역은 보호에 남긴다
# ---------------------------------------------------------------------------


def _open_grid_left_digits_page() -> RawPageData:
    """열린 격자(왼쪽 세로 외곽선 없음) + 왼쪽 열 정수 셀 2개(전부 지어낸 값).

    가로선은 x 60~500, 세로선은 x 250·500에만 있어 왼쪽 열(x 60~250)은 세로 외곽선이
    없는 열린 날개다. 왼쪽 열 정수 셀은 쪽번호 영역(>=92%)에 걸려 제외된다. 오른쪽 열
    스팬은 1개뿐이라 가로선 표 경로(밴드 스팬 >= 4)로는 복원되지 않는다.
    """
    lines = [RawVectorLine(x0=60.0, top=y, x1=500.0, bottom=y) for y in (768, 790, 812)]
    lines += [RawVectorLine(x0=x, top=768.0, x1=x, bottom=812.0) for x in (250, 500)]
    return RawPageData(
        page=1,
        width=595.0,
        height=842.0,
        rotation=0,
        spans=[
            _hf_span("11", 70, 767.8, 81, 777.8),  # 왼쪽 열 정수 셀(쪽번호 후보로 제외)
            _hf_span("22", 70, 789.8, 81, 799.8),  # 왼쪽 열 정수 셀(쪽번호 후보로 제외)
            _hf_span("Alpha", 260, 767.8, 288, 777.8),  # 오른쪽 열 본문 셀
        ],
        lines=lines,
        rects=[],
        curves=[],
        images=[],
    )


def test_open_grid_region_kept_when_left_column_fully_excluded() -> None:
    """열린 격자의 왼쪽 열 스팬이 전부 제외돼 열 복원에 실패해도 영역은 보호에 남아야 한다.

    수정 전에는 왼쪽 날개 복원이 제외 스팬 때문에 실패하면 n_cols=1이 돼 영역이
    used_boxes(consumed_table_boxes)에서 빠졌다. 제외된 스팬이 있는 영역은 남겨 그 안의
    쪽번호성 숫자 행이 삭제되지 않게 해야 한다. 제외 스팬이 없는 영역은 기존처럼 건너뛴다.
    """
    page = _open_grid_left_digits_page()

    # 왼쪽 열 정수 셀(인덱스 0, 1) 전부 제외 → 열 복원 실패 → 표는 못 만들지만 영역은 남아야 한다
    partial = extract_ruled_tables(page, excluded_span_indices={0, 1})
    assert partial.tables == []
    assert partial.consumed_table_boxes != ()

    # 제외가 없으면 왼쪽 열이 복원돼 표가 정상 생성된다
    full = extract_ruled_tables(page, excluded_span_indices=set())
    assert len(full.tables) == 1

    # 제외된 스팬이 없는 영역은 열 복원 실패 시 여전히 건너뛴다(기존 동작 유지)
    no_left = RawPageData(
        page=1,
        width=595.0,
        height=842.0,
        rotation=0,
        spans=[_hf_span("Alpha", 260, 767.8, 288, 777.8)],
        lines=page.lines,
        rects=[],
        curves=[],
        images=[],
    )
    skipped = extract_ruled_tables(no_left, excluded_span_indices=set())
    assert skipped.tables == []
    assert skipped.consumed_table_boxes == ()


def test_open_grid_left_digits_rows_survive(tmp_path: Path) -> None:
    """열린 격자의 왼쪽 열 정수 행이 전부 쪽번호 후보로 제외돼도 셀이 지워지지 않는다."""
    pages: list[_PdfPageSpec] = []
    for p_idx in range(_HF_TABLE_PAGES):
        pg = _PdfPageSpec()
        pg.add_text("Sample Inventory Report 2026", 60, 50, size=9.0)
        # 쪽번호는 하단선(y=812) 아래로 충분히 떨어뜨려 보호 영역 밖에 둔다
        pg.add_text(f"- {p_idx + 1} -", 280, 828, size=9.0)
        pg.add_text("Daily Operations Summary", 60, 112, font="F2", size=14.0)
        for i in range(4):
            pg.add_text(
                f"Paragraph line {i + 1} describes the inventory workflow at site {p_idx + 1}.",
                60,
                150 + i * 30,
                size=10.5,
            )
        # 열린 격자: 가로선은 왼쪽(x 60)까지 뻗고 세로선은 x 250·500에만
        for y in (768, 790, 812):
            pg.add_line(60, y, 500, y)
        for x in (250, 500):
            pg.add_line(x, 768, x, 812)
        pg.add_text("11", 70, 776, size=10.0)  # 쪽번호 영역 정수 셀 → 사전 탐지에서 제외
        pg.add_text("22", 70, 798, size=10.0)  # 쪽번호 영역 정수 셀 → 사전 탐지에서 제외
        pg.add_text("Alpha", 260, 776, size=10.0)
        pages.append(pg)
    pdf_path = tmp_path / "open_grid_left_digits.pdf"
    pdf_path.write_bytes(_build_pdf_bytes(pages))

    doc = parse_document(pdf_path, options=ParseOptions(extract_crops=False))

    for page in doc.pages:
        assert len(page.tables) == 1
        assert page.tables[0].headers == ["11", "Alpha"]
        assert page.tables[0].rows == [["22", ""]]
        assert [b.text for b in page.header_footer_blocks] == [
            "Sample Inventory Report 2026",
            f"- {page.page} -",
        ]


# ---------------------------------------------------------------------------
# D-3. 모든 영역이 선 확인 영역이면 줄 재구성 생략(동작 보존)
# ---------------------------------------------------------------------------


def test_all_ruled_regions_skip_line_rebuild(monkeypatch: pytest.MonkeyPatch) -> None:
    """모든 표 영역이 선 확인 영역이면 전체 줄을 다시 만들지 않고 그대로 보호한다."""
    from autoetl.parser.pdf import layout as pdf_layout

    pages = [
        RawPageData(
            page=1,
            width=595.0,
            height=842.0,
            rotation=0,
            spans=[
                _hf_span("Confidential Draft", 60, 38, 200, 46),
                _hf_span("160", 70, 800, 90, 810),
            ],
            lines=[],
            rects=[],
            curves=[],
            images=[],
        )
    ]
    index = pdf_layout.build_hf_zone_index(pages)
    regions = {1: ((60.0, 740.0, 340.0, 815.0),)}

    def fail_rebuild(*args: Any, **kwargs: Any) -> NoReturn:
        raise AssertionError("선 확인 영역만 있을 때는 줄을 재구성하지 않아야 한다")

    monkeypatch.setattr(pdf_layout, "_build_lines_from_spans", fail_rebuild)
    hf_map, _, _ = pdf_layout.detect_running_headers_footers(
        pages, table_regions=regions, ruled_regions=regions, index=index
    )
    # 영역 안 정수 줄은 보호되고, 단일 페이지의 비상단 머리글은 반복 판정 대상이 아니다
    assert hf_map[1] == frozenset()


# ---------------------------------------------------------------------------
# D-4. 사전 탐지 텍스트 품질·시각 영역 계산 재사용(동작 보존)
# ---------------------------------------------------------------------------


def test_precheck_visuals_and_text_quality_reused_in_analysis(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """제외 스팬이 같으면 사전 탐지의 텍스트 품질·시각 영역 계산을 실제 탐지에서 재사용한다.

    수정 전에는 detect_page_visuals·analyze_text_quality가 사전 탐지와 실제 탐지에서
    같은 인자로 두 번씩 계산됐다. 재사용 조건(확실한 머리글/바닥글 스팬과 최종 제외
    스팬이 일치)이 충족되는 문서에서는 페이지당 한 번만 계산되어야 한다.
    """
    from autoetl.parser.pdf import adapter as pdf_adapter
    from autoetl.parser.pdf.visuals import analyze_text_quality as real_atq
    from autoetl.parser.pdf.visuals import detect_page_visuals as real_vis

    atq_calls: list[int] = []
    vis_calls: list[int] = []

    def atq_spy(page: RawPageData) -> Any:
        atq_calls.append(page.page)
        return real_atq(page)

    def vis_spy(page: RawPageData, **kwargs: Any) -> Any:
        vis_calls.append(page.page)
        return real_vis(page, **kwargs)

    monkeypatch.setattr(pdf_adapter, "analyze_text_quality", atq_spy)
    monkeypatch.setattr(pdf_adapter, "detect_page_visuals", vis_spy)

    # 표가 없는 문서: 최종 머리글/바닥글 스팬 == 확실한 머리글/바닥글 스팬(재사용 조건 충족)
    pages: list[_PdfPageSpec] = []
    for p_idx in range(_HF_TABLE_PAGES):
        pg = _PdfPageSpec()
        _add_running_header_footer(pg, p_idx + 1)
        pg.add_text("Operating Review", 60, 112, font="F2", size=14.0)
        for i in range(6):
            pg.add_text(
                f"Paragraph line {i + 1} covers the workflow at site {p_idx + 1}.",
                60,
                150 + i * 30,
                size=10.5,
            )
        pages.append(pg)
    pdf_path = tmp_path / "reuse_precheck.pdf"
    pdf_path.write_bytes(_build_pdf_bytes(pages))

    doc = parse_document(pdf_path, options=ParseOptions(extract_crops=False))

    assert doc.routing_plan.summary.running_header_detected is True
    assert atq_calls == list(range(1, _HF_TABLE_PAGES + 1))
    assert vis_calls == list(range(1, _HF_TABLE_PAGES + 1))
