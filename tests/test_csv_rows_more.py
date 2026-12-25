"""CSV row-alignment regression tests with invented files."""

from __future__ import annotations

import csv
from pathlib import Path

from autoetl.core.csv_rows import write_aligned_rows
from autoetl.core.stages.s00_ingest import probe_source


def test_single_quoted_csv_may_contain_double_quotes_inside_cells(tmp_path: Path) -> None:
    lines = ["제목1,제목2,제목3"]
    for number in range(1, 13):
        note = 'say "hello, world"' if number in (4, 9) else f"메모{number}"
        lines.append(f"'{number}','{note}','비고{number}'")
    path = tmp_path / "가상.csv"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="")
    spec = probe_source(path)
    target = tmp_path / "정리.csv"

    checked = write_aligned_rows(spec, target, name=path.name)
    with target.open(encoding="utf-8", newline="") as source:
        rows = list(csv.reader(source))

    assert checked.misaligned == ()
    assert checked.kept == 12
    assert rows[3] == ["4", 'say "hello, world"', "비고4"]
    assert rows[8] == ["9", 'say "hello, world"', "비고9"]
    assert rows[0] == ["1", "메모1", "비고1"]
