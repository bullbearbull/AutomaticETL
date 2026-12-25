"""다중 테이블 적재의 추가 회귀 테스트."""

from __future__ import annotations

from autoetl.core.multi_context import MultiTableContext, NamedTableInput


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
