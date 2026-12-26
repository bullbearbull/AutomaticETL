"""S4 통계 회귀 테스트 — 가상의 표만 사용한다."""

from __future__ import annotations

import csv
import datetime
import io
from pathlib import Path

from autoetl.contracts import (
    IngestFormat,
    IngestManifest,
    PhysicalType,
    SemanticType,
    SourceColumn,
    SourceFile,
    TemporalStats,
    TypeAssignment,
)
from autoetl.core.context import AnalysisContext
from autoetl.core.stages import s04_stats


def _temporal_stats(tmp_path: Path, rows: list[tuple[str]]) -> TemporalStats | None:
    source = tmp_path / "가상.csv"
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["day"])
    writer.writerows(rows)
    source.write_text(buffer.getvalue(), encoding="utf-8")
    assignment = TypeAssignment(
        column="day",
        physical_type=PhysicalType.DATE,
        semantic_type=SemanticType.DATETIME,
        detector="synthetic",
        confidence=0.9,
    )
    with AnalysisContext(source, threads=1) as ctx:
        ingest = IngestManifest(
            files=[
                SourceFile(
                    path=source.name,
                    format=IngestFormat.CSV,
                    encoding="utf-8",
                    size_bytes=source.stat().st_size,
                )
            ],
            columns=[SourceColumn(name="day", index=0)],
            row_count=len(rows),
        )
        return s04_stats.run(ctx, ingest, [assignment])[0].temporal


def test_temporal_gap_after_the_first_five_thousand_values_is_counted(
    tmp_path: Path,
) -> None:
    start = datetime.date(2000, 1, 1)
    rows = [((start + datetime.timedelta(days=index)).isoformat(),) for index in range(5000)]
    rows.append(((start + datetime.timedelta(days=5009)).isoformat(),))

    temporal = _temporal_stats(tmp_path, rows)

    assert temporal is not None
    assert temporal.gaps.count == 1
    assert temporal.gaps.longest == (
        f"{start + datetime.timedelta(days=4999)}T00:00:00 ~ "
        f"{start + datetime.timedelta(days=5009)}T00:00:00"
    )
