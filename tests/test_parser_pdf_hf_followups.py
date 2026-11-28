"""PDF 머리글/바닥글 사전 탐지 후속 수정 검증 — 짧은 문서 표 보호·행 수 판정·스캔 술어·본문 반복 줄.

모든 데이터는 지어낸 합성 값이다. 각 테스트는 해당 수정 이전 코드에서 실패하도록 설계됐다.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from autoetl.parser import ParseOptions, parse_document
from autoetl.parser.pdf.geometry import RawPageData
from tests.test_parser_pdf import (
    _HF_TABLE_PAGES,
    _add_running_header_footer,
    _build_pdf_bytes,
    _hf_span,
    _PdfPageSpec,
)

# ---------------------------------------------------------------------------
# A-1. 페이지 수와 무관한 표 영역 사전 탐지 (3페이지 기준은 반복 머리글 판정 전용)
# ---------------------------------------------------------------------------


def test_two_page_grid_table_digits_row_at_page_bottom_survives(tmp_path: Path) -> None:
    """2페이지 문서에서도 하단 쪽번호 영역의 숫자 전용 격자 표 행은 쪽번호로 지워지지 않는다.

    수정 전에는 3페이지 미만이면 표 영역 사전 탐지를 건너뛰어, `_is_page_number_line`이
    표 안의 숫자 행(`160`)을 쪽번호로 삭제했다. 표 행 보호는 페이지 수와 무관해야 한다.
    """
    pages: list[_PdfPageSpec] = []
    for p_idx in range(2):
        pg = _PdfPageSpec()
        _add_running_header_footer(pg, p_idx + 1)
        # 하단 격자 표: 마지막 행이 쪽번호 영역(>=92%)에 걸친 숫자 전용 행(전부 지어낸 값)
        for y in (680, 730, 755, 800):
            pg.add_line(60, y, 340, y)
        for x in (60, 200, 340):
            pg.add_line(x, 680, x, 800)
        pg.add_text("Item", 70, 695, font="F2", size=10.0)
        pg.add_text("Count", 210, 695, font="F2", size=10.0)
        pg.add_text("North", 70, 745, size=10.0)
        pg.add_text("12", 210, 745, size=10.0)
        pg.add_text("160", 70, 780, size=10.0)
        pages.append(pg)
    pdf_path = tmp_path / "two_page_grid.pdf"
    pdf_path.write_bytes(_build_pdf_bytes(pages))

    doc = parse_document(pdf_path, options=ParseOptions(extract_crops=False))

    rows = [row for page in doc.pages for table in page.tables for row in table.rows]
    assert any("160" in row for row in rows)
    for page in doc.pages:
        assert "160" not in [b.text for b in page.header_footer_blocks]


# ---------------------------------------------------------------------------
# A-2. 영역 보호 근거: 영역 전체의 고유 행 수 + 격자 확인 영역 무조건 보호
# ---------------------------------------------------------------------------


def test_grid_table_body_outside_zone_last_row_survives(tmp_path: Path) -> None:
    """표 본문이 하단 영역 밖이고 마지막 행만 영역에 걸친 격자 표도 그 행을 잃지 않는다.

    수정 전에는 보호 조건이 상·하단 영역 줄만 세서, 영역에 걸친 줄이 하나(마지막 행)뿐이면
    보호 근거가 부족해 숫자 전용 마지막 행(`160`)이 쪽번호로 삭제됐다. 격자선이 확인된
    표 영역은 행 수와 무관하게 보호해야 한다.
    """
    pages: list[_PdfPageSpec] = []
    for p_idx in range(_HF_TABLE_PAGES):
        pg = _PdfPageSpec()
        _add_running_header_footer(pg, p_idx + 1)
        # 본문 행은 하단 11% 영역(>=749pt) 밖, 마지막 행만 쪽번호 영역(>=775pt)에 걸침
        for y in (680, 730, 755, 800):
            pg.add_line(60, y, 340, y)
        for x in (60, 200, 340):
            pg.add_line(x, 680, x, 800)
        pg.add_text("Item", 70, 695, font="F2", size=10.0)
        pg.add_text("Count", 210, 695, font="F2", size=10.0)
        pg.add_text("North", 70, 745, size=10.0)
        pg.add_text("12", 210, 745, size=10.0)
        pg.add_text("160", 70, 780, size=10.0)
        pages.append(pg)
    pdf_path = tmp_path / "grid_last_row_zone.pdf"
    pdf_path.write_bytes(_build_pdf_bytes(pages))

    doc = parse_document(pdf_path, options=ParseOptions(extract_crops=False))

    rows = [row for page in doc.pages for table in page.tables for row in table.rows]
    assert any("160" in row for row in rows)
    for page in doc.pages:
        assert "160" not in [b.text for b in page.header_footer_blocks]


def test_single_header_row_two_fragments_do_not_shield_header() -> None:
    """같은 기준선의 머리글 두 조각은 한 행으로 세어, 그림 오탐 영역이 머리글을 가리지 않는다.

    수정 전에는 줄 조각 수를 세서 한 행짜리 머리글이 두 조각으로 나뉘면 2로 계산됐고,
    그림/도식이 무선 표로 오인된 영역이 실제 머리글을 보호(삭제 방지)했다. 영역 전체의
    고유 행 수로 세면 한 행이므로 보호 근거가 부족해 머리글이 정상 제거된다.
    """
    from autoetl.parser.pdf.layout import detect_running_headers_footers

    pages: list[RawPageData] = []
    for p in range(1, _HF_TABLE_PAGES + 1):
        pages.append(
            RawPageData(
                page=p,
                width=595.0,
                height=842.0,
                rotation=0,
                spans=[
                    # 같은 기준선(top=38)의 가로로 떨어진 두 머리글 조각
                    _hf_span("Confidential", 60, 38, 160, 46),
                    _hf_span("Draft", 250, 38, 290, 46),
                    _hf_span("Body paragraph one.", 60, 200, 250, 210),
                    _hf_span("Body paragraph two.", 60, 400, 250, 410),
                ],
                lines=[],
                rects=[],
                curves=[],
                images=[],
            )
        )
    # 머리글 한 행(두 조각)만 덮는 그림 오탐 영역
    regions = dict.fromkeys(range(1, _HF_TABLE_PAGES + 1), ((50.0, 30.0, 320.0, 55.0),))
    hf_map, has_header, _ = detect_running_headers_footers(pages, table_regions=regions)
    assert has_header is True
    for p in range(1, _HF_TABLE_PAGES + 1):
        marked = {pages[p - 1].spans[i].text for i in hf_map[p]}
        assert "Confidential" in marked
        assert "Draft" in marked


def test_header_plus_footer_region_does_not_shield_header() -> None:
    """머리글 한 줄 + 바닥글 한 줄만 든 영역은 표 행이 아니므로 머리글/바닥글을 가리지 않는다.

    수정 전에는 상·하단 영역 줄을 합쳐 조각 수를 세서 머리글 1줄 + 바닥글 1줄이 2로
    계산돼 그림 오탐 영역이 실제 머리글/바닥글을 보호했다. 표 행으로 인정하려면 영역
    전체에서 실제 표 행(둘 이상의 인접 행)이 확인돼야 한다.
    """
    from autoetl.parser.pdf.layout import detect_running_headers_footers

    pages: list[RawPageData] = []
    for p in range(1, _HF_TABLE_PAGES + 1):
        pages.append(
            RawPageData(
                page=p,
                width=595.0,
                height=842.0,
                rotation=0,
                spans=[
                    _hf_span("Confidential Draft", 60, 38, 200, 46),
                    _hf_span("Body paragraph one.", 350, 200, 540, 210),
                    _hf_span("Body paragraph two.", 350, 400, 540, 410),
                    _hf_span("Internal use only", 60, 810, 200, 820),
                ],
                lines=[],
                rects=[],
                curves=[],
                images=[],
            )
        )
    # 머리글(상단)과 바닥글(하단) 한 줄씩만 덮는 세로로 긴 그림 오탐 영역(본문은 x 밖)
    regions = dict.fromkeys(range(1, _HF_TABLE_PAGES + 1), ((50.0, 30.0, 320.0, 825.0),))
    hf_map, has_header, has_footer = detect_running_headers_footers(pages, table_regions=regions)
    assert has_header is True
    assert has_footer is True
    for p in range(1, _HF_TABLE_PAGES + 1):
        marked = {pages[p - 1].spans[i].text for i in hf_map[p]}
        assert "Confidential Draft" in marked
        assert "Internal use only" in marked


# ---------------------------------------------------------------------------
# A-3. 스캔 판정 술어 통합 + detect_borderless 비활성 시 텍스트 품질 분석 생략
# ---------------------------------------------------------------------------


def test_precheck_skips_text_quality_when_borderless_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """detect_borderless가 꺼져 있으면 사전 탐지에서 analyze_text_quality를 계산하지 않는다.

    수정 전에는 text_q가 조건 밖으로 끌어올려져 옵션과 무관하게 매 페이지 계산됐다.
    """
    from autoetl.parser.pdf import adapter as pdf_adapter
    from autoetl.parser.pdf.visuals import analyze_text_quality as real_atq

    calls: list[int] = []

    def spy(page: RawPageData) -> object:
        calls.append(page.page)
        return real_atq(page)

    monkeypatch.setattr(pdf_adapter, "analyze_text_quality", spy)

    page = RawPageData(
        page=1,
        width=595.0,
        height=842.0,
        rotation=0,
        spans=[_hf_span("Body text line.", 60, 400, 250, 410)],
        lines=[],
        rects=[],
        curves=[],
        images=[],
    )
    certain: dict[int, frozenset[int]] = {1: frozenset()}

    pdf_adapter._precheck_table_regions(
        [page], certain_spans=certain, detect_borderless=False, repeating_logo_keys=set()
    )
    assert calls == []

    pdf_adapter._precheck_table_regions(
        [page], certain_spans=certain, detect_borderless=True, repeating_logo_keys=set()
    )
    assert calls == [1]


# ---------------------------------------------------------------------------
# B. 본문에서 반복되는 비수치 서명은 머리글/바닥글로 제거하지 않는다
# ---------------------------------------------------------------------------


def _body_repeated_fixture_pages() -> list[RawPageData]:
    """5페이지: 같은 위치의 진짜 머리글과, 가장자리+본문 양쪽에 나타나는 줄(전부 지어낸 값)."""
    pages: list[RawPageData] = []
    for p in range(1, _HF_TABLE_PAGES + 1):
        pages.append(
            RawPageData(
                page=p,
                width=595.0,
                height=842.0,
                rotation=0,
                spans=[
                    # 진짜 반복 머리글(본문에 없음)
                    _hf_span("Sample Inventory Report 2026", 60, 33, 220, 41),
                    # 가장자리(상단 영역)에도 있고 본문에도 있는 줄
                    _hf_span("Quarterly Compliance Checklist", 60, 45, 250, 53),
                    _hf_span("Quarterly Compliance Checklist", 60, 400, 250, 408),
                    _hf_span("Body paragraph one.", 60, 200, 250, 210),
                    _hf_span("Body paragraph two.", 60, 600, 250, 610),
                ],
                lines=[],
                rects=[],
                curves=[],
                images=[],
            )
        )
    return pages


def test_body_repeated_edge_line_is_not_header_or_footer() -> None:
    """가장자리에 있으면서 본문에서도 임계 페이지 수 이상 반복되는 줄은 머리글/바닥글이 아니다.

    사전 탐지(find_certain_header_footer_spans)와 최종 판정(detect_running_headers_footers)
    양쪽에서 본문 반복 줄은 제외되어야 하고, 진짜 반복 머리글은 계속 제거되어야 한다.
    """
    from autoetl.parser.pdf.layout import (
        build_hf_zone_index,
        detect_running_headers_footers,
        find_certain_header_footer_spans,
    )

    pages = _body_repeated_fixture_pages()
    index = build_hf_zone_index(pages)

    def span_idx(page: RawPageData, text: str) -> int:
        return next(i for i, sp in enumerate(page.spans) if sp.text == text)

    # 사전 탐지: 본문 반복 줄의 가장자리 스팬은 제외되지 않고, 진짜 머리글은 제외된다
    certain = find_certain_header_footer_spans(pages, index=index)
    for page in pages:
        edge_idx = span_idx(page, "Quarterly Compliance Checklist")  # 첫 번째(가장자리) 등장
        header_idx = span_idx(page, "Sample Inventory Report 2026")
        assert edge_idx not in certain[page.page]
        assert header_idx in certain[page.page]

    # 최종 판정: 본문 반복 줄은 남고, 진짜 머리글은 제거된다
    hf_map, has_header, _ = detect_running_headers_footers(pages, index=index)
    assert has_header is True
    for page in pages:
        edge_idx = span_idx(page, "Quarterly Compliance Checklist")
        header_idx = span_idx(page, "Sample Inventory Report 2026")
        assert edge_idx not in hf_map[page.page]
        assert header_idx in hf_map[page.page]


def test_nine_page_report_keeps_all_120_paragraphs(tmp_path: Path) -> None:
    """9페이지 보고서(페이지당 하단 영역에 걸친 본문 줄 포함)에서 120개 문단을 모두 보존한다.

    하단 영역에 걸친 본문 줄은 숫자만 다른 반복 서명이어도, 본문에서 여러 페이지에 걸쳐
    반복되므로 머리글/바닥글로 지워지지 않아야 한다(전부 지어낸 값).
    """
    per_page = [14, 14, 14, 14, 14, 14, 14, 14, 8]
    assert sum(per_page) == 120
    pages: list[_PdfPageSpec] = []
    n = 0
    for p_idx, count in enumerate(per_page):
        pg = _PdfPageSpec()
        pg.add_text("Consolidated Annual Report 2026", 60, 40, size=9.0)
        pg.add_text("Prepared by Finance Team", 60, 810, size=8.0)
        pg.add_text(f"- {p_idx + 1} -", 280, 826, size=9.0)
        pg.add_text("Operating Review", 60, 112, font="F2", size=14.0)
        for i in range(count):
            n += 1
            # 마지막 문단은 하단 11% 영역(>=749pt)에 걸친다(간격 48pt)
            pg.add_text(
                f"Report line {n} summarizes the quarterly performance of division {n}.",
                60,
                132 + i * 48,
                size=10.5,
            )
        pages.append(pg)
    pdf_path = tmp_path / "nine_page_120.pdf"
    pdf_path.write_bytes(_build_pdf_bytes(pages))

    doc = parse_document(pdf_path, options=ParseOptions(extract_crops=False))

    assert doc.routing_plan.summary.running_header_detected is True
    assert doc.routing_plan.summary.running_footer_detected is True
    total = 0
    for page in doc.pages:
        assert [b.text for b in page.header_footer_blocks] == [
            "Consolidated Annual Report 2026",
            "Prepared by Finance Team",
            f"- {page.page} -",
        ]
        body_text = "\n".join(b.text for b in page.blocks)
        assert "Consolidated Annual Report" not in body_text
        assert "Prepared by Finance Team" not in body_text
        total += body_text.count("Report line")
    assert total == 120
