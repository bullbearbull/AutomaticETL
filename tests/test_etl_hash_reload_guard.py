"""Regressions for write-time protection of columns already stored as hashes."""

import sqlite3
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from autoetl.contracts import ColumnOverride, MaskingPolicy, SchemaOverrideSpec
from autoetl.core import db_loader
from autoetl.core.db_loader import _DbAdapter, load_tables
from autoetl.core.errors import InputError
from autoetl.core.multi_context import NamedTableInput

_MEMBERS = NamedTableInput(
    "members",
    ("member_no", "mail"),
    (
        ("101", "quartz@example.test"),
        ("102", "basalt@example.test"),
        ("103", "quartz@example.test"),
    ),
)
_ITEMS = NamedTableInput("items", ("item_no",), (("12001",), ("12002",), ("12003",)))


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
@pytest.mark.parametrize("column", ["member_no", "mail"], ids=["key", "ordinary-column"])
def test_reload_cannot_drop_registered_hash_policy(
    tmp_path: Path, engine: str, column: str
) -> None:
    database = tmp_path / f"members.{engine}"
    hashed = SchemaOverrideSpec(
        columns=[ColumnOverride(table="members", source_column=column, masking=MaskingPolicy.HASH)]
    )
    _, original = load_tables(
        extra_tables=[_MEMBERS], db_path=database, engine=engine, overrides=hashed
    )
    assert original.status == "succeeded"
    before = database.read_bytes()

    with pytest.raises(InputError, match=rf"members\.{column}.*hash"):
        load_tables(
            extra_tables=[_MEMBERS],
            db_path=database,
            engine=engine,
            force_reload=True,
            overrides=SchemaOverrideSpec(include_management_tables=False),
        )

    assert database.read_bytes() == before
    _, skipped = load_tables(extra_tables=[_MEMBERS], db_path=database, engine=engine)
    assert skipped.tables[0].skipped_duplicate_file


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
def test_legacy_database_can_load_an_unrelated_table_without_hash(
    tmp_path: Path, engine: str
) -> None:
    database = tmp_path / f"legacy.{engine}"
    load_tables(extra_tables=[_MEMBERS], db_path=database, engine=engine)
    legacy_token = "h_0123456789abcdef"
    adapter = _DbAdapter(database, engine)
    try:
        adapter.execute("UPDATE members SET mail = " + adapter.placeholder, (legacy_token,))
        adapter.execute(
            "UPDATE _etl_column_registry SET masking_policy = 'hash' "
            "WHERE target_table = 'members' AND target_column = 'mail'"
        )
    finally:
        adapter.close()

    _, result = load_tables(extra_tables=[_ITEMS], db_path=database, engine=engine)
    assert result.status == "succeeded"
    assert result.total_rows_loaded == 3
    assert not (tmp_path / "masking_key.json").exists()
    adapter = _DbAdapter(database, engine, read_only=True)
    try:
        assert adapter.fetchall("SELECT DISTINCT mail FROM members") == [(legacy_token,)]
    finally:
        adapter.close()


@pytest.mark.parametrize("existing_hashes", [False, True], ids=["raw-key", "recorded-hash"])
@pytest.mark.parametrize("late", [False, True], ids=["during-lock-scan", "after-lock-scan"])
def test_postgres_loader_handles_a_target_appearing_around_the_lock_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, existing_hashes: bool, late: bool
) -> None:
    database = tmp_path / "late-target.sqlite"
    anchors = NamedTableInput("anchors", ("anchor_id",), (("201",), ("202",), ("203",)))
    overrides = SchemaOverrideSpec(
        columns=[
            ColumnOverride(table="items", source_column="item_no", masking=MaskingPolicy.HASH)
        ],
        include_management_tables=False,
        include_audit_columns=False,
    )
    _, first = load_tables(
        extra_tables=[anchors, _ITEMS] if existing_hashes else [anchors],
        db_path=database,
        # 마스킹 오버라이드는 대상 열이 있어야 하므로 초기 적재에는 넘기지 않는다.
        overrides=(
            overrides
            if existing_hashes
            else SchemaOverrideSpec(include_management_tables=False, include_audit_columns=False)
        ),
    )
    assert first.status == "succeeded"
    before = database.read_bytes()
    events: list[str] = []
    name_lock_ids: list[int] = []

    class RacingAdapter(_DbAdapter):
        """Exercise PostgreSQL loader ordering with a local SQLite catalog and rows."""

        def __init__(self, target: str | Path, engine: str, *, read_only: bool = False) -> None:
            super().__init__(target, "sqlite", read_only=read_only)
            self._read_only = read_only
            self._checks = 0

        def lock_postgres_target_names(self, table_names: Sequence[str]) -> None:
            events.append(f"targets:{','.join(table_names)}")
            # Run the real PostgreSQL advisory lock helper and intercept its server SQL.
            self.engine = "postgres"
            try:
                super().lock_postgres_target_names(table_names)
            finally:
                self.engine = "sqlite"

        def table_exists(self, table_name: str) -> bool:
            if table_name == "items":
                if self._read_only:
                    return False
                self._checks += 1
                appearance_check = 2 if late else 1
                if self._checks < appearance_check:
                    return False
                if self._checks == appearance_check:
                    events.append("appeared")
                    if not existing_hashes:
                        super().execute("CREATE TABLE items (item_no TEXT PRIMARY KEY)")
                        super().execute("INSERT INTO items VALUES (?)", ("plain-key",))
            return super().table_exists(table_name)

        def execute(self, sql: str, params: Sequence[Any] = ()) -> Any:
            if sql == "SELECT current_schema()":
                return super().execute("SELECT 'public'")
            if sql == "SELECT pg_advisory_xact_lock(%s)":
                events.append("advisory")
                name_lock_ids.append(params[0])
                return None
            if sql.startswith("LOCK TABLE "):
                locked_table = sql.split('"', 2)[1]
                events.append(f"locked:{locked_table}")
                return None
            return super().execute(sql, params)

    monkeypatch.setattr(db_loader, "_DbAdapter", RacingAdapter)
    name_lock_events = ["targets:anchors,items", "advisory", "advisory"]
    if late:
        with pytest.raises(InputError, match=r"items.*잠금"):
            load_tables(
                extra_tables=[_ITEMS, anchors],
                db_path=database,
                engine="postgres",
                overrides=overrides,
            )
        assert database.read_bytes() == before
        assert events == [*name_lock_events, "locked:anchors", "appeared"]
    elif existing_hashes:
        _, result = load_tables(
            extra_tables=[_ITEMS, anchors], db_path=database, engine="postgres", overrides=overrides
        )
        assert result.status == "succeeded"
        adapter = _DbAdapter(database, "sqlite", read_only=True)
        try:
            assert adapter.fetchone("SELECT COUNT(*) FROM items") == (3,)
        finally:
            adapter.close()
        assert events == [*name_lock_events, "locked:anchors", "appeared", "locked:items"]
    else:
        with pytest.raises(InputError, match=r"items\.item_no"):
            load_tables(
                extra_tables=[_ITEMS, anchors],
                db_path=database,
                engine="postgres",
                overrides=overrides,
            )
        assert database.read_bytes() == before
        assert events == [*name_lock_events, "locked:anchors", "appeared", "locked:items"]
    assert len(set(name_lock_ids)) == 2
    assert name_lock_ids == sorted(name_lock_ids)


@pytest.mark.parametrize("appears_during_create", [False, True], ids=["fresh", "external-creator"])
def test_postgres_loader_claims_an_absent_target_without_adopting_an_external_table(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, appears_during_create: bool
) -> None:
    database = tmp_path / "create.sqlite"
    adapter = _DbAdapter(database, "sqlite")
    try:
        adapter.execute("CREATE TABLE unrelated (name TEXT)")
    finally:
        adapter.close()
    before = database.read_bytes()
    events: list[str] = []

    class CreatingAdapter(_DbAdapter):
        """Model an external create immediately after the final existence check."""

        def __init__(self, target: str | Path, engine: str, *, read_only: bool = False) -> None:
            super().__init__(target, "sqlite", read_only=read_only)

        def execute(self, sql: str, params: Sequence[Any] = ()) -> Any:
            if sql.startswith(('CREATE TABLE IF NOT EXISTS "items"', 'CREATE TABLE "items"')):
                events.append(sql.splitlines()[0])
                if appears_during_create:
                    super().execute("CREATE TABLE items (item_no TEXT PRIMARY KEY)")
                    super().execute("INSERT INTO items VALUES (?)", ("plain-key",))
            if sql.startswith('LOCK TABLE "items"'):
                events.append("late lock")
                return None
            return super().execute(sql, params)

    monkeypatch.setattr(db_loader, "_DbAdapter", CreatingAdapter)
    overrides = SchemaOverrideSpec(
        columns=[
            ColumnOverride(table="items", source_column="item_no", masking=MaskingPolicy.HASH)
        ],
        include_management_tables=False,
        include_audit_columns=False,
    )
    if appears_during_create:
        # SQLite supplies the duplicate-table error for the PostgreSQL CREATE statement.
        with pytest.raises(sqlite3.OperationalError, match="already exists"):
            load_tables(
                extra_tables=[_ITEMS], db_path=database, engine="postgres", overrides=overrides
            )
        assert database.read_bytes() == before
    else:
        _, result = load_tables(
            extra_tables=[_ITEMS], db_path=database, engine="postgres", overrides=overrides
        )
        assert result.status == "succeeded"
        assert result.total_rows_loaded == 3
    assert events == ['CREATE TABLE "items" (']


def test_postgres_loader_rechecks_legacy_hashes_after_target_locks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = tmp_path / "legacy-lock.sqlite"
    overrides = SchemaOverrideSpec(
        columns=[ColumnOverride(table="members", source_column="mail", masking=MaskingPolicy.HASH)],
        include_management_tables=False,
        include_audit_columns=False,
    )
    sources = [_MEMBERS, _ITEMS]
    _, initial = load_tables(extra_tables=sources, db_path=database, overrides=overrides)
    assert initial.status == "succeeded"
    before = database.read_bytes()
    events: list[str] = []

    class LegacyOnLockAdapter(_DbAdapter):
        """Make a legacy digest visible during the PostgreSQL lock wait."""

        def __init__(self, target: str | Path, engine: str, *, read_only: bool = False) -> None:
            super().__init__(target, "sqlite", read_only=read_only)

        def execute(self, sql: str, params: Sequence[Any] = ()) -> Any:
            if sql.startswith("LOCK TABLE "):
                locked_table = sql.split('"', 2)[1]
                events.append(f"locked:{locked_table}")
                if locked_table == "members":
                    super().execute(
                        "UPDATE members SET mail = ? WHERE member_no = 101",
                        ("h_0123456789abcdef",),
                    )
                    events.append("legacy-appeared")
                return None
            return super().execute(sql, params)

    monkeypatch.setattr(db_loader, "_DbAdapter", LegacyOnLockAdapter)
    with pytest.raises(InputError, match="예전 방식"):
        load_tables(extra_tables=sources, db_path=database, engine="postgres", overrides=overrides)

    assert events == ["locked:items", "locked:members", "legacy-appeared"]
    assert database.read_bytes() == before
