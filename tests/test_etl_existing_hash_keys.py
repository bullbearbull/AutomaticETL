"""Guards for existing hashed keys and PostgreSQL text column widths."""

from __future__ import annotations

import secrets
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from autoetl.contracts import ColumnOverride, MaskingPolicy, SchemaOverrideSpec
from autoetl.core.db_loader import _DbAdapter, _verify_existing_key_hash_columns, load_tables
from autoetl.core.errors import InputError
from autoetl.core.multi_context import NamedTableInput
from autoetl.security.masking_key import get_or_create_masking_key


class _PostgresColumnCatalog(_DbAdapter):
    def __init__(self, data_type: str, width: int | None) -> None:
        self.engine = "postgres"
        self.placeholder = "%s"
        self.data_type = data_type
        self.width = width

    def list_user_tables(self) -> list[str]:
        return ["items"]

    def column_data_types(self, table_name: str) -> dict[str, str]:
        assert table_name == "items"
        return {"item_no": self.data_type}

    def table_exists(self, table_name: str) -> bool:
        return table_name == "items"

    def fetchall(self, sql: str, params: Sequence[Any] = ()) -> list[tuple[Any, ...]]:
        assert "character_maximum_length" in sql
        assert params == ("items",)
        return [] if self.width is None else [("item_no", self.width)]

    def fetchone(self, sql: str, params: Sequence[Any] = ()) -> tuple[Any, ...] | None:
        assert 'FROM "items" WHERE "item_no" IS NOT NULL' in sql
        assert not params
        return None


def _verify_postgres_width(data_type: str, width: int | None) -> None:
    _verify_existing_key_hash_columns(
        _PostgresColumnCatalog(data_type, width),
        {"items": {"item_no": ("integer", 0)}},
        "k_0123456789ab",
        hash_columns={"items": ["item_no"]},
    )


@pytest.mark.parametrize("width", [27, 32])
def test_postgres_rejects_padded_fixed_width_key_hashes(width: int) -> None:
    with pytest.raises(InputError, match=r"items\.item_no.*고정 길이.*26자.*공백"):
        _verify_postgres_width("character", width)


@pytest.mark.parametrize(
    ("data_type", "width"),
    [("character", 26), ("character varying", 26), ("character varying", 32), ("text", None)],
)
def test_postgres_accepts_columns_that_store_exact_key_hashes(
    data_type: str, width: int | None
) -> None:
    _verify_postgres_width(data_type, width)


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
def test_previous_version_key_hashes_require_a_new_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, engine: str
) -> None:
    monkeypatch.setattr(secrets, "token_bytes", lambda size: bytes(size))
    key, _ = get_or_create_masking_key()
    database = tmp_path / f"items.{engine}"
    legacy_hashes = ("h_" + "a" * 24, "h_" + "b" * 24)
    adapter = _DbAdapter(database, engine)
    try:
        adapter.execute("CREATE TABLE items (item_no TEXT PRIMARY KEY)")
        adapter.executemany("INSERT INTO items VALUES (?)", [(digest,) for digest in legacy_hashes])
        adapter.execute(
            "CREATE TABLE _etl_masking_keys (key_id TEXT PRIMARY KEY, scheme TEXT NOT NULL, "
            "first_batch_id TEXT NOT NULL, registered_at TEXT NOT NULL)"
        )
        adapter.execute(
            "INSERT INTO _etl_masking_keys VALUES (?, ?, ?, ?)",
            (key.key_id, "hmac-sha256-24", "old-batch", "2026-01-01T00:00:00+00:00"),
        )
    finally:
        adapter.close()
    before = database.read_bytes()

    source = NamedTableInput("items", ("item_no",), (("12001",), ("12002",), ("12003",)))
    overrides = SchemaOverrideSpec(
        columns=[
            ColumnOverride(table="items", source_column="item_no", masking=MaskingPolicy.HASH)
        ],
        include_management_tables=False,
        include_audit_columns=False,
    )
    with pytest.raises(InputError, match=r"정규화 기록.*이전 버전.*새 DB에 다시 적재") as stopped:
        load_tables(extra_tables=[source], db_path=database, engine=engine, overrides=overrides)

    assert database.read_bytes() == before
    assert all(digest not in str(stopped.value) for digest in legacy_hashes)
