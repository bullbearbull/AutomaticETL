"""Regressions for the storage and validation of hashed ETL keys."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from autoetl.contracts import (
    ColumnOverride,
    CrossTableForeignKey,
    MaskingPolicy,
    Purpose,
    RelationshipCardinality,
    SchemaOverrideSpec,
)
from autoetl.core import db_loader
from autoetl.core.db_loader import _DbAdapter, load_tables
from autoetl.core.errors import InputError
from autoetl.core.load_planner import build_multi_table_load_plan
from autoetl.core.multi_analyze import analyze_tables
from autoetl.core.multi_context import NamedTableInput

_ITEM_HASH = ColumnOverride(table="items", source_column="item_no", masking=MaskingPolicy.HASH)
_NOTES = NamedTableInput(
    "notes",
    ("note_id", "body"),
    (("1001", "quartz"), ("1002", "shale"), ("1003", "basalt")),
)
_NOTE_HASH = ColumnOverride(table="notes", source_column="body", masking=MaskingPolicy.HASH)


def _items(values: Sequence[str]) -> NamedTableInput:
    return NamedTableInput("items", ("item_no",), tuple((value,) for value in values))


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
@pytest.mark.parametrize("management", [True, False], ids=["managed", "unmanaged"])
@pytest.mark.parametrize(
    ("original", "changed"),
    [
        pytest.param(("00123", "124", "125"), ("00123", "00124", "00125"), id="integer"),
        pytest.param(
            ("2024/02/29", "2024/03/01", "2024/03/02"),
            ("2024/02/29", "day-beta", "day-gamma"),
            id="date",
        ),
    ],
)
def test_changed_key_normalization_refuses_a_second_load(
    tmp_path: Path,
    engine: str,
    management: bool,
    original: tuple[str, ...],
    changed: tuple[str, ...],
) -> None:
    database = tmp_path / f"items.{engine}"
    overrides = SchemaOverrideSpec(columns=[_ITEM_HASH], include_management_tables=management)
    _, initial = load_tables(
        extra_tables=[_items(original)], db_path=database, engine=engine, overrides=overrides
    )
    assert initial.status == "succeeded"
    before = database.read_bytes()

    changed_tables = [_items(changed)]
    with pytest.raises(InputError, match=r"items\.item_no.*정규화 타입"):
        load_tables(
            extra_tables=changed_tables, db_path=database, engine=engine, overrides=overrides
        )

    assert database.read_bytes() == before


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
def test_unmanaged_hashed_key_can_be_reloaded_with_the_same_type(
    tmp_path: Path, engine: str
) -> None:
    database = tmp_path / f"items.{engine}"
    overrides = SchemaOverrideSpec(columns=[_ITEM_HASH], include_management_tables=False)
    for values in (("00123", "124", "125"), ("123", "124", "125")):
        _, result = load_tables(
            extra_tables=[_items(values)], db_path=database, engine=engine, overrides=overrides
        )
        assert result.status == "succeeded"

    adapter = _DbAdapter(database, engine, read_only=True)
    try:
        assert adapter.fetchone("SELECT COUNT(*) FROM items") == (3,)
        assert not adapter.table_exists("_etl_column_registry")
    finally:
        adapter.close()


def test_repeated_values_cannot_be_added_to_a_table_keyed_by_the_hashed_column(
    tmp_path: Path,
) -> None:
    database = tmp_path / "items.sqlite"
    overrides = SchemaOverrideSpec(columns=[_ITEM_HASH])
    _, initial = load_tables(
        extra_tables=[_items(("12001", "12002", "12003"))],
        db_path=database,
        overrides=overrides,
    )
    assert initial.status == "succeeded"
    before = database.read_bytes()

    changed_tables = [_items(("12001", "12001", "12002"))]
    with pytest.raises(InputError, match=r"`item_no` 값으로 행을 구분하는데.*두 번 이상"):
        load_tables(
            extra_tables=changed_tables,
            db_path=database,
            overrides=overrides,
        )

    assert database.read_bytes() == before


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
@pytest.mark.parametrize("legacy", [True, False], ids=["legacy-hash", "hmac-shaped-raw"])
def test_other_hash_column_registration_does_not_prove_the_target_values(
    tmp_path: Path, engine: str, legacy: bool
) -> None:
    database = tmp_path / f"items.{engine}"
    values = (
        ("h_" + "a" * 16, "h_" + "b" * 16, "h_" + "c" * 16)
        if legacy
        else ("h_" + "a" * 24, "h_" + "b" * 24, "h_" + "c" * 24)
    )
    adapter = _DbAdapter(database, engine)
    try:
        if legacy:
            adapter.execute("CREATE TABLE items (id BIGINT PRIMARY KEY, item_no TEXT)")
            adapter.executemany("INSERT INTO items VALUES (?, ?)", list(enumerate(values, 901)))
        else:
            adapter.execute("CREATE TABLE items (item_no TEXT PRIMARY KEY)")
            adapter.executemany("INSERT INTO items VALUES (?)", [(value,) for value in values])
    finally:
        adapter.close()
    _, registered = load_tables(
        extra_tables=[_NOTES],
        db_path=database,
        engine=engine,
        overrides=SchemaOverrideSpec(
            columns=[_NOTE_HASH], include_management_tables=False, include_audit_columns=False
        ),
    )
    assert registered.status == "succeeded"
    before = database.read_bytes()

    # The legacy case hashes a non-key column too, so only the legacy shape scan can reject it.
    source = (
        NamedTableInput("items", ("id", "item_no"), (("101", "quartz"), ("102", "basalt")))
        if legacy
        else _items(("tag-alpha", "tag-beta", "tag-gamma"))
    )
    with pytest.raises(InputError, match="예전 방식" if legacy else "정규화 기록"):
        load_tables(
            extra_tables=[source],
            db_path=database,
            engine=engine,
            overrides=SchemaOverrideSpec(
                columns=[_ITEM_HASH], include_management_tables=False, include_audit_columns=False
            ),
        )
    assert database.read_bytes() == before


def test_postgres_rechecks_keys_after_acquiring_every_target_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = tmp_path / "locks.sqlite"
    items = _items(("12001", "12002", "12003"))
    overrides = SchemaOverrideSpec(
        columns=[_ITEM_HASH, _NOTE_HASH],
        include_management_tables=False,
        include_audit_columns=False,
    )
    _, initial = load_tables(extra_tables=[_NOTES, items], db_path=database, overrides=overrides)
    assert initial.status == "succeeded"
    before = database.read_bytes()
    locks: list[str] = []

    class LockingAdapter(_DbAdapter):
        """Use real SQLite state and expose a row committed during PostgreSQL's lock wait."""

        def __init__(self, target: str | Path, engine: str, *, read_only: bool = False) -> None:
            super().__init__(target, "sqlite", read_only=read_only)

        def execute(self, sql: str, params: Sequence[Any] = ()) -> Any:
            if sql.startswith("LOCK TABLE "):
                locked = sql.split('"', 2)[1]
                locks.append(locked)
                if locked == "notes":
                    super().execute("INSERT INTO items VALUES (?)", ("plain-key",))
                return None
            return super().execute(sql, params)

    monkeypatch.setattr(db_loader, "_DbAdapter", LockingAdapter)
    with pytest.raises(InputError, match=r"items\.item_no.*원래 키"):
        load_tables(
            extra_tables=[_NOTES, items],
            db_path=database,
            engine="postgres",
            overrides=overrides,
        )

    assert locks == ["items", "notes"]
    assert database.read_bytes() == before


@pytest.mark.parametrize("has_fallback", [False, True])
def test_analytics_partition_skips_the_propagated_date_fk(has_fallback: bool) -> None:
    dates = ("2024-02-29", "2024-03-01", "2024-03-02")
    dates_table = NamedTableInput("dated", ("dated_id",), tuple((value,) for value in dates))
    headers = ("event_id", "dated_id", "event_date")
    events = tuple(
        (str(i + 101), day, f"2031-01-{i + 1:02}") for i, day in enumerate((*dates, dates[0]))
    )
    size = len(headers) if has_fallback else len(headers) - 1
    bundle = analyze_tables(
        extra_tables=[
            dates_table,
            NamedTableInput("events", headers[:size], tuple(row[:size] for row in events)),
        ],
        purpose=Purpose.ANALYTICS,
    )
    foreign_key = CrossTableForeignKey(
        child_table="events",
        child_columns=["dated_id"],
        parent_table="dated",
        parent_columns=["dated_id"],
        cardinality=RelationshipCardinality.MANY_TO_ONE,
        inclusion_rate=1.0,
        parent_coverage=1.0,
        matched_rows=4,
        orphan_rows=0,
        confidence=1.0,
        reasons=[],
    )
    relations = bundle.relations.model_copy(update={"foreign_keys": [foreign_key]})
    result = build_multi_table_load_plan(
        bundle.tables,
        relations,
        purpose=Purpose.ANALYTICS,
        decompose_strings=False,
        mctx=None,
        overrides=SchemaOverrideSpec(
            columns=[
                ColumnOverride(table="dated", source_column="dated_id", masking=MaskingPolicy.HASH)
            ]
        ),
    )
    candidate = next(c for c in result.plan.candidates if c.id == "C3_ANALYTICS")
    target = next(t for t in candidate.tables if t.name == "events")
    fk = next(col for col in target.columns if col.name == "dated_id")
    assert fk.foreign_key == "dated(dated_id)"
    assert fk.key_hash_source_type is not None
    assert not fk.is_primary_key
    assert target.partition == ("RANGE (event_date)" if has_fallback else None)


def test_postgres_key_column_with_a_short_varchar_is_rejected() -> None:
    class ColumnCatalog(_DbAdapter):
        def __init__(self) -> None:
            self.engine = "postgres"
            self.placeholder = "%s"

        def list_user_tables(self) -> list[str]:
            return ["items"]

        def column_data_types(self, table_name: str) -> dict[str, str]:
            return {"item_no": "character varying"}

        def table_exists(self, table_name: str) -> bool:
            return table_name == "items"

        def fetchall(self, sql: str, params: Sequence[Any] = ()) -> list[tuple[Any, ...]]:
            assert "character_maximum_length" in sql
            assert params == ("items",)
            return [("item_no", 25)]

        def fetchone(self, sql: str, params: Sequence[Any] = ()) -> tuple[Any, ...] | None:
            return None

    catalog = ColumnCatalog()
    with pytest.raises(InputError, match=r"items\.item_no.*26자"):
        db_loader._verify_existing_key_hash_columns(
            catalog,
            {"items": {"item_no": ("integer", 0)}},
            "k_0123456789ab",
            hash_columns={"items": ["item_no"]},
        )
