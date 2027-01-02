"""에이전트가 자료 폴더의 표를 읽는 도구. 읽기만 되고 개인정보는 가려진다."""

from __future__ import annotations

import sqlite3
import sys
import threading
import time
from contextlib import closing
from pathlib import Path

import pytest

from autoetl.agents import cells, limits, tools
from autoetl.agents.limits import PAGE_BYTES, size_of
from autoetl.agents.protocol import ToolError
from tests._agent_helpers import AgentDesk, make_desk

_WAIT_SECONDS = 60


@pytest.fixture
def desk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AgentDesk:
    return make_desk(tmp_path, monkeypatch)


@pytest.fixture
def members(desk: AgentDesk) -> AgentDesk:
    desk.put_members()
    desk.put_sales("매출.csv", range(1, 20))
    desk.tidy()
    return desk


# 목록과 열


def test_tables_are_listed_with_what_was_left_out(members: AgentDesk) -> None:
    members.put("그림.png", "x")
    members.put_papers()
    members.tidy()
    found = members.call("list_tables")
    assert [(one["name"], one["rows"], one["files"]) for one in found["tables"]] == [
        ("매출", 19, ["매출.csv"]),
        ("재고", 8, ["재고.xlsx::재고"]),
        ("회원", 12, ["회원.csv"]),
    ]
    assert found["documents"] == {"count": 1, "readable": False}
    assert found["not_loaded"] == {"files": ["그림.png"]}


def test_nothing_sorted_yet_is_said_with_the_progress(desk: AgentDesk) -> None:
    desk.tools = tools.AgentTools("codex", lambda: "파일을 읽는 중입니다(3개 중 1번째).")
    with pytest.raises(ToolError, match=r"아직 정리하지 않았습니다.*3개 중 1번째"):
        desk.call("list_tables")


def test_a_folder_without_tables_says_so(desk: AgentDesk) -> None:
    desk.tidy()
    assert desk.call("list_tables")["tables"] == []
    with pytest.raises(ToolError, match="아직 넣은 표가 없습니다"):
        desk.call("query_tables", sql="SELECT 1")


def test_many_files_in_one_table_are_counted(desk: AgentDesk) -> None:
    for month in range(1, 8):
        desk.put_sales(f"매출_{month}월.csv", [month, month + 1])
    desk.tidy()
    question = desk.ask("join")
    desk.sync.answer(question.id, "together")
    (table,) = desk.call("list_tables")["tables"]
    assert table["file_count"] == 7
    assert len(table["files"]) == 5
    columns = desk.call("describe_table", table=table["name"])["columns"]
    assert any(column.get("holds") == "원본 파일의 이름" for column in columns)


def test_columns_are_described_with_hidden_examples(members: AgentDesk) -> None:
    found = members.call("describe_table", table="회원")
    columns = {column["name"]: column for column in found["columns"]}
    assert found["rows"] == 12
    assert columns["전화번호"]["hidden"] == "mask"
    assert columns["전화번호"]["examples"][0] == "010-****-0001"
    assert "hidden" not in columns["회원번호"]
    assert columns["메모"]["examples"] == ["메모 없음", "다시 걸 번호 010-****-9012"]
    assert "세거나" in found["note"]
    assert not any(name.startswith("_") for name in columns)


def test_a_title_that_is_really_a_value_is_hidden(desk: AgentDesk) -> None:
    rows = "".join(f"가게{n},{n}\n" for n in range(1, 9))
    desk.put("연락.csv", "담당 010-1234-5678,순번\n" + rows)
    desk.tidy()
    columns = desk.call("describe_table", table="연락")["columns"]
    assert "담당 010-****-5678" in [column.get("title") for column in columns]


def test_an_unknown_table_points_to_the_list(members: AgentDesk) -> None:
    with pytest.raises(ToolError, match="그런 표가 없습니다: 없음"):
        members.call("describe_table", table="없음")
    with pytest.raises(ToolError, match="있는 표: 매출, 회원"):
        members.call("query_tables", sql="SELECT * FROM 없음")


# SQL


@pytest.mark.parametrize(
    ("sql", "rows"),
    [
        ("SELECT count(*) FROM 회원", [[12]]),
        ("SELECT count(*) FROM 회원 JOIN 매출", [[12 * 19]]),
        ("WITH 고름 AS (SELECT * FROM 회원) SELECT count(*) FROM 고름", [[12]]),
        ("SELECT 회원번호 FROM 회원 ORDER BY 1 LIMIT 1;", [["M001"]]),
        ("SELECT sum(금액), count(DISTINCT 상품) FROM 매출", [[19000, 3]]),
        ("SELECT value FROM json_each('[1, 2]')", [[1], [2]]),
        ("SELECT name FROM sqlite_master WHERE name = '회원'", [["회원"]]),
        ("VALUES (1), (NULL)", [[1], [None]]),
        ("SELECT x'00ff', 9e999", [["(글자가 아닌 값 2바이트)", "inf"]]),
    ],
)
def test_reading_sql_works(members: AgentDesk, sql: str, rows: list[list[object]]) -> None:
    assert members.call("query_tables", sql=sql)["rows"] == rows


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM 회원",
        "UPDATE main.회원 SET 메모 = ''",
        "INSERT INTO 회원 (회원번호) VALUES ('x')",
        "DROP TABLE main.회원",
        "CREATE TEMP TABLE t (a)",
        "ATTACH ':memory:' AS other",
        "VACUUM",
        "VACUUM INTO 'copy.sqlite'",
        "/* SELECT */ VACUUM main INTO 'copy.sqlite'",
        "PRAGMA query_only = OFF",
        "PRAGMA table_info(회원)",
        "SELECT * FROM pragma_table_info('회원')",
        "SELECT count(*) FROM pragma_table_info('회원')",
        "SELECT load_extension('x')",
        "SELECT 1; SELECT 2",
        "BEGIN",
        # 가리기 전의 값이 든 원본 표.
        "SELECT * FROM main.회원",
        "SELECT 전화번호 FROM main.회원",
        "WITH 회원 AS (SELECT * FROM main.회원) SELECT * FROM 회원",
        "WITH read_0 AS (SELECT * FROM main.회원) SELECT * FROM read_0",
        "SELECT (SELECT 전화번호 FROM main.회원)",
        # 관리용 표.
        "SELECT * FROM _etl_datasets",
        "SELECT count(*) FROM _etl_datasets",
        "SELECT * FROM sqlite_temp_master",
        "SELECT sql FROM sqlite_temp_schema",
    ],
)
def test_anything_else_is_refused(members: AgentDesk, sql: str) -> None:
    before = members.rows("SELECT * FROM 회원")
    with pytest.raises(ToolError, match="읽는 SQL"):
        members.call("query_tables", sql=sql)
    assert members.rows("SELECT * FROM 회원") == before
    assert not Path("copy.sqlite").exists()


def test_mistakes_in_sql_are_explained(members: AgentDesk) -> None:
    with pytest.raises(ToolError, match=r"그런 열이 없습니다.*describe_table"):
        members.call("query_tables", sql="SELECT 없음 FROM 회원")
    with pytest.raises(ToolError, match="실행하지 못했습니다"):
        members.call("query_tables", sql="SELECT FROM")


@pytest.mark.skipif(sys.version_info < (3, 11), reason="파이썬 3.11부터 크기를 제한할 수 있다")
def test_a_huge_value_is_refused(members: AgentDesk) -> None:
    with pytest.raises(ToolError, match="too big"):
        members.call("query_tables", sql="SELECT length(zeroblob(500000000))")


def test_endless_sql_is_stopped(members: AgentDesk, monkeypatch: pytest.MonkeyPatch) -> None:
    endless = "WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM n) SELECT max(x) FROM n"
    monkeypatch.setattr(limits.TimeLimit.__init__, "__defaults__", (0.2,))
    with pytest.raises(ToolError, match="안에 끝나지 않아"):
        members.call("query_tables", sql=endless)

    monkeypatch.setattr(limits.TimeLimit.__init__, "__defaults__", (_WAIT_SECONDS,))
    cancelled = threading.Event()
    threading.Timer(0.2, cancelled.set).start()
    with pytest.raises(ToolError):
        members.tools.call("query_tables", {"sql": endless}, cancelled)


# 개인정보


def test_values_saved_without_masking_are_still_hidden(desk: AgentDesk) -> None:
    desk.sync = desk.another(mask_personal=False)
    desk.put_members()
    desk.tidy()
    assert desk.rows("SELECT 전화번호 FROM 회원 LIMIT 1") == [("010-1234-0001",)]

    (row,) = desk.call("query_tables", sql="SELECT * FROM 회원 WHERE 회원번호 = 'M003'")["rows"]
    said = " ".join(map(str, row))
    assert "010-****-0003" in said
    assert "1000003" not in said
    assert "user3@" not in said
    assert "010-****-9012" in said
    columns = desk.call("describe_table", table="회원")["columns"]
    assert {one["name"]: one.get("hidden") for one in columns}["주민등록번호"] == "mask"
    # 가린 뒤의 값만 견줄 수 있다.
    sql = "SELECT count(*) FROM 회원 WHERE 전화번호 = '010-1234-0001'"
    assert desk.call("query_tables", sql=sql)["rows"] == [[0]]


def test_unmasked_keys_become_codes_that_can_still_be_counted(desk: AgentDesk) -> None:
    desk.sync = desk.another(mask_personal=False)
    rows = "".join(f"010-1234-{n:04},{n}\n" for n in range(1, 31))
    desk.put("연락처.csv", "휴대폰번호,순번\n" + rows)
    desk.tidy()
    with closing(sqlite3.connect(desk.workspace.data_db)) as conn:
        conn.execute("UPDATE _etl_column_registry SET is_unique = 1")
        conn.commit()
    found = desk.call("describe_table", table="연락처")["columns"][0]
    assert found["hidden"] == "code"
    sql = "SELECT count(DISTINCT 휴대폰번호), min(휴대폰번호) FROM 연락처"
    ((count, code),) = desk.call("query_tables", sql=sql)["rows"]
    assert count == 30
    assert "010" not in code[:3]


@pytest.mark.parametrize(
    ("picked", "seen"),
    [
        ("substr(메모, 13, 4)", "****"),
        ("replace(메모, '-', '/')", "다시 걸 번호 010/****/9012"),
        ("메모 || '5'", "다시 걸 번호 010-****-90125"),
        ("hex(substr(메모, 13, 4))", "2A2A2A2A"),
        ("instr(메모, '5678')", 0),
        ("메모 LIKE '%5678%'", 0),
    ],
)
def test_sql_cannot_take_a_number_in_a_note_apart(
    members: AgentDesk, picked: str, seen: object
) -> None:
    sql = f"SELECT {picked} FROM 회원 WHERE 메모 LIKE '다시 걸 번호%'"
    assert members.call("query_tables", sql=sql)["rows"] == [[seen]]


def test_a_number_loaded_later_is_hidden_too(desk: AgentDesk) -> None:
    sql = "SELECT substr(메모, 1, 8) FROM 매장 ORDER BY 1"
    rows = [f"{n},메모{n}" for n in range(1, 9)]
    desk.put("매장.csv", "\n".join(["순번,메모", *rows]))
    desk.tidy()
    assert desk.call("query_tables", sql=sql)["rows"][0] == ["메모1"]
    desk.put("매장.csv", "\n".join(["순번,메모", *rows, "9,010-5678-9012"]))
    desk.tidy()
    assert desk.call("query_tables", sql=sql)["rows"][0] == ["010-****"]


def test_hidden_notes_still_compare_as_text(desk: AgentDesk) -> None:
    rows = [f"A{n},{n}" for n in range(1, 9)]
    desk.put("코드.csv", "\n".join(["코드,순번", *rows, "0101,9", "010-5678-9012,10"]))
    desk.tidy()
    sql = "SELECT 순번 FROM 코드 WHERE 코드 IN ('0101', '010-****-9012') ORDER BY 1"
    assert desk.call("query_tables", sql=sql)["rows"] == [[9], [10]]


def test_looking_through_a_big_table_goes_on_from_where_it_stopped(
    members: AgentDesk, monkeypatch: pytest.MonkeyPatch
) -> None:
    def slowly(value: object) -> object:
        time.sleep(0.5)
        return value

    sql = "SELECT count(*) FROM 회원 WHERE 메모 LIKE '다시%'"
    with monkeypatch.context() as patched:
        patched.setattr(cells, "_clean", slowly)
        patched.setattr(limits.TimeLimit.__init__, "__defaults__", (0.1,))
        with pytest.raises(ToolError, match="한 번 더 불러"):
            members.call("query_tables", sql=sql)
    assert members.call("query_tables", sql=sql)["rows"] == [[1]]


# 나누어 읽기


def test_long_results_are_read_in_parts(desk: AgentDesk) -> None:
    rows = "".join(f"{n},{'가나다라마바사' * 8}{n}\n" for n in range(900))
    desk.put("긴 표.csv", "번호,설명\n" + rows)
    desk.tidy()
    (table,) = desk.call("list_tables")["tables"]
    sql = f'SELECT 번호, 설명 FROM "{table["name"]}" ORDER BY 번호'
    seen: list[int] = []
    offset: int | None = 0
    while offset is not None:
        found = desk.call("query_tables", sql=sql, offset=offset, limit=400)
        assert size_of(found) < PAGE_BYTES + 1_000
        seen += [row[0] for row in found["rows"]]
        offset = found.get("next_offset")
    assert seen == list(range(900))


def test_one_huge_cell_is_shortened(desk: AgentDesk) -> None:
    desk.put("표.csv", f"번호,글\n1,{'가' * 50_000}\n2,나\n")
    desk.tidy()
    found = desk.call("query_tables", sql="SELECT 글 FROM 표 ORDER BY 번호")
    assert found["rows"][0][0].endswith("…(모두 50,000자)")
    assert found["rows"][1] == ["나"]


def test_a_wide_row_is_shortened_or_refused(desk: AgentDesk) -> None:
    desk.put("표.csv", f"번호,글\n1,{'가' * 1_000}\n2,나\n")
    desk.tidy()
    wide = "SELECT {} FROM 표 ORDER BY 번호"
    found = desk.call("query_tables", sql=wide.format(", ".join(["글"] * 300)))
    assert size_of(found) <= PAGE_BYTES + 100
    assert found["rows"][0][0].endswith("…(모두 1,000자)")
    assert found["rows"][1] == ["나"] * 300
    too_wide = wide.format(", ".join(["글"] * 900))
    with pytest.raises(ToolError, match="열이 900개라"):
        desk.call("query_tables", sql=too_wide)


@pytest.mark.parametrize(
    ("arguments", "said"),
    [
        ({}, "`sql`이 필요합니다"),
        ({"sql": 3}, "`sql`"),
        ({"sql": "SELECT 1", "offset": "아무"}, "정수"),
        ({"sql": "SELECT 1", "page": 2}, "모르는 인자입니다: page"),
    ],
)
def test_wrong_arguments_are_explained(
    members: AgentDesk, arguments: dict[str, object], said: str
) -> None:
    with pytest.raises(ToolError, match=said):
        members.call("query_tables", **arguments)


def test_numbers_outside_the_limits_are_brought_in(members: AgentDesk) -> None:
    sql = "SELECT 회원번호 FROM 회원 ORDER BY 1"
    found = members.call("query_tables", sql=sql, offset=-5, limit="2")
    assert found == {"columns": ["회원번호"], "rows": [["M001"], ["M002"]], "next_offset": 2}
    assert len(members.call("query_tables", sql=sql, limit=10**30)["rows"]) == 12
