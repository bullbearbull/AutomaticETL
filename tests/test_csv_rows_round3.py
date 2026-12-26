"""CSV 행 정렬 추가 회귀 시험 — 큰따옴표 안의 이스케이프된 역슬래시(`\\\\`)."""

from __future__ import annotations

import csv
from pathlib import Path

from autoetl.core.csv_rows import MisalignedRow, write_aligned_rows
from autoetl.core.stages.s00_ingest import probe_source


def _write_csv(tmp_path: Path, lines: list[str]) -> Path:
    path = tmp_path / "가상.csv"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="")
    return path


def test_escaped_backslash_before_closing_quote_does_not_swallow_following_row(
    tmp_path: Path,
) -> None:
    """`\"` 이스케이프를 쓰는 파일에서 `\\\\"`로 끝나는 칸이 다음 행을 삼키면 안 된다."""
    lines = [
        "번호,품목,경로",
        *[f"{i},항목{i},기본{i}" for i in range(1, 7)],
        r'7,항목7,"3\" 나사, 볼트"',
        r'8,항목8,"5\" 너트, 와셔"',
        r'9,항목9,"C:\\"',
        "10,항목10,정상",
    ]
    path = _write_csv(tmp_path, lines)
    spec = probe_source(path)
    target = tmp_path / "정리.csv"

    checked = write_aligned_rows(spec, target, name=path.name)
    with target.open(encoding="utf-8", newline="") as source:
        rows = list(csv.reader(source))

    assert checked.misaligned == ()
    assert checked.kept == 10
    assert rows[8] == ["9", "항목9", r"C:\\"]
    assert rows[9] == ["10", "항목10", "정상"]


def test_escaped_backslash_before_closing_quote_keeps_extra_cell_misaligned(
    tmp_path: Path,
) -> None:
    """`\\\\"`로 끝나는 칸 뒤의 여분 칸이 한 칸으로 합쳐져 칸 수가 맞아 보이면 안 된다."""
    lines = [
        "번호,품목,경로",
        *[f"{i},항목{i},기본{i}" for i in range(1, 7)],
        r'7,항목7,"3\" 나사, 볼트"',
        r'8,항목8,"5\" 너트, 와셔"',
        r'9,항목9,"C:\\","여분"',
        "10,항목10,정상",
    ]
    path = _write_csv(tmp_path, lines)
    spec = probe_source(path)
    target = tmp_path / "정리.csv"

    checked = write_aligned_rows(spec, target, name=path.name)
    with target.open(encoding="utf-8", newline="") as source:
        rows = list(csv.reader(source))

    assert checked.misaligned == (MisalignedRow(9, first_line=10, last_line=10, cell_count=4),)
    assert checked.kept == 9
    assert [row[0] for row in rows] == ["1", "2", "3", "4", "5", "6", "7", "8", "10"]
