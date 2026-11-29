"""An explicit masking policy keeps extracted values out of the target schema."""

from __future__ import annotations

import hmac
import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path

import duckdb
import pytest

from autoetl.contracts import ColumnOverride, MaskingPolicy, SchemaOverrideSpec
from autoetl.core.db_loader import inspect_db_catalog, load_tables
from autoetl.core.multi_context import NamedTableInput
from autoetl.security.masking_key import read_masking_key


def _inputs() -> tuple[NamedTableInput, ...]:
    return (
        NamedTableInput("branches", ("branch_code",), (("KR",), ("US",), ("JP",))),
        NamedTableInput(
            "orders",
            ("order_id", "order_code", "dispatch_code"),
            (
                ("1001", "ORD-20250301-KR-0125", "LOG-20260101-AA-0001"),
                ("1002", "ORD-20250302-US-0125", "LOG-20260102-BB-0002"),
                ("1003", "ORD-20250303-JP-0126", "LOG-20260103-AA-0003"),
                ("1004", "ORD-20250301-KR-0125", "LOG-20260101-AA-0001"),
                ("1005", "ORD-20250302-US-0125", "LOG-20260102-BB-0002"),
            ),
        ),
    )


def _fetch_rows(db_path: Path, engine: str, query: str) -> list[tuple[object, ...]]:
    if engine == "sqlite":
        with closing(sqlite3.connect(db_path)) as db:
            return db.execute(query).fetchall()
    with duckdb.connect(str(db_path), read_only=True) as db:
        return db.execute(query).fetchall()


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
@pytest.mark.parametrize("policy", [MaskingPolicy.MASK, MaskingPolicy.HASH])
def test_protected_source_has_no_typed_or_hidden_fk_slots(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, engine: str, policy: MaskingPolicy
) -> None:
    key_file = tmp_path / "masking_key.json"
    monkeypatch.setenv("AUTOETL_MASKING_KEY_FILE", str(key_file))
    sources = _inputs()
    db_path = tmp_path / f"orders.{engine}"
    overrides = SchemaOverrideSpec(
        columns=[ColumnOverride(table="orders", source_column="order_code", masking=policy)]
    )

    bundle, result = load_tables(
        extra_tables=sources, db_path=db_path, engine=engine, overrides=overrides
    )

    assert (result.status, result.total_rows_loaded, result.total_rows_quarantined) == (
        "succeeded",
        8,
        0,
    )
    # Detection may still report the source relationship. The destination must not materialize it.
    assert any(
        fk.child_table == "orders"
        and fk.child_columns == ["order_code"]
        and fk.child_slot_name is not None
        and fk.parent_table == "branches"
        for fk in bundle.relations.foreign_keys
    )
    for candidate in bundle.load_plan.candidates:
        table = next(table for table in candidate.tables if table.name == "orders")
        assert [
            column.name for column in table.columns if column.source_columns == ["order_code"]
        ] == ["order_code"]
    order_plan = next(p for p in bundle.load_plan.table_plans if p.target_table == "orders")
    assert [
        (m.target_column, m.transform)
        for m in order_plan.column_mappings
        if m.source_column == "order_code"
    ] == [("order_code", f"pii_{policy.value}")]
    assert order_plan.depends_on == []
    assert order_plan.column_masking == {"order_code": policy}
    assert 'REFERENCES "branches"("branch_code")' not in bundle.load_plan.ddl_sql
    assert next(t for t in result.tables if t.target_table == "orders").masked_columns == [
        "order_code"
    ]

    catalog = inspect_db_catalog(db_path, engine=engine)
    orders_columns = [c for c in catalog["columns"] if c["target_table"] == "orders"]
    assert {c["target_column"] for c in orders_columns} == {
        "order_id",
        "order_code",
        "dispatch_code",
        "dispatch_code_date",
        "dispatch_code_cat_1",
        "dispatch_code_code_2",
    }
    assert [
        (c["target_column"], c["masking_policy"])
        for c in orders_columns
        if c["source_column"] == "order_code"
    ] == [("order_code", policy.value)]
    assert (
        next(c for c in catalog["columns"] if c["target_table"] == "branches")["masking_policy"]
        == "none"
    )

    raw_code = sources[1].rows[0][1]
    protected_code = "OR******25"
    if policy is MaskingPolicy.HASH:
        key = read_masking_key(key_file)
        assert key is not None
        protected_code = "h_" + hmac.digest(key.key, raw_code.encode(), "sha256").hex()[:24]
    assert _fetch_rows(
        db_path,
        engine,
        "SELECT order_code, dispatch_code_date, dispatch_code_cat_1 "
        "FROM orders WHERE order_id = 1001",
    ) == [(protected_code, "2026-01-01" if engine == "sqlite" else date(2026, 1, 1), "AA")]
    assert _fetch_rows(
        db_path, engine, "SELECT branch_code FROM branches ORDER BY branch_code"
    ) == [("JP",), ("KR",), ("US",)]


def test_unprotected_source_keeps_its_typed_and_hidden_fk_slots(tmp_path: Path) -> None:
    db_path = tmp_path / "unprotected.sqlite"

    bundle, result = load_tables(extra_tables=_inputs(), db_path=db_path)

    assert result.status == "succeeded"
    order_plan = next(p for p in bundle.load_plan.table_plans if p.target_table == "orders")
    assert order_plan.depends_on == ["branches"]
    columns = inspect_db_catalog(db_path)["columns"]
    assert [
        (c["target_column"], c["foreign_key_ref"])
        for c in columns
        if c["target_table"] == "orders" and c["source_column"] == "order_code"
    ] == [
        ("order_code", None),
        ("order_code_date", None),
        ("branch_code", "branches(branch_code)"),
        ("order_code_code_2", None),
    ]
    assert _fetch_rows(
        db_path,
        "sqlite",
        "SELECT branch_code, order_code_date FROM orders WHERE order_id = 1001",
    ) == [("KR", "2025-03-01")]


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
def test_propagated_hash_on_foreign_key_has_no_derived_slots(tmp_path: Path, engine: str) -> None:
    branches, orders = _inputs()
    order_keys = NamedTableInput(
        "order_keys", ("order_code",), tuple((row[1],) for row in orders.rows[:3])
    )
    db_path = tmp_path / f"propagated.{engine}"
    overrides = SchemaOverrideSpec(
        columns=[
            ColumnOverride(
                table="order_keys", source_column="order_code", masking=MaskingPolicy.HASH
            )
        ]
    )
    bundle, result = load_tables(
        extra_tables=[branches, order_keys, orders],
        db_path=db_path,
        engine=engine,
        overrides=overrides,
    )
    assert result.status == "succeeded"
    assert any(
        fk.child_table == "orders"
        and fk.child_columns == ["order_code"]
        and fk.child_slot_name is not None
        and fk.parent_table == "branches"
        for fk in bundle.relations.foreign_keys
    )
    order_plan = next(p for p in bundle.load_plan.table_plans if p.target_table == "orders")
    assert order_plan.column_masking["order_code"] is MaskingPolicy.HASH
    assert order_plan.depends_on == ["order_keys"]
    for candidate in bundle.load_plan.candidates:
        table = next(table for table in candidate.tables if table.name == "orders")
        assert [
            (c.name, c.foreign_key) for c in table.columns if c.source_columns == ["order_code"]
        ] == [("order_code", "order_keys(order_code)")]
    assert _fetch_rows(
        db_path, engine, "SELECT count(*) FROM orders JOIN order_keys USING (order_code)"
    ) == [(len(orders.rows),)]
    assert _fetch_rows(
        db_path, engine, "SELECT branch_code FROM branches ORDER BY branch_code"
    ) == [("JP",), ("KR",), ("US",)]
