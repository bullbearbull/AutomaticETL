"""소켓 없이 웹 UI API 요청 하나를 처리하는 실행기(브라우저 안 체험판용).

브라우저 안 파이썬(Pyodide)에서는 포트를 열 수 없다. 이 모듈은 `autoetl ui`의 요청 처리기
(`_ParserUiRequestHandler`)를 그대로 쓰되, 요청 바이트를 메모리에서 넣고 응답 바이트를 메모리에서
받는다. 그래서 Host·접근 토큰·Content-Type·크기 검사와 각 API 처리 코드가 로컬 서버와 똑같이 돈다.

- 처리하는 경로는 `/api/`로 시작하는 것뿐이다. 화면 파일은 정적 호스팅이 준다.
- 접근 토큰은 실행기마다 새로 만들고 요청마다 실행기가 직접 붙인다(바깥에 내보내지 않는다).
- 요청은 한 번에 하나씩 순서대로 처리한다.
"""

from __future__ import annotations

import io
import json
import re
import secrets
import threading
from dataclasses import dataclass
from http import HTTPStatus
from http.client import HTTPResponse
from typing import Any

from autoetl.ui.server import (
    _BundleStore,
    _DocIndexStore,
    _EtlSessionStore,
    _ParserUiHttpServer,
    _ParserUiRequestHandler,
)

# 요청 줄에 그대로 들어가므로 공백·제어 문자 없는 보이는 ASCII만 받는다.
_API_PATH_RE = re.compile(r"/api/[\x21-\x7e]*")
_ALLOWED_METHODS = frozenset({"GET", "POST"})
_JSON_CONTENT_TYPE = "application/json; charset=utf-8"
# Content-Type 헤더 값에 줄바꿈 같은 제어 문자가 섞이면 헤더를 하나 더 끼워 넣을 수 있다.
_HEADER_VALUE_RE = re.compile(r"[\x20-\x7e]*")


@dataclass(frozen=True)
class InProcessResponse:
    """처리기가 돌려준 HTTP 응답(상태 코드·헤더·본문)."""

    status: int
    headers: tuple[tuple[str, str], ...]
    body: bytes

    @property
    def content_type(self) -> str:
        """`Content-Type` 헤더 값(없으면 빈 문자열)."""
        for name, value in self.headers:
            if name.lower() == "content-type":
                return value
        return ""


class _MemorySocket:
    """`StreamRequestHandler`가 쓰는 소켓 메서드만 갖춘 메모리 소켓."""

    def __init__(self, request_bytes: bytes) -> None:
        self._request = request_bytes
        self.sent = bytearray()

    def makefile(self, mode: str, buffering: int = -1) -> io.BytesIO:
        """요청 바이트를 읽는 메모리 파일을 돌려준다.

        `socket.makefile`과 같은 모양으로 불리므로 buffering 인자를 받지만,
        메모리 파일이라 쓰지 않는다.
        """
        if "r" not in mode:
            raise ValueError("메모리 소켓은 읽기 파일만 만든다.")
        return io.BytesIO(self._request)

    def sendall(self, data: bytes) -> None:
        self.sent += data


class _InProcessHttpServer(_ParserUiHttpServer):
    """포트를 열지 않고 로컬 서버와 같은 저장소만 가진 서버 객체."""

    def __init__(self, *, access_token: str) -> None:
        # 부모 생성자는 소켓을 만들므로 부르지 않고, 처리기가 쓰는 속성만 같은 값으로 채운다.
        # 화면 파일(`/`, `/next/`)은 이 실행기로 오지 않으므로 HTML·정적 묶음은 비워 둔다.
        self.ui_html_bytes = b""
        self.static_bundle = {}
        self.bundle_store = _BundleStore()
        self.docindex_store = _DocIndexStore()
        self.etl_session_store = _EtlSessionStore()
        self._file_history_store = None
        self._file_history_lock = threading.Lock()
        self.access_token = access_token
        self.server_address = ("127.0.0.1", 0)

    def server_close(self) -> None:
        # 닫을 소켓이 없으므로 저장소의 임시 폴더만 지운다.
        self.bundle_store.close()
        self.docindex_store.close()
        self.etl_session_store.close()


class InProcessUiApp:
    """웹 UI API 요청을 소켓 없이 하나씩 처리한다.

    Examples:
        >>> app = InProcessUiApp()
        >>> app.handle("GET", "/api/doctor").status
        200
        >>> app.close()
    """

    def __init__(self) -> None:
        self._server = _InProcessHttpServer(access_token=secrets.token_urlsafe(32))
        self._closed = False

    def handle(
        self,
        method: str,
        path: str,
        body: bytes = b"",
        content_type: str = "application/json",
    ) -> InProcessResponse:
        """요청 하나를 로컬 서버와 같은 처리기로 처리하고 응답을 돌려준다.

        Args:
            method: `GET` 또는 `POST`.
            path: `/api/`로 시작하는 요청 경로.
            body: 요청 본문 바이트(`POST`).
            content_type: 요청 본문의 `Content-Type`.

        Returns:
            처리기가 쓴 상태 코드·헤더·본문.
        """
        if self._closed:
            return _json_response(HTTPStatus.SERVICE_UNAVAILABLE, "실행기가 이미 닫혔다.")
        verb = method.upper()
        if verb not in _ALLOWED_METHODS:
            return _json_response(HTTPStatus.METHOD_NOT_ALLOWED, "GET과 POST만 처리한다.")
        if _API_PATH_RE.fullmatch(path) is None:
            return _json_response(HTTPStatus.NOT_FOUND, "알 수 없는 경로다.")
        if _HEADER_VALUE_RE.fullmatch(content_type) is None:
            return _json_response(HTTPStatus.BAD_REQUEST, "Content-Type 값이 올바르지 않다.")

        head = [
            f"{verb} {path} HTTP/1.1",
            "Host: 127.0.0.1",
            f"X-AutoETL-Token: {self._server.access_token}",
        ]
        if verb == "POST":
            head.append(f"Content-Type: {content_type}")
            head.append(f"Content-Length: {len(body)}")
        request_bytes = ("\r\n".join(head) + "\r\n\r\n").encode("ascii")
        if verb == "POST":
            request_bytes += body

        sock = _MemorySocket(request_bytes)
        _ParserUiRequestHandler(sock, ("127.0.0.1", 0), self._server)  # type: ignore[arg-type]
        return _parse_response(bytes(sock.sent))

    def close(self) -> None:
        """저장소의 임시 폴더를 지운다. 닫은 뒤의 요청은 503으로 답한다."""
        if self._closed:
            return
        self._closed = True
        self._server.server_close()

    def __enter__(self) -> InProcessUiApp:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()


def _parse_response(raw: bytes) -> InProcessResponse:
    """처리기가 쓴 HTTP 응답 바이트를 상태·헤더·본문으로 나눈다."""
    response = HTTPResponse(_MemorySocket(raw))  # type: ignore[arg-type]
    response.begin()
    body = response.read()
    return InProcessResponse(
        status=response.status,
        headers=tuple(response.getheaders()),
        body=body,
    )


def _json_response(status: HTTPStatus, message: str) -> InProcessResponse:
    payload: dict[str, Any] = {"error": message}
    return InProcessResponse(
        status=int(status),
        headers=(("Content-Type", _JSON_CONTENT_TYPE),),
        body=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
    )


__all__ = ["InProcessResponse", "InProcessUiApp"]
