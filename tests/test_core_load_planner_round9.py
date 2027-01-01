"""load_planner.py 9라운드 버그 회귀 테스트(합성 값만 사용)."""

from __future__ import annotations

from datetime import datetime, timezone

from autoetl.contracts import PhysicalType
from autoetl.core.load_planner import (
    canonical_key_value,
    parse_temporal_timestamp,
)


def test_parse_temporal_timestamp_accepts_lowercase_z_utc() -> None:
    # RFC 3339는 UTC 접미사로 대문자 Z뿐 아니라 소문자 z도 허용한다.
    parsed = parse_temporal_timestamp("2026-03-15T09:30:45z")
    assert parsed == datetime(2026, 3, 15, 9, 30, 45, tzinfo=timezone.utc)


def test_canonical_key_value_normalizes_lowercase_z_timestamps() -> None:
    upper = canonical_key_value("2026-03-15T09:30:45Z", PhysicalType.TIMESTAMPTZ, False)
    lower = canonical_key_value("2026-03-15T09:30:45z", PhysicalType.TIMESTAMPTZ, False)
    assert lower == upper == "2026-03-15T09:30:45+00:00"
    assert (
        canonical_key_value("2026-03-15T09:30:45z", PhysicalType.TIMESTAMP, False)
        == "2026-03-15T09:30:45"
    )
