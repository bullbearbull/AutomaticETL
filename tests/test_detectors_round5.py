"""내장 탐지기의 대소문자 URL·소수 초 시간 회귀 시험."""

from __future__ import annotations

from autoetl.adapters.detectors import ColumnSample
from autoetl.adapters.detectors.builtin import BUILTIN_DETECTORS
from autoetl.contracts import (
    ColumnProfile,
    LengthStats,
    PhysicalType,
    SemanticType,
)


def _sample(column: str, values: tuple[str, ...]) -> ColumnSample:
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
                minimum=min(map(len, values)),
                maximum=max(map(len, values)),
                mean=sum(map(len, values)) / len(values),
                p50=float(sorted(map(len, values))[len(values) // 2]),
                p95=float(max(map(len, values))),
            ),
        ),
    )


def _detect(column: str, values: tuple[str, ...]) -> tuple[str, object, object] | None:
    sample = _sample(column, values)
    for detector in BUILTIN_DETECTORS:
        guess = detector.detect(sample)
        if guess is not None:
            return detector.name, guess.physical_type, guess.semantic_type
    return None


def test_url_scheme_is_case_insensitive() -> None:
    """URL 스킴은 대소문자를 구분하지 않으므로 대문자 주소도 URL이다."""
    assert _detect("link", ("HTTP://example.com", "HTTPS://example.org")) == (
        "builtin.url",
        PhysicalType.STRING,
        SemanticType.URL,
    )


def test_time_accepts_microsecond_fraction() -> None:
    """정규화가 지원하는 소수 초 시간도 시간으로 탐지해야 한다."""
    assert _detect("time", ("12:34:56.123", "01:02:03.000001")) == (
        "builtin.time",
        PhysicalType.TIME,
        SemanticType.DATETIME,
    )
