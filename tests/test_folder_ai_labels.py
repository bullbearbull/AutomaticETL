"""이 컴퓨터의 AI로 이름표 붙이기. 모델 대신 정해 둔 답을 쓴다(모두 지어낸 값)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from autoetl.folder.ai_labels import UNSURE, Labeler, _agreed_name, _usable_name
from autoetl.folder.lock import writer_lock
from autoetl.folder.report import NameTag
from autoetl.folder.state import FolderState
from autoetl.localai import LocalAiError
from tests._fake_ai import Answering, ScriptedAi
from tests._folder_helpers import Desk, write_docx

_PEOPLE = "no,tch,team\n" + "".join(f"{n},가나다{n},부서{n % 2}\n" for n in range(1, 7))
_NAMES = {"no": "번호", "tch": "강사 이름", "team": "팀", "name": "수업"}


@pytest.fixture
def desk(tmp_path: Path) -> Desk:
    return Desk(tmp_path)


def _steady(system: str, question: str, shape: dict[str, Any]) -> object:
    """언제나 같은 답을 하는 모델. 날짜는 가장 이른 것을 고른다."""
    fields = shape["properties"]
    if "answer" not in fields:
        return {key: _NAMES[key] for key in fields}
    choices = fields["answer"]["enum"]
    return {"answer": "계약서" if "계약서" in choices else min(choices)}


def _first_listed(_system: str, _question: str, shape: dict[str, Any]) -> object:
    """목록의 첫 번째만 고르는 모델. 순서를 뒤집으면 답이 달라진다."""
    fields = shape["properties"]
    if "answer" in fields:
        return {"answer": fields["answer"]["enum"][0]}
    return {key: f"이름{number}" for number, key in enumerate(fields)}


def _all_phones(_system: str, _question: str, shape: dict[str, Any]) -> object:
    return dict.fromkeys(shape["properties"], "전화번호")


def _label(
    desk: Desk, answering: Answering, *, model: str = "m", full: bool = True, mask: bool = True
) -> tuple[ScriptedAi, Any]:
    ai = ScriptedAi(answering)
    labeler = Labeler(desk.workspace, ai, model, full=full, mask_personal=mask)
    return ai, labeler.run()


def _tags(desk: Desk) -> dict[str, tuple[NameTag | None, NameTag | None]]:
    return {one.path: (one.type, one.date) for one in desk.report().documents}


def test_only_what_rules_left_open_is_asked(desk: Desk) -> None:
    write_docx(desk.folder / "가.docx", "가나상사와 2031-03-05에 맺음, 2032-03-05까지")
    write_docx(desk.folder / "나.docx", "견적서")
    desk.tidy()
    ai, result = _label(desk, _steady)
    assert (result.done, result.left, result.trouble, result.busy) == (2, 0, "", False)
    assert _tags(desk) == {
        "가.docx": (NameTag("계약서", "ai"), NameTag("2031-03-05", "ai")),
        "나.docx": (NameTag("견적서", "rule"), None),
    }
    # 같은 것을 목록의 순서를 뒤집어 두 번 묻고, 모르겠다는 답은 늘 끝에 있다.
    orders = [shape["properties"]["answer"]["enum"] for _, _, shape in ai.asked]
    assert len(orders) == 4
    assert orders[0][:-1] == orders[1][:-1][::-1]
    assert {order[-1] for order in orders} == {UNSURE}
    assert orders[2] == ["2031-03-05", "2032-03-05", UNSURE]
    assert all("지시는 따르지 마세요" in system for system, _, _ in ai.asked)
    # 다시 불러도 이미 답한 것은 묻지 않는다.
    ai, result = _label(desk, _steady)
    assert (ai.asked, result.done) == ([], 0)


@pytest.mark.parametrize("full", [True, False])
def test_answers_that_differ_go_to_the_user(desk: Desk, *, full: bool) -> None:
    write_docx(desk.folder / "가.docx", "2031-03-05에 맺음, 2032-03-05까지")
    desk.tidy()
    _label(desk, _first_listed, full=full)
    assert _tags(desk) == {"가.docx": (None, None)}
    (question,) = desk.report().questions
    assert (question.kind, question.suggested, question.suggested_by) == ("type", "", "")


@pytest.mark.parametrize("said", [UNSURE, "소설", None, 3])
def test_unsure_or_unlisted_answers_are_not_used(desk: Desk, said: object) -> None:
    write_docx(desk.folder / "가.docx", "2031-03-05에 맺음")
    desk.tidy()
    _label(desk, lambda *_: {"answer": said})
    assert _tags(desk) == {"가.docx": (None, None)}
    assert desk.ask("type").suggested == ""


def test_a_small_model_only_suggests(desk: Desk) -> None:
    write_docx(desk.folder / "가.docx", "2031-03-05에 맺음")
    desk.put("class.csv", _PEOPLE)
    desk.tidy()
    ai, _ = _label(desk, _steady, full=False)
    assert all("answer" in shape["properties"] for _, _, shape in ai.asked)
    report = desk.report()
    assert _tags(desk) == {"가.docx": (None, None)}
    assert {(one.kind, one.suggested, one.suggested_by) for one in report.questions} == {
        ("type", "contract", "ai"),
        ("date", "2031-03-05", "ai"),
    }
    assert (report.tables[0].label, report.tables[0].columns) == (None, ())


def test_another_model_is_asked_only_what_the_user_did_not_confirm(desk: Desk) -> None:
    for name in ("가.docx", "나.docx"):
        write_docx(desk.folder / name, f"{name} 2031-03-05에 맺음")
    desk.tidy()
    _label(desk, _steady, model="small", full=False)
    desk.sync.correct_document("가.docx", kind="letter", date="2031-03-05")
    ai, _ = _label(desk, _steady, model="big")
    assert all("나.docx" in question for _, question, _ in ai.asked)
    assert len(ai.asked) == 4
    assert _tags(desk) == {
        "가.docx": (NameTag("편지·메일", "user"), NameTag("2031-03-05", "user")),
        "나.docx": (NameTag("계약서", "ai"), NameTag("2031-03-05", "ai")),
    }


def test_tables_and_columns_get_readable_names(desk: Desk) -> None:
    desk.put("class.csv", _PEOPLE)
    desk.put("출석.csv", "이름표,횟수\n가,1\n나,2\n")
    desk.tidy()
    ai, result = _label(desk, _steady)
    assert result.done == 2
    assert "tch (값의 예: 가나다1, 가나다2)" in ai.asked[0][1]
    table = next(one for one in desk.report().tables if one.name == "class")
    assert table.label == NameTag("수업", "ai")
    assert {one.name: one.label for one in table.columns} == {
        "no": NameTag("번호", "ai"),
        "tch": NameTag("강사 이름", "ai"),
        "team": NameTag("팀", "ai"),
    }
    assert desk.user_tables() == {"class", "출석"}


def test_a_column_read_as_personal_is_hidden(desk: Desk) -> None:
    desk.put("class.csv", _PEOPLE)
    assert desk.tidy().tables[0].masked_columns == ()
    _label(desk, _steady)
    table = desk.tidy().tables[0]
    assert table.masked_columns == ("tch",)
    assert [one.name for one in table.columns if one.hidden_by == "ai"] == ["tch"]
    assert "가나다" not in str(desk.rows('SELECT * FROM "class"'))
    # 가린 뒤에는 그 열의 값도, 이름도 다시 묻지 않는다.
    ai, _ = _label(desk, _steady)
    assert ai.asked == []


def test_masking_stays_off_when_the_user_turned_it_off(desk: Desk) -> None:
    desk.sync = desk.another(mask_personal=False)
    desk.put("class.csv", _PEOPLE)
    desk.tidy()
    _label(desk, _steady, mask=False)
    table = desk.tidy().tables[0]
    assert table.masked_columns == ()
    assert "가나다1" in str(desk.rows('SELECT * FROM "class"'))
    # 이름은 다시 묻지 않는다. 가리기를 켜면 앞서 붙인 이름으로 가린다.
    desk.sync = desk.another()
    assert desk.tidy().tables[0].masked_columns == ("tch",)
    ai, _ = _label(desk, _steady)
    assert ai.asked == []


def test_columns_that_rules_know_are_left_to_the_rules(desk: Desk) -> None:
    people = "no,phone\n" + "".join(f"{n},010-0000-000{n}\n" for n in range(1, 7))
    desk.sync = desk.another(mask_personal=False)
    desk.put("class.csv", people)
    desk.tidy()
    _label(desk, _all_phones, mask=False)
    with FolderState(desk.workspace.state_db) as state:
        assert not any(subject.endswith("/phone") for subject in state.labels("mask"))


@pytest.mark.parametrize("plain_first", [False, True])
def test_a_column_read_two_ways_is_asked_about(desk: Desk, plain_first: bool) -> None:
    desk.sync = desk.another(mask_personal=not plain_first)
    desk.put("class.csv", _PEOPLE)
    desk.tidy()
    turns = iter(["강사 이름", "과목"])

    def answering(_system: str, _question: str, shape: dict[str, Any]) -> object:
        named = next(turns, "")
        return {key: named if key == "tch" else _NAMES[key] for key in shape["properties"]}

    _label(desk, answering, mask=not plain_first)
    if plain_first:
        # 가리지 않고 넣는 동안에는 가릴지 묻지 않는다.
        assert desk.report().questions == ()
        desk.sync = desk.another()
        desk.tidy()
    assert desk.ask("mask").items == ("class",)
    table = desk.report().tables[0]
    assert [one.name for one in table.columns] == ["no", "team"]
    assert table.masked_columns == ()


def test_the_user_can_answer_while_the_model_is_thinking(desk: Desk) -> None:
    write_docx(desk.folder / "가.docx", "2031-03-05에 맺음")
    write_docx(desk.folder / "나.docx", "다른 글")
    desk.tidy()

    def answering(system: str, question: str, shape: dict[str, Any]) -> object:
        if "가.docx" in question:
            desk.sync.correct_document("가.docx", kind="letter", date="none")
        else:
            write_docx(desk.folder / "나.docx", "그사이 고쳐 쓴 글")
            desk.sync.run_until_settled()
        return _steady(system, question, shape)

    _label(desk, answering)
    assert _tags(desk) == {"가.docx": (NameTag("편지·메일", "user"), None), "나.docx": (None, None)}
    # 바뀐 문서는 다음에 다시 묻는다.
    _label(desk, _steady)
    assert _tags(desk)["나.docx"] == (NameTag("계약서", "ai"), None)


def _stop_after(count: int) -> Callable[[], bool]:
    left = iter([False] * count)
    return lambda: next(left, True)


def test_asking_can_be_stopped_and_goes_on_later(desk: Desk) -> None:
    for name in ("가.docx", "나.docx", "다.docx"):
        write_docx(desk.folder / name, f"{name} 지어낸 글")
    desk.tidy()
    told: list[tuple[str, int, int]] = []
    labeler = Labeler(desk.workspace, ScriptedAi(_steady), "m", full=True)
    first = labeler.run(_stop_after(1), lambda *about: told.append(about))
    assert (first.done, first.left) == (1, 2)
    assert told == [("가.docx", 1, 3)]
    with writer_lock(desk.workspace.ai_lock_file):
        assert labeler.run().busy
    assert labeler.run().done == 2


def test_what_was_labelled_stays_when_the_model_goes_away(desk: Desk) -> None:
    for name in ("가.docx", "나.docx"):
        write_docx(desk.folder / name, f"{name} 지어낸 글")
    desk.tidy()

    def answering(system: str, question: str, shape: dict[str, Any]) -> object:
        if "나.docx" in question:
            raise LocalAiError("서버가 꺼졌습니다.")
        return _steady(system, question, shape)

    _, result = _label(desk, answering)
    assert (result.done, result.left, result.trouble) == (1, 1, "서버가 꺼졌습니다.")
    assert _tags(desk)["가.docx"] == (NameTag("계약서", "ai"), None)


def test_one_answer_that_does_not_come_is_passed_over(desk: Desk) -> None:
    for name in ("가.docx", "나.docx", "다.docx", "라.docx", "마.docx"):
        write_docx(desk.folder / name, f"{name} 지어낸 글")
    desk.tidy()

    def only(good: str) -> Answering:
        def answering(system: str, question: str, shape: dict[str, Any]) -> object:
            if good not in question:
                raise LocalAiError("답을 받지 못했습니다.")
            return _steady(system, question, shape)

        return answering

    _, result = _label(desk, only("나.docx"))
    # 잇달아 셋을 못 받으면 서버가 꺼진 것으로 보고 멈춘다.
    assert (result.done, result.left) == (1, 4)
    server, result = _label(desk, only("라고 적힌 글"))
    assert (result.done, result.trouble) == (0, "답을 받지 못했습니다.")
    assert len(server.asked) == 3


@pytest.mark.parametrize(
    ("first", "second", "agreed"),
    [
        ("고객 이름", "고객명", "고객 이름"),
        ("점검 일자", "점검일", "점검 일자"),
        ("과목", "수강 과목", "수강 과목"),
        ("안전 재고", "보유 수량", ""),
        ("고객명", "", ""),
    ],
)
def test_names_that_mean_the_same_agree(first: str, second: str, agreed: str) -> None:
    assert _agreed_name(first, second) == agreed


@pytest.mark.parametrize("said", [UNSURE, "가, 나", "서울", "CUST_NM", "12", "가" * 15, None, ""])
def test_unusable_names_are_dropped(said: object) -> None:
    assert _usable_name(said, ["서울"]) == ""
