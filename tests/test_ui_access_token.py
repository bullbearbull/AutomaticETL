"""로컬 웹 UI 서버의 접근 토큰(`autoetl ui` 실행 시 발급) 확인 테스트.

토큰을 모르는 다른 계정·프로그램이 같은 PC에서 `127.0.0.1` UI에 접근하지 못하도록
쿠키·헤더·로그인 쿼리 토큰을 검사하는지 확인한다.
"""

from __future__ import annotations

import html
import http.client
import json
import platform
import re
import stat
import webbrowser
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from autoetl.parser.adapters import ParserInputError
from autoetl.parser.ui import create_ui_server
from autoetl.ui import server
from autoetl.ui.server import LocalParserUiServer

# 16자 이상이면서 영문·숫자·`-`·`_`만 쓰는 고정 토큰(테스트 간 재현성 확보).
_TOKEN = "ui-access-token-0123456789abcdef"
_COOKIE_PREFIX = "autoetl_ui_"


@contextmanager
def _server(*, access_token: str | None = _TOKEN) -> Iterator[LocalParserUiServer]:
    with create_ui_server(host="127.0.0.1", port=0, access_token=access_token) as srv:
        yield srv


def _cookie_name(srv: LocalParserUiServer) -> str:
    """테스트용 서버가 실제로 쓰는 접근 쿠키 이름(포트 번호가 붙는다)."""
    return f"{_COOKIE_PREFIX}{srv.port}"


def _request(
    port: int,
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
) -> tuple[int, dict[str, str], bytes]:
    """요청을 보내고 (상태, 헤더(소문자 키), 본문)을 반환한다."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        data = resp.read()
        return resp.status, {name.lower(): value for name, value in resp.getheaders()}, data
    finally:
        conn.close()


def test_missing_token_rejected() -> None:
    """토큰 없이 접근하면 HTML·API 경로 모두 401이다."""
    with _server() as srv:
        for path in ("/", "/classic", "/next/", "/api/history"):
            status, _, _ = _request(srv.port, "GET", path)
            assert status == 401, path
        status, _, _ = _request(
            srv.port, "POST", "/api/parse", body=b"{}", headers={"Content-Type": "application/json"}
        )
        assert status == 401


def test_wrong_token_rejected() -> None:
    """틀린 헤더·쿠키 값은 401이다."""
    with _server() as srv:
        status, _, _ = _request(
            srv.port, "GET", "/", headers={"X-AutoETL-Token": "wrong-token-value-xxxx"}
        )
        assert status == 401
        status, _, _ = _request(
            srv.port,
            "GET",
            "/",
            headers={"Cookie": f"{_cookie_name(srv)}=wrong-cookie-value-xxxx"},
        )
        assert status == 401


def test_correct_header_allows_access() -> None:
    """올바른 `X-AutoETL-Token` 헤더로는 접근할 수 있다."""
    with _server() as srv:
        status, _, _ = _request(srv.port, "GET", "/", headers={"X-AutoETL-Token": srv.access_token})
        assert status == 200


def test_correct_cookie_allows_access() -> None:
    """올바른 `autoetl_ui_<포트>` 쿠키로는 접근할 수 있다."""
    with _server() as srv:
        status, _, _ = _request(
            srv.port, "GET", "/", headers={"Cookie": f"{_cookie_name(srv)}={srv.access_token}"}
        )
        assert status == 200


def test_cookie_with_wrong_port_name_rejected() -> None:
    """토큰이 맞더라도 다른 포트 이름의 쿠키(`autoetl_ui_1`)는 401이다."""
    with _server() as srv:
        status, _, _ = _request(
            srv.port, "GET", "/", headers={"Cookie": f"{_COOKIE_PREFIX}1={srv.access_token}"}
        )
        assert status == 401


def _body_locations(body: bytes) -> list[str]:
    """로그인 200 HTML 본문에서 meta refresh·script가 이동하는 위치들을 꺼낸다."""
    text = body.decode("utf-8")
    locations: list[str] = []
    meta = re.search(r'http-equiv="refresh" content="0;url=([^"]*)"', text)
    assert meta is not None
    locations.append(html.unescape(meta.group(1)))
    script = re.search(r"location\.replace\((\"[^\"]*\")\)", text)
    assert script is not None
    locations.append(json.loads(script.group(1)))
    return locations


def test_login_with_correct_token_sets_cookie_and_redirects() -> None:
    """`?token=올바른값`은 쿠키를 심고 토큰을 뗀 경로로 이동하는 200 HTML을 보낸다."""
    with _server() as srv:
        status, headers, body = _request(srv.port, "GET", f"/?token={srv.access_token}")
        assert status == 200
        assert headers["content-type"].startswith("text/html")
        assert headers.get("cache-control") == "no-store"
        assert headers.get("referrer-policy") == "no-referrer"
        assert "location" not in headers
        # 3xx 리다이렉트가 아니라 같은 출처로 다시 이동하는 페이지라야 Strict 쿠키가 실린다.
        assert _body_locations(body) == ["/", "/"]
        assert srv.access_token.encode("utf-8") not in body
        set_cookie = headers["set-cookie"]
        assert set_cookie.startswith(f"{_COOKIE_PREFIX}{srv.port}=")
        assert "httponly" in set_cookie.lower()
        assert "samesite=strict" in set_cookie.lower()
        # 심은 쿠키로 다시 접근하면 통과한다.
        cookie_value = set_cookie.split(";", 1)[0]
        status, _, _ = _request(srv.port, "GET", "/", headers={"Cookie": cookie_value})
        assert status == 200


def test_login_redirect_location_is_path_only() -> None:
    """`//`로 시작하는 요청 경로는 외부 호스트가 아닌 서버 경로로 바뀌어 이동한다."""
    with _server() as srv:
        # 절대 URL(`http://host//path`)은 서버가 경로 `//path`로 받는다.
        status, headers, body = _request(
            srv.port, "GET", f"//evil.example/?token={srv.access_token}"
        )
        assert status == 200
        assert "httponly" in headers["set-cookie"].lower()
        assert "samesite=strict" in headers["set-cookie"].lower()
        locations = _body_locations(body)
        assert locations == ["/evil.example/", "/evil.example/"]
        assert all(not location.startswith("//") for location in locations)
        assert srv.access_token.encode("utf-8") not in body


@pytest.mark.parametrize(
    ("location", "expected"),
    [
        ("//evil.example/", "/evil.example/"),
        ("///x", "/x"),
        ("/\\evil.example/", "/evil.example/"),
        ("/next/?a=1", "/next/?a=1"),
    ],
)
def test_path_only_location_strips_leading_slashes(location: str, expected: str) -> None:
    """앞의 `/`·`\\`가 몇 개든 `\\/` 하나를 붙인 서버 안 경로로 만든다."""
    assert server._path_only_location(location) == expected


def test_login_keeps_other_query_parameters() -> None:
    """`token`만 떼고 나머지 쿼리는 그대로 남긴 이동 위치를 쓴다."""
    with _server() as srv:
        status, _, body = _request(srv.port, "GET", f"/next/?tab=a%20b&token={srv.access_token}")
        assert status == 200
        assert _body_locations(body) == ["/next/?tab=a+b", "/next/?tab=a+b"]
        assert srv.access_token.encode("utf-8") not in body


def test_login_with_wrong_token_rejected() -> None:
    """`?token=틀린값`은 401이다."""
    with _server() as srv:
        status, _, _ = _request(srv.port, "GET", "/?token=wrong-token-value-xxxx")
        assert status == 401


def test_short_access_token_rejected() -> None:
    """16자 미만 토큰으로는 서버를 시작할 수 없다."""
    with pytest.raises(ParserInputError):
        create_ui_server(host="127.0.0.1", port=0, access_token="short")


def test_whitespace_access_token_rejected() -> None:
    """공백이 든 토큰으로는 서버를 시작할 수 없다."""
    with pytest.raises(ParserInputError):
        create_ui_server(host="127.0.0.1", port=0, access_token="has space in token")


@pytest.mark.parametrize(
    "access_token",
    # `+`·`&`는 로그인 주소의 질의 문자열(`parse_qs`)을 깨고, `;`는 `Set-Cookie` 쿠키 값을 깬다.
    # 비ASCII(한글)는 `send_header`의 latin-1 인코딩에서 실패한다.
    ["0123456789abcde+", "0123456789abcde;", "0123456789abcd&x", "0123456789abcde한"],
)
def test_url_breaking_access_token_rejected(access_token: str) -> None:
    """`secrets.token_urlsafe`가 만들지 않는 문자(`+`·`;`·`&`·비ASCII)가 든 토큰은 거부한다."""
    with pytest.raises(ParserInputError) as excinfo:
        create_ui_server(host="127.0.0.1", port=0, access_token=access_token)
    assert access_token not in str(excinfo.value)


@pytest.mark.parametrize(
    "access_token",
    ["0123456789abc-_x", "ui-access-token-0123456789", "A-Z_a-z-0123456789", "-" * 16, "_" * 16],
)
def test_token_with_urlsafe_symbols_accepted(access_token: str) -> None:
    """하이픈·밑줄만 있는 16자 이상 토큰은 통과해 로그인·헤더·쿠키에 쓸 수 있다."""
    token = access_token
    with _server(access_token=token) as srv:
        assert srv.access_token == token
        status, _, _ = _request(srv.port, "GET", "/", headers={"X-AutoETL-Token": token})
        assert status == 200
        status, headers, body = _request(srv.port, "GET", f"/?token={token}")
        assert status == 200
        for location in _body_locations(body):
            assert location == "/"
            assert not location.startswith("//")
            assert token not in location
        assert token.encode("utf-8") not in body
        cookie_value = headers["set-cookie"].split(";", 1)[0]
        assert cookie_value == f"{_cookie_name(srv)}={token}"
        status, _, _ = _request(srv.port, "GET", "/", headers={"Cookie": cookie_value})
        assert status == 200


def test_rejection_body_hides_token() -> None:
    """401 응답 본문·오류 메시지에 토큰 값이 노출되지 않는다."""
    with _server() as srv:
        status, _, body = _request(srv.port, "GET", "/")
        assert status == 401
        assert srv.access_token.encode("utf-8") not in body
        # API 경로의 JSON 오류에도 토큰 값이 없어야 한다.
        status, headers, body = _request(srv.port, "GET", "/api/history")
        assert status == 401
        assert headers["content-type"].startswith("application/json")
        assert srv.access_token.encode("utf-8") not in body
        payload = json.loads(body.decode("utf-8"))
        assert isinstance(payload.get("error"), str)


def test_generated_token_when_not_provided(monkeypatch: pytest.MonkeyPatch) -> None:
    """토큰을 지정하지 않으면 서버가 값을 생성하고, 서버마다 서로 다른 값을 쓴다."""
    monkeypatch.delenv("AUTOETL_UI_TOKEN", raising=False)
    with _server(access_token=None) as srv:
        assert len(srv.access_token) >= 16
        first_token = srv.access_token
    with _server(access_token=None) as other:
        assert other.access_token != first_token


def test_env_token_used_when_not_provided(monkeypatch: pytest.MonkeyPatch) -> None:
    """`access_token`이 `None`이면 `AUTOETL_UI_TOKEN` 환경변수 값을 쓴다."""
    env_token = "env-provided-token-0123456789"
    monkeypatch.setenv("AUTOETL_UI_TOKEN", env_token)
    with _server(access_token=None) as srv:
        assert srv.access_token == env_token


def test_explicit_access_token_overrides_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """`access_token` 인자는 `AUTOETL_UI_TOKEN` 환경변수보다 우선한다."""
    monkeypatch.setenv("AUTOETL_UI_TOKEN", "env-provided-token-0123456789")
    with _server(access_token=_TOKEN) as srv:
        assert srv.access_token == _TOKEN


def test_browser_open_passes_file_uri_without_token(monkeypatch: pytest.MonkeyPatch) -> None:
    """브라우저에는 토큰이 없는 `file:` 주소만 넘기고, 임시 파일은 토큰이 든 주소로 이동시킨다."""
    opened: list[str] = []
    monkeypatch.setattr(webbrowser, "open", opened.append)
    login_url = f"http://127.0.0.1:8765/?token={_TOKEN}"

    path = server._open_browser_without_exposing_url(login_url)
    assert path is not None
    try:
        assert len(opened) == 1
        assert opened[0].startswith("file:")
        assert _TOKEN not in opened[0]
        assert opened[0] == Path(path).as_uri()
        content = Path(path).read_text(encoding="utf-8")
        assert login_url in content
        assert f'location.replace("{login_url}")' in content
        assert "&quot;" not in content
    finally:
        server._remove_quietly(path)


@pytest.mark.skipif(platform.system() == "Windows", reason="POSIX 파일 모드 검사")
def test_browser_redirect_file_is_owner_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """임시 리디렉션 파일은 소유자만 읽을 수 있는 0600으로 만든다."""
    monkeypatch.setattr(webbrowser, "open", lambda _url: None)
    path = server._open_browser_without_exposing_url(f"http://127.0.0.1:8765/?token={_TOKEN}")
    assert path is not None
    try:
        assert stat.S_IMODE(Path(path).stat().st_mode) == 0o600
    finally:
        server._remove_quietly(path)


def test_remove_quietly_deletes_file_and_tolerates_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """정리 헬퍼는 파일을 지우고, 이미 없는 파일에도 예외를 내지 않는다."""
    monkeypatch.setattr(webbrowser, "open", lambda _url: None)
    path = server._open_browser_without_exposing_url(f"http://127.0.0.1:8765/?token={_TOKEN}")
    assert path is not None
    server._remove_quietly(path)
    assert not Path(path).exists()
    server._remove_quietly(path)
    server._remove_quietly(None)
