"""로컬 웹 UI 서버의 비밀 키 상태 조회 및 백업 내보내기 API 테스트."""

from __future__ import annotations

import base64
import http.client
import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from autoetl.parser.ui import create_ui_server
from autoetl.security.masking_key import get_or_create_masking_key
from autoetl.ui.server import LocalParserUiServer


@pytest.fixture
def isolated_ui_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[LocalParserUiServer, Path]]:
    key_path = tmp_path / "isolated_masking_key.json"
    monkeypatch.setenv("AUTOETL_MASKING_KEY_FILE", str(key_path))
    with create_ui_server(host="127.0.0.1", port=0) as srv:
        yield srv, key_path


def _request(
    port: int,
    method: str,
    path: str,
    *,
    host: str | None = None,
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
) -> tuple[int, dict[str, str], bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        conn.putheader("Host", host or f"127.0.0.1:{port}")
        for k, v in (headers or {}).items():
            conn.putheader(k, v)
        if body is not None:
            conn.putheader("Content-Length", str(len(body)))
        conn.endheaders(body)
        resp = conn.getresponse()
        resp_headers = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, resp_headers, resp.read()
    finally:
        conn.close()


def test_masking_key_status_and_export_lifecycle(
    isolated_ui_server: tuple[LocalParserUiServer, Path],
) -> None:
    """키가 없을 때는 status/export가 안전히 동작하고, 키 생성 후에는 바이트 노출 없이 내보낸다."""
    srv, key_path = isolated_ui_server
    port = srv.port

    # 1. 키가 아직 없을 때
    st, _, raw = _request(port, "GET", "/api/etl/masking-key/status")
    assert st == 200
    assert json.loads(raw.decode("utf-8")) == {"exists": False}

    st, _, raw = _request(
        port,
        "POST",
        "/api/etl/masking-key/export",
        headers={"Content-Type": "application/json"},
        body=b"{}",
    )
    assert st == 404
    assert "없습니다" in json.loads(raw.decode("utf-8"))["error"]

    # 2. 키 생성 후 status 조회 -> key_id/created_at만 반환, 비밀 키 원문과 로컬 경로는 노출 금지
    created_key, was_created = get_or_create_masking_key(key_path)
    assert was_created is True
    secret_hex = created_key.key.hex()

    st, hdrs, raw = _request(port, "GET", "/api/etl/masking-key/status")
    assert st == 200
    assert hdrs.get("cache-control") == "no-store"
    status_payload = json.loads(raw.decode("utf-8"))
    assert status_payload["exists"] is True
    assert status_payload["key_id"] == created_key.key_id
    assert status_payload["created_at"] == created_key.created_at
    assert secret_hex not in raw.decode("utf-8")
    assert str(key_path) not in raw.decode("utf-8")

    # 3. 백업 파일 다운로드 -> attachment 헤더 + 유효한 키 JSON 반환
    st, hdrs, raw = _request(
        port,
        "POST",
        "/api/etl/masking-key/export",
        headers={"Content-Type": "application/json"},
        body=b"{}",
    )
    assert st == 200
    assert hdrs.get("cache-control") == "no-store"
    assert f"autoetl_masking_key_{created_key.key_id}.json" in hdrs.get("content-disposition", "")
    exported_doc = json.loads(raw.decode("utf-8"))
    assert exported_doc["key_id"] == created_key.key_id
    assert exported_doc["key"] == secret_hex


def test_masking_key_export_enforces_host_origin_and_content_type(
    isolated_ui_server: tuple[LocalParserUiServer, Path],
) -> None:
    """비밀 키 내보내기도 다른 Host·Origin과 JSON 외 본문을 차단한다."""
    srv, _ = isolated_ui_server
    port = srv.port

    st, _, _ = _request(
        port,
        "POST",
        "/api/etl/masking-key/export",
        host=f"evil.example:{port}",
        headers={"Content-Type": "application/json"},
        body=b"{}",
    )
    assert st == 403

    st, _, _ = _request(
        port,
        "POST",
        "/api/etl/masking-key/export",
        headers={"Content-Type": "application/json", "Origin": "http://evil.example"},
        body=b"{}",
    )
    assert st == 403

    st, _, _ = _request(
        port,
        "POST",
        "/api/etl/masking-key/export",
        headers={"Content-Type": "text/plain"},
        body=b"{}",
    )
    assert st == 415


def test_load_db_reports_masking_key_created_without_exposing_key_bytes(
    isolated_ui_server: tuple[LocalParserUiServer, Path],
) -> None:
    """해시 정책 첫 적재는 masking_key_created=True, 다음은 False이며 키는 숨긴다."""
    srv, key_path = isolated_ui_server
    port = srv.port

    csv_b64 = base64.b64encode("customer_id,customer_name\n1,김민수\n2,이서연\n".encode()).decode(
        "ascii"
    )
    st, _, raw = _request(
        port,
        "POST",
        "/api/analyze-tables",
        headers={"Content-Type": "application/json"},
        body=json.dumps(
            {
                "files": [{"filename": "customers.csv", "content_base64": csv_b64}],
                "options": {"purpose": "oltp", "decompose_strings": False},
            }
        ).encode("utf-8"),
    )
    assert st == 200
    session_id = json.loads(raw.decode("utf-8"))["session_id"]

    load_body = json.dumps(
        {
            "session_id": session_id,
            "db_engine": "sqlite",
            "options": {"purpose": "oltp", "decompose_strings": False},
            "overrides": {
                "columns": [
                    {
                        "table": "customers",
                        "source_column": "customer_name",
                        "masking": "hash",
                    }
                ]
            },
            "notes": "",
        }
    ).encode("utf-8")

    st1, _, raw1 = _request(
        port,
        "POST",
        "/api/etl/load-db",
        headers={"Content-Type": "application/json"},
        body=load_body,
    )
    assert st1 == 200
    payload1 = json.loads(raw1.decode("utf-8"))
    assert payload1["masking_key_created"] is True
    assert payload1["masking_key_available"] is True
    assert str(key_path) not in raw1.decode("utf-8")
    assert any("비밀 키를 만들었습니다." in w for w in payload1["load_result"]["warnings"])

    key_doc = json.loads(key_path.read_text(encoding="utf-8"))
    assert key_doc["key"] not in raw1.decode("utf-8")

    st2, _, raw2 = _request(
        port,
        "POST",
        "/api/etl/load-db",
        headers={"Content-Type": "application/json"},
        body=load_body,
    )
    assert st2 == 200
    payload2 = json.loads(raw2.decode("utf-8"))
    assert payload2["masking_key_created"] is False
    assert payload2["masking_key_available"] is True
    assert str(key_path) not in raw2.decode("utf-8")
    assert key_doc["key"] not in raw2.decode("utf-8")


def test_masking_key_export_blocked_when_allow_non_loopback_enabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`allow_non_loopback=True` 서버에서는 비밀 키 내보내기 요청을 403으로 차단한다."""
    key_path = tmp_path / "isolated_masking_key.json"
    monkeypatch.setenv("AUTOETL_MASKING_KEY_FILE", str(key_path))
    created_key, _ = get_or_create_masking_key(key_path)

    with create_ui_server(host="127.0.0.1", port=0, allow_non_loopback=True) as srv:
        st, _, raw = _request(
            srv.port,
            "POST",
            "/api/etl/masking-key/export",
            headers={"Content-Type": "application/json"},
            body=b"{}",
        )
    assert st == 403
    text = raw.decode("utf-8")
    assert "원격 접속" in json.loads(text)["error"]
    assert created_key.key.hex() not in text


def test_masking_key_export_unreadable_error_is_422_not_404(
    isolated_ui_server: tuple[LocalParserUiServer, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """읽기·쓰기 불가 `InputError`는 키 없음(404)이 아니라 422로 반환한다."""
    import autoetl.security.masking_key as mk
    from autoetl.core.errors import InputError

    def _boom(_dest: Path) -> mk.MaskingKey:
        raise InputError("마스킹 키 파일을 읽을 수 없습니다.")

    monkeypatch.setattr(mk, "export_masking_key", _boom)
    srv, _ = isolated_ui_server
    st, _, raw = _request(
        srv.port,
        "POST",
        "/api/etl/masking-key/export",
        headers={"Content-Type": "application/json"},
        body=b"{}",
    )
    assert st == 422
    assert "읽을 수 없습니다" in json.loads(raw.decode("utf-8"))["error"]


def test_sanitize_load_warning_removes_parenthesized_local_paths() -> None:
    """괄호가 포함된 로컬 비밀 키 경로도 경고 문구에서 제거한다."""
    from autoetl.ui.server import _sanitize_load_warning

    raw = (
        "새 가리기 비밀 키를 만들었습니다 (/tmp/dir (1)/masking_key.json). "
        "`autoetl key export <파일>`로 백업해 두세요."
    )
    sanitized = _sanitize_load_warning(raw)
    assert "/tmp/dir (1)/masking_key.json" not in sanitized
    assert sanitized == (
        "새 가리기 비밀 키를 만들었습니다. `autoetl key export <파일>`로 백업해 두세요."
    )
