"""S2 프로파일과 S4 통계의 추가 회귀 테스트."""

from __future__ import annotations

import csv
import io
from pathlib import Path

from autoetl.contracts import (
    IngestFormat,
    IngestManifest,
    PhysicalType,
    SemanticType,
    SourceColumn,
    SourceFile,
    TypeAssignment,
)
from autoetl.core.context import AnalysisContext
from autoetl.core.stages import s02_profile, s04_stats


def _source(tmp_path: Path, rows: list[tuple[str, ...]]) -> Path:
    source = tmp_path / "sample.csv"
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["value"])
    writer.writerows(rows)
    source.write_text(buffer.getvalue(), encoding="utf-8")
    return source


def _ingest(ctx: AnalysisContext) -> IngestManifest:
    return IngestManifest(
        files=[
            SourceFile(
                path=ctx.source_name,
                format=IngestFormat.CSV,
                encoding="utf-8",
                size_bytes=ctx.size_bytes,
            )
        ],
        columns=[SourceColumn(name="value", index=0)],
        row_count=ctx.row_count,
    )


def test_pattern_mask_treats_all_hangul_jamo_as_hangul() -> None:
    assert s02_profile.pattern_mask("ㄱㅏ\ua960\ud7b0") == "가가가가"


def test_temporal_frequency_uses_median_for_even_gap_count(tmp_path: Path) -> None:
    source = _source(
        tmp_path,
        [("2026-01-01",), ("2026-01-02",), ("2026-01-05",)],
    )
    assignment = TypeAssignment(
        column="value",
        physical_type=PhysicalType.DATE,
        semantic_type=SemanticType.DATETIME,
        detector="synthetic",
        confidence=0.9,
    )
    with AnalysisContext(source, threads=1) as ctx:
        stats = s04_stats.run(ctx, _ingest(ctx), [assignment])

    temporal = stats[0].temporal
    assert temporal is not None
    # 간격 1일과 3일의 중앙값은 2일이다.
    assert temporal.dominant_frequency == "2D"
