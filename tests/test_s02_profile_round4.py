"""S2 프로파일 회귀 테스트 — 가상의 표만 사용한다."""

from __future__ import annotations

import csv
import io
from pathlib import Path

import pytest

from autoetl.contracts import (
    ColumnProfile,
    IngestFormat,
    IngestManifest,
    SamplingPlan,
    SourceColumn,
    SourceFile,
)
from autoetl.core.context import AnalysisContext
from autoetl.core.stages import s02_profile


def _profile(
    tmp_path: Path,
    rows: list[tuple[str, ...]],
    monkeypatch: pytest.MonkeyPatch | None = None,
) -> ColumnProfile:
    source = tmp_path / "가상.csv"
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["value"])
    writer.writerows(rows)
    source.write_text(buffer.getvalue(), encoding="utf-8")
    if monkeypatch is not None:
        monkeypatch.setattr(s02_profile, "_unique_count", lambda *args: (2, True))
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
            columns=[SourceColumn(name="value", index=0)],
            row_count=len(rows),
        )
        sampling = SamplingPlan(strategy="full", total_rows=len(rows), rationale="가상 검사")
        return s02_profile.run(ctx, ingest, sampling)[0]


def test_pattern_mask_treats_unicode_decimal_digits_as_digits() -> None:
    assert s02_profile.pattern_mask("\uff11\uff12\uff13 \u0664\u0665\u0666") == "999 999"


def test_unicode_whitespace_only_value_is_missing(tmp_path: Path) -> None:
    profile = _profile(tmp_path, [("\u3000",)])

    assert profile.missing_count == 1
    assert profile.count == 0
    assert profile.length.minimum == 0
    assert profile.top_patterns == []


def test_approximate_unique_count_cannot_exceed_value_count(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    profile = _profile(tmp_path, [("값",)], monkeypatch)

    assert profile.unique_count == 1
    assert profile.cardinality_ratio == 1.0
    assert s02_profile.APPROX_NOTE in profile.notes
