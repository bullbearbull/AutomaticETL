"""autoetl.core.stages.s04_stats 통계 단계 테스트(합성 값만 사용)."""

from __future__ import annotations

import csv
import datetime
import io
from collections.abc import Sequence
from pathlib import Path

import pytest

from autoetl.contracts import (
    ColumnProfile,
    ColumnStats,
    IngestFormat,
    IngestManifest,
    LengthStats,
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
    scale: int | None = None,
) -> TypeAssignment:
    """합성 타입 배정. S3를 거치지 않고 S4 입력만 만든다."""
    return TypeAssignment(
        column=column,
        physical_type=physical_type,
        semantic_type=semantic_type,
        scale=scale,
        detector="synthetic",
        confidence=0.9,
    )


def _profile(column: str, count: int, unique_count: int, ratio: float) -> ColumnProfile:
    """낮은 카디널리티 판정에 쓰는 합성 S2 프로파일."""
    return ColumnProfile(
        column=column,
        count=count,
        missing_count=0,
        missing_rate=0.0,
        unique_count=unique_count,
        cardinality_ratio=ratio,
        length=LengthStats(minimum=1, maximum=4, mean=2.0, p50=2.0, p95=4.0),
    )


def _stage(
    tmp_path: Path,
    header: tuple[str, ...],
    rows: tuple[tuple[str, ...], ...],
    *,
    types: Sequence[TypeAssignment] | None = None,
    profiles: Sequence[ColumnProfile] | None = None,
) -> list[ColumnStats]:
    """작은 합성 CSV를 컨텍스트에 적재하고 S4 단계를 그대로 돌린다."""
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
        if profiles is not None:
            ctx.stage_artifacts["s02_profile"] = list(profiles)
        return list(s04_stats.run(ctx, ingest, types))


def test_safe_float_treats_missing_and_boolean_as_default() -> None:
    assert s04_stats._safe_float(None) == 0.0
    assert s04_stats._safe_float(None, -1.0) == -1.0
    assert s04_stats._safe_float(True) == 0.0
    assert s04_stats._safe_float(False, 9.5) == 9.5


def test_safe_float_keeps_finite_numbers_and_drops_infinite_or_nan() -> None:
    assert s04_stats._safe_float(0) == 0.0
    assert s04_stats._safe_float(7) == 7.0
    assert s04_stats._safe_float(2.5) == 2.5
    assert s04_stats._safe_float(float("inf")) == 0.0
    assert s04_stats._safe_float(float("nan"), 3.0) == 3.0


def test_safe_float_parses_numeric_strings_only() -> None:
    assert s04_stats._safe_float("12.5") == 12.5
    assert s04_stats._safe_float(" 7 ") == 7.0
    assert s04_stats._safe_float("1e2") == 100.0
    assert s04_stats._safe_float("abc", 4.0) == 4.0
    assert s04_stats._safe_float("", 4.0) == 4.0
    assert s04_stats._safe_float("inf", 4.0) == 4.0
    assert s04_stats._safe_float("nan", 4.0) == 4.0


@pytest.mark.parametrize(
    ("seconds", "label"),
    [
        (0.0, "1s"),
        (1.5, "2s"),
        (59.0, "59s"),
        (59.5, "60s"),
        (60.0, "1m"),
        (90.0, "2m"),
        (3599.0, "60m"),
        (3600.0, "1h"),
        (5400.0, "2h"),
        (86399.0, "24h"),
        (86400.0, "1D"),
        (172800.0, "2D"),
    ],
)
def test_format_duration_label_switches_unit_at_boundaries(seconds: float, label: str) -> None:
    assert s04_stats._format_duration_label(seconds) == label


def test_format_duration_label_uses_thirty_day_months_from_twenty_seven_days() -> None:
    assert s04_stats._format_duration_label(86400.0 * 27 - 1) == "27D"
    assert s04_stats._format_duration_label(86400.0 * 27) == "1mo"
    assert s04_stats._format_duration_label(86400.0 * 365) == "12mo"


def test_to_iso_str_serialises_temporal_values_and_stringifies_the_rest() -> None:
    assert s04_stats._to_iso_str(datetime.datetime(2026, 1, 2, 3, 4, 5)) == "2026-01-02T03:04:05"
    assert s04_stats._to_iso_str(datetime.date(2026, 1, 2)) == "2026-01-02"
    assert s04_stats._to_iso_str(datetime.time(3, 4, 5)) == "03:04:05"
    assert s04_stats._to_iso_str(5) == "5"
    assert s04_stats._to_iso_str(None) == "None"


def test_run_without_type_assignments_marks_every_column_other(tmp_path: Path) -> None:
    """s03_types 산출물도 인자도 없으면 전부 OTHER로 남는다."""
    stats = _stage(tmp_path, ("num", "note"), (("1", "가"), ("2", "나")))

    assert [item.column for item in stats] == ["num", "note"]
    assert [item.kind for item in stats] == [StatsKind.OTHER, StatsKind.OTHER]


def test_run_marks_column_without_assignment_other_and_keeps_column_order(tmp_path: Path) -> None:
    stats = _stage(
        tmp_path,
        ("amount", "note", "qty"),
        (("10.5", "가", "1"), ("20.5", "나", "2"), ("30.5", "다", "3")),
        types=[
            _assignment("amount", PhysicalType.DECIMAL, SemanticType.AMOUNT),
            _assignment("qty", PhysicalType.INTEGER, SemanticType.COUNT),
        ],
    )

    assert [item.column for item in stats] == ["amount", "note", "qty"]
    assert [item.kind for item in stats] == [
        StatsKind.NUMERIC,
        StatsKind.OTHER,
        StatsKind.NUMERIC,
    ]


def test_run_marks_typed_columns_with_only_empty_values_other(tmp_path: Path) -> None:
    """수치·날짜·범주로 배정돼도 값이 모두 비면 통계 없이 OTHER다."""
    stats = _stage(
        tmp_path,
        ("num", "day", "grade", "flag"),
        (("", "", "", ""), ("", "", "", "")),
        types=[
            _assignment("num", PhysicalType.INTEGER, SemanticType.COUNT),
            _assignment("day", PhysicalType.DATE, SemanticType.DATETIME),
            _assignment("grade", PhysicalType.STRING, SemanticType.NOMINAL_CATEGORY),
            _assignment("flag", PhysicalType.BOOLEAN, SemanticType.BOOLEAN_LIKE),
        ],
    )

    assert [item.kind for item in stats] == [StatsKind.OTHER] * 4
    assert all(item.numeric is None and item.categorical is None for item in stats)
    assert all(item.temporal is None for item in stats)


def test_run_marks_json_physical_column_other(tmp_path: Path) -> None:
    stats = _stage(
        tmp_path,
        ("payload",),
        (("{}",), ('{"a": 1}',), ("{}",)),
        types=[_assignment("payload", PhysicalType.JSON, SemanticType.NESTED_JSON)],
    )

    assert stats[0].kind is StatsKind.OTHER


def test_run_reports_numeric_distribution_decimal_digits_and_outliers(tmp_path: Path) -> None:
    stats = _stage(
        tmp_path,
        ("amount", "qty"),
        (
            ("10.25", "1"),
            ("20.50", "2"),
            ("30.75", "3"),
            ("1000.00", "4"),
            ("5.10", "5"),
        ),
        types=[
            _assignment("amount", PhysicalType.DECIMAL, SemanticType.AMOUNT),
            _assignment("qty", PhysicalType.INTEGER, SemanticType.COUNT),
        ],
    )
    amount, qty = stats
    assert amount.kind is StatsKind.NUMERIC
    numeric = amount.numeric
    assert numeric is not None
    assert numeric.mean == pytest.approx(213.32)
    assert numeric.std == pytest.approx(393.438629)
    assert numeric.minimum == pytest.approx(5.1)
    assert numeric.maximum == pytest.approx(1000.0)
    assert numeric.p25 == pytest.approx(10.25)
    assert numeric.p50 == pytest.approx(20.5)
    assert numeric.p75 == pytest.approx(30.75)
    assert numeric.skew == pytest.approx(1.498124)
    # 값에서 읽은 실제 최대 소수 자릿수: 10.25는 2자리, 20.50과 5.10은 1자리, 1000.00은 0자리.
    assert numeric.max_decimal_digits == 2
    assert numeric.outliers.count == 1
    assert numeric.outliers.rate == pytest.approx(0.2)
    assert numeric.outliers.bounds == "IQR 1.5배: [-20.5, 61.5]"

    # INTEGER로 배정된 열은 소수 자릿수를 재지 않고 0으로 둔다.
    assert qty.kind is StatsKind.NUMERIC
    integer_numeric = qty.numeric
    assert integer_numeric is not None
    assert integer_numeric.max_decimal_digits == 0
    assert integer_numeric.skew == 0.0
    assert integer_numeric.outliers.count == 0


def test_run_prefers_declared_scale_for_decimal_digits(tmp_path: Path) -> None:
    stats = _stage(
        tmp_path,
        ("ratio",),
        (("0.1234",), ("0.5000",), ("1.0000",), ("0.2500",), ("0.7500",)),
        types=[_assignment("ratio", PhysicalType.FLOAT, SemanticType.RATIO, scale=4)],
    )
    numeric = stats[0].numeric
    assert numeric is not None
    assert numeric.max_decimal_digits == 4


def test_run_reports_temporal_frequency_and_longest_gap(tmp_path: Path) -> None:
    stats = _stage(
        tmp_path,
        ("day",),
        (
            ("2026-01-01",),
            ("2026-01-02",),
            ("2026-01-03",),
            ("2026-01-04",),
            ("2026-01-20",),
        ),
        types=[_assignment("day", PhysicalType.DATE, SemanticType.DATETIME)],
    )
    temporal = stats[0].temporal
    assert stats[0].kind is StatsKind.DATETIME
    assert temporal is not None
    # 원본이 문자열(VARCHAR)이라 최소·최대는 원문 표기를 그대로 쓴다.
    assert temporal.minimum == "2026-01-01"
    assert temporal.maximum == "2026-01-20"
    assert temporal.dominant_frequency == "1D"
    assert temporal.gaps.count == 1
    assert temporal.gaps.longest == "2026-01-04T00:00:00 ~ 2026-01-20T00:00:00"
    assert temporal.seasonality.detected is False


def test_run_skips_frequency_and_gaps_for_time_column(tmp_path: Path) -> None:
    stats = _stage(
        tmp_path,
        ("at",),
        (("09:15:00",), ("09:30:00",), ("11:00:00",)),
        types=[_assignment("at", PhysicalType.TIME, SemanticType.DATETIME)],
    )
    temporal = stats[0].temporal
    assert temporal is not None
    assert temporal.minimum == "09:15:00"
    assert temporal.maximum == "11:00:00"
    assert temporal.dominant_frequency is None
    assert temporal.gaps.count == 0
    assert temporal.gaps.longest == "없음"


def test_run_reports_categorical_entropy_and_top_values(tmp_path: Path) -> None:
    stats = _stage(
        tmp_path,
        ("grade",),
        (("A",), ("B",), ("A",), ("C",), ("A",)),
        types=[_assignment("grade", PhysicalType.STRING, SemanticType.NOMINAL_CATEGORY)],
    )
    categorical = stats[0].categorical
    assert stats[0].kind is StatsKind.CATEGORICAL
    assert categorical is not None
    assert categorical.entropy == pytest.approx(1.370951)
    assert categorical.distinct_ratio == pytest.approx(0.6)
    assert [(value.value, value.count) for value in categorical.top_values] == [
        ("A", 3),
        ("B", 1),
        ("C", 1),
    ]
    assert [value.rate for value in categorical.top_values] == pytest.approx([0.6, 0.2, 0.2])


def test_run_uses_low_cardinality_profile_to_make_string_categorical(tmp_path: Path) -> None:
    """CODE 문자열이라도 S2 프로파일이 낮은 카디널리티를 보이면 범주 통계를 낸다."""
    stats = _stage(
        tmp_path,
        ("code",),
        (("x",), ("y",), ("x",), ("y",), ("x",)),
        types=[_assignment("code", PhysicalType.STRING, SemanticType.CODE)],
        profiles=[_profile("code", count=5, unique_count=2, ratio=0.4)],
    )
    categorical = stats[0].categorical
    assert stats[0].kind is StatsKind.CATEGORICAL
    assert categorical is not None
    assert [(value.value, value.count) for value in categorical.top_values] == [
        ("x", 3),
        ("y", 2),
    ]


@pytest.mark.parametrize(
    "profiles",
    [
        pytest.param(None, id="no-profile"),
        pytest.param([_profile("code", count=25, unique_count=21, ratio=0.84)], id="high-card"),
    ],
)
def test_run_leaves_string_text_when_cardinality_is_not_low(
    tmp_path: Path, profiles: Sequence[ColumnProfile] | None
) -> None:
    stats = _stage(
        tmp_path,
        ("code",),
        (("x",), ("y",), ("x",), ("y",), ("x",)),
        types=[_assignment("code", PhysicalType.STRING, SemanticType.CODE)],
        profiles=profiles,
    )

    assert stats[0].kind is StatsKind.TEXT
    assert stats[0].categorical is None
