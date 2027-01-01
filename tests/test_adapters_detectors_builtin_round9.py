"""내장 탐지기의 소수 scale 상한과 일시 유효성 회귀 시험."""

from __future__ import annotations

from autoetl.adapters.detectors import ColumnSample, TypeGuess
from autoetl.adapters.detectors.builtin import BUILTIN_DETECTORS
from autoetl.contracts import ColumnProfile, LengthStats


def _sample(column: str, values: tuple[str, ...]) -> ColumnSample:
    lengths = [len(value) for value in values]
    return ColumnSample(
        column=column,
        values=values,
        profile=ColumnProfile(
            column=column,
            count=len(values),
            missing_count=0,
            missing_rate=0.0,
            unique_count=len(set(values)),
            cardinality_ratio=len(set(values)) / len(values),
            length=LengthStats(
                minimum=min(lengths),
                maximum=max(lengths),
                mean=sum(lengths) / len(lengths),
                p50=float(sorted(lengths)[len(lengths) // 2]),
                p95=float(max(lengths)),
            ),
        ),
    )


def _guess(name: str, column: str, values: tuple[str, ...]) -> TypeGuess | None:
    detector = next(item for item in BUILTIN_DETECTORS if item.name == name)
    return detector.detect(_sample(column, values))


def test_decimal_scale_does_not_exceed_precision_cap() -> None:
    """precision을 38로 자를 때 scale도 38을 넘지 않아야 한다."""
    guess = _guess("builtin.decimal", "ratio", ("0." + "1" * 40, "0.5"))
    assert guess is not None
    assert guess.precision == 38
    assert guess.scale is not None
    assert guess.scale <= guess.precision


def test_timestamp_rejects_impossible_calendar_and_clock_values() -> None:
    """존재하지 않는 날짜·시각 문자열은 일시로 탐지하지 않는다."""
    guess = _guess(
        "builtin.timestamp",
        "event_at",
        ("2026-02-30 10:00:00", "2026-13-45 25:61:61"),
    )
    assert guess is None
