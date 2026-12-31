"""열이 같은 파일을 한 표로 잇고, 다시 나누는 일."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from autoetl.core.errors import InputError
from autoetl.folder.data_store import SOURCE_COLUMN, DataStore
from autoetl.folder.masking import hide_row
from tests._folder_helpers import STOCK, Desk, names, write_docx, write_xlsx

READ_ONLY = sqlite3.OperationalError("attempt to write a readonly database")


@pytest.fixture
def desk(tmp_path: Path) -> Desk:
    return Desk(tmp_path)


def _two_months(desk: Desk) -> str:
    desk.put_sales("매출_1월.csv", range(1, 6))
    desk.put_sales("매출_2월.csv", range(6, 9))
    desk.tidy()
    question = desk.ask("join")
    assert question.items == ("매출_1월.csv", "매출_2월.csv")
    assert question.suggested_name == "매출"
    return question.id


def _per_file(desk: Desk, table: str = "매출") -> dict[str, int]:
    return dict(desk.rows(f'SELECT "{SOURCE_COLUMN}", count(*) FROM "{table}" GROUP BY 1'))


def test_joining_is_asked_once_and_remembered(desk: Desk) -> None:
    asked = _two_months(desk)
    assert desk.user_tables() == {"매출_1월", "매출_2월"}

    desk.sync.answer(asked, "together")
    assert names(desk.tidy()) == {"매출": ("매출_1월.csv", "매출_2월.csv")}
    assert desk.user_tables() == {"매출"}

    desk.put_sales("매출_3월.csv", [9])
    report = desk.tidy()
    assert not report.questions
    assert _per_file(desk) == {"매출_1월.csv": 5, "매출_2월.csv": 3, "매출_3월.csv": 1}
    assert desk.user_tables() == {"매출"}


def test_apart_is_remembered_and_can_be_changed(desk: Desk) -> None:
    asked = _two_months(desk)
    desk.sync.answer(asked, "apart")
    desk.put_sales("매출_3월.csv", [9])
    report = desk.tidy()
    assert not report.questions
    assert desk.user_tables() == {"매출_1월", "매출_2월", "매출_3월"}
    assert [(one.id, one.choice) for one in report.answers] == [(asked, "apart")]

    desk.sync.answer(asked, "together", name="월별 매출")
    report = desk.tidy()
    assert set(names(report)) == {"월별_매출"}
    assert _per_file(desk, "월별_매출") == {"매출_1월.csv": 5, "매출_2월.csv": 3, "매출_3월.csv": 1}
    with pytest.raises(InputError, match="이름을 바꾸려면"):
        desk.sync.answer(asked, "together", name="다른 이름")


def test_splitting_gives_back_the_same_tables(desk: Desk) -> None:
    asked = _two_months(desk)
    schema = "SELECT name, sql FROM sqlite_master WHERE name LIKE '매출%' ORDER BY name"
    rows = 'SELECT "날짜", "상품", "금액" FROM "매출_1월" ORDER BY 1'
    schema_before, rows_before = desk.rows(schema), desk.rows(rows)
    desk.sync.answer(asked, "together")
    desk.tidy()
    desk.sync.answer(asked, "apart")
    # 파일을 다시 읽기 전에도 표는 나뉘어 있다.
    assert desk.user_tables() == {"매출_1월", "매출_2월"}
    assert desk.rows(rows) == rows_before
    desk.tidy()

    assert desk.rows(schema) == schema_before
    assert desk.rows(rows) == rows_before
    assert desk.rows('SELECT DISTINCT "target_table" FROM "_etl_column_registry" ORDER BY 1') == [
        ("매출_1월",),
        ("매출_2월",),
    ]


def test_a_joined_file_is_replaced_and_removed_alone(desk: Desk) -> None:
    desk.sync.answer(_two_months(desk), "together")
    desk.put_sales("매출_1월.csv", [1, 2])
    desk.tidy()
    assert _per_file(desk) == {"매출_1월.csv": 2, "매출_2월.csv": 3}

    (desk.folder / "매출_2월.csv").unlink()
    desk.tidy()
    assert _per_file(desk) == {"매출_1월.csv": 2, "매출_2월.csv": 3}
    desk.sync.answer("gone", "remove")
    assert _per_file(desk) == {"매출_1월.csv": 2}

    # 열이 달라진 파일은 이은 표에서 빠져 제 표를 갖는다.
    desk.put("매출_1월.csv", "날짜,지점\n2031-01-01,가\n2031-01-02,나\n")
    assert names(desk.tidy()) == {"매출_1월": ("매출_1월.csv",)}
    assert desk.user_tables() == {"매출_1월"}

    # 답은 남아 있어 같은 열의 파일이 다시 오면 묻지 않고 잇는다.
    desk.put_sales("매출_4월.csv", [1])
    report = desk.tidy()
    assert not report.questions
    assert names(report)["매출"] == ("매출_4월.csv",)


def test_a_renamed_file_moves_its_rows(desk: Desk) -> None:
    desk.sync.answer(_two_months(desk), "together")
    (desk.folder / "매출_2월.csv").rename(desk.folder / "매출_이월.csv")
    desk.tidy()
    assert _per_file(desk) == {"매출_1월.csv": 5, "매출_이월.csv": 3}


def test_values_are_not_changed_by_joining(desk: Desk) -> None:
    desk.put("코드_1.csv", "번호,코드\n1,10\n2,20\n3,30\n")
    desk.put("코드_2.csv", "번호,코드\n4,007\n5,08\n6,A9\n")
    desk.tidy()
    desk.sync.answer(desk.ask("join").id, "together")
    report = desk.tidy()
    (table,) = report.tables
    values = [
        str(row[0]) for row in desk.rows(f'SELECT "코드" FROM "{table.name}" ORDER BY "번호"')
    ]
    assert values == ["10", "20", "30", "007", "08", "A9"]


def _joined_values(desk: Desk, **files: str) -> list[object]:
    for name, values in files.items():
        rows = "".join(f"{name}{n},{value}\n" for n, value in enumerate(values.split()))
        desk.put(f"값_{name}.csv", "번호,값\n" + rows)
        desk.tidy()
        if any(question.kind == "join" for question in desk.report().questions):
            desk.sync.answer(desk.ask("join").id, "together")
    (table,) = desk.tidy().tables
    return [value for (value,) in desk.rows(f'SELECT "값" FROM "{table.name}" ORDER BY "번호"')]


@pytest.mark.parametrize("first", ["whole", "parts"])
def test_long_integers_survive_a_file_with_decimals(desk: Desk, first: str) -> None:
    files = {"whole": "9007199254740993 5 6", "parts": "0.5 1.25 2.75"}
    order = sorted(files, key=lambda name: name != first)
    values = _joined_values(desk, **{name: files[name] for name in order})
    assert sorted(map(str, values)) == ["0.5", "1.25", "2.75", "5", "6", "9007199254740993"]


def test_long_decimals_survive_a_file_with_words(desk: Desk) -> None:
    values = _joined_values(
        desk, a="37.56653512345679 1.5 2.5", b="9007199254740993 5 6", c="모름 없음 다름"
    )
    assert "37.56653512345679" in values
    assert "9007199254740993" in values
    assert "모름" in values


def test_columns_in_another_order_and_case_are_the_same_columns(desk: Desk) -> None:
    desk.put("a_1.csv", "Item,Price\nx1,1\nx2,2\n")
    desk.put("a_2.csv", "price,item\n3,x3\n4,x4\n")
    desk.tidy()
    desk.sync.answer(desk.ask("join").id, "together")
    (table,) = desk.tidy().tables
    assert desk.rows(f'SELECT "Item", "Price" FROM "{table.name}" ORDER BY 2') == [
        ("x1", 1),
        ("x2", 2),
        ("x3", 3),
        ("x4", 4),
    ]


def test_a_column_masked_in_one_file_is_masked_in_all(desk: Desk) -> None:
    phones = "".join(f"{n},010-0000-{n:04}\n" for n in range(1, 9))
    desk.put("고객_1.csv", "번호,연락\n" + phones)
    desk.put("고객_2.csv", "번호,연락\n21,02-000-1234\n22,없음\n23,메일로\n24,김가나 과장에게\n")
    report = desk.tidy()
    masked = {table.name: table.masked_columns for table in report.tables}
    assert masked == {"고객_1": ("연락",), "고객_2": ()}

    desk.sync.answer(desk.ask("join").id, "together")
    desk.tidy()
    stored = str(desk.rows('SELECT "연락" FROM "고객"'))
    assert "02-000-1234" not in stored
    assert "김가나" not in stored

    # 나중에 온 파일도 같은 열을 가린다.
    desk.put("고객_3.csv", "번호,연락\n31,박다라 대리에게\n32,없음\n33,메일로\n")
    report = desk.tidy()
    assert names(report) == {"고객": ("고객_1.csv", "고객_2.csv", "고객_3.csv")}
    assert "박다라" not in str(desk.rows('SELECT "연락" FROM "고객"'))


def test_a_new_file_that_masks_more_makes_the_others_follow(desk: Desk) -> None:
    for number in (1, 2):
        desk.put(f"문의_{number}.csv", f"번호,연락\n{number}1,메일로\n{number}2,02-000-1234\n")
    desk.tidy()
    desk.sync.answer(desk.ask("join").id, "together")
    desk.tidy()
    assert "02-000-1234" in str(desk.rows('SELECT "연락" FROM "문의"'))

    phones = "".join(f"3{n},010-0000-{n:04}\n" for n in range(1, 9))
    desk.put("문의_3.csv", "번호,연락\n" + phones)
    desk.tidy()
    assert "02-000-1234" not in str(desk.rows('SELECT "연락" FROM "문의"'))


PHONES = "번호,연락\n" + "".join(f"3{n},010-0000-{n:04}\n" for n in range(1, 9))
MIXED = "번호,연락\n11,메일로\n12,02-000-1234\n13,없음\n"


def _keep_deleted(desk: Desk, path: str) -> None:
    (desk.folder / path).unlink()
    desk.tidy()
    desk.sync.answer("gone", "keep")


@pytest.mark.parametrize("joined_first", [False, True])
def test_a_kept_file_is_masked_like_the_others(desk: Desk, joined_first: bool) -> None:
    # 폴더에서 지우고 남겨 둔 파일은 다시 읽을 수 없으므로 넣어 둔 값을 가린다.
    desk.put("문의_1.csv", MIXED)
    if joined_first:
        desk.put("문의_2.csv", "번호,연락\n21,메일로\n22,없음\n23,전화\n")
        desk.tidy()
        desk.sync.answer(desk.ask("join").id, "together")
    desk.tidy()
    _keep_deleted(desk, "문의_1.csv")
    assert b"02-000-1234" in desk.workspace.data_db.read_bytes()

    desk.put("문의_3.csv", PHONES)
    desk.tidy()
    if not joined_first:
        desk.sync.answer(desk.ask("join").id, "together")
    report = desk.tidy()
    assert [table.masked_columns for table in report.tables] == [("연락",)]
    assert b"02-000-1234" not in desk.workspace.data_db.read_bytes()
    assert _per_file(desk, "문의")["문의_1.csv"] == 3
    assert desk.rows(
        'SELECT DISTINCT "masking_policy" FROM "_etl_column_registry" '
        "WHERE \"source_column\" = '연락'"
    ) == [("mask",)]


def test_a_key_column_can_be_masked_when_joining(desk: Desk) -> None:
    # 대표 키가 된 정수 열에는 가린 글자를 넣을 수 없다. 이은 표에는 대표 키가 없다.
    desk.put("명부_1.csv", "연락,등급\n11,A\n12,B\n13,A\n")
    desk.tidy()
    assert "PRIMARY KEY" in str(desk.rows("SELECT sql FROM sqlite_master WHERE name = '명부_1'"))
    _keep_deleted(desk, "명부_1.csv")
    phones = "".join(f"010-0000-{n:04},A\n" for n in range(1, 9))
    desk.put("명부_2.csv", "연락,등급\n" + phones)
    desk.tidy()
    desk.sync.answer(desk.ask("join").id, "together")
    desk.tidy()
    assert _per_file(desk, "명부") == {"명부_1.csv": 3, "명부_2.csv": 8}
    kept = desk.rows(f'SELECT "연락" FROM "명부" WHERE "{SOURCE_COLUMN}" = \'명부_1.csv\'')
    assert not {"11", "12", "13"} & {str(value) for (value,) in kept}


def test_rows_set_aside_are_masked_too(desk: Desk) -> None:
    policies = {"연락": "mask", "이메일": "hash"}
    row = '{"번호": "1", "연락": "02-000-1234", "이메일": "a@example.com", "비고": null}'
    hidden = json.loads(hide_row(row, policies, b"key"))
    assert hidden["번호"] == "1"
    assert hidden["비고"] is None
    assert hidden["연락"] == "02******34"
    assert hidden["이메일"].startswith("h_")


def test_joining_does_not_mask_when_masking_is_off(desk: Desk) -> None:
    desk.put("문의_1.csv", PHONES)
    desk.tidy()
    _keep_deleted(desk, "문의_1.csv")
    desk.sync = desk.another(mask_personal=False)
    desk.put("문의_2.csv", MIXED)
    desk.tidy()
    desk.sync.answer(desk.ask("join").id, "together")
    desk.tidy()
    desk.put("문의_3.csv", MIXED.replace("없음", "010-0000-0009"))
    desk.tidy()
    stored = str(desk.rows('SELECT "연락" FROM "문의"'))
    assert "02-000-1234" in stored
    assert "010-0000-0009" in stored


def test_joining_waits_for_the_right_masking_key(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    for number in (1, 2):
        people = "".join(f"user{n}@{number}.example.com,A\n" for n in range(9))
        desk.put(f"고객_{number}.csv", "이메일,등급\n" + people)
    desk.tidy()
    asked = desk.ask("join").id
    with monkeypatch.context() as patched:
        patched.setenv("AUTOETL_MASKING_KEY_FILE", str(tmp_path / "새 키.json"))
        with pytest.raises(InputError, match="비밀 키"):
            desk.sync.answer(asked, "together")
    assert desk.ask("join").id == asked
    desk.sync.answer(asked, "together")
    assert set(names(desk.tidy())) == {"고객"}


def test_sheets_of_the_same_shape_can_be_joined(desk: Desk) -> None:
    write_xlsx(desk.folder / "창고.xlsx", 서울=STOCK, 부산=[STOCK[0], ["Q1", "품목", "9"]])
    desk.tidy()
    desk.sync.answer(desk.ask("join").id, "together", name="재고")
    desk.tidy()
    assert _per_file(desk, "재고") == {"창고.xlsx::서울": 8, "창고.xlsx::부산": 1}


def test_tables_without_shared_titles_are_not_asked_about(desk: Desk) -> None:
    # 열이 하나뿐이거나, 제목이 없거나, 대소문자만 다른 제목이 있으면 같은 표라고 볼 수 없다.
    desk.put("가1.csv", "이름표\nx\ny\n")
    desk.put("가2.csv", "이름표\nz\nw\n")
    desk.put("나1.csv", "a,A\n1,2\n3,4\n")
    desk.put("나2.csv", "a,A\n5,6\n7,8\n")
    desk.put("다1.csv", "1,2\n3,4\n5,6\n")
    desk.put("다2.csv", "7,8\n9,10\n11,12\n")
    assert not desk.tidy().questions


def test_a_source_column_of_the_same_name_is_kept(desk: Desk) -> None:
    for number in (1, 2):
        desk.put(f"목록_{number}.csv", f"{SOURCE_COLUMN},쪽\n책{number},1\n글{number},2\n")
    desk.tidy()
    desk.sync.answer(desk.ask("join").id, "together")
    desk.tidy()
    assert desk.rows(f'SELECT "{SOURCE_COLUMN}", "{SOURCE_COLUMN}_2" FROM "목록" ORDER BY 1') == [
        ("글1", "목록_1.csv"),
        ("글2", "목록_2.csv"),
        ("책1", "목록_1.csv"),
        ("책2", "목록_2.csv"),
    ]
    # 다시 이어도 원본 파일 열을 제대로 알아본다.
    desk.put("목록_1.csv", f"{SOURCE_COLUMN},쪽\n책1,3\n")
    desk.tidy()
    assert desk.rows('SELECT count(*) FROM "목록"') == [(3,)]


def test_the_answers_outlive_a_rebuild(desk: Desk) -> None:
    desk.sync.answer(_two_months(desk), "together")
    desk.tidy()
    desk.sync.rebuild()
    report = desk.tidy()
    assert not report.questions
    assert names(report) == {"매출": ("매출_1월.csv", "매출_2월.csv")}


@pytest.mark.parametrize("error", [KeyboardInterrupt(), READ_ONLY])
@pytest.mark.parametrize("choice", ["together", "apart"])
@pytest.mark.parametrize("after", [False, True])
def test_an_answer_cut_short_is_finished_next_time(
    desk: Desk,
    monkeypatch: pytest.MonkeyPatch,
    choice: str,
    after: bool,
    error: BaseException,
) -> None:
    # 폴더에서 지우고 남겨 둔 파일은 다시 읽어서 맞출 수 없다.
    asked = _two_months(desk)
    _keep_deleted(desk, "매출_1월.csv")
    if choice == "apart":
        desk.sync.answer(asked, "together")
        desk.tidy()
    name = "join_tables" if choice == "together" else "split_tables"
    real = getattr(DataStore, name)

    def cut_short(*args: object) -> None:
        if after:
            real(*args)
        raise error

    with monkeypatch.context() as patched:
        patched.setattr(DataStore, name, cut_short)
        with pytest.raises((KeyboardInterrupt, InputError)):
            desk.sync.answer(asked, choice)
        if error is READ_ONLY:
            write_docx(desk.folder / "안내.docx", "지어낸 글")
            assert "쓸 수 없습니다" in desk.sync.run_until_settled().notice
            assert [file.path for file in desk.report().documents] == ["안내.docx"]

    report = desk.tidy()
    assert not report.questions
    assert {table.name: table.rows for table in report.tables} == (
        {"매출": 8} if choice == "together" else {"매출_1월": 5, "매출_2월": 3}
    )
    assert desk.user_tables() == {table.name for table in report.tables}
    if choice == "together":
        assert _per_file(desk) == {"매출_1월.csv": 5, "매출_2월.csv": 3}


@pytest.mark.parametrize(("first", "then"), [("together", "apart"), ("apart", "together")])
def test_changing_an_answer_cut_short_keeps_deleted_files(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, first: str, then: str
) -> None:
    # DB는 답대로 고쳤지만 그것을 적기 전에 꺼졌고, 다시 켜서 반대로 답한다.
    asked = _two_months(desk)
    _keep_deleted(desk, "매출_1월.csv")
    if first == "apart":
        desk.sync.answer(asked, "together")
    name = "join_tables" if first == "together" else "split_tables"
    real = getattr(DataStore, name)

    def cut_short(*args: object) -> None:
        real(*args)
        raise KeyboardInterrupt

    with monkeypatch.context() as patched:
        patched.setattr(DataStore, name, cut_short)
        with pytest.raises(KeyboardInterrupt):
            desk.sync.answer(asked, first)
    desk.sync.answer(asked, then)
    assert {table.name: table.rows for table in desk.tidy().tables} == (
        {"매출": 8} if then == "together" else {"매출_1월": 5, "매출_2월": 3}
    )
    if then == "together":
        assert _per_file(desk) == {"매출_1월.csv": 5, "매출_2월.csv": 3}
    else:
        assert desk.rows('SELECT count(*) FROM "매출_1월"') == [(5,)]


def test_removing_a_file_after_an_answer_cut_short(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = _two_months(desk)
    _keep_deleted(desk, "매출_1월.csv")
    real = DataStore.join_tables

    def cut_short(*args: Any) -> None:
        real(*args)
        raise KeyboardInterrupt

    with monkeypatch.context() as patched:
        patched.setattr(DataStore, "join_tables", cut_short)
        with pytest.raises(KeyboardInterrupt):
            desk.sync.answer(asked, "together")
    desk.sync.answer("gone", "remove", items=["매출_1월.csv"])
    desk.tidy()
    assert _per_file(desk) == {"매출_2월.csv": 3}


def test_nothing_left_to_join(desk: Desk) -> None:
    asked = _two_months(desk)
    desk.sync.answer(asked, "apart")
    for path in ("매출_1월.csv", "매출_2월.csv"):
        (desk.folder / path).unlink()
    desk.tidy()
    desk.sync.answer("gone", "remove")
    with pytest.raises(InputError, match="이을 표가 없습니다"):
        desk.sync.answer(asked, "together")
