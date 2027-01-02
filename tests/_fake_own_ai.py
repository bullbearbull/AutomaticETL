"""내려받는 AI를 흉내 낸다. 파일을 주는 곳과, `llama-server` 대신 켜지는 작은 프로그램."""

from __future__ import annotations

import hashlib
import io
import os
import sys
import tarfile
import threading
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from autoetl.localai import catalog, own
from autoetl.localai.catalog import Download, OwnModel

# 켤 때 준 모델 파일의 첫 줄이 할 일이다. 답은 늘 같다.
_PROGRAM = """
import json, os, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

given = dict(zip(sys.argv, sys.argv[1:]))
orders = Path(given["--model"]).read_text(encoding="utf-8").splitlines()
if orders[0].startswith("exit"):
    sys.exit(int(orders[0].split()[1]))

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass
    def reply(self, status, body):
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)
    def allowed(self):
        if orders[0] == "loading":
            self.reply(503, {"error": "loading"})
            return False
        if self.headers.get("Authorization") != "Bearer " + os.environ["LLAMA_API_KEY"]:
            self.reply(401, {"error": "key"})
            return False
        return True
    def do_GET(self):
        if self.allowed():
            self.reply(200, {"build_info": "b1", "env": sorted(os.environ)})
    def do_POST(self):
        asked = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if orders[0] == "leave":
            os._exit(5)
        if self.allowed():
            shape = asked["response_format"]["json_schema"]["schema"]["properties"]
            choices = shape.get("answer", {}).get("enum")
            if choices:
                said = {"answer": "계약서" if "계약서" in choices else min(choices)}
            else:
                said = {name: "강사 이름" for name in shape}
            content = json.dumps(said, ensure_ascii=False)
            self.reply(200, {"choices": [{"message": {"content": content}}]})

HTTPServer(("127.0.0.1", int(given["--port"])), Handler).serve_forever()
"""


@dataclass
class FileServer:
    """파일을 주는 곳. ``most``가 있으면 한 번에 그만큼만 주고 끊는다."""

    url: str = ""
    files: dict[str, bytes] = field(default_factory=dict)
    asked: list[str] = field(default_factory=list)
    resumes: bool = True
    most: int | None = None


def _handler(server: FileServer) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args: object) -> None:
            return

        def do_GET(self) -> None:
            wanted = self.headers["Range"]
            server.asked.append(f"{self.path} {wanted}")
            content = server.files.get(self.path)
            if content is None:
                self.send_error(404)
                return
            start = int(wanted.removeprefix("bytes=").removesuffix("-")) if server.resumes else 0
            self.send_response(206 if server.resumes else 200)
            rest = content[start:]
            self.send_header("Content-Length", str(len(rest)))
            self.end_headers()
            self.wfile.write(rest[: server.most])

    return Handler


@contextmanager
def file_server() -> Iterator[FileServer]:
    """파일을 주는 서버를 켠다."""
    server = FileServer()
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


def hosted(server: FileServer, name: str, content: bytes) -> Download:
    """``content``를 올려 두고 내려받을 자리를 돌려준다."""
    server.files[f"/{name}"] = content
    return Download(f"{server.url}/{name}", len(content), hashlib.sha256(content).hexdigest())


def _packed() -> tuple[str, bytes]:
    """이 운영체제의 묶음과 모양이 같은 묶음."""
    files = {"LICENSE": b"MIT", "llama-cli": b"x", "llama-cli.exe": b"x", "libggml.so.1.3": b"lib"}
    raw = io.BytesIO()
    if sys.platform == "win32":
        files["llama-server.exe"] = _PROGRAM.encode()
        with zipfile.ZipFile(raw, "w") as bundle:
            for name, content in files.items():
                bundle.writestr(name, content)
        return "llama-b2-bin-here.zip", raw.getvalue()
    files["llama-server"] = _PROGRAM.encode()
    with tarfile.open(fileobj=raw, mode="w:gz") as tar:
        for name, content in files.items():
            member = tarfile.TarInfo(f"llama-b2/{name}")
            member.size = len(content)
            tar.addfile(member, io.BytesIO(content))
        link = tarfile.TarInfo("llama-b2/libggml.so")
        link.type, link.linkname = tarfile.SYMTYPE, "libggml.so.1.3"
        tar.addfile(link)
    return "llama-b2-bin-here.tar.gz", raw.getvalue()


def _model(server: FileServer, key: str, title: str, family: str, orders: str) -> OwnModel:
    content = f"{orders}\n{'지어낸 모델 ' * 2000}".encode()
    return OwnModel(key, title, family, hosted(server, f"{key}.gguf", content))


@dataclass(frozen=True)
class FakeOwnAi:
    """흉내 낸 것들의 자리. ``full``은 이름까지 맡기는 모델이고 ``small``은 권하기만 한다."""

    files: FileServer
    folder: Path
    full: OwnModel
    small: OwnModel
    program: Download


@contextmanager
def fake_own_ai(
    folder: Path, monkeypatch: pytest.MonkeyPatch, *, orders: str = "answer"
) -> Iterator[FakeOwnAi]:
    """내려받을 것을 지어낸 것으로 바꾼다. ``orders``는 켜진 프로그램이 할 일이다."""
    monkeypatch.setenv("AUTOETL_AI_DIR", str(folder))
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    command = own._command
    monkeypatch.setattr(own, "_command", lambda *given: [sys.executable, *command(*given)])
    with file_server() as files:
        full = _model(files, "e2b", "Gemma 4 E2B", "gemma4", orders)
        small = _model(files, "0.8b", "Qwen3.5 0.8B", "qwen35", orders)
        name, content = _packed()
        program = hosted(files, name, content)
        monkeypatch.setattr(catalog, "OWN_MODELS", (full, small))
        monkeypatch.setattr(catalog, "program", lambda: program)
        yield FakeOwnAi(files, folder, full, small, program)


def is_alive(pid: int) -> bool:
    """그 프로그램이 아직 돌고 있는가(POSIX)."""
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True
