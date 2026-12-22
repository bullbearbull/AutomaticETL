"""What an existing table enforces, read from the catalog of each database."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest

from autoetl.contracts import PhysicalType
from autoetl.core.db_loader import _DbAdapter
from autoetl.core.stored_tables import StoredTable, read_stored_tables
from tests._append_db import ENGINES, AppendDb, open_append_db


@pytest.fixture(params=ENGINES)
def db(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[AppendDb]:
    with open_append_db(request.param, tmp_path) as opened:
        yield opened


def _read(db: AppendDb, *names: str) -> dict[str, StoredTable]:
    adapter = _DbAdapter(db.target, db.engine, read_only=True)
    try:
        return read_stored_tables(adapter, names)
    finally:
        adapter.close()


def test_keys_links_and_limits_of_a_table_made_by_hand(db: AppendDb) -> None:
    computed = "STORED" if db.engine == "postgres" else "VIRTUAL"
    db.run(
        'CREATE TABLE "회원" ("전화번호" VARCHAR(20) PRIMARY KEY, "등급" VARCHAR(5))',
        'CREATE TABLE "가입" ("가입번호" INTEGER, "지점" VARCHAR(10), '
        '"전화번호" VARCHAR(20) REFERENCES "회원" ("전화번호"), "코드" VARCHAR(10) UNIQUE, '
        '"수량" INTEGER NOT NULL, "단가" INTEGER DEFAULT 0 NOT NULL, '
        f'"금액" INTEGER GENERATED ALWAYS AS ("수량" * 2) {computed}, '
        'PRIMARY KEY ("지점", "가입번호"))',
        'CREATE UNIQUE INDEX "지점마다하나" ON "가입" ("지점", "전화번호")',
        'CREATE INDEX "수량순" ON "가입" ("수량")',
        'CREATE TABLE "배송" ("번호" INTEGER PRIMARY KEY, "지점" VARCHAR(10), "가입번호" INTEGER, '
        'FOREIGN KEY ("지점", "가입번호") REFERENCES "가입" ("지점", "가입번호"))',
    )

    tables = _read(db, "가입", "배송", "없는표")

    assert list(tables) == ["가입", "배송"]
    joins = tables["가입"]
    assert list(joins.types) == ["가입번호", "지점", "전화번호", "코드", "수량", "단가", "금액"]
    assert joins.primary_key == ("지점", "가입번호")
    assert joins.required == {"지점", "가입번호", "수량"}
    assert joins.computed == {"금액"}
    assert joins.numbered == frozenset()
    assert set(joins.unique_sets) == {("코드",), ("지점", "전화번호")}
    assert joins.links == {"전화번호": ("회원", "전화번호")}
    # 여러 열을 묶은 연결은 열 하나씩 견줄 수 없어 DB가 판단하게 둔다.
    assert tables["배송"].links == {}


def test_names_match_the_way_the_database_compares_them(db: AppendDb) -> None:
    db.run('CREATE TABLE "items" ("Code" VARCHAR(10) PRIMARY KEY, "qty" INTEGER)')

    items = _read(db, "items")["items"]

    assert items.column("Code") == "Code"
    assert items.column("code") == (None if db.engine == "postgres" else "Code")
    assert items.column("price") is None


def test_hashed_keys_are_read_with_the_form_they_were_hashed_in(db: AppendDb) -> None:
    phones = [f"010-{2000 + i}-{5000 + i * 7}" for i in range(30)]
    db.load(
        db.write([f"{p},{'가나다'[i % 3]}" for i, p in enumerate(phones)], header="전화번호,등급"),
        auto_mask_pii=True,
    )

    assert _read(db, "주문")["주문"].key_hashes == {"전화번호": (PhysicalType.STRING, False)}


def test_sqlite_links_without_a_single_known_target(tmp_path: Path) -> None:
    with open_append_db("sqlite", tmp_path) as db:
        db.run(
            'CREATE TABLE "Parents" ("id" INTEGER PRIMARY KEY)',
            'CREATE TABLE "pairs" ("a" INTEGER, "b" INTEGER, PRIMARY KEY ("a", "b"))',
            # 대상 열을 적지 않으면 대상 표의 키를 가리킨다.
            'CREATE TABLE "children" ("parent" INTEGER REFERENCES "parents", '
            '"pair" INTEGER REFERENCES "pairs", "gone" INTEGER REFERENCES "missing" ("id"))',
        )

        assert _read(db, "children")["children"].links == {"parent": ("Parents", "id")}


def test_sqlite_skips_indexes_that_do_not_make_a_whole_column_unique(tmp_path: Path) -> None:
    with open_append_db("sqlite", tmp_path) as db:
        db.run(
            'CREATE TABLE "값" ("번호" INTEGER PRIMARY KEY, "코드" TEXT, "이름표" TEXT)',
            'CREATE UNIQUE INDEX "일부" ON "값" ("코드") WHERE "코드" <> \'\'',
            'CREATE UNIQUE INDEX "식" ON "값" (lower("이름표"))',
        )

        assert _read(db, "값")["값"].unique_sets == ()


class _RecordedPostgres:
    """Give back what a PostgreSQL 16 server answered, so the reading is tested without a server."""

    engine = "postgres"
    _ANSWERS: tuple[tuple[str, list[tuple[Any, ...]]], ...] = (
        (
            "information_schema.columns",
            [
                ("가입번호", "bigint", None, "BY DEFAULT", "NEVER"),
                ("지점", "character varying(10)", None, None, "NEVER"),
                ("전화번호", "character varying(20)", None, None, "NEVER"),
                ("코드", "character varying(10)", None, None, "NEVER"),
                ("일련", "integer", "nextval('\"가입_일련_seq\"'::regclass)", None, "NEVER"),
                ("금액", "numeric(10,2)", None, None, "ALWAYS"),
                ("순번", "integer", None, "ALWAYS", "NEVER"),
            ],
        ),
        (
            "pg_constraint",
            [
                ("f", "가입_다른곳_fkey", "일련", None, None),
                ("f", "가입_묶음_fkey", "지점", "매장", "지점"),
                ("f", "가입_묶음_fkey", "코드", "매장", "코드"),
                ("f", "가입_전화번호_fkey", "전화번호", "회원", "전화번호"),
                ("p", "가입_pkey", "지점", None, None),
                ("p", "가입_pkey", "가입번호", None, None),
            ],
        ),
        ("pg_indexes", [("가입_pkey",), ("가입_코드_key",), ("일련순",)]),
    )

    def fetchall(self, sql: str, params: Sequence[Any] = ()) -> list[tuple[Any, ...]]:
        return next(rows for part, rows in self._ANSWERS if part in sql)

    def table_exists(self, table_name: str) -> bool:
        return table_name == "가입"

    def required_columns(self, table_name: str) -> list[str]:
        return ["지점"]

    def sqlite_single_identity_pk(self, table_name: str, col_name: str) -> bool:
        raise AssertionError("only SQLite tables are asked for this")

    def index_signature(self, table_name: str, index_name: str) -> tuple[tuple[str, ...], bool]:
        return {
            "가입_pkey": (("지점", "가입번호"), True),
            "가입_코드_key": (("코드",), True),
            "일련순": (("일련",), False),
        }[index_name]


def test_postgres_answers_are_read_without_a_server() -> None:
    joins = read_stored_tables(_RecordedPostgres(), ["가입", "없는표"])["가입"]

    assert joins.types["금액"] == "numeric(10,2)"
    assert joins.primary_key == ("지점", "가입번호")
    assert joins.required == {"지점"}
    # 키가 아닌 `일련`은 행을 구분하는 번호가 아니다.
    assert joins.numbered == {"가입번호"}
    assert joins.computed == {"금액", "순번"}
    assert joins.unique_sets == (("코드",),)
    # 다른 스키마의 표를 가리키는 연결과 여러 열을 묶은 연결은 빠진다.
    assert joins.links == {"전화번호": ("회원", "전화번호")}
