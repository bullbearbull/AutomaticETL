"""에이전트와 MCP로 말하는 서버. 두 규격, 취소, 오류, 끝내기."""

from __future__ import annotations

import io
import json
import os
import threading
from collections.abc import Iterator, Mapping
from typing import Any

import pytest

from autoetl.agents.protocol import (
    LEGACY_VERSIONS,
    MODERN_VERSION,
    CallTool,
    McpServer,
    ServerCard,
    ToolError,
)

_WAIT_SECONDS = 60
_PREFIX = "io.modelcontextprotocol/"
_META = {f"{_PREFIX}protocolVersion": MODERN_VERSION, f"{_PREFIX}clientCapabilities": {}}
_CARD = ServerCard("시험", "1.2", "이렇게 쓰세요.", [{"name": "echo"}, {"name": "wait"}])


def _echo(name: str, arguments: Mapping[str, Any], _cancelled: threading.Event) -> str:
    if "fail" in arguments:
        raise ToolError("고쳐서 다시 불러 주세요.")
    if "crash" in arguments:
        raise RuntimeError("010-1234-5678")
    return f"{name}: {arguments.get('say', '')}"


class _Talk:
    """서버 하나와 파이프로 말한다."""

    def __init__(self, call_tool: CallTool) -> None:
        server_in, client_out = os.pipe()
        client_in, server_out = os.pipe()
        self._reader = os.fdopen(client_in, "rb")
        self._writer = os.fdopen(client_out, "wb")
        self._number = 0
        server_reader, server_writer = os.fdopen(server_in, "rb"), os.fdopen(server_out, "wb")

        def serve() -> None:
            with server_reader, server_writer:
                McpServer(_CARD, call_tool).serve(server_reader, server_writer)

        self._thread = threading.Thread(target=serve, daemon=True)
        self._thread.start()

    def say(self, message: Any) -> None:
        line = message if isinstance(message, bytes) else json.dumps(message).encode()
        self._writer.write(line + b"\n")
        self._writer.flush()

    def hear(self) -> Any:
        return json.loads(self._reader.readline())

    def ask(self, method: str, **params: Any) -> Any:
        self._number += 1
        self.say({"jsonrpc": "2.0", "id": self._number, "method": method, "params": params})
        answer = self.hear()
        assert answer["id"] == self._number
        return answer.get("result", answer.get("error"))

    def greet(self) -> None:
        self.ask("initialize", protocolVersion=LEGACY_VERSIONS[0], capabilities={})

    def close(self) -> bytes:
        """입력을 닫고, 서버가 끝날 때까지 더 온 것을 돌려준다."""
        if not self._writer.closed:
            self._writer.close()
        rest = self._reader.read() if not self._reader.closed else b""
        self._reader.close()
        self._thread.join(_WAIT_SECONDS)
        assert not self._thread.is_alive()
        return rest


@pytest.fixture
def talk() -> Iterator[_Talk]:
    talk = _Talk(_echo)
    yield talk
    talk.close()


@pytest.mark.parametrize("version", LEGACY_VERSIONS)
def test_older_clients_greet_first(talk: _Talk, version: str) -> None:
    greeted = talk.ask("initialize", protocolVersion=version, capabilities={})
    assert greeted["protocolVersion"] == version
    assert greeted["serverInfo"] == {"name": "시험", "version": "1.2"}
    assert greeted["instructions"] == "이렇게 쓰세요."
    talk.say({"jsonrpc": "2.0", "method": "notifications/initialized"})

    assert talk.ask("tools/list") == {"tools": list(_CARD.tools)}
    called = talk.ask("tools/call", name="echo", arguments={"say": "안녕"})
    assert called == {"content": [{"type": "text", "text": "echo: 안녕"}], "isError": False}


def test_an_unknown_old_version_gets_the_newest_known_one(talk: _Talk) -> None:
    greeted = talk.ask("initialize", protocolVersion="1999-01-01", capabilities={})
    assert greeted["protocolVersion"] == LEGACY_VERSIONS[0]


def test_newer_clients_say_the_version_on_every_request(talk: _Talk) -> None:
    found = talk.ask("server/discover", _meta=_META)
    assert found["supportedVersions"] == [MODERN_VERSION]
    assert found["resultType"] == "complete"
    assert found["cacheScope"] == "public"
    assert found["_meta"][f"{_PREFIX}serverInfo"]["name"] == "시험"

    assert talk.ask("tools/list", _meta=_META)["ttlMs"] > 0
    called = talk.ask("tools/call", name="echo", arguments={}, _meta=_META)
    assert called["resultType"] == "complete"
    assert "ttlMs" not in called


def test_a_newer_client_is_told_which_version_works(talk: _Talk) -> None:
    meta = {**_META, f"{_PREFIX}protocolVersion": "2099-01-01"}
    refused = talk.ask("tools/list", _meta=meta)
    assert refused["code"] == -32022
    assert refused["data"] == {"supported": [MODERN_VERSION], "requested": "2099-01-01"}


@pytest.mark.parametrize(
    "meta", [{}, {f"{_PREFIX}protocolVersion": MODERN_VERSION}, "모르는 모양", None]
)
def test_a_request_without_a_version_is_refused(talk: _Talk, meta: Any) -> None:
    assert talk.ask("tools/list", _meta=meta)["code"] == -32602


@pytest.mark.parametrize(
    ("line", "code"),
    [
        (b"{", -32700),
        (b"[" * 200_000, -32700),
        (b"[]", -32600),
        (b'{"id": 1}', -32600),
        (b'{"id": null, "method": "ping"}', -32600),
        (b'{"id": true, "method": "ping"}', -32600),
        (b'{"id": 1, "method": "ping", "params": []}', -32602),
    ],
)
def test_broken_messages_do_not_stop_the_server(talk: _Talk, line: bytes, code: int) -> None:
    talk.say(line)
    assert talk.hear()["error"]["code"] == code
    talk.greet()
    assert talk.ask("ping") == {}


def test_answers_and_unknown_notices_are_ignored(talk: _Talk) -> None:
    talk.say({"jsonrpc": "2.0", "id": 9, "result": {}})
    talk.say({"jsonrpc": "2.0", "method": "notifications/unknown"})
    talk.say(b"")
    talk.say({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 77}})
    talk.greet()


def test_unknown_methods_and_tools_are_refused(talk: _Talk) -> None:
    talk.greet()
    assert talk.ask("resources/list")["code"] == -32601
    assert talk.ask("tools/call", name="nope")["code"] == -32602
    assert talk.ask("tools/call", name=["echo"])["code"] == -32602
    assert talk.ask("tools/call", name="echo", arguments=[1])["code"] == -32602


def test_a_tool_says_why_it_failed_without_leaking_values(talk: _Talk) -> None:
    talk.greet()
    failed = talk.ask("tools/call", name="echo", arguments={"fail": 1})
    assert failed["isError"] is True
    assert failed["content"][0]["text"] == "고쳐서 다시 불러 주세요."

    crashed = talk.ask("tools/call", name="echo", arguments={"crash": 1})
    assert crashed["isError"] is True
    assert "RuntimeError" in crashed["content"][0]["text"]
    assert "5678" not in crashed["content"][0]["text"]


def test_names_that_are_not_text_still_travel(talk: _Talk) -> None:
    talk.greet()
    said = talk.ask("tools/call", name="echo", arguments={"say": "파일\udcff"})
    assert said["content"][0]["text"] == "echo: 파일?"


def test_a_cancelled_call_stops_and_stays_silent() -> None:
    started, stopped = threading.Event(), threading.Event()

    def wait(name: str, _arguments: Mapping[str, Any], cancelled: threading.Event) -> str:
        if name == "echo":
            return "다음 것"
        started.set()
        assert cancelled.wait(_WAIT_SECONDS)
        stopped.set()
        return "늦은 답"

    talk = _Talk(wait)
    talk.greet()
    talk.say({"jsonrpc": "2.0", "id": "w", "method": "tools/call", "params": {"name": "wait"}})
    assert started.wait(_WAIT_SECONDS)
    # 도구가 도는 동안에도 다른 것에 답한다.
    assert talk.ask("ping") == {}
    talk.say({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": "w"}})
    assert stopped.wait(_WAIT_SECONDS)
    assert talk.ask("tools/call", name="echo")["content"][0]["text"] == "다음 것"
    assert talk.close() == b""


def test_closing_the_input_ends_the_server_even_while_a_tool_runs() -> None:
    started, cancelled_at_last = threading.Event(), threading.Event()

    def wait(_name: str, _arguments: Mapping[str, Any], cancelled: threading.Event) -> str:
        started.set()
        if cancelled.wait(_WAIT_SECONDS):
            cancelled_at_last.set()
        return ""

    talk = _Talk(wait)
    talk.greet()
    talk.say({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "wait"}})
    assert started.wait(_WAIT_SECONDS)
    assert talk.close() == b""
    assert cancelled_at_last.wait(_WAIT_SECONDS)


def test_an_agent_that_left_first_is_not_an_error() -> None:
    class Gone(io.BytesIO):
        def write(self, _data: Any) -> int:
            raise BrokenPipeError

    asked = b'{"jsonrpc": "2.0", "id": 1, "method": "initialize"}\n' * 2
    McpServer(_CARD, _echo).serve(io.BytesIO(asked), Gone())
