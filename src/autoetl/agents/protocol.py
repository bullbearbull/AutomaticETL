"""에이전트와 MCP로 말하는 서버. 표준 입력으로 받고 표준 출력으로 답한다.

지금의 규격(2026-07-28)은 요청마다 쓰는 판을 적고, 그 앞의 규격은 처음에 `initialize`로 정한다.
둘 다 받는다. 도구를 부르는 것 말고는 바로 답하고, 도구는 따로 돌려 그동안에도 취소를 받는다.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, BinaryIO, TypeGuard

from autoetl.error_reporting import report_current_exception

MODERN_VERSION = "2026-07-28"
#: 처음에 `initialize`로 인사하는 규격. 앞의 것이 새것이다.
LEGACY_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")

_DISCOVER = "server/discover"
_META = "_meta"
_PREFIX = "io.modelcontextprotocol/"
_ASKED_VERSION = f"{_PREFIX}protocolVersion"
_CLIENT_CAPABILITIES = f"{_PREFIX}clientCapabilities"
_SERVER_INFO = f"{_PREFIX}serverInfo"

_PARSE_ERROR = -32700
_INVALID_REQUEST = -32600
_METHOD_NOT_FOUND = -32601
_INVALID_PARAMS = -32602
_UNSUPPORTED_VERSION = -32022

# 언제 물어도 같은 답. 부르는 쪽이 다시 묻지 않고 한 시간 동안 써도 된다.
_SAME_ANSWER = {"ttlMs": 3_600_000, "cacheScope": "public"}
# 부르는 쪽이 한꺼번에 많이 불러도 이만큼씩만 돌린다.
_CALLS_AT_ONCE = 4
_LAST_WAIT_SECONDS = 1.0

CallId = str | int


class ToolError(Exception):
    """도구를 쓸 수 없는 까닭. 에이전트가 읽고 고쳐 부를 수 있게 적는다."""


class _Refused(Exception):
    """요청 자체가 잘못되었다."""

    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.error: dict[str, Any] = {"code": code, "message": message}
        if data is not None:
            self.error["data"] = data


@dataclass(frozen=True)
class ServerCard:
    """연결할 때 알려 주는 이 서버의 소개."""

    name: str
    version: str
    instructions: str
    tools: Sequence[Mapping[str, Any]]

    @property
    def info(self) -> dict[str, str]:
        """서버의 이름과 판."""
        return {"name": self.name, "version": self.version}


#: 도구 이름과 인자를 받아 에이전트가 읽을 글을 돌려준다. 끝의 것은 부른 쪽이 그만두면 켜진다.
CallTool = Callable[[str, Mapping[str, Any], threading.Event], str]


@dataclass(frozen=True)
class _Call:
    """돌고 있는 도구 하나."""

    cancelled: threading.Event = field(default_factory=threading.Event)
    done: threading.Event = field(default_factory=threading.Event)


def _whole(text: str) -> str:
    """짝이 없는 대리 문자(글자로 나타낼 수 없는 파일 이름)를 `?`로 바꾼다."""
    return text.encode("utf-8", "replace").decode("utf-8")


def _is_id(value: Any) -> TypeGuard[CallId]:
    return isinstance(value, (str, int)) and not isinstance(value, bool)


class McpServer:
    """표준 입출력 하나로 에이전트 하나와 말한다."""

    def __init__(self, card: ServerCard, call_tool: CallTool) -> None:
        self._card = card
        self._call_tool = call_tool
        self._writing = threading.Lock()
        self._writer: BinaryIO | None = None
        self._calls: dict[CallId, _Call] = {}
        self._calls_lock = threading.Lock()
        self._places = threading.Semaphore(_CALLS_AT_ONCE)
        self._greeted = False

    def serve(self, reader: BinaryIO, writer: BinaryIO) -> None:
        """입력이 끝날 때까지 답한다. 에이전트는 입력을 닫아 이 프로그램을 끝낸다."""
        self._writer = writer
        for line in reader:
            if line.strip():
                self._receive(line)
        self._finish()

    def _finish(self) -> None:
        """돌던 도구를 잠깐만 기다리고 멈춘다."""
        with self._calls_lock:
            running = list(self._calls.values())
        deadline = time.monotonic() + _LAST_WAIT_SECONDS
        for call in running:
            call.done.wait(max(0.0, deadline - time.monotonic()))
        for call in running:
            call.cancelled.set()

    # 받기

    def _receive(self, line: bytes) -> None:
        try:
            message = json.loads(line)
        except (ValueError, RecursionError):
            self._refuse(None, _Refused(_PARSE_ERROR, "Parse error"))
            return
        if not isinstance(message, dict):
            self._refuse(None, _Refused(_INVALID_REQUEST, "Invalid Request"))
        elif isinstance(message.get("method"), str):
            self._take(message, message["method"])
        elif "result" not in message and "error" not in message:
            # 이 서버는 묻지 않으므로 답이 와도 받을 것이 없다.
            asked = message.get("id")
            known = asked if _is_id(asked) else None
            self._refuse(known, _Refused(_INVALID_REQUEST, "Invalid Request"))

    def _take(self, message: Mapping[str, Any], method: str) -> None:
        """알림이면 듣기만 하고, 요청이면 답한다."""
        asked, params = message.get("id"), message.get("params")
        if "id" not in message:
            self._take_notice(method, params if isinstance(params, dict) else {})
        elif not _is_id(asked):
            self._refuse(None, _Refused(_INVALID_REQUEST, "Invalid Request: id"))
        else:
            self._answer(asked, method, {} if params is None else params)

    def _take_notice(self, method: str, params: Mapping[str, Any]) -> None:
        if method != "notifications/cancelled" or not _is_id(params.get("requestId")):
            return
        with self._calls_lock:
            call = self._calls.get(params["requestId"])
        if call is not None:
            call.cancelled.set()

    def _answer(self, asked: CallId, method: str, params: Any) -> None:
        try:
            if not isinstance(params, dict):
                raise _Refused(_INVALID_PARAMS, "Invalid params")
            is_modern = self._is_modern(method, params)
            if method == "tools/call":
                self._start_call(asked, params, is_modern=is_modern)
                return
            result = self._result_of(method, params)
            if is_modern and method in {_DISCOVER, "tools/list"}:
                result.update(_SAME_ANSWER)
        except _Refused as refused:
            self._refuse(asked, refused)
            return
        self._reply(asked, result, is_modern=is_modern)

    def _is_modern(self, method: str, params: Mapping[str, Any]) -> bool:
        """지금의 규격으로 온 요청인가. 어느 규격도 아니면 거절한다."""
        meta = params.get(_META)
        meta = meta if isinstance(meta, dict) else {}
        asked = meta.get(_ASKED_VERSION)
        if asked is None:
            if method == "initialize" or (self._greeted and method != _DISCOVER):
                return False
            raise _Refused(_INVALID_PARAMS, f"Invalid params: missing _meta {_ASKED_VERSION}")
        if asked != MODERN_VERSION:
            raise _Refused(
                _UNSUPPORTED_VERSION,
                "Unsupported protocol version",
                {"supported": [MODERN_VERSION], "requested": asked},
            )
        if not isinstance(meta.get(_CLIENT_CAPABILITIES), dict):
            raise _Refused(_INVALID_PARAMS, f"Invalid params: missing _meta {_CLIENT_CAPABILITIES}")
        return True

    # 답하기

    def _result_of(self, method: str, params: Mapping[str, Any]) -> dict[str, Any]:
        if method == "initialize":
            return self._greet(params)
        if method == "ping":
            return {}
        if method == _DISCOVER:
            return {
                "supportedVersions": [MODERN_VERSION],
                "capabilities": {"tools": {}},
                "instructions": self._card.instructions,
            }
        if method == "tools/list":
            return {"tools": list(self._card.tools)}
        raise _Refused(_METHOD_NOT_FOUND, f"Method not found: {method}")

    def _greet(self, params: Mapping[str, Any]) -> dict[str, Any]:
        asked = params.get("protocolVersion")
        self._greeted = True
        return {
            "protocolVersion": asked if asked in LEGACY_VERSIONS else LEGACY_VERSIONS[0],
            "capabilities": {"tools": {}},
            "serverInfo": self._card.info,
            "instructions": self._card.instructions,
        }

    # 도구 부르기

    def _start_call(self, asked: CallId, params: Mapping[str, Any], *, is_modern: bool) -> None:
        name, arguments = params.get("name"), params.get("arguments")
        if name not in [tool["name"] for tool in self._card.tools]:
            raise _Refused(_INVALID_PARAMS, f"Unknown tool: {name}")
        arguments = {} if arguments is None else arguments
        if not isinstance(arguments, dict):
            raise _Refused(_INVALID_PARAMS, "Invalid params: arguments")
        call = _Call()
        with self._calls_lock:
            self._calls[asked] = call

        def work() -> None:
            try:
                with self._places:
                    result = self._run_tool(str(name), arguments, call)
                if not call.cancelled.is_set():
                    self._reply(asked, result, is_modern=is_modern)
            finally:
                with self._calls_lock:
                    self._calls.pop(asked, None)
                call.done.set()

        threading.Thread(target=work, name=f"autoetl-{name}", daemon=True).start()

    def _run_tool(self, name: str, arguments: Mapping[str, Any], call: _Call) -> dict[str, Any]:
        failed = True
        try:
            text = self._call_tool(name, arguments, call.cancelled)
            failed = False
        except ToolError as exc:
            text = str(exc)
        except Exception as exc:
            # 자료의 내용이 새지 않게 오류의 종류만 알린다.
            report_current_exception("agents.tool")
            text = f"도구를 쓰는 중에 문제가 생겼습니다({type(exc).__name__})."
        return {"content": [{"type": "text", "text": _whole(text)}], "isError": failed}

    # 보내기

    def _reply(self, asked: CallId, result: dict[str, Any], *, is_modern: bool) -> None:
        if is_modern:
            result = {
                "resultType": "complete",
                **result,
                _META: {_SERVER_INFO: self._card.info},
            }
        self._send({"jsonrpc": "2.0", "id": asked, "result": result})

    def _refuse(self, asked: CallId | None, refused: _Refused) -> None:
        self._send({"jsonrpc": "2.0", "id": asked, "error": refused.error})

    def _send(self, message: Mapping[str, Any]) -> None:
        line = json.dumps(message, separators=(",", ":")).encode("ascii") + b"\n"
        with self._writing:
            if self._writer is None:
                return
            try:
                self._writer.write(line)
                self._writer.flush()
            except (OSError, ValueError):
                # 에이전트가 먼저 나갔다.
                self._writer = None


__all__ = [
    "LEGACY_VERSIONS",
    "MODERN_VERSION",
    "CallTool",
    "McpServer",
    "ServerCard",
    "ToolError",
]
