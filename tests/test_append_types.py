"""How a value of a file is read for a column an earlier load already typed."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Any

import pytest

from autoetl.contracts import (
    ColumnMapping,
    DeduplicationRule,
    IncrementMode,
    MaskingPolicy,
    NullHandling,
    PhysicalType,
    TableLoadStrategy,
    TargetColumn,
    TargetTable,
)
from autoetl.core.append_types import Fit, fit_notices, follow_stored_types
from autoetl.core.split_rules import SplitRule
from autoetl.core.stored_tables import ColumnType, StoredTable, parse_column_type

_TEXT, _INT, _DECIMAL, _FLOAT = (
    PhysicalType.STRING,
    PhysicalType.INTEGER,
    PhysicalType.DECIMAL,
    PhysicalType.FLOAT,
)
_YES_NO, _DATE, _MOMENT = PhysicalType.BOOLEAN, PhysicalType.DATE, PhysicalType.TIMESTAMP
_KST = timezone(timedelta(hours=9))


def _type(label: str) -> ColumnType:
    found = parse_column_type(label)
    assert found is not None
    return found


def _sqlite(label: str) -> ColumnType:
    """SQLite 열: 자릿수를 지키지 않고 형식이 다른 값도 받는다."""
    found = _type(label)
    size = (63,) if found.kind is PhysicalType.INTEGER else ()
    return replace(found, size=size, flexible=True)


@pytest.mark.parametrize(
    ("label", "source", "text", "value"),
    [
        # 정수 열: 쉼표와 통화 표시는 떼고, 1.0은 1로 읽는다.
        ("int", _TEXT, "1,000원", 1000),
        ("int", _DECIMAL, "3.0", 3),
        ("int", _INT, "2147483647", 2147483647),
        ("bigint", _INT, "2147483648", 2147483648),
        ("int", _FLOAT, "1.5e3", 1500),
        ("int", _YES_NO, "예", 1),
        ("int", _YES_NO, "0", 0),
        # 숫자 열
        ("decimal(7, 1)", _TEXT, "₩1,234.5", Decimal("1234.5")),
        ("decimal(7, 1)", _YES_NO, "N", Decimal("0.0")),
        ("decimal(7, 1)", _TEXT, "999999.94", Decimal("999999.9")),
        ("numeric", _TEXT, "123456789.123456789", Decimal("123456789.123456789")),
        ("double precision", _TEXT, "2.5e-3", 0.0025),
        ("real", _DECIMAL, "$1,000.5", 1000.5),
        # 예/아니오 열
        ("boolean", _INT, "1", True),
        ("boolean", _TEXT, "아니오", False),
        # 날짜와 시각
        ("date", _TEXT, "2031년 1월 9일", date(2031, 1, 9)),
        ("date", _INT, "20310109", date(2031, 1, 9)),
        ("date", _DATE, "47000", date(2028, 9, 4)),
        ("date", _MOMENT, "2031-01-09 00:00", date(2031, 1, 9)),
        ("time", _TEXT, "10:30", time(10, 30)),
        ("timestamp", _DATE, "2031.1.9", datetime(2031, 1, 9)),
        ("timestamp", _TEXT, "2031-01-09 10:30", datetime(2031, 1, 9, 10, 30)),
        ("timestamptz", _TEXT, "2031-01-09T10:30+09:00", datetime(2031, 1, 9, 10, 30, tzinfo=_KST)),
        # 글자 열은 파일에 적힌 모양을 지킨다.
        ("varchar(25)", _DECIMAL, " 1,000 ", "1,000"),
        ("text", _DATE, "2031.1.9", "2031.1.9"),
        ("text", _YES_NO, "예", "예"),
        ("varchar(4)", _TEXT, " 가 ", " 가 "),
    ],
)
def test_value_takes_the_form_of_the_column(
    label: str, source: PhysicalType, text: str, value: Any
) -> None:
    ok, found, note = Fit(_type(label), source).value(text)

    assert (ok, found) == (True, value)
    assert type(found) is type(value)
    # 반올림한 값에만 알릴 말이 붙는다.
    assert note == ("에는 값 {count:,}개를 반올림해 저장했습니다." if text == "999999.94" else "")


@pytest.mark.parametrize(
    ("label", "source", "text"),
    [
        ("int", _TEXT, "확인 필요"),
        ("int", _DECIMAL, "1.5"),
        ("smallint", _INT, "32768"),
        ("int", _INT, "2147483648"),
        ("int", _INT, "-2147483649"),
        ("bigint", _INT, "9223372036854775808"),
        # 글자로 읽은 `007`은 코드라서 7과 다르고, `1E3`도 1000이 아닐 수 있다.
        ("int", _TEXT, "007"),
        ("decimal(7, 1)", _TEXT, "-007"),
        ("int", _TEXT, "1E3"),
        ("decimal(7, 1)", _DECIMAL, "999999.95"),
        ("double precision", _TEXT, "NaN"),
        ("double precision", _TEXT, "1e999"),
        ("double precision", _DECIMAL, "9" * 400),
        ("boolean", _INT, "2"),
        ("date", _TEXT, "미정"),
        ("date", _INT, "47000"),
        ("time", _INT, "10"),
        ("time", _MOMENT, "2031-01-09 10:30"),
        ("timestamp", _INT, "2031"),
        ("timestamp", _INT, "20310109110"),
        ("timestamp", _TEXT, "2031-01-09T10:30+09:00"),
        ("varchar(4)", _TEXT, "가나다라마"),
    ],
)
def test_value_that_would_change_is_refused(label: str, source: PhysicalType, text: str) -> None:
    fit = Fit(_type(label), source)

    assert fit.value(text) == (False, None, f"이미 있는 열의 형식({fit.form})에 맞지 않는 값")


def test_value_rounded_to_zero_has_no_sign() -> None:
    _, found, _ = Fit(_type("decimal(7, 1)"), _TEXT).value("-0.04")

    assert str(found) == "0.0"


def test_time_is_cut_from_a_date_column_with_a_notice() -> None:
    assert Fit(_type("date"), _MOMENT).value("2031-01-09 10:30") == (
        True,
        date(2031, 1, 9),
        "에는 값 {count:,}개를 시각을 빼고 저장했습니다.",
    )


@pytest.mark.parametrize(
    ("label", "source", "text", "value"),
    [
        ("int", _TEXT, "1,000", 1000),
        ("int", _TEXT, "1.5", 1.5),
        ("decimal(7, 1)", _TEXT, "1,000", 1000.0),
        ("boolean", _TEXT, "예", 1),
        ("date", _TEXT, "2031.1.9", "2031-01-09"),
        ("timestamp", _TEXT, "2031.1.9", "2031-01-09T00:00:00"),
    ],
)
def test_sqlite_column_gets_the_form_its_values_have(
    label: str, source: PhysicalType, text: str, value: Any
) -> None:
    ok, found, note = Fit(_sqlite(label), source).value(text)

    assert (ok, found, note) == (True, value, "")
    assert type(found) is type(value)


@pytest.mark.parametrize(
    ("label", "text"),
    [("int", "확인 필요"), ("boolean", "모름"), ("date", "2031-01-09 10:30"), ("date", "007")],
)
def test_sqlite_column_keeps_other_values_as_written(label: str, text: str) -> None:
    assert Fit(_sqlite(label), _TEXT).value(text) == (
        True,
        text,
        "에 맞지 않는 값 {count:,}개를 파일에 적힌 그대로 저장했습니다.",
    )


@pytest.mark.parametrize("text", ["007", "-01.5", "1e3", "2.5E+3", "9223372036854775808"])
@pytest.mark.parametrize("label", ["int", "boolean"])
def test_sqlite_would_rewrite_these_so_they_are_refused(label: str, text: str) -> None:
    ok, found, _ = Fit(_sqlite(label), _TEXT).value(text)

    assert (ok, found) == (False, None)


def test_piece_of_another_column_is_left_blank_instead_of_refused() -> None:
    fit = Fit(_type("int"), _TEXT, piece=True)

    # 원래 값이 다른 열에 그대로 있으므로 조각의 `007`은 7로 적어도 된다.
    assert fit.value("007") == (True, 7, "")
    assert fit.value("A07") == (
        True,
        None,
        "에 맞지 않는 값 {count:,}개를 비워 두었습니다.",
    )


@pytest.mark.parametrize(
    ("known", "fitted"),
    [
        pytest.param("거래", ["지점코드"], id="existing-table"),
        # 새 표에 저장하는 조각은 새 DB에 저장할 때와 같이 다룬다.
        pytest.param("지점", [], id="new-table-that-links-to-an-existing-one"),
    ],
)
def test_piece_of_an_existing_table_is_always_fitted(known: str, fitted: list[str]) -> None:
    name, label = "지점코드", "varchar(24)"
    piece = TargetColumn(
        name=name,
        physical_type=_TEXT,
        source_columns=["거래번호"],
        nullable=True,
        foreign_key="지점(지점코드)",
    )
    mapping = ColumnMapping(
        source_column="거래번호",
        target_table="거래",
        target_column=name,
        transform=SplitRule(r"^TX\-([A-Z]{2})$", 1).text,
        type_cast=label,
        null_handling=NullHandling.NULL,
    )
    plan = TableLoadStrategy(
        source_table="거래",
        target_table="거래",
        load_order_index=0,
        increment_mode=IncrementMode.APPEND,
        deduplication=DeduplicationRule(enabled=False),
        expected_row_count=1,
        column_mappings=[mapping],
    )
    stored = {
        known: StoredTable(name=known, types={name: label}, column_types={name: _type(label)})
    }

    found = follow_stored_types(
        stored, TargetTable(name="거래", columns=[piece]), plan, {name: MaskingPolicy.NONE}
    )

    assert list(found.fits) == fitted


@pytest.mark.parametrize(
    ("label", "form"),
    [
        ("int", "정수, 2,147,483,647까지"),
        ("bigint", "정수"),
        ("decimal(7, 1)", "숫자, 정수 6자리와 소수 1자리까지"),
        ("decimal(5)", "숫자, 정수 5자리까지"),
        ("numeric", "숫자"),
        ("double precision", "숫자"),
        ("boolean", "예/아니오"),
        ("date", "날짜"),
        ("time", "시각"),
        ("timestamp", "날짜와 시각"),
        ("varchar(1200)", "글자, 1,200자까지"),
        ("text", "글자"),
    ],
)
def test_notice_names_the_form_of_the_column(label: str, form: str) -> None:
    fits = {"열": Fit(_type(label), _TEXT)}

    assert fit_notices("값", fits, {("열", "에 맞지 않는 값 {count:,}개"): 1234}) == [
        f"`값` 표의 `열` 열({form})에 맞지 않는 값 1,234개"
    ]
