"""Appending a file whose columns look different from the types an earlier load gave them."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest

from autoetl.contracts import DbLoadResult, MaskingPolicy, OrphanPolicy, SchemaOverrideSpec
from autoetl.core.errors import InputError
from tests._append_db import ENGINES, AppendDb, choose, open_append_db, saved

# `값` 표의 `열` 열에 앞 파일이 넣는 값.
_INTEGERS = [str(i * 3 + 1) for i in range(12)]
_AMOUNTS = [f"{i * 3000 + 1000}.5" for i in range(12)]
_DAYS = [f"2031-0{i % 9 + 1}-1{i % 9}" for i in range(12)]
_MOMENTS = [f"{day} 10:3{i % 9}:00" for i, day in enumerate(_DAYS)]
_ANSWERS = ["예", "아니오"] * 6
_NOTES = [f"{'가나다라'[i % 4]}{'마바사'[i % 3]} 상자" for i in range(12)]
_PLAIN = SchemaOverrideSpec(include_management_tables=False)


@pytest.fixture(params=ENGINES)
def db(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[AppendDb]:
    with open_append_db(request.param, tmp_path) as opened:
        yield opened


def _values(db: AppendDb, values: Sequence[str], first: int, column: str = "열") -> Path:
    rows = [f"{first + i},{value}" for i, value in enumerate(values)]
    return db.write(rows, header=f"번호,{column}", name="값")


def _append(
    db: AppendDb, before: Sequence[str], after: Sequence[str], **options: Any
) -> DbLoadResult:
    """`before`로 `값` 표를 만들고 `after`를 이어서 저장한다."""
    db.load(_values(db, before, 100), **options)
    return db.load(_values(db, after, 500), **options)


def _appended(db: AppendDb, count: int = 12) -> list[Any]:
    """이어서 저장한 값. 날짜와 시각은 어느 DB에서나 같은 글자로 돌려준다."""
    found = db.rows('SELECT "열" FROM "값" WHERE "번호" >= 500 ORDER BY "번호"')[:count]
    return [v.isoformat() if hasattr(v, "isoformat") else v for (v,) in found]


def _notices(result: DbLoadResult) -> list[str]:
    return [warning for warning in result.warnings if "` 열(" in warning]


# ── 값을 앞서 만든 열의 형식으로 ───────────────────────────────────────────


@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        pytest.param(_INTEGERS, ["1.0", '"2,000"', *["3.0"] * 10], [1, 2000, 3], id="정수"),
        pytest.param(_AMOUNTS, ["₩1", "2원", *_INTEGERS], [1, 2, 1], id="숫자"),
        pytest.param(_ANSWERS, ["1", "0"] * 6, [True, False, True], id="예아니오"),
        # 글자 열에는 파일에 적힌 모양 그대로 들어간다.
        pytest.param(_NOTES, ["007", *_INTEGERS[1:]], ["007", "4", "7"], id="글자"),
    ],
)
def test_values_take_the_type_of_the_table(
    db: AppendDb, before: Sequence[str], after: Sequence[str], expected: list[Any]
) -> None:
    result = _append(db, before, after)

    assert (saved(result), _notices(result)) == ({"값": (len(after), 0)}, [])
    assert _appended(db, 3) == expected


def test_days_in_a_column_of_dates_and_times(db: AppendDb) -> None:
    result = _append(db, _MOMENTS, _DAYS)

    assert _notices(result) == []
    # SQLite는 날짜만 적힌 값도 파일의 모양대로 둔다.
    midnight = "" if db.engine == "sqlite" else "T00:00:00"
    assert _appended(db, 2) == [f"2031-01-10{midnight}", f"2031-02-11{midnight}"]


def test_excel_serial_numbers_among_dates(db: AppendDb) -> None:
    _append(db, _DAYS, ["47000", "2031-05-02", "47002", *_DAYS[3:]])

    assert _appended(db, 3) == ["2028-09-04", "2031-05-02", "2028-09-06"]


@pytest.mark.parametrize(
    ("before", "odd", "form"),
    [
        (_INTEGERS, "확인 필요", "정수, 2,147,483,647까지"),
        (_AMOUNTS, "협의", "숫자, 정수 6자리와 소수 2자리까지"),
        (_DAYS, "미정", "날짜"),
        (_ANSWERS, "모름", "예/아니오"),
    ],
)
def test_value_that_does_not_fit(db: AppendDb, before: Sequence[str], odd: str, form: str) -> None:
    result = _append(db, before, [odd, *before[1:]])

    if db.engine == "sqlite":
        # SQLite는 형식이 다른 값도 받으므로 행을 버리지 않고 알리기만 한다.
        named = form.partition(",")[0]
        assert saved(result) == {"값": (12, 0)}
        assert _notices(result) == [
            f"`값` 표의 `열` 열({named})에 맞지 않는 값 1개를 파일에 적힌 그대로 저장했습니다."
        ]
        assert _appended(db, 1) == [odd]
        return
    assert saved(result) == {"값": (11, 1)}
    assert _notices(result) == [
        f"`값` 표의 `열` 열({form})에 맞지 않는 값이 든 1행은 저장하지 않았습니다. 이 파일의 값을 "
        "모두 저장하려면 새 DB에 이 파일부터 저장해 보세요."
    ]
    assert db.rows(
        'SELECT "error_category", "error_column", "error_detail" FROM "_etl_quarantine_rows"'
    ) == [("cast_error", "열", f"이미 있는 열의 형식({form})에 맞지 않는 값")]


def test_rounding_is_announced(db: AppendDb) -> None:
    result = _append(db, _AMOUNTS, ["0.125", "0.375", *_AMOUNTS[2:]])

    if db.engine == "sqlite":
        assert (_notices(result), _appended(db, 2)) == ([], [0.125, 0.375])
        return
    assert _notices(result) == [
        "`값` 표의 `열` 열(숫자, 정수 6자리와 소수 2자리까지)에는 값 2개를 반올림해 저장했습니다."
    ]
    assert [str(value) for value in _appended(db, 2)] == ["0.13", "0.38"]


def test_only_saved_values_are_counted(db: AppendDb) -> None:
    header = "번호,열,수량"
    first = [f"{100 + i},{amount},{i + 1}" for i, amount in enumerate(_AMOUNTS)]
    db.load(db.write(first, header=header, name="값"))

    # 첫 행은 `수량`이 비었고 셋째 행은 `수량`이 숫자가 아니라서 저장하지 않는다.
    rows = ["500,0.125,", "501,0.375,3", "502,0.625,확인 필요"]
    result = db.load(db.write(rows, header=header, name="값"))

    if db.engine == "sqlite":
        assert saved(result) == {"값": (2, 1)}
        return
    assert saved(result) == {"값": (1, 2)}
    rounded, refused = sorted(_notices(result), key=lambda notice: "저장하지" in notice)
    assert "`열` 열(숫자, 정수 6자리와 소수 2자리까지)에는 값 1개를 반올림해" in rounded
    assert "`수량` 열(정수, 2,147,483,647까지)에 맞지 않는 값이 든 1행은" in refused


def test_times_cut_from_a_date_column_are_announced(db: AppendDb) -> None:
    result = _append(db, _DAYS, _MOMENTS)

    if db.engine == "sqlite":
        assert (_notices(result), _appended(db, 1)) == ([], ["2031-01-10T10:30:00"])
        return
    assert _notices(result) == ["`값` 표의 `열` 열(날짜)에는 값 12개를 시각을 빼고 저장했습니다."]
    assert _appended(db, 1) == ["2031-01-10"]


def test_only_postgres_limits_the_length_of_text(db: AppendDb) -> None:
    long = "가" * 90

    result = _append(db, _NOTES, [long, *_NOTES[1:]])

    if db.engine == "postgres":
        assert saved(result) == {"값": (11, 1)}
        assert "열(글자, 25자까지)에 맞지 않는 값이 든 1행" in _notices(result)[0]
        return
    assert (saved(result), _notices(result)) == ({"값": (12, 0)}, [])
    assert _appended(db, 1) == [long]


def test_one_bad_value_stops_a_load_that_must_be_whole(db: AppendDb) -> None:
    whole = SchemaOverrideSpec(orphan_policy=OrphanPolicy.REJECT_ALL)

    result = _append(db, _INTEGERS, ["확인 필요", *_INTEGERS[1:]], overrides=whole)

    if db.engine == "sqlite":
        assert (result.status, db.count("값")) == ("succeeded", 24)
        return
    assert (result.status, db.count("값")) == ("failed", 12)
    assert "이미 있는 열의 형식(정수, 2,147,483,647까지)에 맞지 않는 값" in result.warnings[-1]


def test_without_management_tables(db: AppendDb) -> None:
    result = _append(db, _INTEGERS, ["확인 필요", *_INTEGERS[1:]], overrides=_PLAIN)

    if db.engine == "sqlite":
        assert (saved(result), len(_notices(result))) == ({"값": (12, 0)}, 1)
        return
    assert saved(result) == {"값": (11, 1)}
    # 격리함 표가 없는데 거기에 두었다고 알리면 안 된다.
    assert result.warnings[-1] == (
        "변환·제약 오류 행 1건은 저장하지 않았습니다. 관리 표를 만들지 않는 설정이라 격리함에도 "
        "남지 않습니다."
    )


def test_same_file_is_still_recognised(db: AppendDb) -> None:
    db.load(_values(db, _INTEGERS, 100))
    notes = _values(db, [*_INTEGERS[:11], "1.0"], 500)

    results = [db.load(notes), db.load(notes)]

    assert [result.status for result in results] == ["succeeded", "skipped_duplicate"]
    assert db.count("값") == 24
    # 앞 표에 맞춰 저장해도 파일의 모양이 달라진 것은 그대로 알린다.
    assert results[0].tables[0].schema_drift_detected


def test_dictionary_describes_the_column_as_it_is(db: AppendDb) -> None:
    _append(db, _DAYS, ["미정", *_DAYS[1:]])

    described = db.rows(
        'SELECT "db_type", "transform_rule" FROM "_etl_column_registry" '
        "WHERE \"target_column\" = '열'"
    )
    assert sorted(described) == [("date", "parse_iso_temporal"), ("date", "parse_korean_date")]


_SHORT_NUMBERS = {
    "sqlite": "INTEGER PRIMARY KEY AUTOINCREMENT",
    "duckdb": "INTEGER PRIMARY KEY DEFAULT nextval('순번')",
    "postgres": "INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY",
}


def test_number_column_is_not_described_as_a_value_of_the_file(db: AppendDb) -> None:
    if db.engine == "duckdb":
        db.run('CREATE SEQUENCE "순번"')
    db.run(f'CREATE TABLE "값" ("값_id" {_SHORT_NUMBERS[db.engine]}, "코드" VARCHAR(10))')

    db.load(db.write(["가", "나", "가"], header="코드", name="값"))

    assert db.rows(
        'SELECT "source_column", "transform_rule" FROM "_etl_column_registry" '
        "WHERE \"target_column\" = '값_id'"
    ) == [("__surrogate__", "generated_always_as_identity")]


def test_blank_and_number_in_a_required_column(db: AppendDb) -> None:
    db.load(_values(db, _INTEGERS, 100))
    assert "열" in db.required_columns("값")

    result = db.load(_values(db, ["1.0", "", "2.0", "3.0"], 500))

    assert (saved(result), _notices(result)) == ({"값": (3, 1)}, [])


# ── 대표 키와 표 연결 ─────────────────────────────────────────────────────


def _members(db: AppendDb, keys: Sequence[str], prefix: str = "이름") -> Path:
    rows = [f"{key},{prefix}{i}" for i, key in enumerate(keys)]
    return db.write(rows, header="회원번호,이름표", name="회원")


def _orders(db: AppendDb, keys: Sequence[str]) -> Path:
    rows = [f"{5000 + i},{keys[i % len(keys)]},{i % 4 + 1}" for i in range(24)]
    return db.write(rows, header="주문번호,회원번호,수량")


def _recorded_type(db: AppendDb, table: str, column: str) -> str:
    ((recorded,),) = db.rows(
        'SELECT "db_type" FROM "_etl_column_registry" '
        f"WHERE \"target_table\" = '{table}' AND \"target_column\" = '{column}'"
    )
    return str(recorded)


def test_numbers_match_the_codes_of_a_text_key(db: AppendDb) -> None:
    db.load(_members(db, ["M001", "M002", "103", "M004"]))

    result = db.load(_members(db, ["103", "104", "105"], "새이름"))

    assert (saved(result), _notices(result)) == ({"회원": (3, 0)}, [])
    assert db.rows('SELECT * FROM (SELECT "회원번호", "이름표" FROM "회원") t ORDER BY 1') == [
        ("103", "새이름0"),
        ("104", "새이름1"),
        ("105", "새이름2"),
        ("M001", "이름0"),
        ("M002", "이름1"),
        ("M004", "이름3"),
    ]


def test_codes_do_not_enter_a_number_key(db: AppendDb) -> None:
    db.load(_members(db, ["101", "102", "103", "104"]))

    result = db.load(_members(db, ["M001", "102", "M003"], "새이름"))

    # 정수 대표 키는 SQLite에서도 정수만 받는다.
    assert saved(result) == {"회원": (1, 2)}
    assert "`회원번호` 열(정수" in _notices(result)[0]
    assert db.rows('SELECT "이름표" FROM "회원" WHERE "회원번호" = 102') == [("새이름1",)]
    assert db.count("회원") == 4


def test_keys_that_become_the_same_value_of_the_table_stop(db: AppendDb) -> None:
    db.load(_members(db, ["101", "102", "103", "104"]))
    # `M001` 때문에 이 파일의 번호는 글자로 읽히지만, 표에 넣을 때는 둘 다 정수 105가 된다.
    more = _members(db, ["105", "+105", "M001", "106"], "새이름")

    with pytest.raises(InputError, match=r"`회원번호` 값으로 행을 구분하는데.*행이 1개"):
        db.load(more)

    assert db.count("회원") == 4
    assert db.rows('SELECT "status" FROM "_etl_load_batches"') == [("succeeded",)]


@pytest.mark.parametrize(
    ("before", "kind"),
    [(["30000000001", "30000000002"], "bigint"), (["M001", "M002"], "varchar")],
    ids=["큰정수", "코드"],
)
def test_new_table_takes_the_type_of_the_key_it_points_to(
    db: AppendDb, before: Sequence[str], kind: str
) -> None:
    db.load(_members(db, before))
    keys = ["101", "102", "103", "104", "105", "106"]

    # 두 파일의 `회원번호`는 정수지만 앞서 만든 키는 형식이 다르다.
    result = db.load(_members(db, keys), _orders(db, keys))

    assert saved(result) == {"회원": (6, 0), "주문": (24, 0)}
    ((joined,),) = db.rows(
        'SELECT COUNT(*) FROM "주문" o JOIN "회원" m ON o."회원번호" = m."회원번호"'
    )
    assert joined == 24
    assert _recorded_type(db, "주문", "회원번호").startswith((kind, "text"))


def test_own_type_comes_before_the_type_of_the_parent(db: AppendDb) -> None:
    db.run(
        'CREATE TABLE "회원" ("회원번호" VARCHAR(10) PRIMARY KEY, "이름표" VARCHAR(10))',
        'CREATE TABLE "주문" ("주문번호" INTEGER PRIMARY KEY, "회원번호" INTEGER, "수량" INTEGER)',
    )
    keys = ["101", "102", "103", "104", "105", "106"]

    result = db.load(_members(db, keys), _orders(db, keys))

    assert saved(result) == {"회원": (6, 0), "주문": (24, 0)}
    assert _recorded_type(db, "주문", "회원번호") == "int"


def test_piece_that_does_not_fit_leaves_the_row_in(db: AppendDb) -> None:
    db.run(
        'CREATE TABLE "거래" ("거래번호" VARCHAR(40) PRIMARY KEY, "금액" INTEGER, '
        '"거래번호_cat_0" INTEGER)'
    )
    rows = [f"TX-BR{i % 6 + 1:02d}-{i:04d},{i * 10}" for i in range(1, 61)]

    result = db.load(db.write(rows, header="거래번호,금액", name="거래"))

    # 떼어 낸 조각이 맞지 않아도 원래 값은 `거래번호`에 있다.
    assert saved(result) == {"거래": (60, 0)}
    if db.engine == "sqlite":
        assert "값 60개를 파일에 적힌 그대로 저장했습니다" in _notices(result)[0]
        assert db.rows('SELECT MIN("거래번호_cat_0") FROM "거래"') == [("BR01",)]
        return
    assert (
        "열(정수, 2,147,483,647까지)에 맞지 않는 값 60개를 비워 두었습니다."
        in (_notices(result)[0])
    )


# ── 가린 값 ──────────────────────────────────────────────────────────────


def test_masked_text_enters_a_text_column(db: AppendDb) -> None:
    db.load(_values(db, _NOTES, 100))

    db.load(_values(db, _NOTES, 500), overrides=choose("값", "열", masking=MaskingPolicy.MASK))

    assert db.count("값") == 24
    assert set(_appended(db)).isdisjoint(_NOTES)


@pytest.mark.parametrize("policy", [MaskingPolicy.MASK, MaskingPolicy.HASH])
@pytest.mark.parametrize(
    ("before", "form"), [(_DAYS, "날짜"), (_INTEGERS, "정수")], ids=["날짜", "정수"]
)
def test_protected_text_does_not_enter_another_type(
    db: AppendDb, before: Sequence[str], form: str, policy: MaskingPolicy
) -> None:
    db.load(_values(db, before, 100))
    more = _values(db, before, 500)
    protected = choose("값", "열", masking=policy)

    if db.engine == "sqlite":
        db.load(more, overrides=protected)
        assert db.count("값") == 24
        return
    with pytest.raises(
        InputError, match=rf"`열` 열은 앞서 {form} 형식으로 저장해서 가린 값을 넣을 수 없습니다"
    ):
        db.load(more, overrides=protected)
    assert db.count("값") == 12
    assert db.rows('SELECT "status" FROM "_etl_load_batches"') == [("succeeded",)]
