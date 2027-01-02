"""자료 폴더의 문서를 에이전트에게 읽기 전용으로 보여 준다.

사용자가 그 에이전트에게 문서를 읽게 했을 때만 쓴다. 전화번호, 주민등록번호, 이메일은 글을
나누거나 SQL을 돌리기 전에 가린다. 엑셀은 색인에도 들어 있지만, 열마다 가려 둔 표로만 보여
준다.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from itertools import islice
from typing import Any

import duckdb

from autoetl.agents.limits import TimeLimit, one_page, piece_of, short_text
from autoetl.agents.masking import hide_personal
from autoetl.agents.protocol import ToolError
from autoetl.agents.tables import paged_rows
from autoetl.docindex.contracts import EvidenceHit, IndexedTableInfo, SectionNode
from autoetl.docindex.store import DocumentIndex, cells_as_table, validate_readonly_sql
from autoetl.folder.places import Workspace
from autoetl.folder.report import FolderReport
from autoetl.folder.state import FolderState, shown
from autoetl.parser.adapters import ParserInputError

# 엑셀이 많아도 그 뒤의 문서가 남도록 넉넉히 찾는다.
_CANDIDATES = 50
_RELATED_TABLES = 5
_SQL_MEMORY = "1GB"
_SNIPPET_CHARS = 1_200
_BEFORE_MATCH_CHARS = 200
_LONGEST_TITLE = 200
_BUSY = "지금 문서를 넣고 있어 읽지 못했습니다. 잠시 뒤 다시 불러 주세요."
_NO_DOCUMENT = "그런 문서가 없습니다: {}. get_outline으로 doc_id를 봐 주세요."
_NO_SECTION = "그런 부분이 없습니다: {}. get_outline으로 section_id를 봐 주세요."
_NO_TABLE = "그런 표가 없습니다: {}. list_document_tables로 table_id를 봐 주세요."
_EMPTY_TABLE = "칸이 비어 있는 표입니다."


def _title(text: str) -> str:
    return short_text(hide_personal(text), _LONGEST_TITLE)


def _pages(first: int, last: int) -> str:
    return str(first) if first == last else f"{first}-{last}"


def _snippet(hit: EvidenceHit) -> dict[str, Any]:
    """찾은 말이 처음 나오는 곳 앞뒤의 글."""
    text = hide_personal(hit.full_text)
    lowered = text.lower()
    places = [place for term in hit.matched_terms if (place := lowered.find(term)) >= 0]
    start = max(0, min(places, default=0) - _BEFORE_MATCH_CHARS)
    if len(text) <= _SNIPPET_CHARS:
        return {"text": text}
    return {
        "text": text[start : start + _SNIPPET_CHARS],
        "text_offset": start,
        "characters": len(text),
    }


class Documents:
    """자료 폴더 하나의 문서를 읽는다. 부를 때마다 색인을 열고 닫는다."""

    def __init__(self, workspace: Workspace, report: FolderReport) -> None:
        self._workspace = workspace
        self._tags = {document.path: document for document in report.documents}
        with FolderState(workspace.state_db) as state:
            self._paths = {
                entry.doc_id: entry.path
                for entry in state.files().values()
                if entry.doc_id and entry.kind != "table"
            }

    def __len__(self) -> int:
        return len(self._paths)

    @contextmanager
    def _open(self) -> Iterator[DocumentIndex]:
        try:
            with DocumentIndex(self._workspace.documents_db, read_only=True) as index:
                yield index
        except sqlite3.OperationalError:
            raise ToolError(_BUSY) from None

    def _known(self, doc_id: str) -> str:
        if doc_id not in self._paths:
            raise ToolError(_NO_DOCUMENT.format(doc_id))
        return doc_id

    def _name(self, doc_id: str) -> str:
        """자료 폴더에서부터의 경로. 전체 경로에는 사용자의 이름이 들어 있다."""
        return hide_personal(shown(self._paths[doc_id]))

    # 찾기

    def search(self, query: str, *, doc_id: str, limit: int) -> dict[str, Any]:
        """질문과 가까운 부분을 찾아 그 글의 일부를 보여 준다."""
        if not self._paths:
            return {"results": []}
        only = self._known(doc_id) if doc_id else None
        with self._open() as index:
            pack = index.search(query, top_k=_CANDIDATES, candidate_k=_CANDIDATES, doc_id=only)
        hits = [
            {
                "section_id": hit.section_id,
                "document": self._name(hit.doc_id),
                "title": _title(hit.title),
                "pages": _pages(hit.page_start, hit.page_end),
                **_snippet(hit),
            }
            for hit in islice((hit for hit in pack.hits if hit.doc_id in self._paths), limit)
        ]
        found, _ = one_page(hits)
        result: dict[str, Any] = {"results": found}
        if tables := [self._table(table) for table in self._allowed(pack.table_hits)]:
            result["tables"] = tables[:_RELATED_TABLES]
        return result

    def _allowed(self, tables: Iterable[IndexedTableInfo]) -> list[IndexedTableInfo]:
        return [table for table in tables if table.doc_id in self._paths]

    # 목차와 글

    def outline(self, *, doc_id: str, offset: int) -> dict[str, Any]:
        """문서의 목록이나, 고른 문서의 목차."""
        if not self._paths:
            return {"documents": []}
        if doc_id:
            with self._open() as index:
                sections = index.get_outline(self._known(doc_id))
            page = _paged("sections", map(self._section, sections[offset:]), offset)
            return {"document": self._name(doc_id), **page}
        with self._open() as index:
            documents = {one.doc_id: one for one in index.list_documents()}
        listed = sorted((path, doc_id) for doc_id, path in self._paths.items())
        described = [
            {
                "doc_id": doc_id,
                "document": self._name(doc_id),
                **self._tagged(path),
                "pages": documents[doc_id].page_count,
                "sections": documents[doc_id].section_count,
                "tables": documents[doc_id].table_count,
            }
            for path, doc_id in listed
            if doc_id in documents
        ]
        return _paged("documents", described[offset:], offset)

    def _tagged(self, path: str) -> dict[str, str]:
        report = self._tags.get(path)
        tags = (("type", report.type), ("date", report.date)) if report else ()
        return {name: tag.value for name, tag in tags if tag}

    @staticmethod
    def _section(section: SectionNode) -> dict[str, Any]:
        return {
            "section_id": section.section_id,
            "title": _title(section.title),
            "level": section.heading_level,
            "pages": _pages(section.page_start, section.page_end),
            "characters": section.char_count,
        }

    def read(self, section_id: str, *, offset: int) -> dict[str, Any]:
        """문서 한 부분의 글을 ``offset``번째 글자부터 읽는다."""
        with self._open() as index:
            try:
                content = index.read_section(section_id)
            except ParserInputError:
                raise ToolError(_NO_SECTION.format(section_id)) from None
        section = content.section
        if section.doc_id not in self._paths:
            raise ToolError(_NO_SECTION.format(section_id))
        text, next_offset = piece_of(hide_personal(content.full_text), offset)
        result: dict[str, Any] = {
            "document": self._name(section.doc_id),
            "title": _title(section.title),
            "pages": _pages(section.page_start, section.page_end),
            "text": text,
        }
        if next_offset is not None:
            result["next_offset"] = next_offset
        if content.tables and not offset:
            result["table_ids"] = [table.table_uid for table in content.tables]
        return result

    # 문서 속의 표

    def _table(self, table: IndexedTableInfo) -> dict[str, Any]:
        found = {
            "table_id": table.table_uid,
            "document": self._name(table.doc_id),
            "page": table.page,
            "caption": _title(table.caption or ""),
            "columns": [_title(header) for header in table.headers],
        }
        return {key: value for key, value in found.items() if value}

    def tables(self, *, doc_id: str, offset: int) -> dict[str, Any]:
        """문서에서 뽑은 표의 목록."""
        if not self._paths:
            return {"tables": []}
        only = self._known(doc_id) if doc_id else None
        with self._open() as index:
            found = self._allowed(index.list_tables(only))
        return _paged("tables", map(self._table, found[offset:]), offset)

    def query(
        self, table_id: str, sql: str, *, offset: int, limit: int, cancelled: threading.Event
    ) -> dict[str, Any]:
        """문서에서 뽑은 표 하나에 SELECT를 돌린다. 칸은 표로 만들기 전에 가린다."""
        if table_id.rpartition(":")[0] not in self._paths:
            raise ToolError(_NO_TABLE.format(table_id))
        with self._open() as index:
            try:
                headers, rows = index.table_cells(table_id)
            except ParserInputError:
                raise ToolError(_NO_TABLE.format(table_id)) from None
        if not headers and not any(rows):
            raise ToolError(_EMPTY_TABLE)
        try:
            checked = validate_readonly_sql(sql)
        except ParserInputError as exc:
            raise ToolError(str(exc)) from None
        clock = TimeLimit(cancelled)
        hidden = [[hide_personal(cell) for cell in row] for row in rows]
        with cells_as_table([hide_personal(header) for header in headers], hidden) as conn:
            conn.execute(f"SET memory_limit = '{_SQL_MEMORY}'")
            try:
                with clock.stopping(conn.interrupt):
                    found = conn.execute(checked)
                    columns = [str(name) for name, *_ in found.description or ()]
                    fetched = _rows_from(found.fetchone, offset, limit)
            except duckdb.Error as exc:
                raise ToolError(
                    clock.too_long if clock.is_over else f"SQL을 실행하지 못했습니다: {exc}"
                ) from None
        return paged_rows(columns, fetched, offset=offset, limit=limit)


def _rows_from(fetch: Callable[[], Any], offset: int, limit: int) -> list[Any]:
    """``offset``번째 행부터, 남은 것이 있는지 알 수 있게 한 행 더 읽는다."""
    return list(islice(iter(fetch, None), offset, offset + limit + 1))


def _paged(name: str, items: Iterable[dict[str, Any]], offset: int) -> dict[str, Any]:
    page, has_more = one_page(items)
    return {name: page, "next_offset": offset + len(page)} if has_more else {name: page}


__all__ = ["Documents"]
