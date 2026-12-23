"""Keep trimmed and whitespace-preserving text key hashes in separate databases."""

from collections.abc import Sequence
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from autoetl.contracts import ColumnOverride, MaskingPolicy, SchemaOverrideSpec
from autoetl.core import db_loader
from autoetl.core.db_loader import _DbAdapter, load_tables, mask_value
from autoetl.core.errors import InputError
from autoetl.core.multi_context import NamedTableInput
from autoetl.security.masking_key import read_masking_key

_LEGACY_ERROR = r"items\.item_no.*이전.*새 DB"


def _items(label: str = "original") -> NamedTableInput:
    return NamedTableInput(
        "items", ("item_no", "label"), (("SKU-A ", label), ("SKU-B", "stable"), ("SKU-C", "stable"))
    )


def _overrides(*, management: bool) -> SchemaOverrideSpec:
    return SchemaOverrideSpec(
        columns=[
            ColumnOverride(table="items", source_column="item_no", masking=MaskingPolicy.HASH)
        ],
        include_management_tables=management,
    )


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
@pytest.mark.parametrize("management", [True, False], ids=["managed", "unmanaged"])
@pytest.mark.parametrize("legacy", [True, False], ids=["trimmed", "whitespace-preserving"])
def test_reloading_text_key_checks_stored_normalization(
    tmp_path: Path, engine: str, management: bool, legacy: bool
) -> None:
    database = tmp_path / f"items.{engine}"
    overrides = _overrides(management=management)
    _, first = load_tables(
        extra_tables=[_items()], db_path=database, engine=engine, overrides=overrides
    )
    assert first.status == "succeeded"

    key = read_masking_key()
    assert key is not None
    if legacy:
        # Restore the previous release's metadata and digest for the padded key.
        with closing(_DbAdapter(database, engine)) as adapter:
            adapter.execute("UPDATE _etl_key_hash_columns SET source_type = 'string'")
            adapter.execute(
                "UPDATE items SET item_no = ? WHERE label = 'original'",
                (mask_value("SKU-A", None, MaskingPolicy.HASH, hash_key=key.key),),
            )
        before = database.read_bytes()
        changed_tables = [_items("updated")]
        with pytest.raises(InputError, match=_LEGACY_ERROR):
            load_tables(
                extra_tables=changed_tables,
                db_path=database,
                engine=engine,
                overrides=overrides,
            )
        assert database.read_bytes() == before
    else:
        _, result = load_tables(
            extra_tables=[_items("updated")],
            db_path=database,
            engine=engine,
            overrides=overrides,
        )
        assert result.status == "succeeded"

    with closing(_DbAdapter(database, engine, read_only=True)) as adapter:
        assert adapter.fetchone("SELECT COUNT(*) FROM items") == (3,)
        digest = mask_value(
            "SKU-A" if legacy else "SKU-A ", None, MaskingPolicy.HASH, hash_key=key.key
        )
        assert adapter.fetchone("SELECT label FROM items WHERE item_no = ?", (digest,)) == (
            "original" if legacy else "updated",
        )
        assert adapter.table_exists("_etl_column_registry") == management


def test_first_load_rechecks_a_conflicting_old_normalization_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = tmp_path / "first.sqlite"
    with closing(_DbAdapter(database, "sqlite")) as adapter:
        adapter.execute("CREATE TABLE unrelated (label TEXT)")
    before = database.read_bytes()

    class ConcurrentRegistration(_DbAdapter):
        def executemany(self, sql: str, rows: Sequence[Sequence[Any]]) -> Any:
            if sql.startswith('INSERT INTO "_etl_key_hash_columns"'):
                # Model an earlier writer winning ON CONFLICT before the final recheck.
                self.execute(
                    "INSERT INTO _etl_key_hash_columns VALUES ('items', 'item_no', 'string', 0)"
                )
            return super().executemany(sql, rows)

    monkeypatch.setattr(db_loader, "_DbAdapter", ConcurrentRegistration)
    tables = [_items()]
    overrides = _overrides(management=False)
    with pytest.raises(InputError, match=_LEGACY_ERROR):
        load_tables(extra_tables=tables, db_path=database, overrides=overrides)
    assert database.read_bytes() == before


def test_postgres_preflight_rejects_the_unversioned_text_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class PostgresCatalog(_DbAdapter):
        def __init__(self, target: str | Path, engine: str, *, read_only: bool = False) -> None:
            assert engine == "postgres"
            assert read_only
            self.engine = engine
            self.placeholder = "%s"
            self._conn = None

        def table_exists(self, table_name: str) -> bool:
            return table_name in {"items", "_etl_masking_keys", "_etl_key_hash_columns"}

        def list_user_tables(self) -> list[str]:
            return ["items"]

        def column_data_types(self, table_name: str) -> dict[str, str]:
            assert table_name == "items"
            return {"item_no": "text"}

        def fetchall(self, sql: str, params: Sequence[Any] = ()) -> list[tuple[Any, ...]]:
            if 'FROM "_etl_masking_keys"' in sql:
                return [("k_0123456789ab", "hmac-sha256-24")]
            if 'FROM "_etl_key_hash_columns"' in sql:
                assert sql.endswith('WHERE "target_table" = %s')
                assert params == ("items",)
                if sql.startswith('SELECT "target_column" FROM'):
                    return [("item_no",)]
                return [("item_no", "string", 0)]
            assert "character_maximum_length" in sql
            return []

        def fetchone(self, sql: str, params: Sequence[Any] = ()) -> tuple[Any, ...] | None:
            assert sql.startswith('SELECT 1 FROM "items"')
            return None

    def unexpected_key_read() -> None:
        pytest.fail("Preflight accepted a PostgreSQL table using the old text normalization")

    monkeypatch.setattr(db_loader, "_DbAdapter", PostgresCatalog)
    # Only the hash check is under test, so the plan does not look at the stored table.
    monkeypatch.setattr(db_loader, "_stored_tables", lambda *args: {})
    monkeypatch.setattr(db_loader, "read_masking_key", unexpected_key_read)
    tables = [_items()]
    overrides = _overrides(management=False)
    with pytest.raises(InputError, match=_LEGACY_ERROR):
        load_tables(
            extra_tables=tables,
            db_path="postgres-test",
            engine="postgres",
            overrides=overrides,
        )
