"""PDF 머리글/바닥글 사전 탐지 리뷰 후속 일괄 수정 검증(C-1~C-4).

모든 데이터는 지어낸 합성 값이다. 각 테스트는 해당 수정 이전 코드에서 실패하도록 설계됐다.
- C-1: 가로선 표(격자 아님)도 행 간격과 무관하게 보호되어야 한다.
- C-2: 일부 스팬만 제외돼 남은 셀이 2개 미만이어도 격자 영역은 보호에 남아야 한다.
- C-3: 그림 레이블이 무선 표로 오탐된 영역은 실제 머리글/바닥글을 가리지 않아야 한다.
- C-4: 일부 페이지 본문에 우연히 겹치는 진짜 머리글/바닥글은 여전히 제거되어야 한다.
"""

from __future__ import annotations

from pathlib import Path

from autoetl.parser import ParseOptions, ParseStrategy, parse_document
from autoetl.parser.pdf.extractor import extract_pdf_document
from autoetl.parser.pdf.geometry import RawPageData, RawVectorLine, rect_contains_center
from autoetl.parser.pdf.layout import (
    build_hf_zone_index,
    find_certain_header_footer_spans,
)
from autoetl.parser.pdf.tables import extract_borderless_tables, extract_ruled_tables
from tests.test_parser_pdf import (
    _HF_TABLE_PAGES,
    _add_running_header_footer,
    _build_pdf_bytes,
    _hf_span,
    _PdfPageSpec,
)

# ---------------------------------------------------------------------------
# C-1. 선(격자·가로선)으로 확인된 표 영역은 행 간격과 무관하게 항상 보호
# ---------------------------------------------------------------------------


def test_horizontal_ruled_wide_pitch_bottom_digits_row_survives(tmp_path: Path) -> None:
    """헤더선+하단선만 있는 2행 가로선 표(행 간격 > 120pt)의 하단 숫자 행은 지워지지 않는다.

    수정 전에는 행 간격 검사(`_HF_REGION_MAX_ROW_PITCH`)가 가로선 표 영역에도 적용돼, 행 간격이
    120pt를 넘으면 보호 근거가 부족해 하단 숫자 전용 행이 반복 서명으로 삭제됐다. 선으로 확인된
    표 영역(격자·가로선)은 행 수·행 간격과 무관하게 보호해야 한다.

    하단 숫자 행은 페이지마다 서명(숫자 값)은 같되 세로 위치를 조금씩 달리해, 확실한
    머리글/바닥글(같은 위치 반복)로는 제외되지 않으면서도 반복 서명 판정에서는 제거 대상이
    되게 한다. 이렇게 해야 사전 탐지에서 표 영역이 탐지된 채 보호 근거만 행 간격 때문에
    탈락하는 상황을 재현할 수 있다.
    """
    pages: list[_PdfPageSpec] = []
    for p_idx in range(_HF_TABLE_PAGES):
        pg = _PdfPageSpec()
        _add_running_header_footer(pg, p_idx + 1)
        # 세로선 없이 헤더 가로선 + 하단 가로선만(간격 160pt > 120pt)
        pg.add_line(60, 640, 340, 640)
        pg.add_line(60, 800, 340, 800)
        pg.add_text("Item", 70, 624, font="F2", size=10.0)
        pg.add_text("Count", 250, 624, font="F2", size=10.0)
        # 하단 숫자 전용 행(하단 영역에 걸침, 전부 지어낸 값). 행 간격 > 120pt가 되도록
        # 헤더 행(y~621)과 128pt 이상 떨어뜨리고, 페이지마다 위치를 11pt씩 달리한다.
        row_top = 752 + p_idx * 11
        pg.add_text("160.5", 70, row_top, size=10.0)
        pg.add_text("240.5", 250, row_top, size=10.0)
        pg.add_text("Daily Operations Summary", 60, 112, font="F2", size=14.0)
        for i in range(4):
            pg.add_text(
                f"Paragraph line {i + 1} describes the inventory workflow at site {p_idx + 1}.",
                60,
                150 + i * 30,
                size=10.5,
            )
        pages.append(pg)
    pdf_path = tmp_path / "horizontal_wide_pitch.pdf"
    pdf_path.write_bytes(_build_pdf_bytes(pages))

    doc = parse_document(pdf_path, options=ParseOptions(extract_crops=False))

    for page in doc.pages:
        assert len(page.tables) == 1
        assert page.tables[0].strategy == ParseStrategy.HORIZONTAL_RULED_TABLE
        assert page.tables[0].rows == [["160.5", "240.5"]]
        assert [b.text for b in page.header_footer_blocks] == [
            "Sample Inventory Report 2026",
            f"- {page.page} -",
        ]
        body_text = "\n".join(b.text for b in page.blocks)
        assert "Paragraph line 1 describes" in body_text


# ---------------------------------------------------------------------------
# C-2. 일부 스팬 제외로 남은 셀이 2개 미만이어도 격자 영역은 보호에 남긴다
# ---------------------------------------------------------------------------


def _grid_partial_page() -> RawPageData:
    """3행x2열 격자 + 본문 행 셀 하나 + 쪽번호 영역 숫자 셀 하나(전부 지어낸 값)."""
    lines = [RawVectorLine(x0=60.0, top=y, x1=340.0, bottom=y) for y in (700, 730, 760, 830)]
    lines += [RawVectorLine(x0=x, top=700.0, x1=x, bottom=830.0) for x in (60, 200, 340)]
    return RawPageData(
        page=1,
        width=595.0,
        height=842.0,
        rotation=0,
        spans=[
            _hf_span("North", 70, 702, 110, 712),  # 본문 행 셀(제외되지 않음)
            _hf_span("160", 70, 808, 90, 818),  # 쪽번호 영역 숫자 셀(확실한 머리글/바닥글로 제외)
        ],
        lines=lines,
        rects=[],
        curves=[],
        images=[],
    )


def test_grid_region_kept_when_partial_exclusion_leaves_one_cell() -> None:
    """격자 스팬 일부만 제외돼 남은 텍스트 셀이 2개 미만이어도 격자 영역은 보호에 남아야 한다.

    수정 전에는 `non_empty_cells < 2`가 무조건 `continue`를 촉발해 영역이 used_boxes /
    grid_table_boxes에서 빠졌다. 제외된 스팬이 있는 영역은 (전부 제외된 경우의 복원 경로처럼)
    영역 자체를 남겨 그 안의 숫자 행이 쪽번호로 삭제되지 않게 해야 한다.
    """
    page = _grid_partial_page()

    # "160" 스팬(인덱스 1)만 제외 → 남은 셀 1개(< 2) → 표는 못 만들지만 영역은 남아야 한다
    partial = extract_ruled_tables(page, excluded_span_indices={1})
    assert partial.tables == []
    assert partial.grid_table_boxes != ()
    assert partial.consumed_table_boxes != ()

    # 제외가 없으면 셀 2개(North + 160)로 표가 정상 생성된다
    full = extract_ruled_tables(page, excluded_span_indices=set())
    assert len(full.tables) == 1

    # 제외된 스팬이 없는 영역은 남은 셀이 2개 미만이면 여전히 건너뛴다(기존 동작 유지)
    one_cell_page = RawPageData(
        page=1,
        width=595.0,
        height=842.0,
        rotation=0,
        spans=[_hf_span("North", 70, 702, 110, 712)],
        lines=page.lines,
        rects=[],
        curves=[],
        images=[],
    )
    skipped = extract_ruled_tables(one_cell_page, excluded_span_indices=set())
    assert skipped.tables == []
    assert skipped.grid_table_boxes == ()


def test_grid_partial_exclusion_bottom_digits_row_survives(tmp_path: Path) -> None:
    """일부 셀만 확실한 머리글/바닥글로 제외된 격자 표의 하단 숫자 행도 쪽번호로 지워지지 않는다."""
    pages: list[_PdfPageSpec] = []
    for p_idx in range(_HF_TABLE_PAGES):
        pg = _PdfPageSpec()
        _add_running_header_footer(pg, p_idx + 1)
        for y in (700, 730, 760, 830):
            pg.add_line(60, y, 340, y)
        for x in (60, 200, 340):
            pg.add_line(x, 700, x, 830)
        pg.add_text("North", 70, 710, size=10.0)  # 본문 행(하단 영역 밖) → 제외되지 않음
        pg.add_text("160", 70, 816, size=10.0)  # 쪽번호 영역 숫자 행 → 확실한 머리글/바닥글로 제외
        pages.append(pg)
    pdf_path = tmp_path / "grid_partial_exclusion.pdf"
    pdf_path.write_bytes(_build_pdf_bytes(pages))

    doc = parse_document(pdf_path, options=ParseOptions(extract_crops=False))

    rows = [row for page in doc.pages for table in page.tables for row in table.rows]
    assert any("160" in row for row in rows)
    for page in doc.pages:
        assert "160" not in [b.text for b in page.header_footer_blocks]


# ---------------------------------------------------------------------------
# C-3. 그림 레이블의 무선 표 오탐 영역은 실제 머리글/바닥글을 가리지 않는다
# ---------------------------------------------------------------------------


def _figure_label_pages() -> list[_PdfPageSpec]:
    """5페이지: 진짜 반복 머리글 + 그 머리글을 덮는 그림(벡터 차트) 레이블(전부 지어낸 값).

    레이블(Q1/42.0, Q2/57.0, Q3/63.0)은 3행x2열 수치 패턴이라 무선 표 탐지가 표로 오탐할 수 있고,
    그 영역이 상단 머리글 줄을 공간적으로 덮는다. 차트 곡선·축선이 있어 시각 영역으로도 탐지된다.
    """
    pages: list[_PdfPageSpec] = []
    for p_idx in range(_HF_TABLE_PAGES):
        pg = _PdfPageSpec()
        # 진짜 반복 머리글(그림 레이블 영역 안에 공간적으로 위치)
        pg.add_text("Confidential Draft", 60, 38, size=9.0)
        pg.add_text(f"- {p_idx + 1} -", 280, 815, size=9.0)
        # 그림 레이블(3행x2열, 수치/코드) — 머리글 줄을 위아래로 감싸는 배치.
        # 값은 소수점 표기라 쪽번호(정수 전용)로 제외되지 않고, 3행 반복이라 표 행 패턴으로
        # 인식되어 확실한 머리글/바닥글에서도 제외되지 않는다(무선 표 탐지에 그대로 참여).
        for row, (label, value) in enumerate((("Q1", "42.0"), ("Q2", "57.0"), ("Q3", "63.0"))):
            pg.add_text(label, 55, 28 + row * 30, size=10.0)
            pg.add_text(value, 240, 28 + row * 30, size=10.0)
        # 차트 곡선 3개 + 축선 2개(벡터 도식 군집을 이루는 그림 본체)
        pg.add_curve(55, 95, 110, 60, 170, 75, 250, 35)
        pg.add_curve(55, 90, 120, 80, 180, 50, 250, 55)
        pg.add_curve(55, 98, 130, 90, 190, 85, 250, 70)
        pg.add_line(50, 25, 50, 100)  # y축
        pg.add_line(50, 100, 270, 100)  # x축
        pg.add_text("Quarterly Operations Narrative", 60, 140, font="F2", size=14.0)
        for i in range(4):
            pg.add_text(
                f"Paragraph line {i + 1} explains the operational workflow at site {p_idx + 1}.",
                60,
                180 + i * 30,
                size=10.5,
            )
        pages.append(pg)
    return pages


def test_figure_label_borderless_region_does_not_shield_header(tmp_path: Path) -> None:
    """그림 레이블이 실제 무선 표 탐지기로 표 영역이 돼도 그 안의 진짜 머리글은 제거되어야 한다.

    수정 전에는 사전 탐지가 시각 영역을 고려하지 않아 그림 레이블의 무선 표 오탐 영역이
    머리글을 보호(삭제 방지)했다. 영역 보호 근거는 행 수만으로는 부족하며, 그림/시각 영역과
    겹치는 무선 표 영역은 보호에서 제외되어야 한다.
    """
    pdf_path = tmp_path / "figure_labels.pdf"
    pdf_path.write_bytes(_build_pdf_bytes(_figure_label_pages()))

    # 실제 무선 표 탐지기가 이 픽스처에서 (머리글을 덮는) 표 영역을 만들어내는지 확인한다.
    extracted = extract_pdf_document(pdf_path)
    index = build_hf_zone_index(extracted.pages)
    certain = find_certain_header_footer_spans(extracted.pages, index=index)
    raw_page = extracted.pages[0]
    borderless = extract_borderless_tables(
        raw_page, excluded_span_indices=set(certain[raw_page.page])
    )
    assert borderless.tables, "픽스처는 실제 무선 표 탐지기가 표 영역을 만들도록 구성돼야 한다"
    header_span = next(sp for sp in raw_page.spans if sp.text == "Confidential Draft")
    assert any(
        rect_contains_center(
            box, (header_span.x0, header_span.top, header_span.x1, header_span.bottom), margin=2.0
        )
        for box in borderless.consumed_table_boxes
    ), "오탐 영역이 머리글 줄을 덮어야 한다"

    doc = parse_document(pdf_path, options=ParseOptions(extract_crops=False))

    assert doc.routing_plan.summary.running_header_detected is True
    for page in doc.pages:
        hf_texts = [b.text for b in page.header_footer_blocks]
        assert "Confidential Draft" in hf_texts
        body_text = "\n".join(b.text for b in page.blocks)
        assert "Confidential Draft" not in body_text
        assert "Paragraph line 1 explains" in body_text


# ---------------------------------------------------------------------------
# C-4. 일부 페이지 본문에 우연히 겹치는 진짜 머리글/바닥글은 여전히 제거
# ---------------------------------------------------------------------------


def test_header_with_sparse_body_occurrences_is_still_removed(tmp_path: Path) -> None:
    """매 페이지 머리글로 반복되면서 일부 페이지 본문에 한 번씩 겹치는 줄은 머리글로 제거돼야 한다.

    수정 전에는 본문 반복 임계가 완화된 페이지 임계(3~4페이지 문서에서 2페이지)라서, 진짜
    머리글이 두 페이지 본문에 우연히 나타나면 모든 페이지에서 제거되지 않았다. 본문 반복 예외는
    거의 모든 페이지의 본문에 나타나는 줄에만 적용되어야 한다.
    """
    n_pages = 4
    pages: list[_PdfPageSpec] = []
    for p_idx in range(n_pages):
        pg = _PdfPageSpec()
        pg.add_text("Sample Inventory Report 2026", 60, 33, size=9.0)
        # 매 페이지 같은 위치의 머리글이면서, 아래에서 일부 페이지 본문에도 한 번씩 등장
        pg.add_text("Quarterly Compliance Checklist", 60, 45, size=9.0)
        pg.add_text(f"- {p_idx + 1} -", 280, 815, size=9.0)
        pg.add_text("Operating Review", 60, 112, font="F2", size=14.0)
        for i in range(6):
            pg.add_text(
                f"Paragraph line {i + 1} covers the compliance workflow at site {p_idx + 1}.",
                60,
                150 + i * 30,
                size=10.5,
            )
        if p_idx in (0, 1):
            # 본문(상·하단 영역 밖)에 독립 줄로 한 번씩 등장(전부 지어낸 값)
            pg.add_text("Quarterly Compliance Checklist", 60, 400, size=10.0)
        pages.append(pg)
    pdf_path = tmp_path / "sparse_body_header.pdf"
    pdf_path.write_bytes(_build_pdf_bytes(pages))

    doc = parse_document(pdf_path, options=ParseOptions(extract_crops=False))

    assert doc.routing_plan.summary.running_header_detected is True
    for page in doc.pages:
        hf_texts = [b.text for b in page.header_footer_blocks]
        assert "Quarterly Compliance Checklist" in hf_texts
        assert "Sample Inventory Report 2026" in hf_texts
        body_text = "\n".join(b.text for b in page.blocks)
        # 머리글은 본문에서 사라지고, 본문에 독립 줄로 있던 경우는 그 한 번만 남는다
        assert body_text.count("Quarterly Compliance Checklist") == (
            1 if page.page in (1, 2) else 0
        )
        assert "Paragraph line 1 covers" in body_text
