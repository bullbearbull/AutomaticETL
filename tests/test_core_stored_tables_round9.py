"""이미 있는 표를 읽을 때의 경계 경우."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from autoetl.core.db_loader import _DbAdapter
from autoetl.core.stored_tables import parse_column_type, read_stored_tables
from tests._append_db import open_append_db


@pytest.mark.parametrize(
    "label",
    [
        "varchar(abc)",
        "varchar(-5)",
        "varchar(0)",
        "varchar(1,2)",
        "varchar()",
        "varchar(20",
        "decimal(10,x)",
        "decimal(0,2)",
        "decimal(1,2,3)",
    ],
)
def test_broken_size_in_type_name_is_unknown_not_a_crash(label: str) -> None:
    # 다른 프로그램이 만든 SQLite 표의 형식 이름은 한도가 숫자가 아닐 수 있다.
    assert parse_column_type(label) is None


def test_sqlite_table_with_broken_type_size_can_be_read(tmp_path: Path) -> None:
    with open_append_db("sqlite", tmp_path) as db:
        db.run(
            'CREATE TABLE "값" ("번호" INTEGER PRIMARY KEY, "이름표" TEXT)',
            'CREATE TABLE "_etl_column_registry" ("target_table" TEXT, '
            '"target_column" TEXT, "data_role" TEXT, "db_type" TEXT)',
            "INSERT INTO \"_etl_column_registry\" VALUES ('값', '이름표', 'data', 'varchar(-5)')",
        )
        adapter = _DbAdapter(db.target, db.engine, read_only=True)
        try:
            found = read_stored_tables(adapter, ["값"])["값"]
        finally:
            adapter.close()

    assert found.types["이름표"] == "text"
    assert "이름표" not in found.column_types


class _RecordedPostgres:
    """서버 없이 PostgreSQL이 돌려주는 답만 흉내 낸다."""

    engine = "postgres"

    def fetchall(self, sql: str, params: Sequence[Any] = ()) -> list[tuple[Any, ...]]:
        if "information_schema.columns" in sql:
            return [
                ("번호", "integer", None, None, "NEVER"),
                ("이름", "character varying(10)", None, None, "NEVER"),
            ]
        if "pg_constraint" in sql:
            return [("p", "값_pkey", "번호", None, None)]
        return []

    def table_exists(self, table_name: str) -> bool:
        return table_name == "값"

    def required_columns(self, table_name: str) -> list[str]:
        return ["번호"]

    def sqlite_single_identity_pk(self, table_name: str, col_name: str) -> bool:
        raise AssertionError("only SQLite tables are asked for this")

    def index_signature(
        self, table_name: str, index_name: str
    ) -> tuple[tuple[str, ...], bool] | None:
        return None


def test_postgres_integer_key_without_a_record_may_be_numbered() -> None:
    # 기록이 없으면 적재기가 번호를 매겼는지 파일에서 왔는지 알 수 없다.
    found = read_stored_tables(_RecordedPostgres(), ["값"])["값"]

    assert found.numbered == frozenset()
    assert found.maybe_numbered == {"번호"}


def test_sqlite_column_named_autoincrement_is_not_a_numbering_key(tmp_path: Path) -> None:
    with open_append_db("sqlite", tmp_path) as db:
        db.run(
            'CREATE TABLE "주문" ("번호" INTEGER PRIMARY KEY NOT NULL, "autoincrement" TEXT)',
            'CREATE TABLE "_etl_column_registry" ("target_table" TEXT, '
            '"target_column" TEXT, "data_role" TEXT, "db_type" TEXT)',
            'INSERT INTO "_etl_column_registry" '
            "VALUES ('주문', '번호', 'primary_key', 'integer')",
        )
        adapter = _DbAdapter(db.target, db.engine, read_only=True)
        try:
            found = read_stored_tables(adapter, ["주문"])["주문"]
        finally:
            adapter.close()

    # 파일에서 온 키이므로 DB가 새 번호를 지어내면 안 된다.
    assert found.numbered_by_db == frozenset()
    assert "번호" in found.required
