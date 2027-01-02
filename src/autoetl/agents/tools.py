"""에이전트가 부른 도구를 돌리고 결과를 JSON 글로 적는다."""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from autoetl.agents.catalog import read_arguments
from autoetl.agents.limits import one_page
from autoetl.agents.masking import hide_personal
from autoetl.agents.permissions import may_read_documents
from autoetl.agents.protocol import ToolError
from autoetl.edition import own_command
from autoetl.folder.places import Workspace, read_settings, workspace_for

_TABLE_TOOLS = frozenset({"list_tables", "describe_table", "query_tables"})
_NAMED_FILES = 5
_EMPTY = "자료 폴더를 아직 정리하지 않았습니다. 잠시 뒤 다시 불러 주세요."
_BUSY = "지금 자료를 넣고 있어 읽지 못했습니다. 잠시 뒤 다시 불러 주세요."
_NO_TABLE = "그런 표가 없습니다: {}. list_tables로 이름을 봐 주세요."
_LOCKED_DOCUMENTS = (
    "이 에이전트에게는 문서를 읽는 허락이 없습니다. 문서가 필요하면 사용자에게 {how} 켜 달라고 "
    "부탁하세요. 허락을 직접 켜거나 원본 폴더를 대신 열지 마세요."
)


def _how_to_allow(agent: str) -> str:
    if not agent:
        return "에이전트를 이름과 함께 다시 연결하고(`mcp --agent 이름`) 문서 읽기를"
    return f"`{own_command()} agent documents {agent} on`으로"


def _some(names: Sequence[str]) -> dict[str, Any]:
    """파일이 많으면 앞의 몇 개와 모두 몇 개인지만."""
    found: dict[str, Any] = {"files": [hide_personal(name) for name in names[:_NAMED_FILES]]}
    if len(names) > _NAMED_FILES:
        found["file_count"] = len(names)
    return found


class AgentTools:
    """에이전트 하나가 쓰는 도구. 부를 때마다 지금 고른 자료 폴더를 본다."""

    def __init__(self, agent: str, progress: Callable[[], str] = str) -> None:
        self._agent = agent
        # 폴더를 정리하는 일이 어디까지 되었는지 알려 준다.
        self._progress = progress

    def call(self, name: str, arguments: Mapping[str, Any], cancelled: threading.Event) -> str:
        """도구 하나를 돌려 에이전트가 읽을 글을 만든다."""
        given = read_arguments(name, arguments)
        if name not in _TABLE_TOOLS and not may_read_documents(self._agent):
            raise ToolError(_LOCKED_DOCUMENTS.format(how=_how_to_allow(self._agent)))
        workspace = workspace_for(read_settings().folder)
        if not workspace.state_db.exists():
            raise ToolError(" ".join(filter(None, (_EMPTY, self._progress()))))
        try:
            if name in _TABLE_TOOLS:
                result = self._about_tables(name, given, workspace, cancelled)
            else:
                result = self._about_documents(name, given, workspace, cancelled)
        except sqlite3.OperationalError:
            raise ToolError(_BUSY) from None
        return json.dumps(result, ensure_ascii=False, separators=(",", ":"))

    def _about_tables(
        self, name: str, given: dict[str, Any], workspace: Workspace, cancelled: threading.Event
    ) -> dict[str, Any]:
        from autoetl.agents.tables import Tables
        from autoetl.folder.report import folder_report
        from autoetl.folder.state import shown

        tables = Tables(workspace)
        if name == "query_tables":
            return tables.query(cancelled=cancelled, **given)
        report = folder_report(workspace)
        if name == "list_tables":
            return self._list_tables(report, given["offset"])
        wanted = shown(given["table"]).casefold()
        found = next((one for one in report.tables if shown(one.name).casefold() == wanted), None)
        if found is None:
            raise ToolError(_NO_TABLE.format(given["table"]))
        return {"table": found.name, "rows": found.rows, **tables.describe(found, given["offset"])}

    def _list_tables(self, report: Any, offset: int) -> dict[str, Any]:
        listed = [
            {
                "name": table.name,
                **({"label": table.label.value} if table.label else {}),
                "rows": table.rows,
                **_some(table.files),
            }
            for table in report.tables[offset:]
        ]
        page, has_more = one_page(listed)
        result: dict[str, Any] = {"tables": page}
        if has_more:
            result["next_offset"] = offset + len(page)
        if offset:
            return result
        result["documents"] = {
            "count": len(report.documents),
            "readable": may_read_documents(self._agent),
        }
        if report.not_loaded:
            result["not_loaded"] = _some([file.path for file in report.not_loaded])
        if report.questions:
            result["questions_for_user"] = len(report.questions)
        if note := self._progress():
            result["note"] = note
        return result

    def _about_documents(
        self, name: str, given: dict[str, Any], workspace: Workspace, cancelled: threading.Event
    ) -> dict[str, Any]:
        from autoetl.agents.documents import Documents
        from autoetl.folder.report import folder_report

        documents = Documents(workspace, folder_report(workspace))
        if name == "search_documents":
            return documents.search(**given)
        if name == "get_outline":
            return documents.outline(**given)
        if name == "read_section":
            return documents.read(**given)
        if name == "list_document_tables":
            return documents.tables(**given)
        return documents.query(cancelled=cancelled, **given)


__all__ = ["AgentTools"]
