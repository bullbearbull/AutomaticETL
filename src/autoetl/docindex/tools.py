"""Milestone D2: 프레임워크 비종속 에이전트 / MCP 표준 도구 인터페이스(`DocumentToolkit`).

LangGraph·MCP·OpenAI Tool Calling·Anthropic Tool Use·사내 자체 봇 등 어떤 에이전트 프레임워크에도
바로 연결할 수 있도록 순수 Python 메서드 5종과 JSON Schema 스펙·단일 디스패처를 제공한다.
에이전트에는 항상 청크로 잘리지 않은 원문 섹션 전체와 DuckDB 표 SQL 실행 결과를 전달한다.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from autoetl.docindex.reranker import CrossEncoderReranker
from autoetl.docindex.store import DocumentIndex
from autoetl.parser.adapters import ParserInputError


def _required_text(args: Mapping[str, Any], name: str) -> str:
    """디스패처가 반드시 받아야 하는 인자를 이름과 함께 확인해 꺼낸다."""
    if name not in args:
        raise ParserInputError(f"문서 도구에 인자가 없습니다: '{name}'")
    value = args[name]
    if not isinstance(value, str):
        raise ParserInputError(f"문서 도구 인자는 문자열이어야 합니다: '{name}'")
    return value


def _optional_text(args: Mapping[str, Any], name: str) -> str | None:
    """있을 때만 쓰는 인자. 없는 것과 비운 것을 같은 것으로 본다."""
    value = args.get(name)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ParserInputError(f"문서 도구 인자는 문자열이어야 합니다: '{name}'")
    return value.strip() or None


def _arguments(arguments: Mapping[str, Any] | str | None) -> Mapping[str, Any]:
    """도구 호출 인자를 사전으로 맞춘다. JSON 문자열로 온 인자도 그대로 받는다."""
    if arguments is None:
        return {}
    if isinstance(arguments, str):
        if not arguments.strip():
            return {}
        try:
            parsed = json.loads(arguments)
        except ValueError:
            raise ParserInputError("문서 도구 인자는 JSON 객체여야 합니다: 'arguments'") from None
        if parsed is None:
            return {}
        arguments = parsed
    if not isinstance(arguments, Mapping):
        raise ParserInputError("문서 도구 인자는 객체여야 합니다: 'arguments'")
    return arguments


def _check_argument_names(args: Mapping[str, Any], allowed: set[str]) -> None:
    """모르는 인자 이름은 오타일 수 있으므로 조용히 버리지 않고 이름을 적어 막는다."""
    for name in args:
        if name not in allowed:
            raise ParserInputError(f"문서 도구에 없는 인자 이름이다: '{name}'")


def _top_k(args: Mapping[str, Any]) -> int:
    """반환할 섹션 개수. 없거나 비운 값은 기본 5개로 본다. 숫자가 아니면 이름을 적어 거부한다."""
    value = args.get("top_k")
    if value is None:
        return 5
    if isinstance(value, bool):
        raise ParserInputError("문서 도구 인자는 정수여야 합니다: 'top_k'")
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        raise ParserInputError("문서 도구 인자는 정수여야 합니다: 'top_k'") from None


def _expand_synonyms(
    synonyms: Mapping[str, Sequence[str]] | None,
) -> Mapping[str, Sequence[str]] | None:
    """단어 하나를 글로 준 동의어 값도 한 개로 본다."""
    if synonyms is None:
        return None
    return {key: [words] if isinstance(words, str) else words for key, words in synonyms.items()}


def _synonyms(args: Mapping[str, Any]) -> Mapping[str, Sequence[str]] | None:
    """`synonyms`를 검색이 받는 사전 모양으로 바꾼다. 단어 하나를 글로 준 것도 한 개로 본다."""
    value = args.get("synonyms")
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise ParserInputError("문서 도구 인자는 사전이어야 합니다: 'synonyms'")
    result: dict[str, list[str]] = {}
    for key, words in value.items():
        if not isinstance(key, str):
            raise ParserInputError("문서 도구 인자의 항목 이름은 문자열이어야 합니다: 'synonyms'")
        if isinstance(words, str):
            result[key] = [words]
        elif isinstance(words, list) and all(isinstance(word, str) for word in words):
            result[key] = list(words)
        else:
            raise ParserInputError("문서 도구 인자의 값은 문자열 목록이어야 합니다: 'synonyms'")
    return result


class DocumentToolkit:
    """`DocumentIndex`를 감싸 에이전트·MCP용 표준 5종 도구와 JSON Schema를 제공한다."""

    def __init__(
        self,
        index: DocumentIndex | str | Path,
        *,
        reranker: CrossEncoderReranker | None = None,
    ) -> None:
        if isinstance(index, DocumentIndex):
            self._index = index
            self._owns_index = False
        else:
            self._index = DocumentIndex(index)
            self._owns_index = True
        self._reranker = reranker

    def close(self) -> None:
        if self._owns_index:
            self._index.close()

    def __enter__(self) -> DocumentToolkit:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def _known_doc_id(self, doc_id: str | None) -> str | None:
        """빈 doc_id는 제한 없음으로 보고, 없는 문서는 빈 결과 대신 오류로 알린다."""
        if doc_id is None:
            return None
        if not isinstance(doc_id, str):
            raise ParserInputError("문서 도구 인자는 문자열이어야 합니다: 'doc_id'")
        cleaned = doc_id.strip()
        if not cleaned:
            return None
        if all(doc.doc_id != cleaned for doc in self._index.list_documents()):
            raise ParserInputError(
                f"문서 도구 인자 doc_id에 해당하는 문서를 찾을 수 없다: '{cleaned}'"
            )
        return cleaned

    def search_documents(
        self,
        query: str,
        *,
        top_k: int = 5,
        doc_id: str | None = None,
        synonyms: Mapping[str, Sequence[str]] | None = None,
    ) -> dict[str, Any]:
        """질의에 가장 관련 높은 원문 섹션 전체와 관련 표 목록(EvidencePack)을 반환한다."""
        pack = self._index.search(
            query,
            top_k=max(1, min(20, int(top_k))),
            doc_id=self._known_doc_id(doc_id),
            reranker=self._reranker,
            synonyms=_expand_synonyms(synonyms),
        )
        return pack.model_dump(mode="json")

    def get_outline(self, *, doc_id: str | None = None) -> dict[str, Any]:
        """인덱싱된 문서 목록과 제목 계층 목차(Outline Tree)를 반환한다."""
        doc_id = self._known_doc_id(doc_id)
        docs = self._index.list_documents()
        if doc_id is not None:
            docs = [d for d in docs if d.doc_id == doc_id]
        nodes = self._index.get_outline(doc_id=doc_id)
        return {
            "documents": [d.model_dump(mode="json") for d in docs],
            "sections": [n.model_dump(mode="json") for n in nodes],
        }

    def read_section(self, section_id: str) -> dict[str, Any]:
        """지정한 `section_id`의 원문 전체 텍스트와 포함 표 메타데이터를 반환한다."""
        content = self._index.read_section(section_id)
        return content.model_dump(mode="json")

    def list_tables(self, *, doc_id: str | None = None) -> dict[str, Any]:
        """문서들에서 추출되어 SQL 조회가 가능한 표 목록(헤더·행/열 수)을 반환한다."""
        tables = self._index.list_tables(doc_id=self._known_doc_id(doc_id))
        return {"tables": [t.model_dump(mode="json") for t in tables]}

    def query_table(
        self,
        table_uid: str,
        sql: str = "SELECT * FROM tbl LIMIT 50",
    ) -> dict[str, Any]:
        """추출 표(`tbl`)에 읽기 전용 DuckDB SQL(SELECT/WITH)을 실행해 결과를 반환한다."""
        res = self._index.query_table(table_uid, sql)
        return res.model_dump(mode="json")

    @staticmethod
    def tool_schemas() -> list[dict[str, Any]]:
        """OpenAI / MCP / Anthropic Tool Use 호환 JSON Schema 스펙 5종을 반환한다."""
        return [
            {
                "name": "search_documents",
                "description": (
                    "SQLite FTS5 BM25(+선택 CPU ONNX 리랭커)로 문서 원문 섹션을 검색하고 "
                    "절단 없는 원문 전체·출처·관련 표(EvidencePack)를 반환한다."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "검색할 자연어 질문 또는 키워드",
                        },
                        "top_k": {
                            "type": "integer",
                            "description": "반환할 원문 섹션 개수(기본 5, 최대 20)",
                            "default": 5,
                            "minimum": 1,
                            "maximum": 20,
                        },
                        "doc_id": {
                            "type": ["string", "null"],
                            "description": "특정 문서로 범위를 제한할 때 doc_id",
                        },
                        "synonyms": {
                            "type": ["object", "null"],
                            "description": (
                                "질의 어휘를 같은 말로 넓힐 때 쓴다"
                                ' (예: {"출장비": ["여비", "교통비"]})'
                            ),
                            "additionalProperties": {
                                "type": "array",
                                "items": {"type": "string"},
                            },
                        },
                    },
                    "required": ["query"],
                },
            },
            {
                "name": "get_outline",
                "description": (
                    "인덱싱된 문서 목록과 제목 계층 목차(Outline Tree)를 조회해 "
                    "어느 섹션을 원문 그대로 읽을지 탐색한다."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "doc_id": {
                            "type": ["string", "null"],
                            "description": "특정 문서의 목차만 볼 때 doc_id (생략 시 전체)",
                        }
                    },
                },
            },
            {
                "name": "read_section",
                "description": (
                    "목차나 검색 결과에서 확인한 section_id의 원문 텍스트 전체와 "
                    "해당 섹션 내 추출 표 목록을 절단 없이 읽는다."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "section_id": {
                            "type": "string",
                            "description": "읽을 섹션의 section_id (예: 'doc_xxx:s0003')",
                        }
                    },
                    "required": ["section_id"],
                },
            },
            {
                "name": "list_tables",
                "description": (
                    "문서에서 추출된 표 목록(table_uid, 출처, 페이지, 헤더, 행/열 수)을 조회한다."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "doc_id": {
                            "type": ["string", "null"],
                            "description": "특정 문서의 표만 볼 때 doc_id",
                        }
                    },
                },
            },
            {
                "name": "query_table",
                "description": (
                    "추출 표 하나를 격리 DuckDB 테이블 `tbl`로 로드해 읽기 전용 SELECT/WITH SQL을 "
                    "실행한다(합계·평균·필터링·정렬 등 정확한 수치 집계용)."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "table_uid": {
                            "type": "string",
                            "description": "조회할 표의 table_uid (예: 'doc_xxx:p1_t1')",
                        },
                        "sql": {
                            "type": "string",
                            "description": "테이블 `tbl` 대상 읽기 전용 SELECT SQL",
                            "default": "SELECT * FROM tbl LIMIT 50",
                        },
                    },
                    "required": ["table_uid"],
                },
            },
        ]

    def dispatch(
        self, tool_name: str, arguments: Mapping[str, Any] | str | None = None
    ) -> dict[str, Any]:
        """에이전트 도구 호출 `(tool_name, arguments)`을 단일 진입점으로 실행한다."""
        args = _arguments(arguments)
        if tool_name == "search_documents":
            _check_argument_names(args, {"query", "top_k", "doc_id", "synonyms"})
            return self.search_documents(
                query=_required_text(args, "query"),
                top_k=_top_k(args),
                doc_id=_optional_text(args, "doc_id"),
                synonyms=_synonyms(args),
            )
        if tool_name == "get_outline":
            _check_argument_names(args, {"doc_id"})
            return self.get_outline(doc_id=_optional_text(args, "doc_id"))
        if tool_name == "read_section":
            _check_argument_names(args, {"section_id"})
            return self.read_section(section_id=_required_text(args, "section_id"))
        if tool_name == "list_tables":
            _check_argument_names(args, {"doc_id"})
            return self.list_tables(doc_id=_optional_text(args, "doc_id"))
        if tool_name == "query_table":
            _check_argument_names(args, {"table_uid", "sql"})
            sql = args.get("sql")
            if sql is not None and not isinstance(sql, str):
                raise ParserInputError("문서 도구 인자는 문자열이어야 합니다: 'sql'")
            return self.query_table(
                table_uid=_required_text(args, "table_uid"),
                sql=sql or "SELECT * FROM tbl LIMIT 50",
            )
        raise ParserInputError(f"알 수 없는 문서 도구 이름이다: '{tool_name}'")


__all__ = ["DocumentToolkit"]
