"""Rename and name-style changes must not bypass stored protection history."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path

import pytest

from autoetl.contracts import ColumnOverride, MaskingPolicy, SchemaOverrideSpec
from autoetl.core.db_loader import (
    _DbAdapter,
    _has_legacy_hash_values,
    _index_name,
    load_tables,
)
from autoetl.core.errors import InputError
from autoetl.core.multi_analyze import analyze_tables
from autoetl.core.multi_context import NamedTableInput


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

    _, duplicate = load_tables([source], db_path=database, engine=engine, name_style="original")
    assert duplicate.status == "skipped_duplicate"
    assert duplicate.total_rows_loaded == 0

    with closing(_DbAdapter(database, engine, read_only=True)) as adapter:
        assert adapter.table_exists("customer_list")
        assert not adapter.table_exists("고객목록")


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
