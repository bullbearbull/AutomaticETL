"""What an existing table enforces, read from the catalog of each database."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest

from autoetl.contracts import PhysicalType, SchemaOverrideSpec
from autoetl.core.db_loader import _DbAdapter, rollback_batch
from autoetl.core.stored_tables import (
    ColumnType,
    StoredPiece,
    StoredTable,
    parse_column_type,
    read_stored_tables,
)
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


def _types(table: StoredTable) -> dict[str, tuple[str, tuple[int, ...]]]:
    return {name: (found.label, found.size) for name, found in table.column_types.items()}


def test_types_of_a_table_made_by_hand(db: AppendDb) -> None:
    db.run(
        'CREATE TABLE "값" ("번호" INTEGER PRIMARY KEY, "작은수" SMALLINT, "큰수" BIGINT, '
        '"금액" DECIMAL(10,2), "비율" DOUBLE PRECISION, "실수" REAL, "여부" BOOLEAN, '
        '"날짜" DATE, "시각" TIME, "때" TIMESTAMP, "이름표" VARCHAR(20), "고유값" UUID)'
    )

    found = _read(db, "값")["값"]

    if db.engine == "sqlite":
        # 기록이 없으면 SQLite가 지키는 형식만 안다. 정수 키는 다른 형식의 값을 받지 않는다.
        assert _types(found) == {"번호": ("int", (63,)), "실수": ("real", ())}
        assert not found.column_types["번호"].flexible
        assert found.column_types["실수"].flexible
        return
    # DuckDB는 글자 수를 기억하지 않는다. `고유값`처럼 적재기가 만들지 않는 형식은 빠진다.
    name = ("varchar(20)", (20,)) if db.engine == "postgres" else ("text", ())
    assert _types(found) == {
        "번호": ("int", (31,)),
        "작은수": ("smallint", (15,)),
        "큰수": ("bigint", (63,)),
        "금액": ("decimal(10, 2)", (10, 2)),
        "비율": ("double precision", ()),
        "실수": ("real", ()),
        "여부": ("boolean", ()),
        "날짜": ("date", ()),
        "시각": ("time", ()),
        "때": ("timestamp", ()),
        "이름표": name,
    }
    assert not any(column.flexible for column in found.column_types.values())


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("DECIMAL(5)", ColumnType(PhysicalType.DECIMAL, "decimal(5, 0)", (5, 0))),
        (
            "timestamp(3) with time zone",
            ColumnType(PhysicalType.TIMESTAMPTZ, "timestamptz"),
        ),
        ("character varying", ColumnType(PhysicalType.STRING, "text")),
        ("character(5)", None),
        ("integer[]", None),
        ("", None),
    ],
)
def test_type_names_are_read_with_their_limits(label: str, expected: ColumnType | None) -> None:
    assert parse_column_type(label) == expected


def test_sqlite_types_come_from_the_first_record(tmp_path: Path) -> None:
    header = "번호,날짜,여부,수량,단가"
    with open_append_db("sqlite", tmp_path) as db:
        db.load(
            db.write(
                [f"{i},2031-01-{i:02d},{'YN'[i % 2]},{i * 3},{i}.25" for i in range(1, 13)],
                header=header,
                name="값",
            )
        )
        db.load(
            db.write(
                [f"{i},2031-01-{i} 10:30,{i},{i}.5,{i * 2}" for i in range(13, 25)],
                header=header,
                name="값",
            )
        )

        assert _types(_read(db, "값")["값"]) == {
            "번호": ("int", (63,)),
            "날짜": ("date", ()),
            "여부": ("boolean", ()),
            "수량": ("int", (63,)),
            "단가": ("decimal(6, 3)", ()),
        }

        # 기록이 열의 형식과 맞지 않으면 믿지 않는다.
        db.run('UPDATE "_etl_column_registry" SET "db_type" = \'date\'')
        assert _types(_read(db, "값")["값"]) == {
            "번호": ("int", (63,)),
            "날짜": ("date", ()),
            "여부": ("int", (63,)),
            "수량": ("int", (63,)),
            "단가": ("real", ()),
        }


_PIECE = "상품_코드_code_0"


def _codes(db: AppendDb, shape: str, numbers: range) -> Path:
    return db.write(
        [f"{i},{shape.format(i % 3 + 1)},{'가나'[i % 2]}" for i in numbers],
        header="번호,상품 코드,등급",
    )


def test_split_off_columns_come_from_the_first_load_that_still_counts(db: AppendDb) -> None:
    undone = db.load(_codes(db, "M{:03d}", range(1, 21)))
    piece = StoredPiece(
        "상품_코드", "NULLIF(regexp_extract(col, '^M([0-9]{3})$', 1), '')", "varchar(24)"
    )
    assert _read(db, "주문")["주문"].pieces == {_PIECE: piece}
    rollback_batch(db.target, undone.batch_id, engine=db.engine)
    assert _read(db, "주문")["주문"].pieces == {}

    db.load(_codes(db, "N{:04d}", range(1, 21)))
    db.load(_codes(db, "N{:05d}", range(21, 41)))

    (kept,) = _read(db, "주문")["주문"].pieces.values()
    assert kept.rule == "NULLIF(regexp_extract(col, '^N([0-9]{4})$', 1), '')"
    # 가려서 저장했다고 적힌 조각은 다시 채우지 않는다.
    db.run('UPDATE "_etl_column_registry" SET "masking_policy" = \'mask\'')
    assert _read(db, "주문")["주문"].pieces == {}


def test_split_off_columns_are_unknown_without_management_tables(db: AppendDb) -> None:
    plain = SchemaOverrideSpec(include_management_tables=False)
    db.load(_codes(db, "M{:03d}", range(1, 21)), overrides=plain)

    codes = _read(db, "주문")["주문"]

    assert (_PIECE in codes.types, codes.pieces) == (True, {})


def test_split_off_column_without_its_text_is_not_filled(db: AppendDb) -> None:
    db.load(_codes(db, "M{:03d}", range(1, 21)))
    db.run('ALTER TABLE "주문" RENAME COLUMN "상품_코드" TO "옛_코드"')

    codes = _read(db, "주문")["주문"]

    assert (_PIECE in codes.types, codes.pieces) == (True, {})


def test_split_off_column_changed_by_hand_is_no_longer_filled(db: AppendDb) -> None:
    if db.engine == "duckdb":
        pytest.skip("DuckDB cannot add a computed column to a table")
    db.load(_codes(db, "M{:03d}", range(1, 21)))
    computed = "STORED" if db.engine == "postgres" else "VIRTUAL"
    db.run(
        f'ALTER TABLE "주문" DROP COLUMN "{_PIECE}"',
        f'ALTER TABLE "주문" ADD COLUMN "{_PIECE}" TEXT '
        f'GENERATED ALWAYS AS (substr("상품_코드", 2)) {computed}',
    )
    assert _read(db, "주문")["주문"].pieces == {}

    result = db.load(db.write(["21,M0021,가"], header="번호,상품 코드,등급"))

    assert (result.status, db.count("주문")) == ("succeeded", 21)
    assert db.rows(f'SELECT "{_PIECE}" FROM "주문" WHERE "번호" = 21') == [("0021",)]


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
    assert _types(joins) == {
        "가입번호": ("bigint", (63,)),
        "지점": ("varchar(10)", (10,)),
        "전화번호": ("varchar(20)", (20,)),
        "코드": ("varchar(10)", (10,)),
        "일련": ("int", (31,)),
        "금액": ("decimal(10, 2)", (10, 2)),
        "순번": ("int", (31,)),
    }
