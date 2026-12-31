"""S3 타입 추론 10차 회귀 테스트 — 특수 공백과 실수 범위."""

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
from autoetl.core.stages import s01_sampling, s02_profile, s03_types


def _run(tmp_path: Path, column: str, values: list[str]) -> tuple[TypeAssignment, list[str | None]]:
    """값 목록을 CSV로 만들어 S1~S3를 돌리고 확정 타입과 정규화 값을 돌려준다."""
    source = tmp_path / "sample.csv"
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n", quoting=csv.QUOTE_ALL)
    writer.writerow([column])
    writer.writerows([value] for value in values)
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
            columns=[SourceColumn(name=column, index=0)],
            row_count=len(values),
        )
        profiles = s02_profile.run(ctx, ingest, s01_sampling.run(ctx))
        (assignment,) = s03_types.run(ctx, ingest, profiles)
        rows = ctx.connection.execute(
            f"SELECT CAST(c0 AS VARCHAR) FROM {s03_types.NORMALIZED_VIEW}"
        ).fetchall()
    return assignment, [row[0] for row in rows]


def test_unicode_space_only_values_are_missing(tmp_path: Path) -> None:
    """줄바꿈 없는 공백만 있는 값도 결측으로 보고 정수 컬럼으로 확정한다."""
    values = [str(number) for number in range(100, 180)] + ["\u00a0"] * 20
    assignment, normalized = _run(tmp_path, "수량", values)

    assert assignment.physical_type is PhysicalType.INTEGER
    assert normalized[:2] == ["100", "101"]
    assert normalized[-20:] == [None] * 20


def test_boolean_values_with_tab_or_newline_padding(tmp_path: Path) -> None:
    """탭·줄바꿈이 붙은 예/아니오 값도 불리언으로 바꾼다."""
    values = ["\t예", "\n아니오"] * 6
    assignment, normalized = _run(tmp_path, "사용여부", values)

    assert assignment.physical_type is PhysicalType.BOOLEAN
    assert assignment.semantic_type is SemanticType.BOOLEAN_LIKE
    assert normalized == ["true", "false"] * 6


def test_float_values_out_of_double_range_are_not_invented(tmp_path: Path) -> None:
    """double 범위를 넘는 지수 표기를 무한대나 0으로 바꾸지 않는다."""
    values = ["1e999", "2e999", "1e-999", "0e5"] * 6
    assignment, normalized = _run(tmp_path, "측정값", values)

    assert assignment.physical_type is PhysicalType.STRING
    assert normalized == values
