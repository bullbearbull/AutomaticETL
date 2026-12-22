"""A database that a test loads several files into, one after another."""

from __future__ import annotations

import importlib
import os
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from autoetl.contracts import ColumnOverride, DbLoadResult, SchemaOverrideSpec
from autoetl.core.db_loader import _DbAdapter, load_tables

ENGINES = ["sqlite", "duckdb", "postgres"]
ORDERS_HEADER = "주문번호,회원번호,주문일,금액"
_DSN_ENV = "AUTOETL_TEST_POSTGRES_DSN"


@dataclass(frozen=True)
class AppendDb:
    engine: str
    target: str
    folder: Path

    def write(
        self, rows: Sequence[str], *, header: str = ORDERS_HEADER, name: str = "주문"
    ) -> Path:
        path = self.folder / uuid4().hex / f"{name}.csv"
        path.parent.mkdir()
        path.write_text("\n".join([header, *rows]) + "\n", encoding="utf-8")
        return path

    def load(
        self, *paths: Path, overrides: SchemaOverrideSpec | None = None, **options: Any
    ) -> DbLoadResult:
        _, result = load_tables(
            paths, db_path=self.target, engine=self.engine, overrides=overrides, **options
        )
        return result

    def run(self, *statements: str) -> None:
        adapter = _DbAdapter(self.target, self.engine)
        try:
            adapter.begin()
            for statement in statements:
                adapter.execute(statement)
            adapter.commit()
        finally:
            adapter.close()

    def rows(self, sql: str) -> list[tuple[Any, ...]]:
        adapter = _DbAdapter(self.target, self.engine, read_only=True)
        try:
            return adapter.fetchall(sql)
        finally:
            adapter.close()

    def count(self, table: str) -> int:
        ((count,),) = self.rows(f'SELECT COUNT(*) FROM "{table}"')
        return int(count)

    def columns(self, table: str) -> list[str]:
        adapter = _DbAdapter(self.target, self.engine, read_only=True)
        try:
            return adapter.existing_columns(table)
        finally:
            adapter.close()

    def required_columns(self, table: str) -> list[str]:
        adapter = _DbAdapter(self.target, self.engine, read_only=True)
        try:
            return adapter.required_columns(table)
        finally:
            adapter.close()


def choose(table: str, column: str, **chosen: Any) -> SchemaOverrideSpec:
    """What a user sets for one column."""
    return SchemaOverrideSpec(columns=[ColumnOverride(table=table, source_column=column, **chosen)])


def saved(result: DbLoadResult) -> dict[str, tuple[int, int]]:
    """How many rows of each table were saved and set aside."""
    return {o.target_table: (o.rows_loaded, o.rows_quarantined) for o in result.tables}


@contextmanager
def open_append_db(engine: str, folder: Path) -> Iterator[AppendDb]:
    """Give an empty database; PostgreSQL is skipped unless a test server is configured."""
    if engine != "postgres":
        yield AppendDb(engine, str(folder / f"shop.{engine}"), folder)
        return
    dsn = os.environ.get(_DSN_ENV)
    try:
        psycopg = importlib.import_module("psycopg")
    except ImportError:
        psycopg = None
    if not dsn or psycopg is None:
        pytest.skip(f"{_DSN_ENV} is not set or psycopg is not installed")
    schema = f"autoetl_test_{uuid4().hex[:12]}"
    with psycopg.connect(dsn) as admin:
        admin.execute(f'CREATE SCHEMA "{schema}"')
    try:
        options = f"-c search_path={schema}"
        yield AppendDb(engine, str(psycopg.conninfo.make_conninfo(dsn, options=options)), folder)
    finally:
        with psycopg.connect(dsn) as admin:
            admin.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
