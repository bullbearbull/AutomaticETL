"""S2 프로파일과 S4 통계의 2차 회귀 테스트."""

from __future__ import annotations

import csv
import io
from pathlib import Path

import pytest

from autoetl.contracts import (
    ColumnStats,
    IngestFormat,
    IngestManifest,
    PhysicalType,
    SemanticType,
    SourceColumn,
    SourceFile,
    StatsKind,
    TypeAssignment,
)
from autoetl.core.context import AnalysisContext
from autoetl.core.stages import s04_stats


def _assignment(
    column: str,
    physical_type: PhysicalType,
    semantic_type: SemanticType = SemanticType.FREE_TEXT,
) -> TypeAssignment:
    return TypeAssignment(
        column=column,
        physical_type=physical_type,
        semantic_type=semantic_type,
        detector="synthetic",
        confidence=0.9,
    )


def _stage(
    tmp_path: Path,
    header: tuple[str, ...],
    rows: tuple[tuple[str, ...], ...],
    *,
    types: list[TypeAssignment],
) -> list[ColumnStats]:
    source = tmp_path / "sample.csv"
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(header)
    writer.writerows(rows)
    source.write_text(buffer.getvalue(), encoding="utf-8")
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
            columns=[SourceColumn(name=name, index=index) for index, name in enumerate(header)],
            row_count=len(rows),
        )
        return list(s04_stats.run(ctx, ingest, types))


def test_numeric_stats_ignore_infinite_and_nan_values(tmp_path: Path) -> None:
    stats = _stage(
        tmp_path,
        ("amount",),
        (("1",), ("2",), ("3",), ("1e400",), ("NaN",)),
        types=[_assignment("amount", PhysicalType.FLOAT, SemanticType.CONTINUOUS_NUMBER)],
    )

    assert stats[0].kind is StatsKind.NUMERIC
    numeric = stats[0].numeric
    assert numeric is not None
    # 무한대·NaN은 통계에서 빠지고 유한한 1, 2, 3만 남는다.
    assert numeric.mean == pytest.approx(2.0)
    assert numeric.minimum == pytest.approx(1.0)
    assert numeric.maximum == pytest.approx(3.0)
    assert numeric.p50 == pytest.approx(2.0)
    assert numeric.outliers.count == 0
    assert numeric.outliers.rate == pytest.approx(0.0)


@pytest.mark.parametrize(
    ("raw", "digits"),
    [
        ("1e-5", 5),
        ("2.5e-7", 8),
        ("1.5e+20", 0),
    ],
)
def test_numeric_decimal_digits_count_scientific_notation(
    tmp_path: Path, raw: str, digits: int
) -> None:
    stats = _stage(
        tmp_path,
        ("ratio",),
        ((raw,),),
        types=[_assignment("ratio", PhysicalType.FLOAT, SemanticType.RATIO)],
    )

    numeric = stats[0].numeric
    assert numeric is not None
    assert numeric.max_decimal_digits == digits


def test_temporal_stats_compare_timezone_offsets_as_instants(tmp_path: Path) -> None:
    stats = _stage(
        tmp_path,
        ("at",),
        (
            ("2026-01-01 00:00:00+09",),
            ("2025-12-31 20:00:00+00",),
            ("2026-01-01 01:00:00+00",),
            ("2026-01-02 00:00:00+00",),
        ),
        types=[_assignment("at", PhysicalType.TIMESTAMPTZ, SemanticType.DATETIME)],
    )

    temporal = stats[0].temporal
    assert temporal is not None
    # +09 값은 2025-12-31T15:00Z라 문자열 순서와 실제 시점 순서가 다르다.
    assert temporal.minimum == "2025-12-31T15:00:00+00:00"
    assert temporal.maximum == "2026-01-02T00:00:00+00:00"
    assert temporal.dominant_frequency == "5h"
    assert temporal.gaps.count == 1
    assert temporal.gaps.longest == "2026-01-01T01:00:00+00:00 ~ 2026-01-02T00:00:00+00:00"
