"""Additional regression tests for analysis context ingestion and sampling."""

from __future__ import annotations

from pathlib import Path

from autoetl.core.context import AnalysisContext
from autoetl.core.stages.s00_ingest import probe_source


def test_header_only_csv_creates_an_empty_raw_table(tmp_path: Path) -> None:
    source = tmp_path / "headers.csv"
    source.write_text("code,label\n", encoding="utf-8")
    spec = probe_source(source)
    assert spec.row_count == 0

    with AnalysisContext(source, spec=spec, threads=1) as context:
        assert context.connection.execute("SELECT COUNT(*) FROM raw").fetchone() == (0,)
        described = context.connection.execute("DESCRIBE raw").fetchall()
        assert [(row[0], row[1]) for row in described] == [
            ("c0", "VARCHAR"),
            ("c1", "VARCHAR"),
        ]
