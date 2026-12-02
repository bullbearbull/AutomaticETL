"""Rename and name-style changes must not bypass stored protection history."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from contextlib import closing
from pathlib import Path

import pytest

from autoetl.contracts import ColumnOverride, MaskingPolicy, SchemaOverrideSpec
from autoetl.core import db_loader
from autoetl.core.db_loader import (
    _DbAdapter,
    _has_legacy_hash_values,
    _index_name,
    _legacy_index_name,
    load_tables,
)
from autoetl.core.errors import InputError
from autoetl.core.multi_analyze import analyze_tables
from autoetl.core.multi_context import NamedTableInput


def _index_names(adapter: _DbAdapter, table: str) -> set[str]:
    """표에 붙은 사용자 인덱스 이름을 엔진별 카탈로그에서 모은다."""
    if adapter.engine == "sqlite":
        rows = adapter.fetchall(f'PRAGMA index_list("{table}")')
        return {str(row[1]) for row in rows if not str(row[1]).startswith("sqlite_autoindex_")}
    p = adapter.placeholder
    rows = adapter.fetchall(
        f"SELECT index_name FROM duckdb_indexes() WHERE table_name={p}", (table,)
    )
    return {str(row[0]) for row in rows}


def _seed_registry(database: Path, engine: str, rows: list[tuple[str, str, str]]) -> None:
    with closing(_DbAdapter(database, engine)) as adapter:
        adapter.execute(
            "CREATE TABLE _etl_column_registry "
            "(target_table TEXT, target_column TEXT, masking_policy TEXT)"
        )
        adapter.executemany("INSERT INTO _etl_column_registry VALUES (?, ?, ?)", rows)


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
def test_legacy_ascii_alias_inherits_mask_history(tmp_path: Path, engine: str) -> None:
    source = NamedTableInput(
        "고객목록",
        ("고객번호", "고객 Email"),
        (("1001", "quartz@example.invalid"), ("1002", "basalt@example.invalid")),
    )
    database = tmp_path / f"legacy-alias.{engine}"
    _seed_registry(database, engine, [("table_1", "email", "mask")])

    with pytest.raises(InputError, match="보호 정책"):
        load_tables(extra_tables=[source], db_path=database, engine=engine)

    with closing(_DbAdapter(database, engine, read_only=True)) as adapter:
        assert not adapter.table_exists("고객목록")


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
def test_old_unicode_substituted_alias_inherits_mask_history(tmp_path: Path, engine: str) -> None:
    source = NamedTableInput(
        "고객Café",
        ("고객Café",),
        (("first@example.invalid",), ("second@example.invalid",)),
    )
    database = tmp_path / f"unicode-alias.{engine}"
    _seed_registry(database, engine, [("고객caf", "고객caf", "mask")])

    with pytest.raises(InputError, match="보호 정책"):
        load_tables(extra_tables=[source], db_path=database, engine=engine)

    with closing(_DbAdapter(database, engine, read_only=True)) as adapter:
        assert not adapter.table_exists("고객café")


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
def test_name_style_change_inherits_protection_and_duplicate_detection(
    tmp_path: Path, engine: str
) -> None:
    source = tmp_path / "고객목록.csv"
    source.write_text(
        "고객번호,이메일\n1001,quartz@example.invalid\n1002,basalt@example.invalid\n",
        encoding="utf-8",
    )
    database = tmp_path / f"name-style.{engine}"
    protected = SchemaOverrideSpec(
        columns=[
            ColumnOverride(
                table="customer_list",
                source_column="이메일",
                masking=MaskingPolicy.HASH,
            )
        ]
    )
    _, first = load_tables(
        [source],
        db_path=database,
        engine=engine,
        name_style="english",
        overrides=protected,
    )
    assert first.status == "succeeded"

    with pytest.raises(InputError, match="보호 정책"):
        load_tables(
            [source],
            db_path=database,
            engine=engine,
            name_style="original",
            force_reload=True,
        )

    # 별칭으로만 이어지는 같은 원본은 보호 수준을 낮추는 근거가 되지 않는다.
    with pytest.raises(InputError, match="보호 정책"):
        load_tables([source], db_path=database, engine=engine, name_style="original")

    with closing(_DbAdapter(database, engine, read_only=True)) as adapter:
        assert adapter.table_exists("customer_list")
        assert not adapter.table_exists("고객목록")


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
def test_forced_reload_rechecks_alias_history_in_loop(
    tmp_path: Path, engine: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "고객목록.csv"
    source.write_text("고객번호,이메일\n1001,quartz@example.invalid\n", encoding="utf-8")
    database = tmp_path / f"forced-alias-history.{engine}"
    _, first = load_tables([source], db_path=database, engine=engine, name_style="english")
    assert first.status == "succeeded"

    monkeypatch.setattr(db_loader, "_reject_alias_history_sources", lambda *args, **kwargs: None)
    with pytest.raises(InputError, match="이전 이름 `customer_list`로 이미 적재된 원본입니다"):
        load_tables(
            [source],
            db_path=database,
            engine=engine,
            name_style="original",
            force_reload=True,
        )


_ALIAS_CUSTOMER_CSV = "고객번호,이름\n1001,가온\n1002,나래\n"
_ALIAS_ORDER_CSV = "주문번호,고객번호,금액\n10,1001,1500\n"


def _write_alias_duplicate_sources(tmp_path: Path) -> tuple[Path, Path]:
    customer = tmp_path / "고객.csv"
    order = tmp_path / "주문.csv"
    customer.write_text(_ALIAS_CUSTOMER_CSV, encoding="utf-8")
    order.write_text(_ALIAS_ORDER_CSV, encoding="utf-8")
    return customer, order


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
@pytest.mark.parametrize("force_reload", [False, True])
def test_alias_only_duplicate_source_stops_before_load(
    tmp_path: Path, engine: str, force_reload: bool
) -> None:
    customer, order = _write_alias_duplicate_sources(tmp_path)
    database = tmp_path / f"alias-duplicate.{engine}"
    _, first = load_tables([customer, order], db_path=database, engine=engine, name_style="english")
    assert first.status == "succeeded"
    assert {outcome.target_table for outcome in first.tables} == {"customer", "order"}

    order.write_text(_ALIAS_ORDER_CSV + "11,1002,2500\n", encoding="utf-8")
    with closing(_DbAdapter(database, engine, read_only=True)) as adapter:
        batches_before = adapter.fetchone('SELECT COUNT(*) FROM "_etl_load_batches"')
        customer_rows_before = adapter.fetchone('SELECT COUNT(*) FROM "customer"')
    assert batches_before is not None
    assert customer_rows_before is not None

    with pytest.raises(InputError, match="이전 이름 `customer`로 이미 적재된 원본입니다"):
        load_tables(
            [customer, order],
            db_path=database,
            engine=engine,
            name_style="original",
            force_reload=force_reload,
        )

    with closing(_DbAdapter(database, engine, read_only=True)) as adapter:
        assert adapter.fetchone('SELECT COUNT(*) FROM "_etl_load_batches"') == batches_before
        assert adapter.fetchone('SELECT COUNT(*) FROM "customer"') == customer_rows_before
        assert not adapter.table_exists("고객")
        assert not adapter.table_exists("주문")


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
def test_exact_name_duplicate_source_still_skips(tmp_path: Path, engine: str) -> None:
    customer, order = _write_alias_duplicate_sources(tmp_path)
    database = tmp_path / f"exact-duplicate.{engine}"
    _, first = load_tables([customer, order], db_path=database, engine=engine, name_style="english")
    assert first.status == "succeeded"

    _, duplicate = load_tables(
        [customer, order], db_path=database, engine=engine, name_style="english"
    )

    assert duplicate.status == "skipped_duplicate"
    assert duplicate.total_rows_loaded == 0
    assert all(outcome.skipped_duplicate_file for outcome in duplicate.tables)


def test_contract_table_alias_colliding_with_another_table_stops_before_load(
    tmp_path: Path,
) -> None:
    source = tmp_path / "고객목록.csv"
    source.write_text("이메일\nquartz@example.invalid\n", encoding="utf-8")
    other = NamedTableInput("table_1", ("이메일",), (("basalt@example.invalid",),))
    overrides = SchemaOverrideSpec(
        columns=[
            ColumnOverride(table="table_1", source_column="이메일", masking=MaskingPolicy.MASK)
        ]
    )
    database = tmp_path / "table-collision.sqlite"

    with pytest.raises(InputError, match="하나로 정해지지"):
        load_tables(
            [source],
            extra_tables=[other],
            db_path=database,
            overrides=overrides,
        )
    assert not database.exists()


def test_contract_column_alias_colliding_with_another_column_stops_before_load(
    tmp_path: Path,
) -> None:
    source = NamedTableInput(
        "members",
        ("고객 Email", "email"),
        (("first@example.invalid", "second@example.invalid"),),
    )
    overrides = SchemaOverrideSpec(
        columns=[ColumnOverride(table="members", source_column="email", masking=MaskingPolicy.MASK)]
    )

    with pytest.raises(InputError, match="하나로 정해지지"):
        analyze_tables(extra_tables=[source], overrides=overrides)

    database = tmp_path / "column-collision.sqlite"
    with pytest.raises(InputError, match="하나로 정해지지"):
        load_tables(extra_tables=[source], db_path=database, overrides=overrides)
    assert not database.exists()


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
def test_case_only_column_alias_resolves_to_exact_column(tmp_path: Path, engine: str) -> None:
    source = NamedTableInput(
        "members",
        ("Email", "name"),
        (("quartz@example.invalid", "alpha"),),
    )
    overrides = SchemaOverrideSpec(
        columns=[ColumnOverride(table="members", source_column="email", masking=MaskingPolicy.MASK)]
    )
    database = tmp_path / f"case-alias.{engine}"

    _, loaded = load_tables(
        extra_tables=[source],
        db_path=database,
        engine=engine,
        overrides=overrides,
    )

    assert loaded.status == "succeeded"
    assert loaded.total_rows_loaded == 1


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
def test_alias_duplicate_requires_same_source_name(tmp_path: Path, engine: str) -> None:
    contents = "고객번호,이메일\n1001,quartz@example.invalid\n1002,basalt@example.invalid\n"
    first = tmp_path / "table_1.csv"
    second = tmp_path / "고객목록.csv"
    first.write_text(contents, encoding="utf-8")
    second.write_text(contents, encoding="utf-8")
    database = tmp_path / f"alias-different-source.{engine}"

    _, initial = load_tables([first], db_path=database, engine=engine)
    assert initial.status == "succeeded"

    _, loaded = load_tables([second], db_path=database, engine=engine)
    assert loaded.status == "succeeded"
    assert loaded.total_rows_loaded == 2

    with closing(_DbAdapter(database, engine, read_only=True)) as adapter:
        assert adapter.table_exists("table_1")
        assert adapter.table_exists("고객목록")


def test_index_name_hash_input_is_unambiguous_for_different_segmentations() -> None:
    prefix = "a" * 35
    left = _index_name("idx", prefix, ["b" * 15, "c" * 15], 0)
    right = _index_name("idx", f"{prefix}_{'b' * 15}", ["c" * 15], 0)

    assert left != right
    assert len(left.encode("utf-8")) <= 63
    assert len(right.encode("utf-8")) <= 63


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
def test_existing_hash_targets_match_unicode_and_ascii_case(tmp_path: Path, engine: str) -> None:
    legacy_hash = "h_0123456789abcdef"
    database = tmp_path / f"hash-targets.{engine}"
    with closing(_DbAdapter(database, engine)) as adapter:
        adapter.execute('CREATE TABLE "고객" ("이메일" TEXT)')
        adapter.execute('INSERT INTO "고객" VALUES (?)', (legacy_hash,))
        adapter.execute('CREATE TABLE "Members" ("Email" TEXT)')
        adapter.execute('INSERT INTO "Members" VALUES (?)', (legacy_hash,))

        assert _has_legacy_hash_values(adapter, {"고객": ["이메일"]})
        assert _has_legacy_hash_values(adapter, {"members": ["email"]})


def test_case_only_alias_decision_does_not_depend_on_hash_seed() -> None:
    """`Email`과 `email`이 함께 있으면 집합 순회 순서와 무관하게 항상 모호하다."""
    script = textwrap.dedent(
        """
        from autoetl.contracts import ColumnOverride, MaskingPolicy, SchemaOverrideSpec
        from autoetl.core.errors import InputError
        from autoetl.core.multi_analyze import analyze_tables
        from autoetl.core.multi_context import NamedTableInput

        source = NamedTableInput(
            "members",
            ("Email", "email"),
            (("first@example.invalid", "second@example.invalid"),),
        )
        overrides = SchemaOverrideSpec(
            columns=[
                ColumnOverride(
                    table="members",
                    source_column="email",
                    masking=MaskingPolicy.MASK,
                )
            ]
        )
        try:
            analyze_tables(extra_tables=[source], overrides=overrides)
        except InputError:
            print("ambiguous")
        else:
            print("resolved")
        """
    )
    outputs: list[str] = []
    for seed in ("0", "1", "12345"):
        env = {**os.environ, "PYTHONHASHSEED": seed}
        result = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            check=True,
            env=env,
            text=True,
        )
        outputs.append(result.stdout.strip())

    assert outputs == ["ambiguous", "ambiguous", "ambiguous"]


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
def test_reload_keeps_legacy_named_long_index(tmp_path: Path, engine: str) -> None:
    """옛 이름의 긴 인덱스가 있는 DB에 다시 적재해도 인덱스가 늘지 않는다."""
    table = "customer_event_history_archive_table_for_region_" + "x" * 10
    column = "event_recorded_at_timestamp_utc"
    source = NamedTableInput(
        table,
        ("customer_code", column),
        (("A-1", "2024-01-02"), ("A-2", "2024-01-03")),
    )
    database = tmp_path / f"legacy-index.{engine}"

    _, first = load_tables(extra_tables=[source], db_path=database, engine=engine)
    assert first.status == "succeeded"

    legacy_name = _legacy_index_name("idx", table, [column], 0)
    new_name = _index_name("idx", table, [column], 0)
    assert legacy_name != new_name

    # 이 브랜치 이전에 만들어진 DB처럼 새 해시 이름 대신 옛 이름 인덱스를 남긴다.
    with closing(_DbAdapter(database, engine)) as adapter:
        assert _index_names(adapter, table) == {new_name}
        adapter.execute(f'DROP INDEX "{new_name}"')
        adapter.execute(f'CREATE INDEX "{legacy_name}" ON "{table}" ("{column}")')
        assert adapter.index_exists(table, legacy_name)

    _, second = load_tables(
        extra_tables=[source], db_path=database, engine=engine, force_reload=True
    )
    assert second.status == "succeeded"

    with closing(_DbAdapter(database, engine, read_only=True)) as adapter:
        assert _index_names(adapter, table) == {legacy_name}
        assert not adapter.index_exists(table, new_name)


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
@pytest.mark.parametrize("mismatch", ["columns", "unique"])
def test_legacy_named_index_with_different_definition_is_recreated(
    tmp_path: Path, engine: str, mismatch: str
) -> None:
    """옛 해시 이름이 다른 인덱스와 겹치면 새 이름의 인덱스를 그대로 만든다."""
    table = "customer_event_history_archive_table_for_region_" + "x" * 10
    column = "event_recorded_at_timestamp_utc"
    source = NamedTableInput(
        table,
        ("customer_code", column),
        (("A-1", "2024-01-02"), ("A-2", "2024-01-03")),
    )
    database = tmp_path / f"legacy-index-mismatch-{mismatch}.{engine}"

    _, first = load_tables(extra_tables=[source], db_path=database, engine=engine)
    assert first.status == "succeeded"

    legacy_name = _legacy_index_name("idx", table, [column], 0)
    new_name = _index_name("idx", table, [column], 0)
    assert legacy_name != new_name

    with closing(_DbAdapter(database, engine)) as adapter:
        assert _index_names(adapter, table) == {new_name}
        adapter.execute(f'DROP INDEX "{new_name}"')
        if mismatch == "columns":
            adapter.execute(f'CREATE INDEX "{legacy_name}" ON "{table}" ("customer_code")')
        else:
            adapter.execute(f'CREATE UNIQUE INDEX "{legacy_name}" ON "{table}" ("{column}")')
        assert adapter.index_signature(table, legacy_name) != (
            (column,),
            False,
        )

    _, second = load_tables(
        extra_tables=[source], db_path=database, engine=engine, force_reload=True
    )
    assert second.status == "succeeded"

    with closing(_DbAdapter(database, engine, read_only=True)) as adapter:
        assert _index_names(adapter, table) == {legacy_name, new_name}
        assert adapter.index_exists(table, legacy_name)
        assert adapter.index_exists(table, new_name)


def test_partial_legacy_index_does_not_replace_full_index(tmp_path: Path) -> None:
    table = "partial_index_legacy_collision_table"
    column = "sample_code"
    source = NamedTableInput(table, ("record_id", column), (("R-1", "A-1"), ("R-2", "A-2")))
    overrides = SchemaOverrideSpec(
        columns=[ColumnOverride(table=table, source_column=column, unique=True)]
    )
    database = tmp_path / "partial-legacy-index.sqlite"

    _, first = load_tables(extra_tables=[source], db_path=database, overrides=overrides)
    assert first.status == "succeeded"

    legacy_name = _legacy_index_name("uq", table, [column], 0)
    new_name = _index_name("uq", table, [column], 0)
    with closing(_DbAdapter(database, "sqlite")) as adapter:
        assert _index_names(adapter, table) == {new_name}
        adapter.execute(f'DROP INDEX "{new_name}"')
        adapter.execute(
            f'CREATE UNIQUE INDEX "{legacy_name}" ON "{table}" ("{column}") '
            f'WHERE "{column}" IS NOT NULL'
        )
        assert adapter.index_signature(table, legacy_name) is None

    _, second = load_tables(
        extra_tables=[source],
        db_path=database,
        overrides=overrides,
        force_reload=True,
    )
    assert second.status == "succeeded"

    with closing(_DbAdapter(database, "sqlite", read_only=True)) as adapter:
        assert _index_names(adapter, table) == {legacy_name, new_name}
        assert adapter.index_exists(table, legacy_name)
        assert adapter.index_exists(table, new_name)


def test_duckdb_index_exists_is_scoped_to_main_schema_and_database(tmp_path: Path) -> None:
    database = tmp_path / "index-scope.duckdb"
    other_database = tmp_path / "index-scope-other.duckdb"
    with closing(_DbAdapter(database, "duckdb")) as adapter:
        adapter.execute('CREATE SCHEMA "other"')
        adapter.execute('CREATE TABLE "main"."t" ("a" INTEGER)')
        adapter.execute('CREATE TABLE "other"."t" ("a" INTEGER)')
        adapter.execute('CREATE INDEX "idx_scope" ON "other"."t" ("a")')
        assert not adapter.index_exists("t", "idx_scope")

        adapter.execute("ATTACH '" + str(other_database).replace("'", "''") + "' AS other_db")
        adapter.execute('CREATE TABLE "other_db"."t" ("a" INTEGER)')
        adapter.execute('CREATE INDEX "idx_scope" ON "other_db"."t" ("a")')
        assert not adapter.index_exists("t", "idx_scope")

        adapter.execute('CREATE INDEX "idx_scope" ON "main"."t" ("a")')
        assert adapter.index_exists("t", "idx_scope")


def test_duckdb_index_signature_reads_quoted_column_expressions(tmp_path: Path) -> None:
    database = tmp_path / "index-signature.duckdb"
    with closing(_DbAdapter(database, "duckdb")) as adapter:
        adapter.execute('CREATE TABLE "t" ("고객 번호" INTEGER, "mixedCase" INTEGER)')
        adapter.execute('CREATE UNIQUE INDEX "idx_quoted" ON "t" ("고객 번호", "mixedCase")')

        assert adapter.index_signature("t", "idx_quoted") == (
            ("고객 번호", "mixedCase"),
            True,
        )
