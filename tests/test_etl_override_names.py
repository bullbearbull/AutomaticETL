"""Test that masking overrides are resolved against the input names or reported."""

from pathlib import Path

import pytest

from autoetl.contracts import ColumnOverride, MaskingPolicy, SchemaOverrideSpec
from autoetl.core.db_loader import _DbAdapter, inspect_db_catalog, load_tables
from autoetl.core.errors import InputError
from autoetl.core.multi_analyze import analyze_tables
from autoetl.core.multi_context import NamedTableInput

_MEMBERS = NamedTableInput(
    "My Members",
    ("Member No", "Mail Address"),
    (
        ("123457", "quartz@example.test"),
        ("123458", "jasper@example.test"),
        ("123459", "basalt@example.test"),
        ("123460", "quartz@example.test"),
    ),
)


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
@pytest.mark.parametrize(
    ("table", "column"),
    [("My Members", "Mail Address"), ("my_members", "mail_address")],
    ids=["original", "normalized"],
)
def test_override_accepts_original_and_normalized_identifiers(
    tmp_path: Path, engine: str, table: str, column: str
) -> None:
    overrides = SchemaOverrideSpec(
        columns=[ColumnOverride(table=table, source_column=column, masking=MaskingPolicy.HASH)]
    )
    bundle = analyze_tables(extra_tables=[_MEMBERS], overrides=overrides)
    assert bundle.load_plan.table_plans[0].column_masking["Mail Address"] is MaskingPolicy.HASH

    database = tmp_path / f"members.{engine}"
    _, result = load_tables(
        extra_tables=[_MEMBERS],
        db_path=database,
        overrides=overrides,
        engine=engine,
        auto_mask_pii=True,
    )
    assert result.status == "succeeded"
    columns = inspect_db_catalog(database, engine=engine)["columns"]
    entry = next(c for c in columns if c["target_column"] == "mail_address")
    assert entry["masking_policy"] == "hash"
    adapter = _DbAdapter(database, engine, read_only=True)
    try:
        rows = adapter.fetchall("SELECT mail_address FROM my_members")
    finally:
        adapter.close()
    assert len(rows) == len(_MEMBERS.rows)
    assert all(value.startswith("h_") and len(value) == 26 for (value,) in rows)


def test_unresolved_non_masking_overrides_warn_in_analysis_and_load(tmp_path: Path) -> None:
    missing = [
        ("Absent Members", "Mail Address"),
        ("My Members", "Missing Mail"),
        ("my_members", "Missing Key"),
    ]
    overrides = SchemaOverrideSpec(
        columns=[
            ColumnOverride(table=missing[0][0], source_column=missing[0][1]),
            ColumnOverride(table=missing[1][0], source_column=missing[1][1]),
            ColumnOverride(table=missing[2][0], source_column=missing[2][1], unique=True),
        ]
    )
    analysis = analyze_tables(extra_tables=[_MEMBERS], overrides=overrides)
    loaded, result = load_tables(
        extra_tables=[_MEMBERS], db_path=tmp_path / "members.sqlite", overrides=overrides
    )
    for warnings in (analysis.warnings, loaded.warnings, result.warnings):
        for table, column in missing:
            found = [w for w in warnings if "오버라이드" in w and table in w and column in w]
            assert len(found) == 1
            assert "example.test" not in found[0]


def test_unresolved_masking_override_aborts_before_writing(tmp_path: Path) -> None:
    overrides = SchemaOverrideSpec(
        columns=[
            ColumnOverride(
                table="My Members", source_column="Missing Mail", masking=MaskingPolicy.HASH
            )
        ]
    )
    with pytest.raises(InputError, match="mask/hash"):
        analyze_tables(extra_tables=[_MEMBERS], overrides=overrides)

    database = tmp_path / "members.sqlite"
    with pytest.raises(InputError, match="mask/hash"):
        load_tables(extra_tables=[_MEMBERS], db_path=database, overrides=overrides)
    assert not database.exists()


def test_ambiguous_original_table_name_does_not_choose_a_table() -> None:
    overrides = SchemaOverrideSpec(
        columns=[ColumnOverride(table="My Members", source_column="Mail Address", unique=True)]
    )
    bundle = analyze_tables(extra_tables=[_MEMBERS, _MEMBERS], overrides=overrides)

    assert all(not plan.column_masking for plan in bundle.load_plan.table_plans)
    assert sum("오버라이드" in w and "My Members" in w for w in bundle.warnings) == 1


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
def test_masking_override_accepts_legacy_table_and_column_names(
    tmp_path: Path, engine: str
) -> None:
    """저장된 계약이 옛 ASCII 이름(table_1, email)을 써도 새 유니코드 이름에 적용한다."""
    source = tmp_path / "고객목록.csv"
    source.write_text(
        "고객번호,고객 Email\n1001,a@example.test\n1002,b@example.test\n",
        encoding="utf-8",
    )
    overrides = SchemaOverrideSpec(
        columns=[ColumnOverride(table="table_1", source_column="email", masking=MaskingPolicy.HASH)]
    )

    bundle = analyze_tables([source], overrides=overrides)
    plan = bundle.load_plan.table_plans[0]
    assert plan.target_table == "고객목록"
    assert plan.column_masking["고객 Email"] is MaskingPolicy.HASH

    database = tmp_path / f"legacy.{engine}"
    _, result = load_tables(
        [source],
        db_path=database,
        engine=engine,
        overrides=overrides,
    )
    assert result.status == "succeeded"
    catalog = inspect_db_catalog(database, engine=engine)
    entry = next(c for c in catalog["columns"] if c["target_column"] == "고객_email")
    assert entry["masking_policy"] == "hash"

    adapter = _DbAdapter(database, engine, read_only=True)
    try:
        rows = adapter.fetchall('SELECT "고객_email" FROM "고객목록"')
    finally:
        adapter.close()
    assert len(rows) == 2
    assert all(value.startswith("h_") and len(value) == 26 for (value,) in rows)


def _sheet_table(display_suffix: str) -> NamedTableInput:
    from autoetl.contracts import TableSourceKind

    return NamedTableInput(
        f"sheet.xlsx::Mail Sheet_{display_suffix}",
        _MEMBERS.headers,
        _MEMBERS.rows,
        source_path="sheet.xlsx",
        sheet_name="Mail Sheet",
        source_kind=TableSourceKind.XLSX_SHEET,
    )


def test_override_accepts_original_xlsx_sheet_name_after_display_suffix() -> None:
    override = ColumnOverride(
        table="Mail Sheet", source_column="Mail Address", masking=MaskingPolicy.HASH
    )
    bundle = analyze_tables(
        extra_tables=[_sheet_table("1")], overrides=SchemaOverrideSpec(columns=[override])
    )

    assert bundle.load_plan.table_plans[0].column_masking == {"Mail Address": MaskingPolicy.HASH}
    assert not any("오버라이드" in w for w in bundle.warnings)


def test_ambiguous_masking_override_for_xlsx_sheet_aborts() -> None:
    override = ColumnOverride(
        table="Mail Sheet", source_column="Mail Address", masking=MaskingPolicy.HASH
    )
    tables = [_sheet_table("1"), _sheet_table("2")]
    overrides = SchemaOverrideSpec(columns=[override])
    with pytest.raises(InputError, match="하나로 정해지지"):
        analyze_tables(extra_tables=tables, overrides=overrides)
