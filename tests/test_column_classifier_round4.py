"""칼럼 역할 분류 회귀 테스트 — 가상의 표만 사용한다."""

from __future__ import annotations

import csv
import io
from pathlib import Path

from autoetl.core.column_classifier import _fetch_non_missing_strings
from autoetl.core.context import AnalysisContext


def _sample_strings(tmp_path: Path, values: list[str]) -> list[str]:
    source = tmp_path / "가상.csv"
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["value"])
    writer.writerows((value,) for value in values)
    source.write_text(buffer.getvalue(), encoding="utf-8")
    with AnalysisContext(source, threads=1) as ctx:
        return _fetch_non_missing_strings(ctx, "c0")


def test_unicode_whitespace_is_not_sampled_as_a_value(tmp_path: Path) -> None:
    assert _sample_strings(tmp_path, ["\u3000", "값"]) == ["값"]
