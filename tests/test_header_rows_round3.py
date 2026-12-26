"""표 위쪽 줄의 제목 판정 회귀 테스트."""

from __future__ import annotations

import csv
from collections.abc import Sequence
from pathlib import Path

import pytest

from autoetl.core.stages.s00_ingest import probe_source


def _probe(tmp_path: Path, rows: Sequence[Sequence[str]]) -> tuple[list[str], int, int]:
    path = tmp_path / "보고서.csv"
    with path.open("w", encoding="utf-8", newline="") as stream:
        csv.writer(stream, lineterminator="\n").writerows(rows)
    spec = probe_source(path)
    return spec.header, spec.header_row_count, spec.row_count


@pytest.mark.parametrize(
    "titles",
    [
        ["2026-01-05", "2026-01-06", "2026-01-07"],
        ["이름", "전화번호", "생년월일", "2026-01-05"],
    ],
    ids=["date-columns", "personal-columns-beside-a-date"],
)
def test_full_dates_below_a_note_name_the_columns(tmp_path: Path, titles: list[str]) -> None:
    if titles[0] == "이름":
        rows = [
            ["회원 실적", "", "", "", ""],
            titles,
            ["김하늘", "010-1234-5678", "1990-01-01", "10"],
            ["박하린", "010-2345-6789", "1991-02-02", "20"],
        ]
    else:
        rows = [
            ["일별 실적", "", "", "", ""],
            titles,
            ["영업", "100", "80", "60"],
            ["총무", "90", "70", "50"],
        ]

    header, header_rows, row_count = _probe(tmp_path, rows)

    assert header == titles
    assert header_rows == 2
    assert row_count == 2


def test_year_prefixed_measures_below_a_note_name_the_columns(tmp_path: Path) -> None:
    titles = ["2025년 매출", "2025년 비용", "2025년 이익"]
    rows = [
        ["연간 실적", "", "", ""],
        titles,
        ["영업", "100", "80", "20"],
        ["총무", "90", "70", "20"],
    ]

    header, header_rows, row_count = _probe(tmp_path, rows)

    assert header == titles
    assert header_rows == 2
    assert row_count == 2
