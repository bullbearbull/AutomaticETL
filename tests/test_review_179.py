"""검토에서 나온 세 가지 회귀 시험."""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from autoetl.core.multi_context import MultiTableContext, NamedTableInput, profile_all_tables
from autoetl.core.relations_multi import analyze_multi_table_relations
from autoetl.core.stages.s00_ingest import probe_source
from autoetl.parser import exporters


@pytest.mark.parametrize("last", [",", "4,", "-,-"])
def test_short_headerless_csv_keeps_first_record_when_last_row_is_incomplete(
    tmp_path: Path, last: str
) -> None:
    source = tmp_path / "a.csv"
    source.write_text(f"1,10\n2,20\n3,30\n{last}\n", encoding="utf-8", newline="")

    spec = probe_source(source)

    assert spec.header_row_count == 0
    assert spec.row_count == 4


def test_integer_child_is_not_linked_to_zero_padded_text_parent() -> None:
    codes = NamedTableInput(
        name="items",
        headers=("item_code", "item_name"),
        rows=tuple((f"{i:03d}", f"상품{i}") for i in range(1, 21)),
    )
    lines = NamedTableInput(
        name="order_lines",
        headers=("line_id", "item_code"),
        rows=tuple((f"{i}a", str(i % 20 + 1)) for i in range(40)),
    )

    with MultiTableContext(extra_tables=[codes, lines]) as mctx:
        analysis = analyze_multi_table_relations(mctx, profile_all_tables(mctx))

    assert not [
        fk
        for fk in analysis.foreign_keys
        if fk.child_table == "order_lines" and fk.parent_table == "items"
    ]


@pytest.mark.skipif(os.name != "posix", reason="POSIX 권한")
def test_atomic_write_keeps_the_mode_of_the_replaced_file(tmp_path: Path) -> None:
    target = tmp_path / "parsed.json"
    target.write_text("{}", encoding="utf-8")
    target.chmod(0o600)

    exporters._atomic_write_text(target, "[]")

    assert target.read_text(encoding="utf-8") == "[]"
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
