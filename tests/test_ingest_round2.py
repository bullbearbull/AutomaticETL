"""CSV 표본 처리의 회귀 테스트."""

from __future__ import annotations

from pathlib import Path

from autoetl.core.context import AnalysisContext
from autoetl.core.stages.s00_ingest import probe_source


def test_total_row_does_not_hide_hidden_header_in_short_sheet(tmp_path: Path) -> None:
    """합계 줄이 붙은 짧은 표에서도 숨은 헤더를 찾는다."""
    source = tmp_path / "방문.csv"
    source.write_text(
        "고객명,부서,방문일,,결제일,\n"
        "오나래,영업,방문 전,부재중,결제 전,보류\n"
        "박하린,총무,2026-01-02,2026-01-02,2026-01-02,2026-01-02\n"
        "최도별,개발,2026-01-03,2026-01-03,2026-01-03,2026-01-03\n"
        "정하늘,영업,2026-01-04,2026-01-04,2026-01-04,2026-01-04\n"
        "합계,,2026-01-02,2026-01-02,2026-01-02,2026-01-02\n",
        encoding="utf-8",
        newline="",
    )

    spec = probe_source(source)

    assert spec.header_row_count == 1
    assert spec.row_count == 5
    assert spec.header == ["고객명", "부서", "방문일", "col_4", "결제일", "col_6"]
    assert "오나래" not in spec.header


def test_short_two_title_file_keeps_titles_out_of_profile(tmp_path: Path) -> None:
    """두 줄 제목이 있는 짧은 파일에서 제목을 데이터로 읽지 않는다."""
    source = tmp_path / "지점.csv"
    source.write_text(
        "구분,상반기,,하반기,\n지점,예정,완료,예정,완료\n강남점,1200,1300,1400,1500\n",
        encoding="utf-8",
        newline="",
    )

    spec = probe_source(source)

    assert spec.header_row_count == 2
    assert spec.row_count == 1
    assert spec.header == ["지점", "예정", "완료", "예정", "완료"]


def test_spaced_quotes_with_multiline_cells_keep_semicolon_delimiter(
    tmp_path: Path,
) -> None:
    """따옴표 앞 빈칸과 셀 안 줄바꿈이 있어도 세미콜론 표로 읽는다."""
    source = tmp_path / "메모.csv"
    source.write_text(
        'code;note;other\n001; "a,b\nc,d"; "x"\n002; "e,f"; "y"\n003; "g,h"; "z"\n',
        encoding="utf-8",
        newline="",
    )

    spec = probe_source(source)

    assert spec.delimiter == ";"
    assert spec.header == ["code", "note", "other"]
    assert spec.row_count == 3
    assert spec.warnings == []
    with AnalysisContext(source, spec=spec, threads=1) as context:
        rows = context.connection.execute("SELECT * FROM raw ORDER BY c0").fetchall()
    assert rows == [
        ("001", "a,b\nc,d", "x"),
        ("002", "e,f", "y"),
        ("003", "g,h", "z"),
    ]
