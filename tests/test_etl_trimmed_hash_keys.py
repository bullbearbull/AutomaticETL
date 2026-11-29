"""Verify text keys preserve whitespace across hashed loads."""

from __future__ import annotations

import hmac
import sqlite3
from contextlib import closing
from pathlib import Path

import duckdb
import pytest

from autoetl.contracts import ColumnOverride, MaskingPolicy, SchemaOverrideSpec
from autoetl.core.db_loader import load_tables
from autoetl.core.load_planner import canonical_key_value
from autoetl.core.multi_context import NamedTableInput
from autoetl.security.masking_key import read_masking_key


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
def test_reloading_text_keys_with_different_spaces_creates_distinct_hashes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, engine: str
) -> None:
    key_path = tmp_path / "masking_key.json"
    monkeypatch.setenv("AUTOETL_MASKING_KEY_FILE", str(key_path))
    db_path = tmp_path / f"items.{engine}"
    overrides = SchemaOverrideSpec(
        columns=[ColumnOverride(table="items", source_column="item_no", masking=MaskingPolicy.HASH)]
    )
    for key, label in (("SKU-A", "original"), ("SKU-A ", "revised")):
        source = NamedTableInput(
            "items",
            ("item_no", "label"),
            ((key, label), ("SKU-B", "stable"), ("SKU-C", "stable")),
        )
        _, result = load_tables(
            extra_tables=[source], db_path=db_path, engine=engine, overrides=overrides
        )
        assert result.status == "succeeded"
        assert result.total_rows_quarantined == 0

    masking_key = read_masking_key(key_path)
    assert masking_key is not None
    query = "SELECT item_no, label FROM items ORDER BY item_no"
    if engine == "sqlite":
        with closing(sqlite3.connect(db_path)) as db:
            rows = db.execute(query).fetchall()
    else:
        with duckdb.connect(str(db_path), read_only=True) as db:
            rows = db.execute(query).fetchall()

    stored_labels = (
        (b"SKU-A", "original"),
        (b"SKU-A ", "revised"),
        (b"SKU-B", "stable"),
        (b"SKU-C", "stable"),
    )
    assert rows == sorted(
        [
            (f"h_{hmac.digest(masking_key.key, item_no, 'sha256').hex()[:24]}", label)
            for item_no, label in stored_labels
        ]
    )


def test_only_whitespace_in_a_text_key_is_missing() -> None:
    assert canonical_key_value(" \t ", "string", False) is None
