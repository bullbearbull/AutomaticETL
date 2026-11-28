"""Verify legacy hashes are detected in target columns without catalog tables."""

from pathlib import Path

import pytest

from autoetl.contracts import ColumnOverride, MaskingPolicy, SchemaOverrideSpec
from autoetl.core.db_loader import (
    _database_masking_key_id,
    _DbAdapter,
    _register_masking_key,
    load_tables,
)
from autoetl.core.errors import InputError
from autoetl.core.multi_context import NamedTableInput

_MEMBERS = NamedTableInput(
    "members",
    ("member_no", "phone", "label"),
    (
        ("910001", "202-555-0150", "Quartz"),
        ("910002", "202-555-0151", "Dune"),
        ("910003", "202-555-0152", "Larch"),
    ),
)
_HASH_OVERRIDE = SchemaOverrideSpec(
    columns=[
        ColumnOverride(
            table="members",
            source_column="phone",
            target_column="phone_token",
            masking=MaskingPolicy.HASH,
        )
    ],
    include_audit_columns=False,
    include_management_tables=False,
)
_LEGACY_HASH = "h_0123456789aBcDeF"


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
@pytest.mark.parametrize(
    ("table", "token_column"),
    [
        pytest.param("members", "phone_token", id="exact-case"),
        pytest.param("Members", "Phone_Token", id="mixed-case"),
    ],
)
def test_unregistered_legacy_hash_blocks_load_before_database_or_key_changes(
    tmp_path: Path, engine: str, table: str, token_column: str
) -> None:
    database = tmp_path / f"legacy.{engine}"
    adapter = _DbAdapter(database, engine)
    try:
        adapter.execute(
            f'CREATE TABLE "{table}" '
            f'(member_no BIGINT PRIMARY KEY, "{token_column}" TEXT, label TEXT)'
        )
        adapter.execute(f'INSERT INTO "{table}" VALUES (?, ?, ?)', (910000, _LEGACY_HASH, "Fir"))
    finally:
        adapter.close()
    before = database.read_bytes()

    with pytest.raises(InputError, match=r"예전 방식.*새 DB") as error:
        load_tables(
            extra_tables=[_MEMBERS], db_path=database, engine=engine, overrides=_HASH_OVERRIDE
        )

    assert _LEGACY_HASH not in str(error.value)
    assert database.read_bytes() == before
    assert not (tmp_path / "masking_key.json").exists()


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
def test_unregistered_near_matches_and_unrelated_columns_do_not_block_hashing(
    tmp_path: Path, engine: str
) -> None:
    database = tmp_path / f"legacy.{engine}"
    near_matches = [
        "H_0123456789abcdef",
        "h_0123456789abcdeg",
        f"{_LEGACY_HASH} ",
        f"{_LEGACY_HASH}\n",
        f"{_LEGACY_HASH}\0suffix",
        f"{_LEGACY_HASH}01234567",
    ]
    adapter = _DbAdapter(database, engine)
    try:
        adapter.execute(
            "CREATE TABLE members (member_no BIGINT PRIMARY KEY, phone_token TEXT, label TEXT)"
        )
        adapter.executemany(
            "INSERT INTO members VALUES (?, ?, ?)",
            [(920000 + i, value, _LEGACY_HASH) for i, value in enumerate(near_matches)],
        )
        adapter.execute("CREATE TABLE archive (phone_token TEXT)")
        adapter.execute("INSERT INTO archive VALUES (?)", (_LEGACY_HASH,))
    finally:
        adapter.close()

    _, result = load_tables(
        extra_tables=[_MEMBERS], db_path=database, engine=engine, overrides=_HASH_OVERRIDE
    )

    assert result.status == "succeeded"
    assert result.tables[0].rows_loaded == 3
    adapter = _DbAdapter(database, engine, read_only=True)
    try:
        assert adapter.table_exists("_etl_masking_keys")
        assert not adapter.table_exists("_etl_column_registry")
        assert adapter.fetchall("SELECT phone_token FROM archive") == [(_LEGACY_HASH,)]
    finally:
        adapter.close()


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
def test_register_rechecks_for_legacy_hashes_before_writing_key_record(
    tmp_path: Path, engine: str
) -> None:
    database = tmp_path / f"legacy.{engine}"
    hash_columns = {'member"archive': ('phone"token', "absent"), "missing_table": ("token",)}
    adapter = _DbAdapter(database, engine)
    try:
        adapter.execute('CREATE TABLE "member""archive" ("phone""token" TEXT)')
        assert (
            _database_masking_key_id(adapter, reject_legacy=True, hash_columns=hash_columns) is None
        )
        adapter.execute('INSERT INTO "member""archive" VALUES (?)', (_LEGACY_HASH,))

        adapter.begin()
        with pytest.raises(InputError, match=r"예전 방식.*새 DB"):
            _register_masking_key(
                adapter,
                "k_0123456789ab",
                "BATCH-TEST",
                "2026-01-01T00:00:00Z",
                hash_columns=hash_columns,
            )
        assert not adapter.table_exists("_etl_masking_keys")
        adapter.rollback()
        assert adapter.fetchall('SELECT "phone""token" FROM "member""archive"') == [(_LEGACY_HASH,)]
    finally:
        adapter.close()
    assert not (tmp_path / "masking_key.json").exists()
