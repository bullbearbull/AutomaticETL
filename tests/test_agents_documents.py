"""에이전트가 자료 폴더의 문서를 읽는 도구. 사용자가 켜야 읽고, 개인정보는 가려진다."""

from __future__ import annotations

import json
import stat
import sys
from pathlib import Path

import pytest

from autoetl.agents import limits
from autoetl.agents.limits import PAGE_BYTES, piece_of, size_of
from autoetl.agents.permissions import agent_name, let_read_documents, may_read_documents
from autoetl.agents.protocol import ToolError
from autoetl.agents.tools import AgentTools
from autoetl.core.errors import InputError
from autoetl.folder.places import stores_dir
from autoetl.folder.state import FileEntry, FolderState
from tests._agent_helpers import AgentDesk, make_desk
from tests._folder_helpers import FORM, write_docx, write_xlsx

_DOCUMENT_TOOLS = {
    "search_documents": {"query": "계약"},
    "get_outline": {},
    "read_section": {"section_id": "x:1"},
    "list_document_tables": {},
    "query_document_table": {"table_id": "x:1"},
}


@pytest.fixture
def desk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AgentDesk:
    desk = make_desk(tmp_path, monkeypatch)
    desk.put_papers()
    desk.tidy()
    return desk


@pytest.fixture
def reader(desk: AgentDesk) -> AgentDesk:
    desk.allow_documents()
    return desk


def _only_document(desk: AgentDesk) -> str:
    (document,) = desk.call("get_outline")["documents"]
    return str(document["doc_id"])


# 허락


@pytest.mark.parametrize("name", _DOCUMENT_TOOLS)
def test_documents_are_closed_until_the_user_opens_them(desk: AgentDesk, name: str) -> None:
    with pytest.raises(ToolError, match=r"허락이 없습니다.*agent documents codex on"):
        desk.call(name, **_DOCUMENT_TOOLS[name])
    assert desk.call("list_tables")["documents"] == {"count": 1, "readable": False}


def test_the_choice_takes_effect_at_once_and_only_for_that_agent(desk: AgentDesk) -> None:
    desk.allow_documents()
    assert desk.call("search_documents", query="계약 금액")["results"]
    assert desk.call("list_tables")["documents"]["readable"] is True
    assert may_read_documents("hermes") is False

    let_read_documents("codex", False)
    with pytest.raises(ToolError, match="허락이 없습니다"):
        desk.call("search_documents", query="계약 금액")


def test_an_agent_without_a_name_never_reads_documents(desk: AgentDesk) -> None:
    desk.tools = AgentTools("")
    with pytest.raises(ToolError, match="--agent"):
        desk.call("get_outline")
    assert may_read_documents("") is False


@pytest.mark.parametrize(
    "written", ["", "{", "[]", '{"documents": "codex"}', '{"documents": [1]}', '{"documents": {}}']
)
def test_a_broken_choice_file_means_nobody(desk: AgentDesk, written: str) -> None:
    (stores_dir() / "agents.json").parent.mkdir(parents=True, exist_ok=True)
    (stores_dir() / "agents.json").write_text(written, encoding="utf-8")
    assert may_read_documents("codex") is False
    desk.allow_documents()
    assert may_read_documents("codex") is True


def test_the_choice_file_holds_only_names(reader: AgentDesk) -> None:
    let_read_documents("hermes", True)
    path = stores_dir() / "agents.json"
    assert json.loads(path.read_text(encoding="utf-8")) == {"documents": ["codex", "hermes"]}
    if sys.platform != "win32":
        assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700


def test_agent_names_are_simple() -> None:
    assert agent_name(" Codex ") == "codex"
    for written in ("", "한글", "a b", "-x", "a" * 41, "../x"):
        with pytest.raises(InputError, match="에이전트 이름"):
            agent_name(written)


# 찾기와 읽기


def test_documents_are_found_listed_and_read(reader: AgentDesk) -> None:
    (found,) = reader.call("search_documents", query="계약 금액")["results"]
    assert found["document"] == "계약서.docx"
    assert "삼백만 원" in found["text"]

    (document,) = reader.call("get_outline")["documents"]
    assert document["document"] == "계약서.docx"
    assert document["tables"] == 1
    outline = reader.call("get_outline", doc_id=document["doc_id"])
    assert [one["section_id"] for one in outline["sections"]] == [found["section_id"]]
    read = reader.call("read_section", section_id=found["section_id"])
    assert "삼백만 원" in read["text"]
    assert len(read["table_ids"]) == 1


def test_personal_values_never_leave_through_any_document_tool(reader: AgentDesk) -> None:
    doc_id = _only_document(reader)
    (table,) = reader.call("list_document_tables", doc_id=doc_id)["tables"]
    section = reader.call("get_outline", doc_id=doc_id)["sections"][0]["section_id"]
    said = [
        reader.call("search_documents", query="010-9876-5432"),
        reader.call("read_section", section_id=section),
        reader.call("query_document_table", table_id=table["table_id"]),
        # 글자를 나누어 물어도 가리기 전의 값은 없다.
        reader.call(
            "query_document_table",
            table_id=table["table_id"],
            sql="SELECT substr(휴대폰, 5, 4) AS 가운데 FROM tbl",
        ),
    ]
    for result in said:
        text = json.dumps(result, ensure_ascii=False)
        assert "9876" not in text
        assert "2222" not in text
        assert "hong@" not in text
    assert "010-****-5432" in said[1]["text"]


def test_personal_values_in_names_and_titles_are_hidden(reader: AgentDesk) -> None:
    write_docx(
        reader.folder / "010-3333-4444 통화.docx",
        "통화 기록을 적은 글이다.",
        table=[["010-5555-6666", "내용"], ["가", "나"]],
    )
    reader.tidy()
    said = [
        reader.call("get_outline"),
        reader.call("search_documents", query="통화 기록"),
        reader.call("list_document_tables"),
        reader.call("list_tables"),
    ]
    for result in said:
        text = json.dumps(result, ensure_ascii=False)
        assert "3333" not in text
        assert "5555" not in text
    assert "010-****-4444 통화.docx" in json.dumps(said[0], ensure_ascii=False)


def test_spreadsheets_are_not_shown_as_documents(reader: AgentDesk) -> None:
    write_xlsx(reader.folder / "휴가.xlsx", 신청=FORM)
    reader.tidy()
    asked = reader.ask("form")
    reader.sync.answer(asked.id, "document")
    reader.tidy()
    assert len(reader.call("get_outline")["documents"]) == 1
    assert reader.call("search_documents", query="휴가 신청서 가나다")["results"] == []
    tables = reader.call("list_document_tables")["tables"]
    assert {one["document"] for one in tables} == {"계약서.docx"}

    hidden = [entry.doc_id for entry in _files(reader) if entry.path == "휴가.xlsx"]
    assert hidden[0]
    for name, arguments in (
        ("get_outline", {"doc_id": hidden[0]}),
        ("search_documents", {"query": "휴가", "doc_id": hidden[0]}),
        ("read_section", {"section_id": f"{hidden[0]}:s0001"}),
        ("query_document_table", {"table_id": f"{hidden[0]}:t0001"}),
    ):
        with pytest.raises(ToolError, match=r"그런 .* 없습니다"):
            reader.call(name, **arguments)


def _files(desk: AgentDesk) -> list[FileEntry]:
    with FolderState(desk.workspace.state_db) as state:
        return list(state.files().values())


def test_wide_tables_in_documents_are_told_in_short(reader: AgentDesk) -> None:
    headers = [f"{'긴제목' * 60}{n}" for n in range(60)]
    write_docx(reader.folder / "넓은 표.docx", "넓은 표", table=[headers, ["값"] * 60])
    reader.tidy()
    found = reader.call("search_documents", query="긴제목")
    assert size_of(found) <= PAGE_BYTES
    (table,) = [one for one in found["tables"] if one["document"] == "넓은 표.docx"]
    assert table["column_count"] == 60 > len(table["columns"]) > 5


# 문서 속의 표


def test_a_table_in_a_document_is_asked_with_sql(reader: AgentDesk) -> None:
    (table,) = reader.call("list_document_tables")["tables"]
    assert table["columns"] == ["담당", "휴대폰", "금액"]
    found = reader.call(
        "query_document_table",
        table_id=table["table_id"],
        sql="SELECT 담당, 금액 FROM tbl ORDER BY 금액 DESC",
        limit=2,
    )
    assert found["rows"] == [["담당30", 30000], ["담당29", 29000]]
    assert found["next_offset"] == 2


@pytest.mark.parametrize(
    "sql",
    [
        "DROP TABLE tbl",
        "SELECT * FROM read_text('/etc/passwd')",
        "COPY tbl TO 'copy.csv'",
        "ATTACH 'x.db'",
        "SELECT 1; SELECT 2",
        "SELECT 없음 FROM tbl",
        "",
    ],
)
def test_other_sql_on_a_document_table_is_refused(reader: AgentDesk, sql: str) -> None:
    (table,) = reader.call("list_document_tables")["tables"]
    with pytest.raises(ToolError):
        reader.call("query_document_table", table_id=table["table_id"], sql=sql or "  ")
    assert not Path("copy.csv").exists()


def test_endless_sql_on_a_document_table_is_stopped(
    reader: AgentDesk, monkeypatch: pytest.MonkeyPatch
) -> None:
    (table,) = reader.call("list_document_tables")["tables"]
    monkeypatch.setattr(limits.TimeLimit.__init__, "__defaults__", (0.2,))
    with pytest.raises(ToolError, match="안에 끝나지 않아"):
        reader.call(
            "query_document_table",
            table_id=table["table_id"],
            sql="SELECT max(hash(a.i, b.i)) FROM range(1000000) a(i), range(1000000) b(i)",
        )


# 나누어 읽기


def test_a_long_document_is_read_to_the_end_in_parts(reader: AgentDesk) -> None:
    body = " ".join(f"제{n}조의 내용은 이러하다." for n in range(4_000))
    write_docx(reader.folder / "규정.docx", body)
    reader.tidy()
    listed = {one["document"]: one["doc_id"] for one in reader.call("get_outline")["documents"]}
    text = ""
    for section in reader.call("get_outline", doc_id=listed["규정.docx"])["sections"]:
        offset: int | None = 0
        while offset is not None:
            found = reader.call("read_section", section_id=section["section_id"], offset=offset)
            assert size_of(found) < PAGE_BYTES + 1_000
            text += found["text"]
            offset = found.get("next_offset")
    assert all(f"제{n}조의" in text for n in range(4_000))

    hit = reader.call("search_documents", query="제3999조의 내용")["results"][0]
    assert hit["characters"] > len(hit["text"])


def test_a_piece_ends_at_a_line_and_always_moves_on() -> None:
    lines = "".join(f"{n}번째 줄\n" for n in range(100))
    piece, offset = piece_of(lines, 0, room=200)
    assert piece.endswith("\n")
    assert offset == len(piece)
    assert piece_of(lines, len(lines), room=200) == ("", None)

    seen = ""
    place: int | None = 0
    while place is not None:
        part, place = piece_of('"\x01😀' * 50, place, room=40)
        assert part
        seen += part
    assert seen == '"\x01😀' * 50


def test_a_busy_index_is_explained(reader: AgentDesk) -> None:
    reader.workspace.documents_db.unlink()
    with pytest.raises(ToolError, match="잠시 뒤 다시"):
        reader.call("get_outline")
