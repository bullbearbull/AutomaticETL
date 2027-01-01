"""자료 폴더의 파일을 넣고, 바꾸고, 빼는 일."""

from __future__ import annotations

import os
import sqlite3
import sys
import time
import unicodedata
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from autoetl.core.errors import InputError
from autoetl.docindex import DocumentIndex
from autoetl.folder import data_store, sync
from autoetl.folder.lock import writer_lock
from autoetl.folder.state import FolderState
from tests._folder_helpers import FORM, STOCK, Desk, names, write_docx, write_xlsx


@pytest.fixture
def desk(tmp_path: Path) -> Desk:
    return Desk(tmp_path)


def _indexed(desk: Desk) -> list[str]:
    with closing(sqlite3.connect(desk.workspace.documents_db)) as conn:
        return [row[0] for row in conn.execute("SELECT source_path FROM documents")]


def test_tables_go_to_the_database_and_documents_to_the_index(desk: Desk) -> None:
    desk.put_sales("영업/매출.csv", range(1, 6))
    write_xlsx(desk.folder / "창고.xlsx", 재고=STOCK)
    write_docx(desk.folder / "안내.docx", "지어낸 안내 글입니다.")

    report = desk.tidy()

    assert names(report) == {
        "영업_매출": ("영업/매출.csv",),
        "창고_재고": ("창고.xlsx::재고",),
    }
    assert [table.rows for table in report.tables] == [5, 8]
    assert desk.user_tables() == {"영업_매출", "창고_재고"}
    assert [file.path for file in report.documents] == ["안내.docx"]
    assert _indexed(desk) == [str(desk.folder / "안내.docx")]
    with DocumentIndex(desk.workspace.documents_db) as index:
        assert index.search("안내")
    assert not report.questions
    assert not report.not_loaded


def test_originals_and_the_folder_are_left_as_they_were(desk: Desk) -> None:
    desk.put_sales("매출.csv", range(1, 6))
    desk.put("깨진.xlsx", "엑셀이 아님")
    write_docx(desk.folder / "안내.docx", "지어낸 글")

    def look() -> dict[str, tuple[bytes, int]]:
        return {
            file.name: (file.read_bytes(), file.stat().st_mtime_ns)
            for file in desk.folder.rglob("*")
        }

    before = look()
    desk.tidy()

    assert look() == before
    assert not list(desk.workspace.store.glob("work-*"))


def test_a_file_still_being_copied_waits(tmp_path: Path) -> None:
    desk = Desk(tmp_path)
    slow = desk.another(settle_seconds=0.2)
    file = desk.put_sales("매출.csv", [1, 2])

    assert slow.run_once().waiting == ["매출.csv"]
    time.sleep(0.25)
    desk.put_sales("매출.csv", [1, 2, 3])
    assert slow.run_once().waiting == ["매출.csv"]
    assert not desk.report().tables
    time.sleep(0.25)
    assert slow.run_once().changed == ["매출.csv"]
    assert desk.report().tables[0].rows == 3
    assert file.exists()


def test_a_file_changed_while_it_is_read_waits(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    file = desk.put_sales("매출.csv", [1, 2])
    real = os.stat

    def grown(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        if path == file:
            with file.open("a", encoding="utf-8") as stream:
                stream.write("2031-01-09,상품0,1000\n")
        return real(path, follow_symlinks=follow_symlinks)

    with monkeypatch.context() as patched:
        patched.setattr(os, "stat", grown)
        assert desk.sync.run_once().waiting == ["매출.csv"]
    assert not desk.report().tables
    assert desk.tidy().tables[0].rows == 3


def test_an_unchanged_file_is_not_read_again(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    file = desk.put_sales("매출.csv", [1, 2])
    desk.tidy()
    monkeypatch.setattr(sync, "stage_file", lambda *_args, **_options: pytest.fail("다시 읽음"))

    assert not desk.sync.run_once().changed
    # 시각만 바뀌고 내용이 그대로인 때도 다시 넣지 않는다.
    os.utime(file, ns=(1, 1))
    assert not desk.sync.run_once().changed


def test_the_table_holds_what_the_file_holds_now(desk: Desk) -> None:
    desk.put_sales("매출.csv", range(1, 11))
    desk.tidy()
    desk.put("매출.csv", "날짜,상품,금액,비고\n2031-01-02,상품2,7,확인\n2031-01-03,상품0,8,\n")
    report = desk.tidy()

    assert names(report) == {"매출": ("매출.csv",)}
    assert desk.rows('SELECT "날짜", "금액" FROM "매출" ORDER BY 1') == [
        ("2031-01-02", 7),
        ("2031-01-03", 8),
    ]
    assert desk.rows('SELECT count(*) FROM "_etl_datasets"') == [(1,)]
    assert desk.rows('SELECT count(*) FROM "_etl_load_batches"') == [(1,)]


def test_every_row_of_the_file_is_kept(desk: Desk) -> None:
    desk.put("기록.csv", "번호,이름표,값\n" + "1,가,2\n1,가,2\n2,나,\n,다,3\n2,나,5\n")
    desk.put("한 줄.csv", "번호,짧은값\n1,2\n")
    report = desk.tidy()
    assert [(table.name, table.rows, table.held_rows) for table in report.tables] == [
        ("기록", 5, 0),
        ("한_줄", 1, 0),
    ]


def test_one_bad_file_does_not_stop_the_others(desk: Desk) -> None:
    desk.put("가_깨진.xlsx", "엑셀이 아님")
    desk.put("나_빈.csv", "")
    desk.put("다_메모.txt", "글")
    desk.put_sales("매출.csv", [1, 2])

    report = desk.tidy()

    assert names(report) == {"매출": ("매출.csv",)}
    reasons = {file.path: file.note for file in report.not_loaded}
    assert set(reasons) == {"가_깨진.xlsx", "나_빈.csv", "다_메모.txt"}
    assert all(reasons.values())
    assert str(desk.workspace.store) not in "".join(reasons.values())


def test_a_failed_change_keeps_the_earlier_rows(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk.put_sales("매출.csv", [1, 2, 3])
    desk.tidy()
    desk.put("매출.csv", "")
    report = desk.tidy()

    assert [file.path for file in report.not_loaded] == ["매출.csv"]
    assert report.tables[0].rows == 3
    assert desk.rows('SELECT count(*) FROM "매출"') == [(3,)]

    # 옮겨 담는 도중에 실패해도 앞의 행으로 돌아간다.
    desk.put_sales("매출.csv", [4])
    with monkeypatch.context() as patched:

        def broken(*_: object) -> None:
            raise ValueError("비밀 값")

        patched.setattr(data_store.DataStore, "_copy_table", broken)
        report = desk.tidy()
    (failed,) = report.not_loaded
    assert "ValueError" in failed.note
    assert "비밀 값" not in failed.note
    assert desk.rows('SELECT count(*) FROM "매출"') == [(3,)]

    assert desk.sync.retry(["없는.csv"]) == 0
    assert desk.sync.retry() == 1
    assert desk.tidy().tables[0].rows == 1


def test_copies_go_in_once(desk: Desk) -> None:
    first = desk.put_sales("매출.csv", [1, 2])
    desk.put_sales("매출_사본.csv", [1, 2])
    report = desk.tidy()

    assert names(report) == {"매출": ("매출.csv",)}
    assert [(file.path, file.note) for file in report.copies] == [("매출_사본.csv", "매출.csv")]
    assert not report.questions

    # 앞의 파일이 바뀌면 사본은 이제 다른 내용이므로 따로 넣는다.
    first.write_text("날짜,상품,금액\n2031-01-05,상품1,5\n", encoding="utf-8")
    report = desk.tidy()
    assert names(report) == {"매출": ("매출.csv",), "매출_사본": ("매출_사본.csv",)}
    assert not report.copies


@pytest.mark.parametrize("copy", ["매출 사본.csv", "매출 (1).csv", "매출 - 복사본.csv"])
def test_the_table_is_named_after_the_file_that_was_copied(desk: Desk, copy: str) -> None:
    desk.put_sales(copy, [1, 2])
    desk.put_sales("매출.csv", [1, 2])
    report = desk.tidy()

    assert names(report) == {"매출": ("매출.csv",)}
    assert [file.path for file in report.copies] == [copy]


def test_two_files_that_both_turn_unreadable_keep_their_rows(desk: Desk) -> None:
    desk.put_sales("가.csv", [1, 2])
    desk.put_sales("나.csv", [3, 4, 5])
    desk.tidy()
    for path in ("가.csv", "나.csv"):
        desk.put(path, "")
    report = desk.tidy()
    assert [file.path for file in report.not_loaded] == ["가.csv", "나.csv"]
    assert {table.name: table.rows for table in report.tables} == {"가": 2, "나": 3}


def test_a_copy_takes_over_when_the_first_file_goes(desk: Desk) -> None:
    first = desk.put_sales("매출.csv", [1, 2])
    desk.put_sales("매출_사본.csv", [1, 2])
    desk.tidy()
    first.unlink()
    report = desk.tidy()

    assert names(report) == {"매출": ("매출_사본.csv",)}
    assert not report.questions
    assert not report.copies


def test_a_file_turned_into_a_copy_gives_up_its_table(desk: Desk) -> None:
    desk.put_sales("매출.csv", [1, 2])
    desk.put_sales("비용.csv", [3])
    desk.tidy()
    desk.put_sales("비용.csv", [1, 2])
    report = desk.tidy()

    assert names(report) == {"매출": ("매출.csv",)}
    assert desk.user_tables() == {"매출"}
    assert [file.path for file in report.copies] == ["비용.csv"]


def test_a_renamed_file_keeps_its_table(desk: Desk) -> None:
    file = desk.put_sales("매출.csv", [1, 2])
    document = write_docx(desk.folder / "안내.docx", "지어낸 글")
    desk.tidy()
    (desk.folder / "정리").mkdir()
    file.rename(desk.folder / "정리" / "작년 매출.csv")
    document.rename(desk.folder / "정리" / "안내문.docx")
    report = desk.tidy()

    assert names(report) == {"매출": ("정리/작년 매출.csv",)}
    assert not report.questions
    assert desk.rows('SELECT "source_name" FROM "_etl_datasets"') == [("작년 매출.csv",)]
    assert _indexed(desk) == [str(desk.folder / "정리" / "안내문.docx")]


def test_a_deleted_file_is_asked_about(desk: Desk) -> None:
    for name in ("가.csv", "나.csv", "다.csv"):
        desk.put(name, f"번호,{name[0]}값\n1,2\n2,3\n")
    document = write_docx(desk.folder / "안내.docx", "지어낸 글")
    desk.put("메모.txt", "글")
    desk.tidy()
    for name in ("가.csv", "나.csv", "메모.txt"):
        (desk.folder / name).unlink()
    document.unlink()
    report = desk.tidy()

    # 답하기 전에는 그대로 있고, 만든 것이 없는 파일은 묻지 않는다.
    assert set(names(report)) == {"가", "나", "다"}
    assert desk.ask("gone").items == ("가.csv", "나.csv", "안내.docx")
    assert not report.not_loaded

    desk.sync.answer("gone", "keep", items=["가.csv"])
    assert desk.ask("gone").items == ("나.csv", "안내.docx")
    desk.sync.answer("gone", "remove")
    report = desk.tidy()
    assert set(names(report)) == {"가", "다"}
    assert desk.user_tables() == {"가", "다"}
    assert not report.questions
    assert not report.documents
    assert _indexed(desk) == []
    assert [file.path for file in report.kept] == ["가.csv"]

    # 그대로 두기로 한 파일도 나중에 뺄 수 있고, 다시 넣으면 새로 읽는다.
    desk.sync.answer("gone", "remove", items=["가.csv"])
    assert set(names(desk.report())) == {"다"}
    desk.put("가.csv", "번호,가값\n1,2\n2,3\n")
    assert set(names(desk.tidy())) == {"가", "다"}


def test_a_file_put_back_is_no_longer_asked_about(desk: Desk) -> None:
    file = desk.put_sales("매출.csv", [1, 2])
    desk.tidy()
    aside = file.rename(desk.workspace.store / "잠시")
    assert desk.tidy().questions
    aside.rename(file)
    report = desk.tidy()

    assert not report.questions
    assert names(report) == {"매출": ("매출.csv",)}


def test_a_missing_folder_changes_nothing(desk: Desk) -> None:
    desk.put_sales("매출.csv", [1, 2])
    desk.tidy()
    away = desk.folder.rename(desk.folder.with_name("다른 곳"))
    assert desk.sync.run_once().folder_missing
    assert not desk.report().questions
    away.rename(desk.folder)
    assert not desk.sync.run_once().changed


def test_an_unreadable_file_is_tried_again(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    desk.put_sales("매출.csv", [1, 2])

    def denied(*_: object) -> str:
        raise PermissionError(13, "거절")

    with monkeypatch.context() as patched:
        patched.setattr(sync, "_copy_settled", denied)
        report = desk.tidy()
    assert [file.path for file in report.waiting] == ["매출.csv"]
    assert report.waiting[0].note
    report = desk.tidy()
    assert not report.waiting
    assert set(names(report)) == {"매출"}


def test_a_file_that_keeps_crashing_the_program_is_given_up(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk.put_sales("매출.csv", [1, 2])

    def crash(*_args: object, **_options: object) -> None:
        raise KeyboardInterrupt

    with monkeypatch.context() as patched:
        patched.setattr(sync, "stage_file", crash)
        for _ in range(3):
            with pytest.raises(KeyboardInterrupt):
                desk.sync.run_once()
            assert [file.path for file in desk.report().waiting] == ["매출.csv"]
        report = desk.tidy()
    assert [file.path for file in report.not_loaded] == ["매출.csv"]
    desk.sync.retry()
    assert set(names(desk.tidy())) == {"매출"}


def test_personal_columns_are_masked_unless_turned_off(desk: Desk) -> None:
    desk.put("고객.csv", "번호,전화번호\n1,010-0000-0001\n2,010-0000-0002\n3,010-0000-0003\n")
    report = desk.tidy()
    assert report.tables[0].masked_columns == ("전화번호",)
    assert desk.rows('SELECT "전화번호" FROM "고객" WHERE "번호" = 1') == [("010-****-0001",)]
    assert b"010-0000-0001" not in desk.workspace.data_db.read_bytes()

    plain = desk.another(mask_personal=False)
    plain.run_until_settled()
    assert desk.report().tables[0].masked_columns == ()
    assert desk.rows('SELECT "전화번호" FROM "고객" WHERE "번호" = 1') == [("010-0000-0001",)]


def test_a_changed_masking_key_stops_tables_and_says_so(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    people = "이메일,등급\n" + "".join(f"user{n}@example.com,A\n" for n in range(9))
    desk.put("고객.csv", people)
    desk.tidy()
    if not desk.rows("SELECT 1 FROM sqlite_master WHERE name = '_etl_masking_keys'"):
        pytest.fail("비밀 키를 쓰는 열이 있어야 하는 시험이다.")
    monkeypatch.setenv("AUTOETL_MASKING_KEY_FILE", str(tmp_path / "새 키.json"))
    desk.put("고객2.csv", people.replace("example.com", "example.org"))
    write_docx(desk.folder / "안내.docx", "지어낸 글")

    result = desk.sync.run_until_settled()
    assert "비밀 키" in result.notice
    report = desk.report()
    assert set(names(report)) == {"고객"}
    assert [file.path for file in report.documents] == ["안내.docx"]

    desk.sync.rebuild()
    assert not desk.workspace.data_db.exists()
    report = desk.tidy()
    assert set(names(report)) == {"고객", "고객2"}
    assert [file.path for file in report.documents] == ["안내.docx"]


def test_a_form_like_workbook_is_asked_about(desk: Desk) -> None:
    write_xlsx(desk.folder / "양식.xlsx", 신청서=FORM, 재고=STOCK)
    report = desk.tidy()

    # 표로 보이는 시트는 기다리지 않고 넣는다.
    assert names(report) == {"양식_재고": ("양식.xlsx::재고",)}
    question = desk.ask("form")
    assert question.items == ("신청서",)

    desk.sync.answer(question.id, "document")
    report = desk.tidy()
    assert not report.questions
    assert names(report) == {"양식_재고": ("양식.xlsx::재고",)}
    assert [file.path for file in report.documents] == ["양식.xlsx"]

    desk.sync.answer(question.id, "table")
    report = desk.tidy()
    assert {name.split("_")[1] for name in names(report)} == {"신청서", "재고"}
    assert not report.documents

    desk.sync.answer(question.id, "leave")
    report = desk.tidy()
    assert set(names(report)) == {"양식_재고"}
    assert not report.questions


@pytest.mark.parametrize("choice", ["table", "document"])
def test_changing_a_workbook_answer_keeps_what_is_there_until_done(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, choice: str
) -> None:
    write_xlsx(desk.folder / "신청서.xlsx", 신청=FORM)
    desk.tidy()
    asked = desk.ask("form").id
    desk.sync.answer(asked, "document" if choice == "table" else "table")
    before = desk.tidy()

    def broken(*_: object, **__: object) -> None:
        raise sqlite3.OperationalError("attempt to write a readonly database")

    with monkeypatch.context() as patched:
        patched.setattr(data_store.DataStore, "replace_file", broken)
        desk.sync.answer(asked, choice)
        report = desk.tidy()
    assert [file.path for file in report.not_loaded] == ["신청서.xlsx"]
    assert report.tables == before.tables
    # 색인에 든 문서와 보고하는 문서가 언제나 같다.
    assert _indexed(desk) == [str(desk.folder / "신청서.xlsx")]
    assert [file.path for file in report.documents] == ["신청서.xlsx"]

    desk.sync.retry()
    report = desk.tidy()
    assert (bool(report.tables), bool(report.documents)) == (choice == "table", choice != "table")


def test_a_workbook_with_only_text_is_asked_about(desk: Desk) -> None:
    write_xlsx(desk.folder / "보고.xlsx", 보고=[["올해는 지난해보다 늘었다."], [""], ["끝."]])
    report = desk.tidy()
    assert not report.not_loaded
    question = desk.ask("form")

    desk.sync.answer(question.id, "leave")
    report = desk.tidy()
    assert not report.questions
    assert not report.tables
    desk.sync.answer(question.id, "document")
    assert [file.path for file in desk.tidy().documents] == ["보고.xlsx"]


def test_wrong_answers_are_refused(desk: Desk) -> None:
    write_xlsx(desk.folder / "양식.xlsx", 신청서=FORM)
    desk.tidy()
    form = desk.ask("form").id
    for asked, choice in (("form-000000", "leave"), (form, "together"), ("gone", "table")):
        with pytest.raises(InputError):
            desk.sync.answer(asked, choice)
    assert desk.ask("form").id == form


def test_only_one_program_writes(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sync, "_ANSWER_WAIT_SECONDS", 0.2)
    desk.put_sales("매출.csv", [1, 2])
    with writer_lock(desk.workspace.lock_file) as locked:
        assert locked
        assert desk.sync.run_once().busy
        for act in (desk.sync.rebuild, desk.sync.retry, lambda: desk.sync.answer("gone", "keep")):
            with pytest.raises(InputError, match="정리하고 있습니다"):
                act()
    assert desk.sync.run_once().changed == ["매출.csv"]


@pytest.mark.parametrize("text", ["copy", "not a table"])
def test_a_database_that_cannot_be_written_does_not_stop_documents(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, text: str
) -> None:
    desk.put_sales("가.csv", [1, 2])
    desk.put_sales("나.csv", [3, 4, 5])
    desk.tidy()

    def broken(*_: object, **__: object) -> None:
        raise sqlite3.OperationalError("attempt to write a readonly database")

    with monkeypatch.context() as patched:
        patched.setattr(data_store.DataStore, "replace_file", broken)
        if text == "copy":
            desk.put_sales("나.csv", [1, 2])
        else:
            desk.put("나.csv", text)
        write_docx(desk.folder / "안내.docx", "지어낸 글")
        report = desk.tidy()
    assert [file.path for file in report.not_loaded] == ["나.csv"]
    assert [file.path for file in report.documents] == ["안내.docx"]
    assert {table.name: table.rows for table in report.tables} == {"가": 2, "나": 3}

    desk.put_sales("나.csv", [3, 4, 5])
    assert not desk.tidy().not_loaded


def test_a_broken_database_is_reported_and_documents_go_on(desk: Desk) -> None:
    desk.put_sales("매출.csv", [1, 2])
    desk.tidy()
    desk.workspace.data_db.write_bytes(b"not a database" * 100)
    desk.put_sales("새것.csv", [3])
    write_docx(desk.folder / "안내.docx", "지어낸 글")
    assert "읽을 수 없습니다" in desk.sync.run_until_settled().notice
    assert [file.path for file in desk.report().documents] == ["안내.docx"]


def test_a_busy_database_is_tried_again(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    desk.put_sales("매출.csv", [1, 2])

    def busy(*_args: object, **_options: object) -> None:
        raise sqlite3.OperationalError("database is locked")

    with monkeypatch.context() as patched:
        patched.setattr(data_store.DataStore, "replace_file", busy)
        for _ in range(5):
            desk.sync.run_once()
        assert [file.path for file in desk.report().waiting] == ["매출.csv"]
    assert set(names(desk.tidy())) == {"매출"}


def test_leftover_copies_are_removed(desk: Desk) -> None:
    left = desk.workspace.store / "work-지난번"
    left.mkdir()
    (left / "매출.csv").write_text("남은 사본", encoding="utf-8")
    desk.sync.run_once()
    assert not left.exists()


def test_stopping_between_files(desk: Desk) -> None:
    desk.put_sales("가.csv", [1])
    desk.put_sales("나.csv", [2])
    asked = iter([False, True])
    assert desk.sync.run_once(lambda: next(asked)).changed == ["가.csv"]
    with FolderState(desk.workspace.state_db) as state:
        assert set(state.files()) == {"가.csv"}


def test_a_removed_database_is_made_again(desk: Desk) -> None:
    desk.put_sales("매출.csv", [1, 2])
    write_docx(desk.folder / "안내.docx", "지어낸 글")
    desk.tidy()
    desk.workspace.data_db.unlink()
    assert desk.tidy().tables[0].rows == 2
    assert desk.user_tables() == {"매출"}
    desk.workspace.documents_db.unlink()
    assert desk.tidy().documents
    assert _indexed(desk) == [str(desk.folder / "안내.docx")]


def test_losing_one_store_leaves_the_other_as_it_was(desk: Desk) -> None:
    desk.put_sales("매출.csv", [1, 2])
    desk.put_sales("남길 표.csv", [3])
    write_docx(desk.folder / "안내.docx", "지어낸 글")
    write_docx(desk.folder / "남길 글.docx", "지어낸 다른 글")
    desk.tidy()
    for path in ("남길 표.csv", "남길 글.docx"):
        (desk.folder / path).unlink()
    (desk.folder / "매출.csv").rename(desk.folder / "새 이름.csv")
    desk.tidy()
    desk.sync.answer("gone", "keep")

    desk.workspace.documents_db.unlink()
    report = desk.tidy()
    assert names(report) == {"남길_표": ("남길 표.csv",), "매출": ("새 이름.csv",)}
    assert [file.path for file in report.documents] == ["안내.docx"]
    assert [file.path for file in report.kept] == ["남길 표.csv"]

    write_docx(desk.folder / "또 남길 글.docx", "지어낸 또 다른 글")
    desk.tidy()
    (desk.folder / "또 남길 글.docx").unlink()
    desk.tidy()
    desk.sync.answer("gone", "keep")
    desk.workspace.data_db.unlink()
    report = desk.tidy()
    assert names(report) == {"새_이름": ("새 이름.csv",)}
    assert [file.path for file in report.documents] == ["또 남길 글.docx", "안내.docx"]
    assert [file.path for file in report.kept] == ["또 남길 글.docx"]


@pytest.mark.skipif(sys.platform != "linux", reason="깨진 이름을 만들 수 있는 곳")
def test_a_file_whose_name_is_not_text_is_only_counted(desk: Desk) -> None:
    desk.put_sales("매출.csv", [1, 2])
    broken = os.fsencode(desk.folder) + b"/\xff.csv"
    with open(broken, "wb") as stream:
        stream.write(b"a,b\n1,2\n")
    result = desk.sync.run_once()
    assert result.changed == ["매출.csv"]
    assert "1개" in result.notice


def test_a_copy_with_another_extension_is_read_as_its_own_kind(desk: Desk) -> None:
    stock = write_xlsx(desk.folder / "창고.xlsx", 재고=STOCK)
    (desk.folder / "창고.docx").write_bytes(stock.read_bytes())
    report = desk.tidy()
    assert set(names(report)) == {"창고_재고"}
    assert [file.path for file in report.not_loaded] == ["창고.docx"]


def test_only_the_new_file_is_read(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    for number in range(4):
        desk.put(f"표{number}.csv", f"번호,값{number}\n1,{number}\n2,5\n")
    desk.tidy()
    read: list[str] = []
    real = data_store.stage_file

    def noted(snapshot: Path, *args: Any, **options: Any) -> data_store.Staged:
        read.append(snapshot.name)
        return real(snapshot, *args, **options)

    monkeypatch.setattr(sync, "stage_file", noted)
    desk.put_sales("새 표.csv", range(1, 20))
    assert desk.sync.run_once().changed == ["새 표.csv"]
    assert read == ["새 표.csv"]
    assert len(desk.report().tables) == 5


def _put_twins(desk: Desk) -> tuple[str, str]:
    """맥에서 만든 이름과 윈도우에서 만든 이름. 글자는 같아 보이지만 다른 파일이다."""
    joined, split = "매출.csv", unicodedata.normalize("NFD", "매출.csv")
    desk.put_sales(joined, [1, 2])
    desk.put_sales(split, [3, 4, 5])
    if len(list(desk.folder.iterdir())) < 2:
        pytest.skip("두 이름을 한 파일로 보는 파일 시스템")
    return joined, split


@pytest.mark.parametrize("picked", [0, 1])
def test_only_the_picked_one_of_two_names_that_look_alike_is_taken_out(
    desk: Desk, picked: int
) -> None:
    twins = _put_twins(desk)
    desk.tidy()
    for name in twins:
        (desk.folder / name).unlink()
    desk.tidy()
    assert set(desk.ask("gone").items) == set(twins)

    desk.sync.answer("gone", "remove", items=[twins[picked]])

    (left,) = desk.ask("gone").items
    assert left == twins[1 - picked]
    assert [table.rows for table in desk.report().tables] == [[3, 2][picked]]


@pytest.mark.parametrize("picked", [0, 1])
def test_only_the_picked_one_of_two_names_that_look_alike_is_read_again(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, picked: int
) -> None:
    twins = _put_twins(desk)

    def broken(*_args: Any, **_options: Any) -> Any:
        raise InputError("읽지 못함")

    monkeypatch.setattr(sync, "stage_file", broken)
    desk.tidy()
    assert {file.path for file in desk.report().not_loaded} == set(twins)
    assert desk.sync.retry([twins[picked]]) == 1


def test_a_file_named_on_a_mac_can_be_picked_by_the_name_people_type(desk: Desk) -> None:
    file = desk.put_sales(unicodedata.normalize("NFD", "매출.csv"), [1, 2])
    desk.tidy()
    file.unlink()
    desk.tidy()
    desk.sync.answer("gone", "remove", items=["매출.csv"])
    assert not desk.report().tables
