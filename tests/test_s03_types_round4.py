"""S3 타입 추론 4차 회귀 테스트 — 기호·공백·시리얼 표기가 섞인 컬럼."""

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
    writer = csv.writer(buffer, lineterminator="\n")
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


def test_negative_amount_sign_before_won_sign_is_decimal(tmp_path: Path) -> None:
    """'-₩3,000'처럼 부호가 통화 기호 앞에 있어도 금액으로 확정한다."""
    values = ["₩1,000", "₩2,500", "-₩3,000", "-₩4,500"] * 3
    assignment, normalized = _run(tmp_path, "금액", values)

    assert assignment.physical_type is PhysicalType.DECIMAL
    assert assignment.semantic_type is SemanticType.AMOUNT
    assert normalized == ["1000", "2500", "-3000", "-4500"] * 3


def test_mixed_date_forms_with_surrounding_spaces_are_date(tmp_path: Path) -> None:
    """앞뒤 공백이 있는 날짜가 다른 형식과 섞여도 날짜로 확정한다."""
    values = [" 2024-02-03", "2024/02/04 ", "2024.02.05", "20240206"] * 3
    assignment, normalized = _run(tmp_path, "날짜", values)

    assert assignment.physical_type is PhysicalType.DATE
    assert normalized == ["2024-02-03", "2024-02-04", "2024-02-05", "2024-02-06"] * 3


def test_excel_serial_with_plus_sign_mixed_with_text_dates(tmp_path: Path) -> None:
    """'+45000'처럼 부호가 붙은 엑셀 시리얼도 날짜로 바꾼다."""
    values = ["2024-02-03", "2024/02/04", "+45000", "+45001"] * 3
    assignment, normalized = _run(tmp_path, "날짜", values)

    assert assignment.physical_type is PhysicalType.DATE
    assert normalized == ["2024-02-03", "2024-02-04", "2023-03-15", "2023-03-16"] * 3
