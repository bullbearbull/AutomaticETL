"""다중 테이블 적재의 추가 회귀 테스트."""

from __future__ import annotations

from pathlib import Path

import pytest

from autoetl.core.multi_analyze import analyze_tables
from autoetl.core.multi_context import MultiTableContext, NamedTableInput, profile_all_tables
from autoetl.core.stages.s07_sensitivity import detect_table_sensitivity


def test_memory_table_preserves_line_breaks_inside_cells() -> None:
    table = NamedTableInput(
        name="notes",
        headers=("code", "note"),
        rows=(("A1", "first line\nsecond line"), ("A2", "left\r\nright")),
    )

    with MultiTableContext(extra_tables=[table], threads=1) as ctx:
        assert ctx.connection is not None
        rows = ctx.connection.execute("SELECT c0, c1 FROM t0.raw ORDER BY c0").fetchall()

    assert rows == [("A1", "first line\nsecond line"), ("A2", "left\r\nright")]


def test_line_break_at_the_end_of_a_cell_does_not_change_its_type() -> None:
    rows = tuple(("YN"[i % 2] + "\n", f"\n2024년 {i % 12 + 1}월 {i + 1}일\r\n") for i in range(20))
    clean = tuple(tuple(cell.strip() for cell in row) for row in rows)

    found = []
    for cells in (rows, clean):
        table = NamedTableInput(name="t", headers=("사용 여부", "시작"), rows=cells)
        bundle = analyze_tables(extra_tables=[table])
        found.append([item.physical_type for item in bundle.tables[0].types])

    assert found[0] == found[1]


@pytest.mark.parametrize("line_break", ["\n", "\r\n", "\r"])
def test_card_number_written_on_two_lines_is_still_sensitive(line_break: str) -> None:
    rows = tuple((f"4111 1111{line_break}1111 1111", str(i)) for i in range(20))
    table = NamedTableInput(name="t", headers=("메모", "순번"), rows=rows)

    with MultiTableContext(extra_tables=[table], threads=1) as ctx:
        bundle = profile_all_tables(ctx)[0]
        found = detect_table_sensitivity(bundle, ctx.slots[0]).assignments

    assert [item.column for item in found] == ["메모"]


def test_report_table_keeps_one_line_per_column(tmp_path: Path) -> None:
    rows = tuple((f"첫 줄\n둘째 {i % 3}", str(i)) for i in range(30))
    table = NamedTableInput(name="t", headers=("메모", "번호"), rows=rows)

    analyze_tables(extra_tables=[table], out_dir=tmp_path)

    report = (tmp_path / "analysis_report.md").read_text(encoding="utf-8")
    row = next(line for line in report.splitlines() if line.startswith("| `메모`"))
    assert "첫 줄 둘째" in row
    assert row.endswith("|")
