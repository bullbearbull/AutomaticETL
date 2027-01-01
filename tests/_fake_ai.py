"""이 컴퓨터의 AI 서버를 흉내 낸다. 모델 없이 정해 둔 답만 한다."""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

Answering = Callable[[str, str, dict[str, Any]], object]


@dataclass
class FakeServer:
    """켜져 있는 서버 하나. ``answers``의 답은 ``(상태, 내용)``이거나 내용이다."""

    url: str = ""
    answers: dict[str, Any] = field(default_factory=dict)
    asked: list[tuple[str, dict[str, Any]]] = field(default_factory=list)


def _handler(server: FakeServer) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args: object) -> None:
            return

        def _answer(self, payload: dict[str, Any]) -> None:
            server.asked.append((self.path, payload))
            found = server.answers.get(self.path, (404, {"error": "없음"}))
            if callable(found):
                found = found(payload)
            status, body = found if isinstance(found, tuple) else (200, found)
            raw = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(status)
            if status in {301, 302, 307}:
                self.send_header("Location", raw.decode())
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            self._answer({})

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            self._answer(json.loads(self.rfile.read(length)))

    return Handler


@contextmanager
def serving(answers: Mapping[str, Any]) -> Iterator[FakeServer]:
    """정해 둔 답을 하는 서버를 켠다."""
    server = FakeServer(answers=dict(answers))
    http = ThreadingHTTPServer(("127.0.0.1", 0), _handler(server))
    server.url = f"http://127.0.0.1:{http.server_address[1]}"
    thread = threading.Thread(target=http.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        http.shutdown()
        http.server_close()
        thread.join()


def ollama(answering: Answering | None = None, **models: Mapping[str, Any]) -> dict[str, Any]:
    """Ollama의 답. ``models``는 모델마다 알려 줄 정보다."""
    shown = {name.replace("__", ":"): dict(about) for name, about in models.items()}

    def show(payload: dict[str, Any]) -> object:
        about = shown.get(payload["model"])
        return (404, {"error": "없음"}) if about is None else about

    def chat(payload: dict[str, Any]) -> object:
        system, question = (message["content"] for message in payload["messages"])
        said = answering(system, question, payload["format"]) if answering else {}
        return {"message": {"content": json.dumps(said, ensure_ascii=False)}}

    return {
        "/api/version": {"version": "1.0"},
        "/api/tags": {"models": [{"name": name, **about} for name, about in shown.items()]},
        "/api/show": show,
        "/api/chat": chat,
    }


def llama_server(said: object) -> dict[str, Any]:
    """llama-server의 답."""
    content = json.dumps(said, ensure_ascii=False)
    return {
        "/props": {"build_info": "b1", "model_path": "/models/gemma-4-E2B_q4_0-it.gguf"},
        "/v1/models": {"data": [{"id": "my-model", "meta": {"size": 30}}, {"id": ""}]},
        "/v1/chat/completions": {"choices": [{"message": {"content": content}}]},
    }


class ScriptedAi:
    """묻는 말을 보고 ``answering``대로 답하는 모델. 물은 것을 모두 적어 둔다."""

    def __init__(self, answering: Answering) -> None:
        self._answering = answering
        self.asked: list[tuple[str, str, dict[str, Any]]] = []

    def ask(
        self, model: str, *, system: str, question: str, shape: Mapping[str, Any]
    ) -> dict[str, Any]:
        """정해 둔 답을 한다."""
        self.asked.append((system, question, dict(shape)))
        said = self._answering(system, question, dict(shape))
        assert isinstance(said, dict)
        return said
