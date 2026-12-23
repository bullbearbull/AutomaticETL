"""Appending a file whose own best key or links differ from the table an earlier load made."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from autoetl.cli import main as cli_main
from autoetl.contracts import ColumnOverride, DbLoadResult, MaskingPolicy, SchemaOverrideSpec
from autoetl.core.db_loader import inspect_db_catalog, load_tables
from autoetl.core.errors import InputError
from tests._append_db import ENGINES, AppendDb, open_append_db

_PURCHASES = "회원,상품,수량"
_VALUES = "번호,코드,점수"
# 같은 값이 되풀이되어 자동 번호를 매기게 되는 구매 기록.
_REPEATING = [
    f"{'가나다라마'[i % 5]}{'갑을병'[i % 3]},{('연필', '공책', '자')[i % 3]},{i % 4 + 1}"
    for i in range(30)
]


@pytest.fixture(params=ENGINES)
def db(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[AppendDb]:
    with open_append_db(request.param, tmp_path) as opened:
        yield opened


def _column(table: str, column: str, **chosen: Any) -> SchemaOverrideSpec:
    return SchemaOverrideSpec(columns=[ColumnOverride(table=table, source_column=column, **chosen)])


def _count(db: AppendDb, table: str) -> int:
    ((count,),) = db.rows(f'SELECT COUNT(*) FROM "{table}"')
    return int(count)


def _saved(result: DbLoadResult) -> dict[str, tuple[int, int]]:
    return {o.target_table: (o.rows_loaded, o.rows_quarantined) for o in result.tables}


# ── 대표 키 ──────────────────────────────────────────────────────────────


def test_short_file_gets_the_next_numbers(db: AppendDb) -> None:
    db.load(db.write(_REPEATING, header=_PURCHASES, name="구매"))

    # 행이 적어 값이 겹치지 않으면 이 파일만 봐서는 `회원`이 키가 된다.
    result = db.load(db.write(["홍갑,연필,1", "이을,공책,2"], header=_PURCHASES, name="구매"))

    assert (result.status, result.warnings) == ("succeeded", [])
    assert db.rows('SELECT "구매_id", "회원" FROM "구매" WHERE "구매_id" > 29 ORDER BY 1') == [
        (30, "마병"),
        (31, "홍갑"),
        (32, "이을"),
    ]


def test_numbers_continue_without_management_tables(db: AppendDb) -> None:
    plain = SchemaOverrideSpec(include_management_tables=False)

    for rows in (_REPEATING, _REPEATING[:29]):
        db.load(db.write(rows, header=_PURCHASES, name="구매"), overrides=plain)

    assert db.rows('SELECT COUNT(DISTINCT "구매_id"), MAX("구매_id") FROM "구매"') == [(59, 59)]


def test_exported_numbers_update_their_rows(db: AppendDb) -> None:
    db.load(db.write(_REPEATING, header=_PURCHASES, name="구매"))
    exported = db.write(
        ["1,가갑,연필,9", "31,이을,공책,2", "32,박병,자,3"],
        header=f"구매_id,{_PURCHASES}",
        name="구매",
    )

    if db.engine == "postgres":
        # PostgreSQL의 번호 열은 늘 DB가 채우므로 파일의 번호를 넣을 수 없다.
        with pytest.raises(InputError, match=r"DB가 스스로 채우는 열\(`구매_id`\)"):
            db.load(exported)
        assert _count(db, "구매") == 30
        return
    db.load(exported)
    assert _count(db, "구매") == 32
    assert db.rows('SELECT "수량" FROM "구매" WHERE "구매_id" IN (1, 31) ORDER BY "구매_id"') == [
        (9,),
        (2,),
    ]


def test_column_named_like_the_number_stays_beside_it(db: AppendDb) -> None:
    rows = [f"{i % 7},{row}" for i, row in enumerate(_REPEATING)]
    db.load(db.write(rows, header=f"구매_id,{_PURCHASES}", name="구매"))
    assert db.columns("구매")[:2] == ["구매_id", "구매_id_2"]

    db.load(
        db.write(
            ["501,홍갑,연필,1", "502,이을,공책,2"], header=f"구매_id,{_PURCHASES}", name="구매"
        )
    )

    assert db.rows('SELECT "구매_id", "구매_id_2" FROM "구매" WHERE "구매_id" > 29 ORDER BY 1') == [
        (30, 1),
        (31, 501),
        (32, 502),
    ]


def test_repeated_keys_stop_before_a_row_is_lost(db: AppendDb) -> None:
    header = "회원번호,상품,수량"
    db.load(db.write(["M001,연필,1", "M002,공책,2", "M003,자,3"], header=header, name="구매"))
    repeated = db.write(
        [f"M{i % 7 + 1:03d},연필,{i % 4 + 1}" for i in range(30)], header=header, name="구매"
    )

    with pytest.raises(
        InputError, match=r"`구매` 표에 이어서.*`회원번호` 값으로 행을 구분하는데.*행이 23개"
    ):
        db.load(repeated)

    assert db.rows('SELECT * FROM "구매" WHERE "회원번호" > \'M003\'') == []
    assert db.rows('SELECT "status" FROM "_etl_load_batches"') == [("succeeded",)]


@pytest.mark.parametrize("again", ["+1104", "01104", '"1,104"'])
def test_numbers_written_differently_are_the_same_key(db: AppendDb, again: str) -> None:
    header = "회원번호,상품,수량"
    db.load(db.write(["1101,연필,1", "1102,공책,2", "1103,자,3"], header=header, name="구매"))
    # 글자로는 다른 번호지만 저장하면 같은 정수라, 앞 행이 뒤 행으로 바뀐다.
    repeated = db.write(
        ["1104,연필,1", f"{again},연필,2", "1105,자,3", "1106,자,3"], header=header, name="구매"
    )

    with pytest.raises(InputError, match=r"`회원번호` 값으로 행을 구분하는데.*행이 1개"):
        db.load(repeated)

    assert db.rows('SELECT "회원번호" FROM "구매" ORDER BY 1') == [(1101,), (1102,), (1103,)]


def test_days_written_differently_are_the_same_key(db: AppendDb) -> None:
    db.run('CREATE TABLE "방문" ("날짜" DATE PRIMARY KEY, "매장" VARCHAR(10), "수" INTEGER)')
    repeated = db.write(
        ["2026-01-04,본점,1", "2026.01.04,본점,2", "2026-01-05,본점,2", "2026-01-06,별관,1"],
        header="날짜,매장,수",
        name="방문",
    )

    with pytest.raises(InputError, match=r"`날짜` 값으로 행을 구분하는데.*행이 1개"):
        db.load(repeated)

    assert _count(db, "방문") == 0


def test_blank_keys_are_set_aside_instead_of_stopping(db: AppendDb) -> None:
    header = "회원번호,상품,수량"
    db.load(db.write(["M001,연필,1", "M002,공책,2"], header=header, name="구매"))

    result = db.load(
        db.write([",공책,2", ",자,3", "M002,자,9", "M003,자,3"], header=header, name="구매")
    )

    assert _saved(result) == {"구매": (2, 2)}
    assert db.rows('SELECT "회원번호", "수량" FROM "구매" ORDER BY 1') == [
        ("M001", 1),
        ("M002", 9),
        ("M003", 3),
    ]


@pytest.mark.parametrize("keys", ["text", "number", "by-hand"])
def test_file_without_the_key_column_stops(db: AppendDb, keys: str) -> None:
    if keys == "by-hand":
        # SQLite는 손으로 만든 글자 키에 빈칸을 받아 주어, 막지 않으면 키가 없는 행이 쌓인다.
        db.run(
            'CREATE TABLE "구매" ("회원번호" VARCHAR(10) PRIMARY KEY, "상품" VARCHAR(10), '
            '"수량" INTEGER)',
            "INSERT INTO \"구매\" VALUES ('M001', '연필', 1), ('M002', '공책', 2)",
        )
    else:
        first = ["M001,연필,1", "M002,공책,2"] if keys == "text" else ["101,연필,1", "102,공책,2"]
        db.load(db.write(first, header="회원번호,상품,수량", name="구매"))
    keyless = db.write(["연필,1", "자,3"], header="상품,수량", name="구매")

    with pytest.raises(InputError, match=r"이번 파일에는 `회원번호` 열이 없습니다"):
        db.load(keyless)

    assert _count(db, "구매") == 2


def test_rows_are_matched_by_the_composite_key_of_the_table(db: AppendDb) -> None:
    db.run(
        'CREATE TABLE "재고" ("창고" VARCHAR(10), "품목" VARCHAR(10), "수량" INTEGER, '
        'PRIMARY KEY ("창고", "품목"))',
        "INSERT INTO \"재고\" VALUES ('가', 'a', 1), ('가', 'b', 2)",
    )

    db.load(db.write(["가,a,5", "나,b,7", "다,c,8"], header="창고,품목,수량", name="재고"))

    assert db.rows('SELECT "창고", "품목", "수량" FROM "재고" ORDER BY 1, 2') == [
        ("가", "a", 5),
        ("가", "b", 2),
        ("나", "b", 7),
        ("다", "c", 8),
    ]


def test_table_without_a_key_only_gets_new_rows(db: AppendDb) -> None:
    db.run('CREATE TABLE "값" ("번호" INTEGER, "점수" INTEGER)', 'INSERT INTO "값" VALUES (2, 20)')

    result = db.load(db.write(["2,25", "3,30", "4,40"], header="번호,점수", name="값"))

    (notice,) = result.warnings
    assert "`값` 표에서 이번 파일의 행을 구분할 키를 찾지 못해 모두 새 행으로 더했습니다" in notice
    assert db.rows('SELECT "번호", "점수" FROM "값" ORDER BY 1, 2') == [
        (2, 20),
        (2, 25),
        (3, 30),
        (4, 40),
    ]


def test_table_without_a_key_is_numbered_when_rows_repeat(db: AppendDb) -> None:
    db.run('CREATE TABLE "구매" ("회원" VARCHAR(10), "상품" VARCHAR(10), "수량" INTEGER)')

    result = db.load(db.write(_REPEATING, header=_PURCHASES, name="구매"))

    assert (result.status, result.warnings) == ("succeeded", [])
    assert db.rows('SELECT COUNT(DISTINCT "구매_id"), MAX("구매_id") FROM "구매"') == [(30, 30)]


def test_other_key_of_the_file_does_not_replace_the_key_of_the_table(db: AppendDb) -> None:
    db.run(
        'CREATE TABLE "값" ("번호" INTEGER, "코드" VARCHAR(10) PRIMARY KEY, "점수" INTEGER)',
        "INSERT INTO \"값\" VALUES (1, 'a', 10), (2, 'b', 20)",
    )
    rows = db.write(["1,b,25", "2,c,30", "3,d,30"], header=_VALUES, name="값")

    masked = _column("값", "코드", masking=MaskingPolicy.MASK)
    with pytest.raises(
        InputError, match=r"`코드` 열은 이 표에서 행을 구분하는 키라서.*해시\(hash\)"
    ):
        db.load(rows, overrides=masked)
    db.load(rows)

    assert db.rows('SELECT "번호", "코드", "점수" FROM "값" ORDER BY 2') == [
        (1, "a", 10),
        (1, "b", 25),
        (2, "c", 30),
        (3, "d", 30),
    ]


_NUMBERED = {
    "sqlite": '"{0}" INTEGER PRIMARY KEY AUTOINCREMENT',
    "duckdb": "\"{0}\" BIGINT PRIMARY KEY DEFAULT nextval('순번')",
    "postgres": '"{0}" BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY',
}


def _numbered_table(db: AppendDb, number: str, columns: str) -> None:
    """DB가 번호를 매기는 표를 손으로 만든 것처럼 만든다."""
    if db.engine == "duckdb":
        db.run('CREATE SEQUENCE "순번"')
    db.run(f'CREATE TABLE "값" ({_NUMBERED[db.engine].format(number)}, {columns})')


def test_unique_column_of_a_numbered_table_matches_rows(db: AppendDb) -> None:
    _numbered_table(db, "번호", '"코드" VARCHAR(10) UNIQUE, "점수" INTEGER')
    db.run('INSERT INTO "값" ("코드", "점수") VALUES (\'a\', 10), (\'b\', 20)')

    db.load(db.write(["b,25", "c,30", "d,30"], header="코드,점수", name="값"))

    assert db.rows('SELECT "번호", "코드", "점수" FROM "값" ORDER BY 2')[:2] == [
        (1, "a", 10),
        (2, "b", 25),
    ]
    assert _count(db, "값") == 4


@pytest.mark.parametrize("number", ["내 번호", "번호_"])
def test_number_column_keeps_a_name_the_loader_would_not_give(db: AppendDb, number: str) -> None:
    _numbered_table(db, number, '"코드" VARCHAR(10), "점수" INTEGER')
    db.run('INSERT INTO "값" ("코드", "점수") VALUES (\'a\', 10)')

    db.load(db.write(["b,25", "c,30"], header="코드,점수", name="값"))

    assert db.columns("값")[:4] == [number, "코드", "점수", "_etl_batch_id"]
    assert db.rows(f'SELECT "{number}", "코드" FROM "값" ORDER BY 1') == [
        (1, "a"),
        (2, "b"),
        (3, "c"),
    ]


def test_numbers_of_the_db_go_on_after_a_load(db: AppendDb) -> None:
    _numbered_table(db, "번호", '"코드" VARCHAR(10), "점수" INTEGER')
    db.load(db.write(["a,10", "b,20"], header="코드,점수", name="값"))

    # 적재기가 번호를 스스로 정했다면 DB가 매기는 다음 번호와 겹친다.
    db.run('INSERT INTO "값" ("코드", "점수") VALUES (\'c\', 30)')

    assert db.rows('SELECT "번호", "코드" FROM "값" ORDER BY 1') == [(1, "a"), (2, "b"), (3, "c")]


def test_number_column_of_unknown_origin_is_not_made_up(db: AppendDb) -> None:
    # 기본값도 기록도 없는 번호 열에는 SQLite만 스스로 번호를 매긴다.
    db.run(
        'CREATE TABLE "값" ("순번" INTEGER PRIMARY KEY, "코드" VARCHAR(10), "점수" INTEGER)',
        "INSERT INTO \"값\" VALUES (1, 'a', 10)",
    )
    rows = db.write(["c,25", "d,30"], header="코드,점수", name="값")

    if db.engine == "sqlite":
        db.load(rows)
        assert db.rows('SELECT "순번", "코드" FROM "값"') == [(1, "a"), (2, "c"), (3, "d")]
        return
    with pytest.raises(InputError, match=r"이번 파일에는 `순번` 열이 없습니다"):
        db.load(rows)
    assert _count(db, "값") == 1


def test_analytics_load_keeps_the_key_of_the_table(db: AppendDb) -> None:
    def customers(count: int) -> Path:
        rows = [f"{1001 + i},{'가나다라'[i % 4]}{i}" for i in range(count)]
        return db.write(rows, header="고객번호,이름표", name="고객")

    def orders(first: int) -> Path:
        rows = [f"{first + i},{1001 + i % 30},2031-04-{i % 28 + 1:02d},{i % 4}" for i in range(90)]
        return db.write(rows, header="주문번호,고객번호,주문일,수량")

    db.load(customers(30), orders(1))
    # 분석용 계획은 새 표라면 `주문일`까지 키에 넣는다.
    result = db.load(customers(31), orders(46), purpose="analytics")

    assert _saved(result) == {"고객": (31, 0), "주문": (90, 0)}
    assert _count(db, "주문") == 135


# ── DB가 지키는 다른 제약 ─────────────────────────────────────────────────


def test_column_computed_by_the_db_is_named(db: AppendDb) -> None:
    kind = "STORED" if db.engine == "postgres" else "VIRTUAL"
    db.run(
        f'CREATE TABLE "값" ("번호" INTEGER PRIMARY KEY, "점수" INTEGER, '
        f'"두배" INTEGER GENERATED ALWAYS AS ("점수" * 2) {kind})'
    )
    rows = db.write(["2,25,50", "3,30,60"], header="번호,점수,두배", name="값")

    with pytest.raises(InputError, match=r"DB가 스스로 채우는 열\(`두배`\)"):
        db.load(rows)


@pytest.mark.parametrize("unique", ["UNIQUE", "INDEX"])
def test_refused_rows_name_the_unique_column(db: AppendDb, unique: str) -> None:
    inline = "UNIQUE" if unique == "UNIQUE" else ""
    db.run(
        f'CREATE TABLE "값" ("번호" INTEGER PRIMARY KEY, "코드" VARCHAR(10) {inline}, '
        '"점수" INTEGER)',
        "INSERT INTO \"값\" VALUES (1, 'a', 10), (2, 'b', 20)",
    )
    if unique == "INDEX":
        db.run('CREATE UNIQUE INDEX "코드마다하나" ON "값" ("코드")')
    rows = db.write(["3,a,25", "4,c,30", "5,d,30"], header=_VALUES, name="값")

    with pytest.raises(InputError, match=r"`값` 표에 이어서 저장할 수 없습니다.*`코드`") as caught:
        db.load(rows)

    assert "저장한 것은 없습니다" in str(caught.value)
    assert _count(db, "값") == 2


def test_uniqueness_confirmed_over_repeated_values_stops(db: AppendDb) -> None:
    db.load(db.write(["1,a,10", "2,a,20", "3,b,20"], header=_VALUES, name="값"))
    rows = db.write(["4,c,25", "5,d,30"], header=_VALUES, name="값")
    confirmed = _column("값", "코드", unique=True)

    with pytest.raises(InputError, match="DB가 받지 않았습니다"):
        db.load(rows, overrides=confirmed)

    assert _count(db, "값") == 3


def test_column_names_that_differ_only_in_case(db: AppendDb) -> None:
    db.run('CREATE TABLE "items" ("Code" VARCHAR(10) PRIMARY KEY, "qty" INTEGER)')
    rows = db.write(["b,2", "c,3"], header="code,QTY", name="items")

    if db.engine == "postgres":
        # PostgreSQL에서는 대소문자가 다르면 다른 열이다.
        with pytest.raises(InputError, match=r"이번 파일에는 `Code` 열이 없습니다"):
            db.load(rows)
        return
    db.load(rows)
    assert db.columns("items")[:2] == ["Code", "qty"]
    assert db.rows('SELECT "Code", "qty" FROM "items" ORDER BY 1') == [("b", 2), ("c", 3)]


def test_table_names_that_differ_only_in_case(db: AppendDb) -> None:
    db.run('CREATE TABLE "Items" ("code" VARCHAR(10) PRIMARY KEY)')
    rows = db.write(["b,2", "c,3"], header="code,qty", name="items")

    if db.engine == "postgres":
        # PostgreSQL에서는 대소문자가 다르면 다른 표다.
        db.load(rows)
        assert (_count(db, "items"), _count(db, "Items")) == (2, 0)
        return
    with pytest.raises(InputError, match=r"대소문자만 다른 `Items` 표가 있어 `items` 표에"):
        db.load(rows)
    assert _count(db, "Items") == 0


# ── 표 연결 ──────────────────────────────────────────────────────────────


def _phone(i: int) -> str:
    return f"010-{2000 + i:04d}-{5000 + i * 7:04d}"


def _members(db: AppendDb, numbers: range) -> Path:
    rows = [f"{_phone(i)},{'가나다'[i % 3]}" for i in numbers]
    return db.write(rows, header="전화번호,등급", name="회원")


def _joins(db: AppendDb, numbers: range, member: Callable[[int], int] = lambda i: i % 30) -> Path:
    rows = [f"{i},{_phone(member(i))},{i % 4 + 1}" for i in numbers]
    return db.write(rows, header="가입번호,전화번호,수량", name="가입")


def _joined(db: AppendDb) -> int:
    """회원과 이어지는 가입 행의 수를 센다."""
    ((count,),) = db.rows(
        'SELECT COUNT(*) FROM "가입" g JOIN "회원" m ON g."전화번호" = m."전화번호"'
    )
    return int(count)


def test_new_parents_are_saved_before_their_children(db: AppendDb) -> None:
    db.load(_members(db, range(30)), _joins(db, range(1, 91)))

    # 두 파일의 겹치는 회원이 적어 파일만 봐서는 연결을 찾지 못한다.
    result = db.load(_members(db, range(30, 35)), _joins(db, range(200, 260), lambda i: 5 + i % 30))

    assert _saved(result) == {"회원": (5, 0), "가입": (60, 0)}
    assert _joined(db) == 150


def test_child_of_an_unknown_parent_is_set_aside(db: AppendDb) -> None:
    db.load(_members(db, range(30)), _joins(db, range(1, 91)))

    result = db.load(_joins(db, range(200, 230), lambda i: 999 if i == 210 else i % 30))

    assert _saved(result) == {"가입": (29, 1)}
    assert db.rows('SELECT "error_category", "error_column" FROM "_etl_quarantine_rows"') == [
        ("fk_orphan", "전화번호")
    ]


def test_link_between_columns_of_different_types(db: AppendDb) -> None:
    # 파일의 `코드`는 정수로 읽히지만 DB의 두 열은 글자이거나 소수다.
    parent, child = ("NUMERIC(10,2)", "INTEGER") if db.engine == "postgres" else ("VARCHAR",) * 2
    db.run(
        f'CREATE TABLE "상품" ("코드" {parent} PRIMARY KEY, "이름표" VARCHAR(10))',
        "INSERT INTO \"상품\" VALUES ('1', '연필'), ('2', '공책')",
        f'CREATE TABLE "판매" ("번호" INTEGER PRIMARY KEY, "코드" {child} '
        'REFERENCES "상품" ("코드"), "수량" INTEGER)',
    )

    result = db.load(db.write(["1,1,3", "2,2,3", "3,9,4"], header="번호,코드,수량", name="판매"))

    assert _saved(result) == {"판매": (2, 1)}
    assert db.rows('SELECT "번호" FROM "판매" ORDER BY 1') == [(1,), (2,)]


def test_sqlite_decides_which_values_link(tmp_path: Path) -> None:
    with open_append_db("sqlite", tmp_path) as db:
        # 부모 열이 대소문자를 가리지 않으면 SQLite는 `ab1`을 `AB1`에 잇는다.
        db.run(
            'CREATE TABLE "상품" ("코드" TEXT COLLATE NOCASE PRIMARY KEY)',
            "INSERT INTO \"상품\" VALUES ('AB1'), ('AB2')",
            'CREATE TABLE "판매" ("번호" INTEGER PRIMARY KEY, "코드" TEXT '
            'REFERENCES "상품" ("코드"), "수량" INTEGER)',
        )

        result = db.load(
            db.write(["1,ab1,3", "2,AB2,3", "3,ab9,4"], header="번호,코드,수량", name="판매")
        )

        assert _saved(result) == {"판매": (2, 1)}


def test_new_child_table_of_a_numbered_parent(db: AppendDb) -> None:
    header = "고객번호,지역"
    repeated = [f"C{1001 + i % 20},{('서울', '부산')[i % 2]}" for i in range(40)]
    db.load(db.write(repeated, header=header, name="고객"))
    customers = [f"C{2001 + i},{('서울', '부산')[i % 2]}" for i in range(30)]
    orders = [f"{i},C{2001 + i % 30},{i % 4 + 1}" for i in range(1, 91)]

    result = db.load(
        db.write(customers, header=header, name="고객"),
        db.write(orders, header="주문번호,고객번호,수량"),
    )

    assert _saved(result) == {"고객": (30, 0), "주문": (90, 0)}


@pytest.mark.parametrize("with_parent", [False, True], ids=["child-only", "with-parent-file"])
@pytest.mark.parametrize("by_user", [False, True], ids=["automatic", "chosen-hash"])
def test_hashed_link_still_matches_after_appending(
    db: AppendDb, with_parent: bool, by_user: bool
) -> None:
    members = _members(db, range(30))
    db.load(members, _joins(db, range(1, 91)), auto_mask_pii=True)
    hashed = _column("가입", "전화번호", masking=MaskingPolicy.HASH) if by_user else None

    # 회원마다 가입이 하나뿐이라 파일만 봐서는 `전화번호`가 다른 표를 가리키는 열이 아니다.
    result = db.load(
        *([members] if with_parent else []),
        _joins(db, range(200, 230)),
        overrides=hashed,
        auto_mask_pii=not by_user,
    )

    assert _saved(result)["가입"] == (30, 0)
    assert _joined(db) == 120
    assert db.rows('SELECT COUNT(*) FROM "가입" WHERE "전화번호" LIKE \'010%\'') == [(0,)]


def test_both_sides_of_a_link_made_by_hand_can_be_protected(db: AppendDb) -> None:
    db.run(
        'CREATE TABLE "회원" ("전화번호" VARCHAR(40) PRIMARY KEY, "등급" VARCHAR(5))',
        'CREATE TABLE "가입" ("가입번호" INTEGER PRIMARY KEY, "전화번호" VARCHAR(40) '
        'REFERENCES "회원" ("전화번호"), "수량" INTEGER)',
    )

    db.load(_members(db, range(30)), _joins(db, range(1, 91)), auto_mask_pii=True)

    assert _joined(db) == 90
    assert db.rows('SELECT COUNT(*) FROM "회원" WHERE "전화번호" LIKE \'010%\'') == [(0,)]


@pytest.mark.parametrize("policy", [None, MaskingPolicy.MASK, MaskingPolicy.HASH])
def test_protecting_only_the_child_of_a_link_stops(
    db: AppendDb, policy: MaskingPolicy | None
) -> None:
    db.load(_members(db, range(30)), _joins(db, range(1, 91)))
    more = _joins(db, range(200, 230))
    chosen = _column("가입", "전화번호", masking=policy) if policy is not None else None

    with pytest.raises(
        InputError, match=r"`가입` 표에.*`회원` 표의 `전화번호` 열과 이어져 있어 이 표에서만 가리면"
    ):
        db.load(more, overrides=chosen, auto_mask_pii=policy is None)

    assert _count(db, "가입") == 90


def test_file_already_saved_is_skipped_instead_of_refused(db: AppendDb) -> None:
    joins = _joins(db, range(1, 91))
    db.load(_members(db, range(30)), joins)

    result = db.load(joins, auto_mask_pii=True)

    assert result.status == "skipped_duplicate"
    assert _count(db, "가입") == 90


# ── 저장할 곳 ─────────────────────────────────────────────────────────────


_ADDRESS = "postgresql://someone:hidden@localhost/shop"


@pytest.mark.parametrize(
    "address",
    [
        _ADDRESS,
        "postgres://localhost/shop",
        " postgresql+psycopg://localhost/shop",
        "host=localhost dbname=shop",
        "user=someone dbname = shop",
    ],
)
def test_postgres_address_is_refused_before_any_work(tmp_path: Path, address: str) -> None:
    with pytest.raises(InputError, match="--engine postgres"):
        load_tables([tmp_path / "없는파일.csv"], db_path=address)
    with pytest.raises(InputError, match="--engine postgres"):
        inspect_db_catalog(address)


def test_postgres_address_needs_the_postgres_engine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    rows = tmp_path / "값.csv"
    rows.write_text(f"{_VALUES}\n1,a,10\n2,b,20\n", encoding="utf-8")

    exit_code = cli_main(["load", str(rows), "--db", _ADDRESS])

    assert exit_code == 1
    message = capsys.readouterr().err
    assert "--engine postgres" in message
    assert "hidden" not in message
    assert sorted(path.name for path in tmp_path.iterdir()) == ["값.csv"]
