"""End-to-end coverage of protecting keys while preserving ETL relationships."""

from __future__ import annotations

import hmac
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import duckdb
import pytest

from autoetl.contracts import ColumnOverride, MaskingPolicy, PhysicalType, SchemaOverrideSpec
from autoetl.core.db_loader import inspect_db_catalog, load_tables, rollback_batch
from autoetl.core.errors import InputError
from autoetl.core.multi_analyze import analyze_tables
from autoetl.core.multi_context import NamedTableInput
from autoetl.security.masking_key import read_masking_key


@pytest.fixture
def key_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "private" / "masking_key.json"
    monkeypatch.setenv("AUTOETL_MASKING_KEY_FILE", str(path))
    return path


def _fetch_rows(db_path: Path, engine: str, query: str) -> list[tuple[object, ...]]:
    if engine == "sqlite":
        with closing(sqlite3.connect(db_path)) as db:
            return db.execute(query).fetchall()
    with duckdb.connect(str(db_path), read_only=True) as db:
        return db.execute(query).fetchall()


def _hash(key: bytes, canonical_value: str) -> str:
    return "h_" + hmac.digest(key, canonical_value.encode(), "sha256").hex()[:24]


def _policy(
    table: str, column: str, policy: MaskingPolicy = MaskingPolicy.HASH
) -> SchemaOverrideSpec:
    return SchemaOverrideSpec(
        columns=[ColumnOverride(table=table, source_column=column, masking=policy)]
    )


def _related_numeric_tables() -> tuple[NamedTableInput, ...]:
    return (
        NamedTableInput("members", ("member_no",), (("900001",), ("900002",), ("900003",))),
        NamedTableInput(
            "entries",
            ("entry_id", "member_no"),
            (("101", "900001"), ("102", "900001"), ("103", "900002"), ("104", "900003")),
        ),
        NamedTableInput(
            "vouchers",
            ("voucher_id", "member_no"),
            (("501", "900003"), ("502", "900001"), ("503", "900002"), ("504", "900003")),
        ),
    )


def _members_and_entries(
    parent_keys: tuple[str, ...], child_keys: tuple[str, ...]
) -> tuple[NamedTableInput, ...]:
    return (
        NamedTableInput("members", ("member_no",), tuple((value,) for value in parent_keys)),
        NamedTableInput(
            "entries",
            ("entry_id", "member_no"),
            tuple((str(10100 + index), value) for index, value in enumerate(child_keys)),
        ),
    )


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
@pytest.mark.parametrize("hash_table", ["members", "entries"], ids=["from-pk", "from-fk"])
def test_hash_propagates_across_the_related_key_component(
    tmp_path: Path, key_file: Path, engine: str, hash_table: str
) -> None:
    sources = _related_numeric_tables()
    db_path = tmp_path / f"related.{engine}"

    bundle, result = load_tables(
        extra_tables=sources,
        db_path=db_path,
        engine=engine,
        overrides=_policy(hash_table, "member_no"),
    )

    assert result.status == "succeeded"
    assert result.total_rows_loaded == 11
    registry = {
        column["target_table"]: column
        for column in inspect_db_catalog(db_path, engine=engine)["columns"]
        if column["target_column"] == "member_no"
    }
    assert registry["members"]["is_primary_key"] is True
    assert registry["entries"]["foreign_key_ref"] == "members(member_no)"
    assert registry["vouchers"]["foreign_key_ref"] == "members(member_no)"
    assert {name: column["masking_policy"] for name, column in registry.items()} == dict.fromkeys(
        ("members", "entries", "vouchers"), "hash"
    )
    assert {outcome.target_table: outcome.masked_columns for outcome in result.tables} == {
        "members": ["member_no"],
        "entries": ["member_no"],
        "vouchers": ["member_no"],
    }
    assert {plan.source_table: plan.column_masking for plan in bundle.load_plan.table_plans} == {
        name: {"member_no": MaskingPolicy.HASH} for name in registry
    }
    key = read_masking_key(key_file)
    assert key is not None
    first, second, third = (_hash(key.key, value) for (value,) in sources[0].rows)
    assert _fetch_rows(db_path, engine, "SELECT member_no FROM members ORDER BY member_no") == [
        (value,) for value in sorted((first, second, third))
    ]
    assert _fetch_rows(
        db_path,
        engine,
        "SELECT member_no FROM entries JOIN members USING (member_no) ORDER BY entry_id",
    ) == [(first,), (first,), (second,), (third,)]
    assert _fetch_rows(
        db_path,
        engine,
        "SELECT member_no FROM vouchers JOIN members USING (member_no) ORDER BY voucher_id",
    ) == [(third,), (first,), (second,), (third,)]


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
def test_hash_reaches_grandparent_from_leaf_fk(tmp_path: Path, engine: str) -> None:
    members = tuple(str(n) for n in range(900001, 900021))
    appeal_members = (*members[:7], members[1], members[3])
    sources = [
        NamedTableInput("members", ("member_no",), tuple((n,) for n in members)),
        NamedTableInput("suspensions", ("member_no",), tuple((n,) for n in members[:9])),
        NamedTableInput(
            "appeals",
            ("appeal_id", "member_no"),
            tuple((str(100 + i), n) for i, n in enumerate(appeal_members)),
        ),
    ]
    db_path = tmp_path / f"transitive.{engine}"
    bundle, result = load_tables(
        extra_tables=sources,
        db_path=db_path,
        engine=engine,
        overrides=_policy("appeals", "member_no"),
        decompose_strings=False,
    )

    assert result.status == "succeeded"
    registry = {
        col["target_table"]: col
        for col in inspect_db_catalog(db_path, engine=engine)["columns"]
        if col["target_column"] == "member_no"
    }
    assert registry["suspensions"]["foreign_key_ref"] == "members(member_no)"
    assert registry["appeals"]["foreign_key_ref"] == "suspensions(member_no)"
    assert all(col["masking_policy"] == "hash" for col in registry.values())
    assert _fetch_rows(
        db_path,
        engine,
        "SELECT COUNT(*) FROM appeals JOIN suspensions USING (member_no) "
        "JOIN members USING (member_no)",
    ) == [(len(appeal_members),)]
    for name in ("suspensions", "members"):
        plan = next(tp for tp in bundle.load_plan.table_plans if tp.target_table == name)
        assert any("연결된 키" in note and "member_no" in note for note in plan.notes)
        assert any("연결된 키" in warning and name in warning for warning in result.warnings)


def test_analysis_plans_text_keys_and_preserves_relationship_without_creating_secret(
    key_file: Path,
) -> None:
    bundle = analyze_tables(
        extra_tables=_related_numeric_tables(),
        overrides=_policy("entries", "member_no"),
    )

    assert not key_file.exists()
    load_plan = bundle.load_plan
    candidate = next(c for c in load_plan.candidates if c.id == load_plan.selected_candidate_id)
    key_columns = {
        table.name: next(column for column in table.columns if column.name == "member_no")
        for table in candidate.tables
    }
    assert all(column.physical_type is PhysicalType.STRING for column in key_columns.values())
    assert key_columns["members"].is_primary_key
    assert key_columns["entries"].foreign_key == "members(member_no)"
    assert key_columns["vouchers"].foreign_key == "members(member_no)"
    for plan in load_plan.table_plans:
        mapping = next(m for m in plan.column_mappings if m.target_column == "member_no")
        assert mapping.type_cast.lower() == "text"
    assert load_plan.ddl_sql.count('"member_no" TEXT') == 3
    assert "TEXT member_no PK" in load_plan.erd_mermaid
    assert load_plan.erd_mermaid.count("TEXT member_no FK") == 2
    score = next(
        c for c in load_plan.scorecards if c.candidate_id == load_plan.selected_candidate_id
    )
    assert score.validation.trial_load_ok is True


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
@pytest.mark.parametrize(
    ("parent_keys", "child_keys", "canonical_values", "orphans"),
    [
        (
            ("123", "124", "125"),
            ("00123", "123", "123", "124", "125"),
            ("123", "123", "123", "124", "125"),
            0,
        ),
        (
            ("key-alpha", "key-beta", "key-gamma"),
            (" key-alpha ",) + ("key-alpha",) * 19 + ("key-beta", "key-gamma"),
            ("key-alpha",) * 19 + ("key-beta", "key-gamma"),
            1,
        ),
    ],
    ids=["integer-equivalence", "whitespace-distinguishes-text-keys"],
)
def test_canonical_key_values_agree_in_trial_and_load(
    tmp_path: Path,
    key_file: Path,
    engine: str,
    parent_keys: tuple[str, ...],
    child_keys: tuple[str, ...],
    canonical_values: tuple[str, ...],
    orphans: int,
) -> None:
    sources = _members_and_entries(parent_keys, child_keys)
    db_path = tmp_path / f"canonical.{engine}"

    bundle, result = load_tables(
        extra_tables=sources,
        db_path=db_path,
        engine=engine,
        overrides=_policy("members", "member_no"),
        decompose_strings=False,
    )

    assert result.status == ("partial" if orphans else "succeeded")
    assert result.total_rows_quarantined == orphans
    validation = next(
        s.validation
        for s in bundle.load_plan.scorecards
        if s.candidate_id == bundle.load_plan.selected_candidate_id
    )
    assert validation.fk_violation_count == orphans
    key = read_masking_key(key_file)
    assert key is not None
    assert _fetch_rows(
        db_path,
        engine,
        "SELECT member_no FROM entries JOIN members USING (member_no) ORDER BY entry_id",
    ) == [(_hash(key.key, value),) for value in canonical_values]


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
def test_hashed_date_key_upsert_and_rollback_use_the_same_canonical_key(
    tmp_path: Path, key_file: Path, engine: str
) -> None:
    db_path = tmp_path / f"dated.{engine}"
    columns = ("dated_id", "label")
    original = NamedTableInput(
        "dated",
        columns,
        (("2024/02/29", "original"), ("2024.03.01", "stable"), ("20240302", "stable")),
    )
    revised = NamedTableInput(
        "dated",
        columns,
        (("2024-02-29", "revised"), ("2024-03-03", "new"), ("2024-03-04", "new")),
    )
    overrides = _policy("dated", "dated_id")

    _, initial = load_tables(
        extra_tables=[original], db_path=db_path, engine=engine, overrides=overrides
    )
    assert initial.status == "succeeded"
    key = read_masking_key(key_file)
    assert key is not None
    digest = _hash(key.key, "2024-02-29")
    query = "SELECT dated_id, label, _etl_batch_id FROM dated ORDER BY dated_id"
    original_rows = _fetch_rows(db_path, engine, query)
    assert original_rows == sorted(
        [
            (digest, "original", initial.batch_id),
            (_hash(key.key, "2024-03-01"), "stable", initial.batch_id),
            (_hash(key.key, "2024-03-02"), "stable", initial.batch_id),
        ]
    )

    _, update = load_tables(
        extra_tables=[revised], db_path=db_path, engine=engine, overrides=overrides
    )

    assert update.status == "succeeded"
    dataset = next(
        row
        for row in inspect_db_catalog(db_path, engine=engine)["datasets"]
        if row["batch_id"] == update.batch_id
    )
    assert dataset["rows_updated"] == 1
    ((snapshot,),) = _fetch_rows(
        db_path,
        engine,
        "SELECT rollback_snapshots_json FROM _etl_datasets ORDER BY loaded_at DESC LIMIT 1",
    )
    assert isinstance(snapshot, str)
    assert digest in snapshot
    assert "2024/02/29" not in snapshot
    assert "2024-02-29" not in snapshot
    updated_rows = _fetch_rows(db_path, engine, query)
    assert (digest, "revised", update.batch_id) in updated_rows
    assert len(updated_rows) == 5
    rollback_batch(db_path, update.batch_id, engine=engine)
    assert _fetch_rows(db_path, engine, query) == original_rows


def test_quarantined_orphan_fk_records_the_canonical_digest(tmp_path: Path, key_file: Path) -> None:
    parent_keys = tuple(str(value) for value in range(123, 135))
    orphan = "00999"
    child_keys = parent_keys * 2 + (parent_keys[0], orphan)
    sources = _members_and_entries(parent_keys, child_keys)
    db_path = tmp_path / "orphan.sqlite"

    bundle, result = load_tables(
        extra_tables=sources,
        db_path=db_path,
        overrides=_policy("members", "member_no"),
    )

    validation = bundle.load_plan.scorecards[0].validation
    assert validation.trial_load_executed
    assert validation.fk_violation_count == 1
    assert (result.total_rows_loaded, result.total_rows_quarantined) == (37, 1)
    key = read_masking_key(key_file)
    assert key is not None
    (rejected,) = inspect_db_catalog(db_path)["quarantine"]
    assert (rejected["error_category"], rejected["error_column"]) == ("fk_orphan", "member_no")
    assert json.loads(rejected["raw_row_json"]) == {
        "entry_id": "10125",
        "member_no": _hash(key.key, "999"),
    }


@pytest.mark.parametrize(
    ("engine", "parents"),
    [
        ("sqlite", ("key-alpha", "key-beta", "key-gamma")),
        ("duckdb", ("900001", "900002", "900003")),
    ],
    ids=["existing-text-keys", "existing-numeric-keys"],
)
def test_hashing_existing_raw_keys_fails_before_writing(
    tmp_path: Path, key_file: Path, engine: str, parents: tuple[str, ...]
) -> None:
    sources = _members_and_entries(parents, (parents[0], *parents))
    db_path = tmp_path / f"existing.{engine}"
    _, initial = load_tables(extra_tables=sources, db_path=db_path, engine=engine)
    assert initial.status == "succeeded"
    before = inspect_db_catalog(db_path, engine=engine)
    query = "SELECT member_no FROM entries JOIN members USING (member_no) ORDER BY entry_id"
    raw_rows = _fetch_rows(db_path, engine, query)
    assert len(raw_rows) == 4

    overrides = _policy("entries", "member_no")
    with pytest.raises(InputError) as exc:
        load_tables(
            extra_tables=sources,
            db_path=db_path,
            engine=engine,
            overrides=overrides,
            force_reload=True,
        )

    assert all(raw not in str(exc.value) for raw in parents)
    assert _fetch_rows(db_path, engine, query) == raw_rows
    assert inspect_db_catalog(db_path, engine=engine) == before


def test_text_key_mask_is_skipped_and_hash_is_recommended(tmp_path: Path, key_file: Path) -> None:
    parents = ("key-alpha", "key-beta", "key-gamma")
    sources = _members_and_entries(parents, (parents[0], *parents))
    db_path = tmp_path / "text-mask.sqlite"
    overrides = SchemaOverrideSpec(
        columns=[
            ColumnOverride(table=table, source_column="member_no", masking=MaskingPolicy.MASK)
            for table in ("members", "entries")
        ]
    )

    bundle, result = load_tables(extra_tables=sources, db_path=db_path, overrides=overrides)

    assert result.status == "succeeded"
    assert not key_file.exists()
    assert _fetch_rows(
        db_path,
        "sqlite",
        "SELECT member_no FROM entries JOIN members USING (member_no) ORDER BY entry_id",
    ) == [(parents[0],), *((value,) for value in parents)]
    assert all(outcome.masked_columns == [] for outcome in result.tables)
    for warnings in (bundle.warnings, result.warnings):
        for table in ("members", "entries"):
            matching = [
                warning
                for warning in warnings
                if table in warning and "member_no" in warning and "가리기" in warning
            ]
            assert len(matching) == 1
            assert "해시" in matching[0] or "hash" in matching[0].lower()
            assert all(value not in matching[0] for value in parents)
