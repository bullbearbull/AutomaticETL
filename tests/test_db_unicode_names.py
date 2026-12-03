"""원본(유니코드 보존) 기본 이름: 한글 표·열 이름의 적재·DDL·ERD·마스킹 회귀 테스트."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from autoetl.contracts import ColumnOverride, MaskingPolicy, SchemaOverrideSpec, validate_name
from autoetl.core.db_loader import _DbAdapter, _index_name, inspect_db_catalog, load_tables
from autoetl.core.ddl.postgres import MAX_IDENTIFIER_BYTES
from autoetl.core.multi_analyze import analyze_tables
from autoetl.core.multi_context import NamedTableInput, sanitize_table_names

_KOREAN_CSV = (
    "고객번호,고객명,이메일\n1001,홍길동,hong@example.test\n1002,김철수,kim@example.test\n"
)


def _write_korean_csv(tmp_path: Path) -> Path:
    path = tmp_path / "고객목록.csv"
    path.write_text(_KOREAN_CSV, encoding="utf-8")
    return path


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
def test_korean_table_and_column_names_round_trip(tmp_path: Path, engine: str) -> None:
    source = _write_korean_csv(tmp_path)
    database = tmp_path / f"고객.{engine}"
    _bundle, result = load_tables([source], db_path=database, engine=engine)

    assert result.status == "succeeded"
    assert result.total_rows_loaded == 2

    catalog = inspect_db_catalog(database, engine=engine)
    assert "고객목록" in {table["table"] for table in catalog["business_tables"]}
    target_columns = {
        c["target_column"] for c in catalog["columns"] if c["target_table"] == "고객목록"
    }
    assert {"고객번호", "고객명", "이메일"} <= target_columns

    adapter = _DbAdapter(database, engine, read_only=True)
    try:
        rows = adapter.fetchall('SELECT "고객번호", "고객명" FROM "고객목록" ORDER BY "고객번호"')
    finally:
        adapter.close()
    assert rows == [(1001, "홍길동"), (1002, "김철수")]


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
def test_reloading_same_korean_file_skips_duplicate(tmp_path: Path, engine: str) -> None:
    source = _write_korean_csv(tmp_path)
    database = tmp_path / f"reload.{engine}"

    _b1, first = load_tables([source], db_path=database, engine=engine)
    assert first.status == "succeeded"
    assert first.total_rows_loaded == 2

    _b2, second = load_tables([source], db_path=database, engine=engine)
    assert second.status == "skipped_duplicate"
    assert second.total_rows_loaded == 0
    assert all(t.skipped_duplicate_file for t in second.tables)

    adapter = _DbAdapter(database, engine, read_only=True)
    try:
        count = adapter.fetchone('SELECT COUNT(*) FROM "고객목록"')
    finally:
        adapter.close()
    assert count is not None
    assert count[0] == 2


def test_korean_table_and_column_names_appear_in_erd_and_ddl(tmp_path: Path) -> None:
    source = _write_korean_csv(tmp_path)
    bundle = analyze_tables([source], out_dir=tmp_path / "out")
    plan = bundle.load_plan

    assert "고객목록" in plan.erd_mermaid
    assert "고객번호" in plan.erd_mermaid
    assert '"고객목록"' in plan.ddl_sql
    assert '"고객번호"' in plan.ddl_sql
    erd_file = (tmp_path / "out" / "erd.mmd").read_text(encoding="utf-8")
    assert "고객목록" in erd_file
    assert "고객번호" in erd_file


def test_override_target_keeps_user_unicode_column_name(tmp_path: Path) -> None:
    source = NamedTableInput(
        name="회원목록",
        headers=("회원번호", "이름"),
        rows=(("1", "가온"), ("2", "나래")),
    )
    overrides = SchemaOverrideSpec(
        columns=[ColumnOverride(table="회원목록", source_column="이름", target_column="표시_이름")]
    )
    bundle = analyze_tables(extra_tables=[source], overrides=overrides)
    targets = {m.target_column for tp in bundle.load_plan.table_plans for m in tp.column_mappings}
    assert "표시_이름" in targets
    assert '"회원목록"' in bundle.load_plan.ddl_sql
    assert '"표시_이름"' in bundle.load_plan.ddl_sql


def test_overlong_korean_names_are_truncated_to_63_bytes(tmp_path: Path) -> None:
    long_name = "가" * 30  # 90바이트
    long_column = "나" * 30
    source = NamedTableInput(
        name=long_name,
        headers=(long_column, "값"),
        rows=(("1", "가"), ("2", "나"), ("3", "다")),
    )
    bundle = analyze_tables(extra_tables=[source])
    for tp in bundle.load_plan.table_plans:
        assert len(tp.target_table.encode("utf-8")) <= MAX_IDENTIFIER_BYTES
        for mapping in tp.column_mappings:
            assert len(mapping.target_column.encode("utf-8")) <= MAX_IDENTIFIER_BYTES
            assert validate_name(mapping.target_column) == mapping.target_column


def test_colliding_and_digit_starting_names_are_unique_and_valid() -> None:
    names = sanitize_table_names(["123 매출", "123_매출", "지점목록", "지점목록"])
    assert names[0] == "t_123_매출"
    assert names[1] == "t_123_매출_2"
    assert names[2] == "지점목록"
    assert names[3] == "지점목록_2"
    for name in names:
        assert validate_name(name) == name

    source = NamedTableInput(
        name="123 매출",
        headers=("123", "값", "값"),
        rows=(("1", "가", "나"), ("2", "다", "라")),
    )
    bundle = analyze_tables(extra_tables=[source])
    targets = [
        mapping.target_column
        for tp in bundle.load_plan.table_plans
        for mapping in tp.column_mappings
    ]
    assert len(targets) == len(set(targets))
    for target in targets:
        assert validate_name(target) == target


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
def test_masking_and_hashing_apply_to_korean_columns(tmp_path: Path, engine: str) -> None:
    source = NamedTableInput(
        name="회원목록",
        headers=("회원번호", "이메일", "이름"),
        rows=(("1", "a@example.test", "가온"), ("2", "b@example.test", "나래")),
    )
    overrides = SchemaOverrideSpec(
        columns=[
            ColumnOverride(table="회원목록", source_column="이메일", masking=MaskingPolicy.HASH),
            ColumnOverride(table="회원목록", source_column="이름", masking=MaskingPolicy.MASK),
        ]
    )
    database = tmp_path / f"masked.{engine}"
    _bundle, result = load_tables(
        extra_tables=[source],
        db_path=database,
        engine=engine,
        overrides=overrides,
        auto_mask_pii=True,
    )
    assert result.status == "succeeded"
    assert set(result.tables[0].masked_columns) >= {"이메일", "이름"}

    catalog = inspect_db_catalog(database, engine=engine)
    policies = {
        c["target_column"]: c["masking_policy"]
        for c in catalog["columns"]
        if c["target_table"] == "회원목록"
    }
    assert policies["이메일"] == "hash"
    assert policies["이름"] == "mask"

    adapter = _DbAdapter(database, engine, read_only=True)
    try:
        rows = adapter.fetchall('SELECT "이메일", "이름" FROM "회원목록" ORDER BY "회원번호"')
    finally:
        adapter.close()
    assert len(rows) == 2
    assert all(value.startswith("h_") and len(value) == 26 for value, _ in rows)
    assert all(name.endswith("*") for _, name in rows)


def test_old_contract_with_overlong_ascii_name_raises_clear_error() -> None:
    long_target = "customer_registration_and_billing_identifier_with_extra_words_" + "x" * 40
    assert len(long_target.encode("utf-8")) > 63
    with pytest.raises(ValidationError) as excinfo:
        SchemaOverrideSpec.model_validate(
            {
                "columns": [
                    {
                        "table": "customers",
                        "source_column": "customer_id",
                        "target_column": long_target,
                    }
                ]
            }
        )
    assert "63" in str(excinfo.value)


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
def test_case_only_override_collision_loads_with_original_casing(
    tmp_path: Path, engine: str
) -> None:
    source = NamedTableInput(
        name="members",
        headers=("first_name", "second_name"),
        rows=(("1", "2"),),
    )
    overrides = SchemaOverrideSpec(
        columns=[
            ColumnOverride(table="members", source_column="first_name", target_column="Email"),
            ColumnOverride(table="members", source_column="second_name", target_column="email"),
        ]
    )

    database = tmp_path / f"case-collision.{engine}"
    bundle, result = load_tables(
        extra_tables=[source], db_path=database, engine=engine, overrides=overrides
    )
    assert result.status == "succeeded"
    mapping = bundle.load_plan.table_plans[0].column_mappings
    assert {item.target_column for item in mapping} >= {"Email", "email_2"}

    adapter = _DbAdapter(database, engine, read_only=True)
    try:
        assert adapter.fetchall('SELECT "Email", "email_2" FROM "members"') == [(1, 2)]
    finally:
        adapter.close()


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
def test_non_ascii_case_pairs_are_not_collapsed(tmp_path: Path, engine: str) -> None:
    """`Å`와 `å`는 SQLite·DuckDB에서 서로 다른 이름이므로 `_2`를 붙이지 않는다."""
    source = NamedTableInput(
        name="members",
        headers=("first_name", "second_name"),
        rows=(("1", "2"),),
    )
    overrides = SchemaOverrideSpec(
        columns=[
            ColumnOverride(table="members", source_column="first_name", target_column="Å"),
            ColumnOverride(table="members", source_column="second_name", target_column="å"),
        ]
    )
    database = tmp_path / f"non-ascii-case.{engine}"
    bundle, result = load_tables(
        extra_tables=[source], db_path=database, engine=engine, overrides=overrides
    )
    assert result.status == "succeeded"
    targets = {item.target_column for item in bundle.load_plan.table_plans[0].column_mappings}
    assert {"Å", "å"} <= targets

    adapter = _DbAdapter(database, engine, read_only=True)
    try:
        assert adapter.fetchall('SELECT "Å", "å" FROM "members"') == [(1, 2)]
    finally:
        adapter.close()


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
def test_override_names_are_not_collapsed_by_casefold(tmp_path: Path, engine: str) -> None:
    """`ß`와 `ss`처럼 casefold가 같은 이름도 서로 다른 식별자로 적재한다."""
    source = NamedTableInput(
        name="members",
        headers=("first_name", "second_name"),
        rows=(("1", "2"),),
    )
    overrides = SchemaOverrideSpec(
        columns=[
            ColumnOverride(table="members", source_column="first_name", target_column="ß"),
            ColumnOverride(table="members", source_column="second_name", target_column="ss"),
        ]
    )
    database = tmp_path / f"unicode-case.{engine}"
    bundle, result = load_tables(
        extra_tables=[source], db_path=database, engine=engine, overrides=overrides
    )
    assert result.status == "succeeded"
    targets = {item.target_column for item in bundle.load_plan.table_plans[0].column_mappings}
    assert {"ß", "ss"} <= targets

    adapter = _DbAdapter(database, engine, read_only=True)
    try:
        assert adapter.fetchall('SELECT "ß", "ss" FROM "members"') == [(1, 2)]
    finally:
        adapter.close()


def test_index_names_fit_postgres_byte_limit_and_stay_distinct() -> None:
    table = "가" * 20  # 60바이트
    first = _index_name("uq", table, ["고객번호"], 0)
    second = _index_name("uq", table, ["이메일"], 0)
    assert first != second
    for name in (first, second):
        assert len(name.encode("utf-8")) <= MAX_IDENTIFIER_BYTES
        assert name.encode("utf-8").decode("utf-8") == name

    # 앞부분이 같고 마지막 글자만 다른 긴 이름도 해시 접미사로 구분한다.
    long_prefix = "a" * 70
    left = _index_name("idx", "members", [f"{long_prefix}1"], 0)
    right = _index_name("idx", "members", [f"{long_prefix}2"], 0)
    assert left != right
    assert len(left.encode("utf-8")) <= MAX_IDENTIFIER_BYTES
    assert len(right.encode("utf-8")) <= MAX_IDENTIFIER_BYTES
    # 63바이트 이하 이름은 그대로 둔다.
    assert _index_name("idx", "members", ["email"], 0) == "idx_members_email_0"
