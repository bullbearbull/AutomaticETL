"""AnalysisContext 적재 추가 회귀 시험 — 줄바꿈 혼용과 한 열 파일의 빈 줄."""

from __future__ import annotations

from pathlib import Path

from autoetl.core.context import AnalysisContext
from autoetl.core.stages.s00_ingest import probe_source


def test_mixed_line_endings_are_loaded_as_rows(tmp_path: Path) -> None:
    """\\r\\n과 \\n이 섞인 파일도 probe가 센 행 그대로 적재한다."""
    source = tmp_path / "매출.csv"
    source.write_text(
        'code,label\r\n001,"say ""hi"""\n002,plain\r\n003,끝',
        encoding="utf-8",
        newline="",
    )
    spec = probe_source(source)
    assert spec.delimiter == ","
    assert spec.header == ["code", "label"]
    assert spec.row_count == 3

    with AnalysisContext(source, spec=spec, threads=1) as context:
        assert context.connection.execute("SELECT * FROM raw").fetchall() == [
            ("001", 'say "hi"'),
            ("002", "plain"),
            ("003", "끝"),
        ]


def test_single_column_blank_lines_do_not_become_rows(tmp_path: Path) -> None:
    """한 열 파일의 빈 줄은 probe처럼 행으로 세지 않고, 따옴표 빈 값은 남긴다."""
    source = tmp_path / "이름.csv"
    source.write_text('name\n가나\n\n""\n나다\n\n', encoding="utf-8", newline="")
    spec = probe_source(source)
    assert spec.header == ["name"]
    assert spec.header_row_count == 1
    assert spec.row_count == 3

    with AnalysisContext(source, spec=spec, threads=1) as context:
        assert context.connection.execute("SELECT * FROM raw").fetchall() == [
            ("가나",),
            ("",),
            ("나다",),
        ]
