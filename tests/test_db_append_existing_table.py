"""Appending a file to a table that an earlier load made."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import duckdb
import pytest

from autoetl.cli import main as cli_main
from autoetl.contracts import ColumnOverride, DbLoadResult, MaskingPolicy, SchemaOverrideSpec
from autoetl.core.db_loader import _DbAdapter, _insert_rows, rollback_batch
from autoetl.core.errors import InputError
from tests._append_db import ENGINES, AppendDb, open_append_db

_PIECE = "회원번호_code_0"
_ORDERS = [f"{1000 + i},M00{i % 3 + 1},2031-04-{i:02d},{i * 1000 + 500}" for i in range(1, 21)]
_ORDERS_TABLE = (
    'CREATE TABLE "주문" ("주문번호" BIGINT PRIMARY KEY, "회원번호" VARCHAR NOT NULL, '
    f'"{_PIECE}" VARCHAR NOT NULL, "주문일" DATE NOT NULL, "금액" INTEGER NOT NULL)'
)


@pytest.fixture(params=ENGINES)
def db(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[AppendDb]:
    with open_append_db(request.param, tmp_path) as opened:
        yield opened


def _pieces(db: AppendDb, *order_numbers: int) -> list[tuple[Any, ...]]:
    numbers = ", ".join(map(str, order_numbers))
    return db.rows(
        f'SELECT "주문번호", "회원번호", "{_PIECE}" FROM "주문" '
        f'WHERE "주문번호" IN ({numbers}) ORDER BY 1'
    )


def _notices(result: DbLoadResult) -> list[str]:
    return [warning for warning in result.warnings if "떼어 둔" in warning]


_TOTALS_HEADER = "주문번호,단가,수량,합계"


def _totals(base: int, count: int, *, raised: int = 0, discount: int = 0) -> list[str]:
    """`합계`가 `단가 * 수량`인 행을 만든다. 할인을 주면 그 식이 맞지 않는다."""
    rows = []
    for i in range(1, count + 1):
        price, quantity = (i % 7 + 1) * 100 + raised, i % 5 + 1
        rows.append(f"{base + i},{price},{quantity},{price * quantity - discount * i}")
    return rows


def test_codes_of_another_shape_are_saved_without_a_piece(db: AppendDb) -> None:
    first = db.load(db.write(_ORDERS))
    assert (first.status, _notices(first)) == ("succeeded", [])

    rows = [f"{2000 + i},VIP-{i % 3 + 1}호,2031-05-{i:02d},{i}500" for i in range(1, 21)]
    result = db.load(db.write(rows))

    assert (result.status, result.total_rows_loaded) == ("succeeded", len(rows))
    (notice,) = _notices(result)
    assert f"`{_PIECE}` 열은 `회원번호` 값의 일부" in notice
    assert "모양이 다른 값이 20개 있어" in notice
    assert _pieces(db, 1001, 2001) == [(1001, "M002", "002"), (2001, "VIP-2호", None)]
    assert db.rows('SELECT COUNT(*) FROM "주문"') == [(len(_ORDERS) + len(rows),)]


def test_file_with_the_same_codes_fills_the_piece_without_a_notice(db: AppendDb) -> None:
    db.load(db.write(_ORDERS))

    result = db.load(db.write([row.replace("10", "20", 1) for row in _ORDERS]))

    assert (result.status, _notices(result)) == ("succeeded", [])
    assert _pieces(db, 1001, 2001) == [(1001, "M002", "002"), (2001, "M002", "002")]


def test_changed_row_gets_its_new_piece_and_rollback_restores_the_old_one(db: AppendDb) -> None:
    db.load(db.write(_ORDERS))
    before = db.rows('SELECT * FROM "주문" ORDER BY "주문번호"')

    result = db.load(
        db.write(["1002,M009,2031-05-01,7", "1003,VIP,2031-05-02,8", "1004,M002,2031-05-03,9"])
    )

    assert _pieces(db, 1002, 1003, 1004, 1005) == [
        (1002, "M009", "009"),
        (1003, "VIP", None),
        (1004, "M002", "002"),
        (1005, "M003", "003"),
    ]
    rollback_batch(db.target, result.batch_id, engine=db.engine)
    assert db.rows('SELECT * FROM "주문" ORDER BY "주문번호"') == before


def test_protecting_the_source_later_also_clears_its_piece(db: AppendDb) -> None:
    db.load(db.write(_ORDERS))
    protect = ColumnOverride(table="주문", source_column="회원번호", masking=MaskingPolicy.MASK)

    db.load(
        db.write(["1002,M003,2031-05-01,7", "2001,M001,2031-05-02,8"]),
        overrides=SchemaOverrideSpec(columns=[protect]),
    )

    changed, untouched, added = _pieces(db, 1002, 1004, 2001)
    assert (changed[2], added[2]) == (None, None)
    assert not {"M003", "M001"} & {changed[1], added[1]}
    assert untouched == (1004, "M002", "002")


def test_linked_piece_is_filled_without_the_file_of_the_other_table(db: AppendDb) -> None:
    branches = db.write(
        [f"BR{i:02d},{name}점" for i, name in enumerate("가나다라마바", 1)],
        header="지점코드,지점명",
        name="지점",
    )

    def sales(numbers: range, amount: int) -> Path:
        rows = [f"TX-BR{i % 6 + 1:02d}-{i:04d},글{i},{amount + i}" for i in numbers]
        return db.write(rows, header="거래번호,메모,금액", name="거래")

    db.load(branches, sales(range(1, 61), 100))
    columns = db.columns("거래")
    result = db.load(sales(range(60, 62), 900))

    assert (result.status, _notices(result)) == ("succeeded", [])
    assert db.columns("거래") == columns
    assert db.rows(
        'SELECT "거래번호", "지점코드", "금액" FROM "거래" WHERE "금액" > 158 ORDER BY 1'
    ) == [
        ("TX-BR01-0060", "BR01", 960),
        ("TX-BR02-0061", "BR02", 961),
        ("TX-BR06-0059", "BR06", 159),
    ]


@pytest.mark.parametrize("total", ["합계", "total"], ids=["same-name", "renamed"])
def test_total_the_table_already_has_is_saved_even_if_it_can_be_computed(
    db: AppendDb, total: str
) -> None:
    renamed = ColumnOverride(table="주문", source_column="합계", target_column=total)
    spec = SchemaOverrideSpec(columns=[renamed])
    db.load(db.write(_totals(1000, 3), header=_TOTALS_HEADER), overrides=spec)

    result = db.load(db.write(_totals(2000, 20), header=_TOTALS_HEADER), overrides=spec)

    assert (result.status, result.warnings) == ("succeeded", [])
    assert db.rows(
        f'SELECT COUNT(*), COUNT("{total}") FROM "주문" WHERE "{total}" = "단가" * "수량"'
    ) == [(23, 23)]


def test_total_is_still_left_out_of_a_table_without_it(db: AppendDb) -> None:
    for base in (1000, 2000):
        db.load(db.write(_totals(base, 20), header=_TOTALS_HEADER))

    assert "수량" in db.columns("주문")
    assert "합계" not in db.columns("주문")


def test_changed_row_gets_its_new_total_and_rollback_restores_the_old_one(db: AppendDb) -> None:
    first = _totals(1000, 20, discount=3)
    first[-1] = first[-1].rsplit(",", 1)[0] + ","
    db.load(db.write(first, header=_TOTALS_HEADER))
    before = db.rows('SELECT * FROM "주문" ORDER BY "주문번호"')

    result = db.load(db.write(_totals(1000, 20, raised=50), header=_TOTALS_HEADER))

    assert db.rows(
        'SELECT "단가", "수량", "합계" FROM "주문" WHERE "주문번호" IN (1001, 1020) ORDER BY 1'
    ) == [(250, 2, 500), (750, 1, 750)]
    assert db.rows(
        'SELECT COUNT(*) FROM "주문" WHERE "합계" IS NULL OR "합계" <> "단가" * "수량"'
    ) == [(0,)]
    rollback_batch(db.target, result.batch_id, engine=db.engine)
    assert db.rows('SELECT * FROM "주문" ORDER BY "주문번호"') == before


def test_total_is_saved_while_another_connection_keeps_the_db_open(tmp_path: Path) -> None:
    # 같은 프로세스가 열어 둔 DuckDB 파일은 읽기 전용으로 다시 열 수 없다.
    db = AppendDb("duckdb", str(tmp_path / "shop.duckdb"), tmp_path)
    db.load(db.write(_totals(1000, 3), header=_TOTALS_HEADER))
    with duckdb.connect(db.target):
        result = db.load(db.write(_totals(2000, 20), header=_TOTALS_HEADER))

    assert result.status == "succeeded"
    assert db.rows('SELECT COUNT("합계") FROM "주문"') == [(23,)]


def test_missing_required_column_is_named_and_nothing_is_saved(db: AppendDb) -> None:
    db.load(db.write(_ORDERS))
    before = db.rows('SELECT * FROM "주문" ORDER BY "주문번호"')
    rows = [row.replace("10", "20", 1).rsplit(",", 1)[0] for row in _ORDERS]
    short = db.write(rows, header="주문번호,회원번호,주문일")

    with pytest.raises(InputError, match=r"`주문` 표에 이어서 저장할 수 없습니다.*`금액` 열은"):
        db.load(short)

    assert db.rows('SELECT * FROM "주문" ORDER BY "주문번호"') == before
    assert db.rows('SELECT "status" FROM "_etl_load_batches"') == [("succeeded",)]


def test_row_without_a_piece_is_set_aside_if_an_older_db_refuses_blanks(db: AppendDb) -> None:
    # 앞선 버전은 표본에 빈칸이 없으면 떼어 낸 열이 빈칸을 받지 않게 만들었다.
    db.run(_ORDERS_TABLE)
    assert db.load(db.write(_ORDERS)).status == "succeeded"

    result = db.load(db.write(["2001,VIP,2031-05-01,7", "2002,M0001,2031-05-02,8"]))

    assert (result.total_rows_loaded, result.total_rows_quarantined) == (1, 1)
    assert _pieces(db, 2001, 2002) == [(2002, "M0001", "0001")]
    assert db.rows('SELECT "error_category", "error_column" FROM "_etl_quarantine_rows"') == [
        ("not_null_violation", _PIECE)
    ]


def test_piece_that_refuses_blanks_in_an_older_db_is_named(
    db: AppendDb, capsys: pytest.CaptureFixture[str]
) -> None:
    db.run(_ORDERS_TABLE)
    assert db.load(db.write(_ORDERS)).status == "succeeded"
    # 원본 글을 가리면 조각도 저장하지 않는다.
    masked = db.folder / "masked.json"
    masked.write_text(
        '{"columns": [{"table": "주문", "source_column": "회원번호", "masking": "mask"}]}',
        encoding="utf-8",
    )
    short = db.write(["2001,M001,2031-05-01,1500"])
    options = ["--db", db.target, "--engine", db.engine, "--overrides", str(masked)]

    exit_code = cli_main(["load", str(short), *options])

    assert exit_code == 1
    assert f"이 표의 `{_PIECE}` 열은 빈칸을 받지 않는데" in capsys.readouterr().err
    assert db.rows('SELECT COUNT(*) FROM "주문"') == [(len(_ORDERS),)]


def test_db_without_history_tables_stops_instead_of_keeping_an_outdated_piece(db: AppendDb) -> None:
    no_history = SchemaOverrideSpec(include_management_tables=False)
    db.load(db.write(_ORDERS), overrides=no_history)
    changed = db.write(["1002,M009,2031-05-01,7"])

    # 어느 열이 떼어 낸 조각인지 적어 두지 않아, 고친 행의 앞 조각을 비울 수 없다.
    with pytest.raises(InputError, match=f"이 표의 `{_PIECE}` 열은 빈칸을 받지 않는데"):
        db.load(changed, overrides=no_history)

    assert _pieces(db, 1002) == [(1002, "M003", "003")]


def test_codes_that_differ_after_the_sample_still_yield_no_piece(tmp_path: Path) -> None:
    db = AppendDb("sqlite", str(tmp_path / "shop.sqlite"), tmp_path)
    rows = [f"{i},M00{i % 3 + 1},{i * 10}" for i in range(1, 2999)] + ["2999,모름,1", "3000,모름,2"]

    result = db.load(db.write(rows, header="주문번호,회원번호,금액"))

    assert (result.status, result.total_rows_loaded) == ("succeeded", 3000)
    assert _PIECE not in [column[1] for column in db.rows('PRAGMA table_info("주문")')]


_SELF_FILLED_TABLES = {
    "sqlite": """
        CREATE TABLE "표" (
            "번호" INTEGER PRIMARY KEY NOT NULL,
            "이름" TEXT NOT NULL,
            "상태" TEXT NOT NULL DEFAULT '새것',
            "메모" TEXT,
            "길이" INTEGER NOT NULL GENERATED ALWAYS AS (length("이름")) STORED
        )""",
    "duckdb": """
        CREATE TABLE "표" (
            "번호" BIGINT PRIMARY KEY DEFAULT nextval('순번'),
            "이름" VARCHAR NOT NULL,
            "상태" VARCHAR NOT NULL DEFAULT '새것',
            "메모" VARCHAR
        )""",
    "postgres": """
        CREATE TABLE "표" (
            "번호" BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            "이름" TEXT NOT NULL,
            "상태" TEXT NOT NULL DEFAULT '새것',
            "메모" TEXT,
            "길이" INTEGER NOT NULL GENERATED ALWAYS AS (length("이름")) STORED
        )""",
}


def test_columns_the_db_fills_itself_are_not_required(db: AppendDb) -> None:
    if db.engine == "duckdb":
        db.run('CREATE SEQUENCE "순번"')
    db.run(_SELF_FILLED_TABLES[db.engine])

    assert db.required_columns("표") == ["이름"]


def test_other_save_errors_are_passed_on_unchanged(db: AppendDb) -> None:
    db.run('CREATE TABLE "표" ("번호" BIGINT PRIMARY KEY, "이름" VARCHAR NOT NULL)')
    adapter = _DbAdapter(db.target, db.engine)
    mark = adapter.placeholder
    insert = f'INSERT INTO "표" ("번호", "이름") VALUES ({mark}, {mark})'
    try:
        adapter.begin()
        with pytest.raises(Exception) as caught:
            _insert_rows(adapter, "표", ["번호", "이름"], insert, [(1, "가"), (1, "나")])
        adapter.rollback()
    finally:
        adapter.close()

    assert not isinstance(caught.value, InputError)
    assert caught.type.__name__ in {"IntegrityError", "ConstraintException", "UniqueViolation"}


def test_failure_unrelated_to_blanks_is_not_blamed_on_a_missing_column(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = AppendDb("sqlite", str(tmp_path / "shop.sqlite"), tmp_path)
    db.run('CREATE TABLE "표" ("번호" BIGINT PRIMARY KEY, "이름" VARCHAR NOT NULL)')
    adapter = _DbAdapter(db.target, db.engine)

    def locked(sql: str, rows: Sequence[Sequence[Any]]) -> None:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(adapter, "executemany", locked)
    try:
        with pytest.raises(sqlite3.OperationalError, match="database is locked"):
            _insert_rows(adapter, "표", ["번호"], "", [(1,)])
    finally:
        adapter.close()
