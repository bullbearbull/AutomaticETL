"""Reporting for requested value protection on ETL key columns."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Sequence
from contextlib import closing
from pathlib import Path

import duckdb
import pytest

from autoetl.contracts import ColumnOverride, MaskingPolicy, SchemaOverrideSpec
from autoetl.core.db_loader import inspect_db_catalog, load_tables
from autoetl.core.errors import InputError
from autoetl.core.load_planner import build_multi_table_load_plan
from autoetl.core.multi_analyze import analyze_tables
from autoetl.core.multi_context import NamedTableInput


def _numeric_members() -> tuple[NamedTableInput, SchemaOverrideSpec]:
    return (
        NamedTableInput(
            name="members",
            headers=("member_no",),
            rows=(("900001",), ("900002",), ("900003",)),
        ),
        SchemaOverrideSpec(
            columns=[
                ColumnOverride(
                    table="members",
                    source_column="member_no",
                    masking=MaskingPolicy.HASH,
                )
            ]
        ),
    )


def _assert_key_warning(warnings: Sequence[str], table: str, column: str) -> None:
    (warning,) = [
        entry
        for entry in warnings
        if table in entry and column in entry and "키" in entry and "가리기" in entry
    ]
    assert "hash 정책을 지정" in warning


def _fetch_rows(db_path: Path, engine: str, query: str) -> list[tuple[object, ...]]:
    if engine == "sqlite":
        with closing(sqlite3.connect(db_path)) as db:
            return db.execute(query).fetchall()
    with duckdb.connect(str(db_path), read_only=True) as db:
        return db.execute(query).fetchall()


def _hash(value: str) -> str:
    import hmac

    return "h_" + hmac.digest(bytes(32), value.encode("utf-8"), hashlib.sha256).hex()[:24]


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
def test_numeric_primary_key_is_stored_and_reported_as_hashed(tmp_path: Path, engine: str) -> None:
    source, overrides = _numeric_members()
    db_path = tmp_path / f"members.{engine}"

    bundle, result = load_tables(
        extra_tables=[source], db_path=db_path, engine=engine, overrides=overrides
    )

    assert result.status == "succeeded"
    values = _fetch_rows(db_path, engine, "SELECT member_no FROM members ORDER BY member_no")
    assert values == [(value,) for value in sorted(_hash(raw) for (raw,) in source.rows)]

    catalog = inspect_db_catalog(db_path, engine=engine)
    (column,) = catalog["columns"]
    assert column["is_primary_key"] is True
    assert column["masking_policy"] == "hash"
    assert column["db_type"] == "text"
    assert result.tables[0].masked_columns == ["member_no"]
    assert bundle.load_plan.table_plans[0].column_masking == {"member_no": MaskingPolicy.HASH}
    assert not any("키 열 가리기 미적용" in w for w in [*bundle.warnings, *result.warnings])
    for (raw,) in source.rows:
        assert all(raw not in warning for warning in [*bundle.warnings, *result.warnings])


def test_analysis_reports_skipped_key_mask_without_mutating_relation_notes() -> None:
    source, overrides = _numeric_members()
    overrides = overrides.model_copy(
        update={
            "columns": [overrides.columns[0].model_copy(update={"masking": MaskingPolicy.MASK})]
        }
    )

    bundle = analyze_tables(extra_tables=[source], overrides=overrides)

    _assert_key_warning(bundle.warnings, "members", "member_no")
    assert bundle.load_plan.table_plans[0].column_masking == {}
    for (raw,) in source.rows:
        assert all(raw not in warning for warning in bundle.warnings)

    notes = list(bundle.relations.notes)
    assert not any("키 열 가리기 미적용" in note for note in notes)
    plan = build_multi_table_load_plan(
        bundle.tables,
        bundle.relations,
        purpose=bundle.purpose,
        decompose_strings=True,
        mctx=None,
        overrides=overrides,
    )
    _assert_key_warning(plan.warnings, "members", "member_no")
    assert bundle.relations.notes == notes


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
@pytest.mark.parametrize("text_keys", [False, True], ids=["numeric-keys", "text-keys"])
def test_linked_keys_report_effective_policy_and_keep_matching_values(
    tmp_path: Path, engine: str, text_keys: bool
) -> None:
    keys = ("key-alpha", "key-beta", "key-gamma") if text_keys else ("900001", "900002", "900003")
    members = NamedTableInput("members", ("member_no",), tuple((key,) for key in keys))
    entries = NamedTableInput(
        "entries",
        ("entry_id", "member_no", "memo"),
        (
            ("101", keys[0], "alpha@example.test"),
            ("102", keys[0], "alpha@example.test"),
            ("103", keys[1], "beta@example.test"),
            ("104", keys[2], "beta@example.test"),
        ),
    )
    overrides = SchemaOverrideSpec(
        columns=[
            ColumnOverride(table="members", source_column="member_no", masking=MaskingPolicy.HASH),
            ColumnOverride(table="entries", source_column="member_no", masking=MaskingPolicy.HASH),
            ColumnOverride(table="entries", source_column="memo", masking=MaskingPolicy.MASK),
        ]
    )
    db_path = tmp_path / f"linked.{engine}"
    bundle, result = load_tables(
        extra_tables=[members, entries],
        db_path=db_path,
        engine=engine,
        overrides=overrides,
        decompose_strings=False,
    )

    assert result.status == "succeeded"
    assert result.total_rows_loaded == 7
    stored = [_hash(key) for key in keys]
    assert _fetch_rows(db_path, engine, "SELECT member_no FROM members ORDER BY member_no") == [
        (value,) for value in sorted(stored, key=str)
    ]
    assert _fetch_rows(
        db_path,
        engine,
        "SELECT entries.member_no, memo FROM entries JOIN members USING (member_no) "
        "ORDER BY entry_id",
    ) == [
        (stored[0], "al***@example.test"),
        (stored[0], "al***@example.test"),
        (stored[1], "be***@example.test"),
        (stored[2], "be***@example.test"),
    ]

    registry = {
        (c["target_table"], c["target_column"]): c
        for c in inspect_db_catalog(db_path, engine=engine)["columns"]
    }
    parent = registry["members", "member_no"]
    child = registry["entries", "member_no"]
    assert parent["is_primary_key"] is True
    assert child["foreign_key_ref"] == "members(member_no)"
    assert parent["masking_policy"] == child["masking_policy"] == "hash"
    assert registry["entries", "memo"]["masking_policy"] == "mask"

    for warnings in (bundle.warnings, result.warnings):
        assert not any("키 열 가리기 미적용" in warning for warning in warnings)
        assert all(key not in warning for key in keys for warning in warnings)


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
def test_auto_masking_stores_a_non_text_key_as_codes(tmp_path: Path, engine: str) -> None:
    keys = ("7100001", "7100002", "7100003")
    source = NamedTableInput("accounts", ("bank_account",), tuple((key,) for key in keys))
    db_path = tmp_path / f"accounts.{engine}"
    bundle, result = load_tables(
        extra_tables=[source], db_path=db_path, engine=engine, auto_mask_pii=True
    )

    assert result.status == "succeeded"
    assert _fetch_rows(
        db_path, engine, "SELECT bank_account FROM accounts ORDER BY bank_account"
    ) == [(value,) for value in sorted(_hash(key) for key in keys)]
    (column,) = inspect_db_catalog(db_path, engine=engine)["columns"]
    assert (column["is_primary_key"], column["pii_level"], column["masking_policy"]) == (
        True,
        "L2",
        "hash",
    )
    assert result.tables[0].masked_columns == ["bank_account"]
    (strategy,) = bundle.load_plan.table_plans
    assert strategy.column_masking == {"bank_account": MaskingPolicy.HASH}
    for warnings in (bundle.warnings, result.warnings):
        assert not any("키 열 가리기 미적용" in warning for warning in warnings)
        assert all(key not in warning for key in keys for warning in warnings)


_CLIENTS = NamedTableInput(
    "clients",
    ("email", "phone", "city_code"),
    (
        ("alpha@example.test", "010-0000-1001", "KR-1"),
        ("beta@example.test", "010-0000-1002", "KR-2"),
        ("gamma@example.test", "010-0000-1003", "KR-1"),
    ),
)
_VISITS = NamedTableInput(
    "visits",
    ("visit_no", "email", "phone"),
    (
        ("501", "alpha@example.test", "010-0000-1001"),
        ("502", "alpha@example.test", "010-0000-1001"),
        ("503", "beta@example.test", "010-0000-1002"),
        ("504", "gamma@example.test", "010-0000-1003"),
    ),
)


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
def test_auto_masking_hashes_linked_text_keys_and_masks_the_rest(
    tmp_path: Path, engine: str
) -> None:
    db_path = tmp_path / f"clients.{engine}"
    bundle, result = load_tables(
        extra_tables=[_CLIENTS, _VISITS], db_path=db_path, engine=engine, auto_mask_pii=True
    )

    assert result.status == "succeeded"
    registry = {
        (c["target_table"], c["target_column"]): c
        for c in inspect_db_catalog(db_path, engine=engine)["columns"]
    }
    assert registry["clients", "email"]["is_primary_key"] is True
    assert registry["visits", "email"]["foreign_key_ref"] == "clients(email)"
    assert {key: c["masking_policy"] for key, c in registry.items()} == {
        ("clients", "email"): "hash",
        ("clients", "phone"): "mask",
        ("clients", "city_code"): "none",
        ("visits", "visit_no"): "none",
        ("visits", "email"): "hash",
        ("visits", "phone"): "mask",
    }
    assert {t.target_table: t.masked_columns for t in result.tables} == {
        "clients": ["email", "phone"],
        "visits": ["email", "phone"],
    }
    assert _fetch_rows(
        db_path,
        engine,
        "SELECT visits.email, visits.phone FROM visits JOIN clients USING (email) "
        "ORDER BY visit_no",
    ) == [
        (_hash("alpha@example.test"), "010-****-1001"),
        (_hash("alpha@example.test"), "010-****-1001"),
        (_hash("beta@example.test"), "010-****-1002"),
        (_hash("gamma@example.test"), "010-****-1003"),
    ]
    for warnings in (bundle.warnings, result.warnings):
        assert not any("키 열 가리기 미적용" in warning for warning in warnings)


@pytest.mark.parametrize("policy", [MaskingPolicy.NONE, MaskingPolicy.MASK])
def test_auto_masking_replaces_a_policy_that_would_leave_a_key_unprotected(
    tmp_path: Path, policy: MaskingPolicy
) -> None:
    db_path = tmp_path / "clients.sqlite"
    _, result = load_tables(
        extra_tables=[_CLIENTS],
        db_path=db_path,
        overrides=SchemaOverrideSpec(
            columns=[ColumnOverride(table="clients", source_column="email", masking=policy)]
        ),
        auto_mask_pii=True,
    )

    assert result.tables[0].masked_columns == ["email", "phone"]
    assert _fetch_rows(db_path, "sqlite", "SELECT email FROM clients ORDER BY phone") == [
        (_hash(row[0]),) for row in _CLIENTS.rows
    ]


def test_auto_masking_keeps_the_policy_chosen_for_other_columns(tmp_path: Path) -> None:
    db_path = tmp_path / "clients.sqlite"
    load_tables(
        extra_tables=[_CLIENTS],
        db_path=db_path,
        overrides=SchemaOverrideSpec(
            columns=[
                ColumnOverride(table="clients", source_column="phone", masking=MaskingPolicy.HASH),
                ColumnOverride(
                    table="clients", source_column="city_code", masking=MaskingPolicy.MASK
                ),
            ]
        ),
        auto_mask_pii=True,
    )

    assert _fetch_rows(
        db_path, "sqlite", "SELECT email, phone, city_code FROM clients ORDER BY rowid LIMIT 1"
    ) == [(_hash("alpha@example.test"), _hash("010-0000-1001"), "K**1")]


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
def test_auto_masking_refuses_to_mix_codes_with_keys_stored_unmasked(
    tmp_path: Path, engine: str
) -> None:
    db_path = tmp_path / f"clients.{engine}"
    load_tables(extra_tables=[_CLIENTS], db_path=db_path, engine=engine)
    before = db_path.read_bytes()

    with pytest.raises(InputError, match=r"clients\.email.*새 DB에 다시 적재"):
        load_tables(
            extra_tables=[_CLIENTS],
            db_path=db_path,
            engine=engine,
            force_reload=True,
            auto_mask_pii=True,
        )

    assert db_path.read_bytes() == before


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
def test_hashed_key_policy_also_protects_quarantine_payload(tmp_path: Path, engine: str) -> None:
    source = NamedTableInput(
        "members",
        ("member_no", "sample_code"),
        (("900001", "A1"), ("900002", "B2"), ("900003", "A1")),
    )
    overrides = SchemaOverrideSpec(
        columns=[
            ColumnOverride(table="members", source_column="member_no", masking=MaskingPolicy.HASH),
            ColumnOverride(table="members", source_column="sample_code", unique=True),
        ]
    )
    db_path = tmp_path / f"quarantine.{engine}"
    _, result = load_tables(
        extra_tables=[source], db_path=db_path, engine=engine, overrides=overrides
    )

    assert (result.total_rows_loaded, result.total_rows_quarantined) == (2, 1)
    (rejected,) = inspect_db_catalog(db_path, engine=engine)["quarantine"]
    assert json.loads(rejected["raw_row_json"])["member_no"] == _hash("900003")
    assert not any("키 열 가리기 미적용" in warning for warning in result.warnings)


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
def test_date_key_reports_effective_hash_on_both_engines(tmp_path: Path, engine: str) -> None:
    values = ("2031-03-01", "2031-03-02", "2031-03-03")
    source = NamedTableInput("dated", ("dated_id",), tuple((value,) for value in values))
    overrides = SchemaOverrideSpec(
        columns=[
            ColumnOverride(table="dated", source_column="dated_id", masking=MaskingPolicy.HASH)
        ]
    )
    db_path = tmp_path / f"dated.{engine}"
    bundle, result = load_tables(
        extra_tables=[source], db_path=db_path, engine=engine, overrides=overrides
    )

    assert result.status == "succeeded"
    (column,) = inspect_db_catalog(db_path, engine=engine)["columns"]
    assert column["is_primary_key"] is True
    rows = _fetch_rows(db_path, engine, "SELECT dated_id FROM dated ORDER BY dated_id")
    assert column["masking_policy"] == "hash"
    assert rows == [(value,) for value in sorted(_hash(value) for value in values)]
    assert not any("키 열 가리기 미적용" in w for w in [*bundle.warnings, *result.warnings])


def test_analysis_plans_date_key_hash_without_needing_a_target_engine() -> None:
    values = ("2031-03-01", "2031-03-02", "2031-03-03")
    source = NamedTableInput("dated", ("dated_id",), tuple((value,) for value in values))
    overrides = SchemaOverrideSpec(
        columns=[
            ColumnOverride(table="dated", source_column="dated_id", masking=MaskingPolicy.HASH)
        ]
    )

    bundle = analyze_tables(extra_tables=[source], overrides=overrides)

    assert not any("키 열 가리기 미적용" in warning for warning in bundle.warnings)
    (strategy,) = bundle.load_plan.table_plans
    assert strategy.column_masking == {"dated_id": MaskingPolicy.HASH}
    assert strategy.column_mappings[0].type_cast == "text"
    assert all(value not in warning for value in values for warning in bundle.warnings)
