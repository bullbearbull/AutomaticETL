"""문서와 표, 열에 붙이는 이름표. 규칙과 사용자가 정하는 것(모두 지어낸 값)."""

from __future__ import annotations

from pathlib import Path

import pytest

from autoetl.core.errors import InputError
from autoetl.folder.labels import HIDE, needs_name, series_of
from autoetl.folder.report import DocumentReport, NameTag, TableReport
from autoetl.folder.state import FolderState, Label, TableEntry, column_subject
from tests._folder_helpers import Desk, write_docx

_PEOPLE = "no,part_nm,team\n" + "".join(f"{n},가나다{n},부서{n % 2}\n" for n in range(1, 7))


@pytest.fixture
def desk(tmp_path: Path) -> Desk:
    return Desk(tmp_path)


def _document(desk: Desk, path: str) -> DocumentReport:
    (found,) = [one for one in desk.report().documents if one.path == path]
    return found


def _table(desk: Desk, name: str) -> TableReport:
    (found,) = [one for one in desk.report().tables if one.name == name]
    return found


def _save(desk: Desk, *labels: Label) -> None:
    """AI가 붙였다고 친다."""
    with FolderState(desk.workspace.state_db) as state:
        state.save_ai_labels(labels)


def _entry(desk: Desk, name: str) -> TableEntry:
    with FolderState(desk.workspace.state_db) as state:
        return next(table for table in state.tables() if table.name == name)


def _offer(desk: Desk, path: str, kind: str = "", day: str = "") -> None:
    with FolderState(desk.workspace.state_db) as state:
        for name, value in (("type", kind), ("date", day)):
            label = state.label(name, path)  # type: ignore[arg-type]
            if label and value:
                state.save_ai_labels(
                    [label.having(value=value, made_by="ai", standing="offered", model="m")]
                )


# 규칙


def test_rules_label_documents_and_follow_changes(desk: Desk) -> None:
    write_docx(desk.folder / "가.docx", "견적서 발행일 2031-03-05")
    write_docx(desk.folder / "나.docx", "견적서")
    desk.tidy()
    assert _document(desk, "나.docx").type == NameTag("견적서", "rule")
    assert _document(desk, "가.docx").type is None
    write_docx(desk.folder / "나.docx", "다시 쓴 계약서")
    (desk.folder / "가.docx").rename(desk.folder / "다.docx")
    desk.tidy()
    assert _document(desk, "나.docx").type == NameTag("계약서", "rule")
    with FolderState(desk.workspace.state_db) as state:
        assert set(state.labels("type")) == {"나.docx", "다.docx"}
        assert state.labels("date")["나.docx"].standing == "none"


def test_a_document_that_could_not_be_read_again_is_labeled_later(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_docx(desk.folder / "가.docx", "견적서 2031-03-05")
    desk.tidy()
    write_docx(desk.folder / "가.docx", "다시 쓴 계약서")
    with monkeypatch.context() as patched:

        def refuse(*_: object, **__: object) -> None:
            raise InputError("읽을 수 없습니다.")

        patched.setattr("autoetl.folder.sync.put_document", refuse)
        assert [one.path for one in desk.tidy().not_loaded] == ["가.docx"]
    # 색인에 남은 앞의 글로 바뀐 파일의 이름표를 정하지 않는다.
    assert desk.sync.retry() == 1
    desk.tidy()
    found = _document(desk, "가.docx")
    assert (found.type, found.date) == (NameTag("계약서", "rule"), None)


def test_nothing_is_asked_about_documents_without_an_ai(desk: Desk) -> None:
    write_docx(desk.folder / "글.docx", "지어낸 글 2031-03-05")
    report = desk.tidy()
    assert report.questions == ()
    assert report.documents == (DocumentReport("글.docx"),)


@pytest.mark.parametrize(
    ("name", "is_hard"),
    [("CUST_NM", True), ("고객", False), ("고객_ID", False), ("col_3", False), ("2031", False)],
)
def test_only_names_without_hangul_need_one(name: str, is_hard: bool) -> None:
    assert needs_name(name) is is_hard


def test_a_series_shares_its_name_and_first_line() -> None:
    march = series_of("견적/견적_0312.pdf", "가나상사 견적 3월 12일\n사과")
    assert march == series_of("다른 곳/견적_0401.pdf", "가나상사 견적 4월 1일\n배")
    assert march != series_of("견적/견적_0312.pdf", "다라상사 견적\n사과")
    assert series_of("0312.pdf", "가나상사 견적") == ""
    assert series_of("견적.pdf", "") == ""


# 사용자가 고친 것


def test_what_the_user_says_about_a_document_comes_first(desk: Desk) -> None:
    for day in (1, 2):
        write_docx(desk.folder / f"납품_030{day}.docx", f"가나상사 납품 {day}일 2031-03-0{day}")
    desk.tidy()
    _offer(desk, "납품_0301.docx", kind="letter", day="2031-03-01")
    desk.sync.correct_document("납품_0301.docx", kind="계약서", date="2031-03-09")
    found = _document(desk, "납품_0301.docx")
    assert (found.type, found.date) == (NameTag("계약서", "user"), NameTag("2031-03-09", "user"))
    # 비슷한 문서에는 이미 넣은 것에도, 새로 넣는 것에도 규칙처럼 쓴다.
    assert _document(desk, "납품_0302.docx").type == NameTag("계약서", "rule")
    write_docx(desk.folder / "납품_0303.docx", "가나상사 납품 3일")
    desk.tidy()
    assert _document(desk, "납품_0303.docx").type == NameTag("계약서", "rule")
    # 내용이 바뀌거나 AI가 다르게 말해도 사용자가 정한 것은 그대로다.
    write_docx(desk.folder / "납품_0301.docx", "회의록")
    desk.tidy()
    _offer(desk, "납품_0301.docx", kind="letter", day="2031-01-01")
    found = _document(desk, "납품_0301.docx")
    assert (found.type, found.date) == (NameTag("계약서", "user"), NameTag("2031-03-09", "user"))
    desk.sync.correct_document("납품_0301.docx", date="none")
    assert _document(desk, "납품_0301.docx").date is None


def test_a_document_without_a_series_is_corrected_alone(desk: Desk) -> None:
    for name in ("1.docx", "2.docx"):
        write_docx(desk.folder / name, f"같은 첫 줄 {name}")
    desk.tidy()
    desk.sync.correct_document("1.docx", kind="그 밖의 문서")
    assert _document(desk, "1.docx").type == NameTag("그 밖의 문서", "user")
    assert _document(desk, "2.docx").type is None


@pytest.mark.parametrize(
    ("path", "kind", "day", "said"),
    [
        ("글.docx", "소설", "", "그런 문서 종류가 없습니다"),
        ("글.docx", "", "3월 5일", "2031-03-05처럼"),
        ("없음.docx", "계약서", "", "그런 파일이 없습니다"),
        ("표.csv", "계약서", "", "색인에 넣은 문서가 아닙니다"),
    ],
)
def test_a_wrong_correction_is_refused(
    desk: Desk, path: str, kind: str, day: str, said: str
) -> None:
    write_docx(desk.folder / "글.docx", "지어낸 글")
    desk.put_sales("표.csv", range(1, 7))
    desk.tidy()
    with pytest.raises(InputError, match=said):
        desk.sync.correct_document(path, kind=kind, date=day)


def test_names_for_tables_and_columns(desk: Desk) -> None:
    desk.put("ppl.csv", _PEOPLE)
    desk.put("old.csv", _PEOPLE.replace("team", "grp"))
    desk.tidy()
    desk.sync.correct_table("ppl", name="  참가자   명단 ")
    desk.sync.correct_table("ppl", column="NO", name="번호")
    table = _table(desk, "ppl")
    assert table.label == NameTag("참가자 명단", "user")
    assert [(one.name, one.label) for one in table.columns] == [("no", NameTag("번호", "user"))]
    # 제목이 같은 열이면 다른 표에서도 그 이름을 쓴다. AI가 붙인 것보다 먼저다.
    header = _entry(desk, "old").header_key
    _save(desk, Label("column", column_subject(header, "no"), "순번", model="m"))
    assert _table(desk, "old").columns[0].label == NameTag("번호", "user")
    assert desk.user_tables() == {"ppl", "old"}
    for bad in ("   ", "가" * 41):
        with pytest.raises(InputError, match="40글자"):
            desk.sync.correct_table("ppl", name=bad)
    with pytest.raises(InputError, match="그런 표가 없습니다"):
        desk.sync.correct_table("none", name="이름")
    with pytest.raises(InputError, match="그런 열이 없습니다"):
        desk.sync.correct_table("ppl", column="없음", name="이름")


# 가리기


def _values(desk: Desk, table: str, column: str) -> list[str]:
    return [value for (value,) in desk.rows(f'SELECT "{column}" FROM "{table}"')]


def test_an_added_column_is_hidden_and_shown_again(desk: Desk) -> None:
    desk.put("ppl.csv", _PEOPLE)
    desk.tidy()
    assert _values(desk, "ppl", "part_nm")[0] == "가나다1"
    subject = column_subject(_entry(desk, "ppl").header_key, "part_nm")
    _save(desk, Label("mask", subject, HIDE, model="m"))
    # 다시 읽기 전에는 가렸다고 하지 않는다.
    assert _table(desk, "ppl").columns == ()
    desk.tidy()
    assert "가나다" not in "".join(_values(desk, "ppl", "part_nm"))
    table = _table(desk, "ppl")
    assert table.masked_columns == ("part_nm",)
    assert [(one.name, one.hidden_by) for one in table.columns] == [("part_nm", "ai")]
    # 한 번 더 살펴도 다시 읽지 않는다.
    assert desk.sync.run_once().changed == []

    desk.sync.correct_table("ppl", column="part_nm", hide=False)
    desk.tidy()
    assert _values(desk, "ppl", "part_nm")[0] == "가나다1"
    assert _table(desk, "ppl").masked_columns == ()
    _save(desk, Label("mask", subject, HIDE, model="m"))
    desk.tidy()
    assert _table(desk, "ppl").masked_columns == ()


def test_an_added_column_is_hidden_in_every_file_of_a_joined_table(desk: Desk) -> None:
    for part in (1, 2):
        desk.put(f"ppl_{part}.csv", _PEOPLE.replace("가나다", f"가나다{part}"))
    desk.tidy()
    desk.sync.answer(desk.ask("join").id, "together", name="ppl")
    desk.tidy()
    desk.sync.correct_table("ppl", column="part_nm", hide=True)
    desk.tidy()
    assert "가나다" not in "".join(_values(desk, "ppl", "part_nm"))
    assert _table(desk, "ppl").columns[0].hidden_by == "user"

    (desk.folder / "ppl_2.csv").unlink()
    desk.tidy()
    with pytest.raises(InputError, match="없어진 파일"):
        desk.sync.correct_table("ppl", column="part_nm", hide=False)
    desk.sync.answer("gone", "remove")
    desk.sync.correct_table("ppl", column="part_nm", hide=False)
    desk.tidy()
    assert _values(desk, "ppl", "part_nm")[0] == "가나다11"


@pytest.mark.parametrize("joined", [False, True])
def test_a_kept_table_is_hidden_without_its_file(desk: Desk, joined: bool) -> None:
    # 폴더에서 지우고 남겨 둔 파일은 다시 읽을 수 없으므로 넣어 둔 값을 가린다.
    for part in (1, 2) if joined else (1,):
        desk.put(f"ppl_{part}.csv", _PEOPLE.replace("가나다", f"가나다{part}"))
    desk.tidy()
    name = "ppl" if joined else "ppl_1"
    if joined:
        desk.sync.answer(desk.ask("join").id, "together", name=name)
        desk.tidy()
    for file in list(desk.folder.iterdir()):
        file.unlink()
    desk.tidy()
    desk.sync.answer("gone", "keep")
    before = len(_values(desk, name, "part_nm"))

    desk.sync.correct_table(name, column="part_nm", hide=True)
    desk.tidy()
    hidden = _values(desk, name, "part_nm")
    assert len(hidden) == before
    assert all(value.startswith("h_") for value in hidden)
    assert "가나다".encode() not in desk.workspace.data_db.read_bytes()
    assert _values(desk, name, "team")[0] == "부서1"
    table = _table(desk, name)
    assert (table.masked_columns, table.columns[0].hidden_by) == (("part_nm",), "user")
    # 기록을 남기기 전에 꺼졌어도 가린 값을 또 가리지 않는다.
    with FolderState(desk.workspace.state_db) as state:
        state.save_masking(one.having(masking={}) for one in state.tables())
    desk.tidy()
    assert _values(desk, name, "part_nm") == hidden
    assert _table(desk, name).masked_columns == ("part_nm",)
    with pytest.raises(InputError, match="없어진 파일"):
        desk.sync.correct_table(name, column="part_nm", hide=False)


def test_a_key_column_of_a_kept_table_can_be_hidden(desk: Desk) -> None:
    desk.put("ppl.csv", _PEOPLE)
    desk.put("상담.csv", "번호,이메일\n" + "".join(f"{n},u{n}@a.example\n" for n in range(9)))
    desk.tidy()
    assert "PRIMARY KEY" in str(desk.rows("SELECT sql FROM sqlite_master WHERE name = 'ppl'"))
    (desk.folder / "ppl.csv").unlink()
    desk.tidy()
    desk.sync.correct_table("ppl", column="no", hide=True)
    desk.tidy()
    assert all(value.startswith("h_") for value in _values(desk, "ppl", "no"))
    assert desk.user_tables() == {"ppl", "상담"}
    assert len(desk.rows('SELECT * FROM "_etl_masking_keys"')) == 1


def test_a_table_that_cannot_be_read_again_is_hidden_too(desk: Desk) -> None:
    desk.put("ppl.csv", _PEOPLE)
    desk.tidy()
    desk.sync.correct_table("ppl", column="part_nm", hide=True)
    (desk.folder / "ppl.csv").write_bytes(b"\xff\xfe\x00")
    assert [one.path for one in desk.tidy().not_loaded] == ["ppl.csv"]
    assert all(value.startswith("h_") for value in _values(desk, "ppl", "part_nm"))


def test_what_rules_hide_stays_hidden(desk: Desk) -> None:
    desk.put("상담.csv", "번호,전화번호\n" + "".join(f"{n},010-0000-000{n}\n" for n in range(1, 7)))
    desk.tidy()
    with pytest.raises(InputError, match="하나씩 풀 수 없습니다"):
        desk.sync.correct_table("상담", column="전화번호", hide=False)
    subject = column_subject(_entry(desk, "상담").header_key, "전화번호")
    _save(desk, Label("mask", subject, "none", model="m"))
    desk.tidy()
    assert _table(desk, "상담").masked_columns == ("전화번호",)


def test_nothing_is_hidden_when_masking_is_off(desk: Desk) -> None:
    desk.put("ppl.csv", _PEOPLE)
    desk.tidy()
    desk.sync.correct_table("ppl", column="part_nm", hide=True)
    desk.sync = desk.another(mask_personal=False)
    desk.tidy()
    assert _values(desk, "ppl", "part_nm")[0] == "가나다1"
    assert _table(desk, "ppl").columns == ()
    with pytest.raises(InputError, match="--mask-pii"):
        desk.sync.correct_table("ppl", column="team", hide=True)


# 확인할 것


def test_an_offer_is_used_only_after_the_user_says_so(desk: Desk) -> None:
    for name in ("가.docx", "나.docx", "다.docx"):
        write_docx(desk.folder / name, f"{name} 지어낸 글 2031-03-05")
    desk.tidy()
    for name in ("가.docx", "나.docx"):
        _offer(desk, name, kind="letter", day="2031-03-05")
    with FolderState(desk.workspace.state_db) as state:
        label = state.labels("type")["다.docx"]
        state.save_ai_labels([label.having(made_by="ai", standing="open", model="m")])
    questions = {(one.kind, one.subject): one for one in desk.report().questions}
    assert len(questions) == 5
    offered = questions["type", "가.docx"]
    assert (offered.suggested, offered.suggested_by) == ("letter", "ai")
    assert questions["type", "다.docx"].suggested == ""
    assert _document(desk, "가.docx").type is None

    desk.sync.answer(offered.id, "report")
    desk.sync.answer(questions["date", "가.docx"].id, "none")
    assert _document(desk, "가.docx").type == NameTag("보고서", "user")
    assert desk.sync.accept() == 2
    found = _document(desk, "나.docx")
    assert (found.type, found.date) == (NameTag("편지·메일", "user"), NameTag("2031-03-05", "user"))
    (left,) = desk.report().questions
    assert (left.kind, left.subject) == ("type", "다.docx")
    with pytest.raises(InputError, match="그런 문서 종류가 없습니다"):
        desk.sync.answer(left.id, "소설")


@pytest.mark.parametrize(("choice", "hidden"), [("hide", ("part_nm",)), ("show", ())])
def test_an_unsure_column_is_asked_about(desk: Desk, choice: str, hidden: tuple[str, ...]) -> None:
    desk.put("ppl.csv", _PEOPLE)
    desk.tidy()
    header = _entry(desk, "ppl").header_key
    subject = column_subject(header, "part_nm")
    _save(
        desk,
        Label("mask", subject, standing="open", model="m"),
        Label("column", subject, "참가자", model="m"),
    )
    question = desk.ask("mask")
    assert "part_nm(참가자)" in question.title
    assert question.items == ("ppl",)
    with pytest.raises(InputError, match="hide"):
        desk.sync.answer(question.id, "maybe")
    desk.sync.answer(question.id, choice)
    assert desk.tidy().questions == ()
    assert _table(desk, "ppl").masked_columns == hidden


def test_files_that_go_on_are_suggested_as_one_table(desk: Desk) -> None:
    desk.put_sales("판매_1월.csv", range(1, 7))
    desk.put_sales("판매_2월.csv", range(8, 14))
    desk.tidy()
    question = desk.ask("join")
    assert (question.suggested, question.suggested_by) == ("together", "rule")
    desk.put_sales("반품.csv", range(15, 20))
    desk.tidy()
    assert desk.ask("join").suggested == ""
