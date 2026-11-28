"""로컬 웹 UI 서버의 Host·Origin·Content-Type 요청 헤더 확인 테스트.

본문을 읽기 전에 거절하는 POST 경로가 거절 응답 앞에서 본문을 읽어 버리고 연결을 닫는지도 확인한다.
"""

from __future__ import annotations

import http.client
import json
import select
import socket
from collections.abc import Iterator
from contextlib import contextmanager

import pytest

from autoetl.parser.ui import create_ui_server
from autoetl.ui.server import (
    _MAX_REJECTED_BODY_DRAIN_BYTES,
    _MAX_REQUEST_BYTES,
    LocalParserUiServer,
    _is_allowed_host,
    _parse_host_header,
)

_HOST_ERROR = "허용하지 않는 Host 헤더다."
_ORIGIN_ERROR = "다른 출처에서 온 요청은 허용하지 않는다."
_CONTENT_TYPE_ERROR = "요청 본문은 application/json 형식이어야 한다."
_CONTENT_LENGTH_ERROR = "유효하지 않은 Content-Length다."
_TOO_LARGE_ERROR = "요청 본문 크기가 허용 상한(50MB)을 초과했다."
_UNKNOWN_PATH_ERROR = "알 수 없는 API 경로다."
_MISSING_INDEX_ERROR = "문서 인덱스를 찾을 수 없다"
_QUERY_BODY = json.dumps({"index_id": "missing", "query": "x"}).encode("utf-8")
_DEFAULT_HOST = object()
_JSON_PATH = "/api/docindex/query"
# 상한보다 4KiB 작은 본문: 상한 바로 아래까지는 읽어 버려야 한다.
_NEAR_LIMIT_BODY = b"x" * (_MAX_REJECTED_BODY_DRAIN_BYTES - 4096)
# ASCII 숫자만으로 이루어져 `isdigit()`는 통과하지만, 자릿수 상한(기본 4300자리)을 넘어
# `int()`가 거부하는 `Content-Length`.
_DIGIT_LIMIT_LENGTH = "1" * 4301
# `Expect: 100-continue` 요청의 응답을 기다리는 시간(초).
_EXPECT_CONTINUE_TIMEOUT = 2.0

# 본문을 읽지 않고 거절하는 POST 경로: (경로, 기본 헤더를 덮어쓰는 헤더, 상태, 오류 메시지).
_DRAINED_REJECTIONS = [
    pytest.param(_JSON_PATH, {"Host": "evil.example:{port}"}, 403, _HOST_ERROR, id="host"),
    pytest.param(_JSON_PATH, {"Origin": "http://evil.example"}, 403, _ORIGIN_ERROR, id="origin"),
    pytest.param("/api/unknown", {}, 404, _UNKNOWN_PATH_ERROR, id="unknown-path"),
    pytest.param(
        _JSON_PATH, {"Content-Type": "text/plain"}, 415, _CONTENT_TYPE_ERROR, id="content-type"
    ),
]

# 본문 길이를 알 수 없거나 요청 상한을 넘어 읽지 않는 요청: (헤더, 상태, 오류 메시지).
_UNREAD_REJECTIONS = [
    pytest.param({"Content-Length": "12ab"}, 400, _CONTENT_LENGTH_ERROR, id="invalid-length"),
    pytest.param({"Content-Length": "-1"}, 400, _CONTENT_LENGTH_ERROR, id="negative-length"),
    pytest.param(
        {"Content-Length": str(_MAX_REQUEST_BYTES + 1)}, 413, _TOO_LARGE_ERROR, id="over-max-bytes"
    ),
    pytest.param(
        {"Host": "evil.example:{port}", "Transfer-Encoding": "chunked"},
        403,
        _HOST_ERROR,
        id="transfer-encoded-body",
    ),
    # `isdigit()`는 통과시키지만 `int()`는 거부하는 글자: 길이를 알 수 없으므로 403을 그대로 답한다.
    pytest.param(
        {"Host": "evil.example:{port}", "Content-Length": "²"},
        403,
        _HOST_ERROR,
        id="non-decimal-digit-length",
    ),
    # JSON 본문을 읽는 경로도 같은 값을 길이를 알 수 없는 것으로 보고 400으로 거절한다.
    pytest.param(
        {"Content-Length": "²"},
        400,
        _CONTENT_LENGTH_ERROR,
        id="non-decimal-digit-length-json-body",
    ),
]


def _request(
    port: int,
    method: str,
    path: str,
    *,
    host: object = _DEFAULT_HOST,
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
) -> tuple[int, str, bytes]:
    """`http.client`로 헤더를 그대로 지정해 요청하고 (상태, Content-Type, 본문)을 반환한다.

    `host`를 생략하면 `127.0.0.1:<port>`, `None`이면 Host 헤더를 보내지 않는다.
    """
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        if host is _DEFAULT_HOST:
            conn.putheader("Host", f"127.0.0.1:{port}")
        elif isinstance(host, str):
            conn.putheader("Host", host)
        for key, value in (headers or {}).items():
            conn.putheader(key, value)
        if body is not None:
            conn.putheader("Content-Length", str(len(body)))
        conn.endheaders(body)
        resp = conn.getresponse()
        return resp.status, resp.getheader("Content-Type", ""), resp.read()
    finally:
        conn.close()


def _error_of(content_type: str, body: bytes) -> str:
    assert content_type.startswith("application/json")
    payload = json.loads(body.decode("utf-8"))
    assert isinstance(payload, dict)
    error = payload["error"]
    assert isinstance(error, str)
    return error


def _post_json(
    port: int,
    path: str,
    *,
    host: object = _DEFAULT_HOST,
    origin: str | None = None,
    content_type: str | None = "application/json",
    body: bytes = _QUERY_BODY,
) -> tuple[int, str]:
    headers: dict[str, str] = {}
    if content_type is not None:
        headers["Content-Type"] = content_type
    if origin is not None:
        headers["Origin"] = origin
    status, ctype, raw = _request(port, "POST", path, host=host, headers=headers, body=body)
    return status, _error_of(ctype, raw)


def _post_head(
    port: int, path: str, headers: dict[str, str], content_length: int | str = 0
) -> bytes:
    """JSON POST의 요청 줄과 헤더를 원시 바이트로 만든다. `headers`는 기본 헤더를 덮어쓴다."""
    merged = {
        "Host": f"127.0.0.1:{port}",
        "Content-Type": "application/json",
        "Content-Length": str(content_length),
        **{name: value.format(port=port) for name, value in headers.items()},
    }
    lines = [f"POST {path} HTTP/1.1", *(f"{name}: {value}" for name, value in merged.items())]
    # 서버는 헤더 바이트를 latin-1로 읽으므로 헤더 값도 latin-1로 보낸다.
    return ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1")


@contextmanager
def _raw_connection(port: int, *, timeout: float = 10) -> Iterator[socket.socket]:
    """요청을 조각 내어 보내고 응답을 연결이 닫힐 때까지 읽을 수 있는 소켓을 돌려준다.

    Nagle을 꺼서 헤더와 본문이 서로 다른 세그먼트로 도착하게 한다.
    """
    with socket.create_connection(("127.0.0.1", port), timeout=timeout) as sock:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        yield sock


def _send_body(sock: socket.socket, body: bytes) -> None:
    """본문을 8KiB 조각으로 나눠 보낸다(`http.client`가 본문을 보내는 방식과 같다)."""
    for offset in range(0, len(body), 8192):
        sock.sendall(body[offset : offset + 8192])


def _response_pending(sock: socket.socket, timeout: float) -> bool:
    """`timeout` 안에 서버가 응답이나 연결 종료를 보냈는지 돌려준다."""
    readable, _, _ = select.select([sock], [], [], timeout)
    return bool(readable)


def _read_response(sock: socket.socket) -> tuple[int, dict[str, str], bytes]:
    """응답을 연결이 닫힐 때까지 읽어 (상태, 소문자 헤더 사전, 본문)을 반환한다."""
    chunks: list[bytes] = []
    while chunk := sock.recv(65536):
        chunks.append(chunk)
    raw = b"".join(chunks)
    assert raw, "서버가 응답 없이 연결을 닫았다"
    head, _, body = raw.partition(b"\r\n\r\n")
    status_line, *header_lines = head.decode("latin-1").split("\r\n")
    headers = {}
    for line in header_lines:
        name, _, value = line.partition(":")
        headers[name.strip().lower()] = value.strip()
    return int(status_line.split(" ", 2)[1]), headers, body


def _assert_rejection(
    status: int, headers: dict[str, str], body: bytes, expected: tuple[int, str]
) -> None:
    """거절 응답의 상태·JSON 오류 본문·`Connection: close`를 확인한다."""
    assert status == expected[0]
    assert headers["content-type"].startswith("application/json")
    assert headers["connection"] == "close"
    assert json.loads(body.decode("utf-8")) == {"error": expected[1]}


@pytest.fixture(scope="module")
def ui_server() -> Iterator[LocalParserUiServer]:
    with create_ui_server(host="127.0.0.1", port=0) as srv:
        yield srv


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("127.0.0.1:8765", "127.0.0.1"),
        ("  LocalHost:8765 ", "localhost"),
        ("localhost", "localhost"),
        ("[::1]:8765", "::1"),
        ("[::1]", "::1"),
        ("", None),
        (None, None),
        ("localhost:", None),
        ("localhost:abc", None),
        ("localhost:\uff18\uff17", None),  # 전각 숫자
        ("[::1", None),
        ("[::1]x", None),
        ("[]:8765", None),
        ("[localhost]:8765", None),
        ("[127.0.0.1]", None),
        ("[2001:db8::1]:8765", "2001:db8::1"),
        ("::1", None),
        (":8765", None),
    ],
)
def test_parse_host_header(raw: str | None, expected: str | None) -> None:
    """Host 헤더 값에서 포트를 뗀 소문자 호스트명을 얻고, 형식 오류는 `None`으로 본다."""
    assert _parse_host_header(raw) == expected


def test_is_allowed_host_modes() -> None:
    """기본 모드는 루프백 이름만, 비루프백 허용 모드는 IP 리터럴·바인딩 호스트도 허용한다."""
    for name in ("127.0.0.1", "localhost", "::1"):
        assert _is_allowed_host(name, allow_non_loopback=False, bind_host="127.0.0.1")
    for name in ("192.0.2.10", "evil.example", "127.0.0.1.evil.example", "ui.lan"):
        assert not _is_allowed_host(name, allow_non_loopback=False, bind_host="ui.lan")
    for name in ("192.0.2.10", "2001:db8::1", "ui.lan"):
        assert _is_allowed_host(name, allow_non_loopback=True, bind_host="ui.lan")
    assert not _is_allowed_host("evil.example", allow_non_loopback=True, bind_host="ui.lan")


def test_get_allows_loopback_host_headers(ui_server: LocalParserUiServer) -> None:
    """루프백 Host 헤더(포트 포함)로 온 GET 요청은 그대로 처리한다."""
    port = ui_server.port
    for host in (f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"):
        status, ctype, _ = _request(port, "GET", "/", host=host)
        assert status == 200, host
        assert ctype.startswith("text/html")


@pytest.mark.parametrize("path", ["/", "/api/doctor"])
def test_get_rejects_foreign_host_with_json_error(
    ui_server: LocalParserUiServer, path: str
) -> None:
    """루프백이 아닌 Host 헤더의 GET 요청은 라우팅 전에 403 JSON 오류로 거절한다."""
    port = ui_server.port
    status, ctype, raw = _request(port, "GET", path, host=f"evil.example:{port}")
    assert status == 403
    assert _error_of(ctype, raw) == _HOST_ERROR


@pytest.mark.parametrize(
    "host",
    [
        "127.0.0.1.evil.example",
        "localhost.evil.example",
        "192.0.2.10:{port}",
        "[localhost]:{port}",
        "",
        None,
    ],
)
def test_get_rejects_invalid_host_headers(ui_server: LocalParserUiServer, host: str | None) -> None:
    """루프백 이름을 붙인 도메인, 기본 모드의 IP, 대괄호 속 이름, 빈 Host, Host 없음은 403이다."""
    port = ui_server.port
    sent = None if host is None else host.format(port=port)
    status, ctype, raw = _request(port, "GET", "/", host=sent)
    assert status == 403
    assert _error_of(ctype, raw) == _HOST_ERROR


def test_post_origin_check(ui_server: LocalParserUiServer) -> None:
    """Origin이 없거나 `http://<Host>`와 같으면 통과하고, 다른 출처면 403이다."""
    port = ui_server.port
    path = "/api/docindex/query"

    status, error = _post_json(port, path)
    assert status == 404
    assert _MISSING_INDEX_ERROR in error

    status, error = _post_json(port, path, origin=f"http://127.0.0.1:{port}")
    assert status == 404
    assert _MISSING_INDEX_ERROR in error

    status, error = _post_json(port, path, origin=f"HTTP://127.0.0.1:{port}")
    assert status == 404

    for origin in (
        "http://evil.example",
        "null",
        f"http://localhost:{port}",
        f"https://127.0.0.1:{port}",
        f"http://127.0.0.1:{port + 1 if port < 65535 else port - 1}",
    ):
        status, error = _post_json(port, path, origin=origin)
        assert status == 403, origin
        assert error == _ORIGIN_ERROR


def test_post_content_type_check(ui_server: LocalParserUiServer) -> None:
    """JSON 본문을 읽는 엔드포인트는 `application/json` 외의 Content-Type을 415로 거절한다."""
    port = ui_server.port
    path = "/api/docindex/query"

    for ctype in (
        "text/plain",
        "application/x-www-form-urlencoded",
        "multipart/form-data; boundary=x",
        None,
    ):
        status, error = _post_json(port, path, content_type=ctype)
        assert status == 415, ctype
        assert error == _CONTENT_TYPE_ERROR

    for ctype in ("application/json; charset=utf-8", "Application/JSON"):
        status, error = _post_json(port, path, content_type=ctype)
        assert status == 404, ctype
        assert _MISSING_INDEX_ERROR in error


def test_post_rejects_foreign_host(ui_server: LocalParserUiServer) -> None:
    """루프백이 아닌 Host 헤더의 POST 요청은 Content-Type이 맞아도 403이다."""
    port = ui_server.port
    status, error = _post_json(port, "/api/docindex/query", host=f"evil.example:{port}")
    assert status == 403
    assert error == _HOST_ERROR


def test_post_unknown_path_keeps_404(ui_server: LocalParserUiServer) -> None:
    """알 수 없는 POST 경로는 Content-Type과 무관하게 기존 404 응답을 유지한다."""
    port = ui_server.port
    for ctype in ("application/json", "text/plain"):
        status, error = _post_json(port, "/api/unknown", content_type=ctype)
        assert status == 404, ctype
        assert error == "알 수 없는 API 경로다."


def test_non_loopback_mode_allows_ip_literal_hosts() -> None:
    """`allow_non_loopback=True`이면 IP 리터럴 Host는 허용하되 다른 도메인 이름은 거절한다."""
    with create_ui_server(host="127.0.0.1", port=0, allow_non_loopback=True) as srv:
        port = srv.port
        for host in (f"192.0.2.10:{port}", f"[2001:db8::1]:{port}"):
            status, _, _ = _request(port, "GET", "/", host=host)
            assert status == 200, host

        status, ctype, raw = _request(port, "GET", "/", host=f"evil.example:{port}")
        assert status == 403
        assert _error_of(ctype, raw) == _HOST_ERROR


def test_rejected_body_drain_limit_stays_small() -> None:
    """거절한 요청의 본문을 읽어 버리는 상한은 작은 값이어야 한다(DoS 방지)."""
    assert _MAX_REJECTED_BODY_DRAIN_BYTES <= 1024 * 1024


@pytest.mark.parametrize(
    "body", [_QUERY_BODY, _NEAR_LIMIT_BODY], ids=["small-body", "near-limit-body"]
)
@pytest.mark.parametrize(("path", "headers", "status", "error"), _DRAINED_REJECTIONS)
def test_post_rejection_reads_body_before_responding(
    ui_server: LocalParserUiServer,
    path: str,
    headers: dict[str, str],
    status: int,
    error: str,
    body: bytes,
) -> None:
    """본문을 읽지 않고 거절하는 경로는 본문을 먼저 읽어 버린 뒤 4xx JSON으로 답하고 연결을 닫는다.

    본문을 모두 보낸 뒤 응답을 연결이 닫힐 때까지 읽는다. 읽지 않은 본문을 남긴 채 닫히면
    클라이언트가 4xx 응답 대신 연결 중단을 겪는다.
    """
    port = ui_server.port
    with _raw_connection(port) as sock:
        sock.sendall(_post_head(port, path, headers, len(body)))
        _send_body(sock, body)
        got_status, got_headers, raw = _read_response(sock)
    _assert_rejection(got_status, got_headers, raw, (status, error))


@pytest.mark.parametrize(("path", "headers", "status", "error"), _DRAINED_REJECTIONS)
def test_post_rejection_waits_for_whole_body(
    ui_server: LocalParserUiServer, path: str, headers: dict[str, str], status: int, error: str
) -> None:
    """선언된 본문이 상한 이하면(여기서는 상한 크기 그대로) 본문이 끝까지 와야 거절 응답을 보낸다.

    본문의 앞절반만 보낸 상태에서는 응답이 오지 않아야 한다.
    """
    port = ui_server.port
    body = b"x" * _MAX_REJECTED_BODY_DRAIN_BYTES
    cut = len(body) // 2
    with _raw_connection(port) as sock:
        sock.sendall(_post_head(port, path, headers, len(body)) + body[:cut])
        assert not _response_pending(sock, 0.5), "본문이 끝나기 전에 거절 응답을 보냈다"
        sock.sendall(body[cut:])
        got_status, got_headers, raw = _read_response(sock)
    _assert_rejection(got_status, got_headers, raw, (status, error))


@pytest.mark.parametrize(("path", "headers", "status", "error"), _DRAINED_REJECTIONS)
def test_post_rejection_skips_body_over_drain_limit(
    ui_server: LocalParserUiServer, path: str, headers: dict[str, str], status: int, error: str
) -> None:
    """선언된 본문이 상한을 넘으면 읽지 않고 바로 거절 응답을 보낸다.

    서버가 본문을 기다리면 안 되므로 본문 없이 헤더만 보내고 응답을 읽는다.
    """
    port = ui_server.port
    head = _post_head(port, path, headers, _MAX_REJECTED_BODY_DRAIN_BYTES + 1)
    with _raw_connection(port) as sock:
        sock.sendall(head)
        got_status, got_headers, raw = _read_response(sock)
    _assert_rejection(got_status, got_headers, raw, (status, error))


@pytest.mark.parametrize(("headers", "status", "error"), _UNREAD_REJECTIONS)
def test_post_rejection_skips_body_of_unknown_or_oversized_length(
    ui_server: LocalParserUiServer, headers: dict[str, str], status: int, error: str
) -> None:
    """본문 길이를 알 수 없거나 요청 상한을 넘으면 읽지 않고 바로 거절 응답을 보낸다.

    서버가 본문을 읽지 않는 경로라서 본문을 보내지 않는다. 읽지 않은 본문을 남긴 채 닫히면
    클라이언트가 응답 대신 연결 중단을 볼 수 있기 때문이다.
    """
    port = ui_server.port
    with _raw_connection(port) as sock:
        sock.sendall(_post_head(port, _JSON_PATH, headers, content_length=10))
        got_status, got_headers, raw = _read_response(sock)
    _assert_rejection(got_status, got_headers, raw, (status, error))


@pytest.mark.parametrize(
    ("path", "headers", "status", "error"),
    [
        *_DRAINED_REJECTIONS,
        # JSON 본문을 읽는 경로: 길이를 알 수 없어서 `_read_json_body`가 400으로 거절한다.
        pytest.param(_JSON_PATH, {}, 400, _CONTENT_LENGTH_ERROR, id="json-body-length"),
    ],
)
def test_post_rejection_skips_body_of_digit_limit_content_length(
    ui_server: LocalParserUiServer, path: str, headers: dict[str, str], status: int, error: str
) -> None:
    """`Content-Length`가 4300자리를 넘는 숫자면 본문을 읽지 않고 거절 응답을 보낸다.

    ASCII 숫자만으로 이루어진 이 값은 `isdigit()`를 통과하지만 `int()`가 자릿수 상한 때문에
    `ValueError`를 일으킨다. 길이를 알 수 없는 것으로 보고 미리 정해진 거절 응답을 그대로
    보내야 한다. 서버가 본문을 읽지 않으므로, 남은 본문 때문에 연결이 끊기지 않도록 헤더와
    작은 본문을 한 번에 보낸다.
    """
    port = ui_server.port
    head = _post_head(port, path, headers, content_length=_DIGIT_LIMIT_LENGTH)
    with _raw_connection(port) as sock:
        sock.sendall(head + _QUERY_BODY)
        got_status, got_headers, raw = _read_response(sock)
    _assert_rejection(got_status, got_headers, raw, (status, error))


@pytest.mark.parametrize("expect", ["100-continue", "100-Continue", " 100-CONTINUE "])
@pytest.mark.parametrize(("path", "headers", "status", "error"), _DRAINED_REJECTIONS)
def test_post_rejection_skips_body_of_expect_continue(
    ui_server: LocalParserUiServer,
    path: str,
    headers: dict[str, str],
    status: int,
    error: str,
    expect: str,
) -> None:
    """`Expect: 100-continue`를 보낸 요청은 본문을 읽지 않고 바로 거절 응답을 보낸다(대소문자 무시).

    이 헤더를 보낸 클라이언트는 응답을 받기 전까지 본문을 보내지 않고, 서버는 HTTP/1.0으로 응답해서
    `100 Continue`를 보내지 않는다. 서버가 본문을 읽으려 하면 둘 다 상대를 기다리게 되므로 본문 없이
    헤더만 보내고, 짧은 시간 안에 응답이 오는지 확인한다.
    """
    port = ui_server.port
    head = _post_head(port, path, {**headers, "Expect": expect}, len(_QUERY_BODY))
    with _raw_connection(port, timeout=_EXPECT_CONTINUE_TIMEOUT) as sock:
        sock.sendall(head)
        try:
            got_status, got_headers, raw = _read_response(sock)
        except TimeoutError:
            pytest.fail("서버가 보내지 않을 본문을 기다리며 거절 응답을 보내지 않았다")
    _assert_rejection(got_status, got_headers, raw, (status, error))
