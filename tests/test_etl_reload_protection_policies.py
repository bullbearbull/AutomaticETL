"""Reloads must preserve protection recorded for the target columns they will write."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path

import pytest

from autoetl.contracts import ColumnOverride, MaskingPolicy, SchemaOverrideSpec
from autoetl.core.db_loader import _DbAdapter, _verify_unhashed_columns, load_tables
from autoetl.core.errors import InputError
from autoetl.core.multi_context import NamedTableInput

_MEMBERS = NamedTableInput(
    "members",
    ("member_no", "mail"),
    (
        ("101", "quartz@example.invalid"),
        ("102", "basalt@example.invalid"),
        ("103", "quartz@example.invalid"),
    ),
)


def _seed_catalog(adapter: _DbAdapter) -> None:
    adapter.execute(
        "CREATE TABLE _etl_column_registry "
        "(target_table TEXT, target_column TEXT, masking_policy TEXT)"
    )
    adapter.executemany(
        "INSERT INTO _etl_column_registry VALUES (?, ?, ?)",
        [
            ("members", "mail", "mask"),
            ("members", "member_no", "hash"),
            ("members", "tag", "hash"),
            ("members", "tag", "mask"),
            ("members", "removed_column", "hash"),
            ("orders", "contact", "mask"),
            ("archived", "tag", "hash"),
        ],
    )


def test_reload_report_lists_every_blocked_column_and_its_strongest_policy(tmp_path: Path) -> None:
    with closing(_DbAdapter(tmp_path / "catalog.sqlite", "sqlite")) as adapter:
        _seed_catalog(adapter)

        with pytest.raises(InputError) as stopped:
            _verify_unhashed_columns(
                adapter,
                {
                    "orders": {"contact": MaskingPolicy.NONE},
                    "members": {
                        "member_no": MaskingPolicy.NONE,
                        "mail": MaskingPolicy.NONE,
                        "tag": MaskingPolicy.MASK,
                    },
                },
                {},
            )

    error = str(stopped.value)
    for target, policy in (
        ("members.mail", "mask"),
        ("members.member_no", "hash"),
        ("members.tag", "hash"),
        ("orders.contact", "mask"),
    ):
        assert f"`{target}`에 {policy}를 다시 지정" in error
    assert error.count("`members.tag`") == 1
    assert "removed_column" not in error
    assert "archived" not in error


def test_reload_allows_equal_or_stronger_policies_and_unrelated_targets(tmp_path: Path) -> None:
    with closing(_DbAdapter(tmp_path / "catalog.sqlite", "sqlite")) as adapter:
        _seed_catalog(adapter)

        _verify_unhashed_columns(
            adapter,
            {
                "members": {"mail": MaskingPolicy.MASK, "member_no": MaskingPolicy.HASH},
                "orders": {"contact": MaskingPolicy.HASH, "memo": MaskingPolicy.NONE},
                "unrelated": {"tag": MaskingPolicy.NONE},
            },
            {},
        )


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
def test_key_hash_policy_survives_without_the_management_catalog(
    tmp_path: Path, engine: str
) -> None:
    database = tmp_path / f"members.{engine}"
    hashed = SchemaOverrideSpec(
        columns=[
            ColumnOverride(table="members", source_column="member_no", masking=MaskingPolicy.HASH)
        ],
        include_management_tables=False,
        include_audit_columns=False,
    )
    _, initial = load_tables(
        extra_tables=[_MEMBERS], db_path=database, engine=engine, overrides=hashed
    )
    assert initial.status == "succeeded"
    with closing(_DbAdapter(database, engine, read_only=True)) as adapter:
        assert adapter.table_exists("_etl_key_hash_columns")
        assert not adapter.table_exists("_etl_column_registry")
    before = database.read_bytes()

    with pytest.raises(InputError, match=r"members\.member_no.*hash를 다시 지정"):
        load_tables(
            extra_tables=[_MEMBERS],
            db_path=database,
            engine=engine,
            force_reload=True,
            overrides=SchemaOverrideSpec(
                include_management_tables=False, include_audit_columns=False
            ),
        )

    assert database.read_bytes() == before


def test_mask_policy_is_required_for_writes_but_allows_unchanged_duplicate_skip(
    tmp_path: Path,
) -> None:
    database = tmp_path / "members.sqlite"
    masked = SchemaOverrideSpec(
        columns=[ColumnOverride(table="members", source_column="mail", masking=MaskingPolicy.MASK)],
    )
    _, initial = load_tables(extra_tables=[_MEMBERS], db_path=database, overrides=masked)
    assert initial.status == "succeeded"
    before = database.read_bytes()

    with pytest.raises(InputError, match=r"members\.mail.*mask를 다시 지정"):
        load_tables(extra_tables=[_MEMBERS], db_path=database, force_reload=True)

    assert database.read_bytes() == before
    _, duplicate = load_tables(extra_tables=[_MEMBERS], db_path=database)
    assert duplicate.tables[0].skipped_duplicate_file
