"""로컬 웹 UI 서버의 비밀 키 상태 조회 및 백업 내보내기 API 테스트."""

from __future__ import annotations

import base64
import http.client
import io
import json
import zipfile
from collections.abc import Iterator
from pathlib import Path

import pytest

from autoetl.parser.ui import create_ui_server
from autoetl.security.masking_key import get_or_create_masking_key
from autoetl.ui.server import LocalParserUiServer


def _minimal_docx_bytes(text: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.'
            'openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/word/document.xml" ContentType="application/vnd.'
            'openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            "</Types>",
        )
        zf.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/'
            '2006/relationships/officeDocument" Target="word/document.xml"/>'
            "</Relationships>",
        )
        zf.writestr(
            "word/document.xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f"<w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>",
        )
    return buf.getvalue()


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

    st0, _, raw0 = _request(
        port,
        "POST",
        "/api/etl/load-db",
        headers={"Content-Type": "application/json"},
        body=json.dumps(
            {
                "session_id": session_id,
                "db_engine": "sqlite",
                "options": {"purpose": "oltp", "decompose_strings": False},
                "overrides": {
                    "columns": [
                        {
                            "table": "customers",
                            "source_column": "customer_name",
                            "masking": "none",
                        }
                    ]
                },
                "notes": "",
            }
        ).encode("utf-8"),
    )
    assert st0 == 200
    payload0 = json.loads(raw0.decode("utf-8"))
    assert payload0["masking_key_created"] is False
    assert payload0["masking_key_available"] is False
    assert "db_target" not in payload0["load_result"]
    assert "db_target" not in payload0["catalog"]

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
    assert "db_target" not in payload1["load_result"]
    assert "db_target" not in payload1["catalog"]
    assert "autoetl_ui_dbload_" not in raw1.decode("utf-8")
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
    """`allow_non_loopback=True` 서버에서는 비밀 키 상태 조회·내보내기 요청을 403으로 차단한다."""
    key_path = tmp_path / "isolated_masking_key.json"
    monkeypatch.setenv("AUTOETL_MASKING_KEY_FILE", str(key_path))
    created_key, _ = get_or_create_masking_key(key_path)

    with create_ui_server(host="127.0.0.1", port=0, allow_non_loopback=True) as srv:
        st_status, _, raw_status = _request(srv.port, "GET", "/api/etl/masking-key/status")
        assert st_status == 403
        assert "원격 접속" in json.loads(raw_status.decode("utf-8"))["error"]
        assert created_key.key.hex() not in raw_status.decode("utf-8")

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


def test_corrupt_masking_key_file_returns_422_without_exposing_contents(
    isolated_ui_server: tuple[LocalParserUiServer, Path],
) -> None:
    """손상된 비밀 키 파일은 상태·내보내기 모두 422로 반환하며 파일 내용을 노출하지 않는다."""
    srv, key_path = isolated_ui_server
    key_path.write_text('{"key": "not-valid-secret-marker"}', encoding="utf-8")

    st_status, _, raw_status = _request(srv.port, "GET", "/api/etl/masking-key/status")
    assert st_status == 422
    assert "not-valid-secret-marker" not in raw_status.decode("utf-8")

    st_exp, _, raw_exp = _request(
        srv.port,
        "POST",
        "/api/etl/masking-key/export",
        headers={"Content-Type": "application/json"},
        body=b"{}",
    )
    assert st_exp == 422
    assert "not-valid-secret-marker" not in raw_exp.decode("utf-8")


def test_docindex_query_returns_structured_reranker_error_codes(
    tmp_path: Path,
) -> None:
    """`/api/docindex/query`는 ONNX 경로 미입력과 파일 오류에 구분된 `error_code`를 반환한다."""
    docx_b64 = base64.b64encode(_minimal_docx_bytes("제1조 보관 기간 안내")).decode("ascii")
    with create_ui_server(host="127.0.0.1", port=0) as srv:
        st_b, _, raw_b = _request(
            srv.port,
            "POST",
            "/api/docindex/build",
            headers={"Content-Type": "application/json"},
            body=json.dumps(
                {"files": [{"filename": "guide.docx", "content_base64": docx_b64}]}
            ).encode("utf-8"),
        )
        assert st_b == 200
        index_id = json.loads(raw_b.decode("utf-8"))["index_id"]

        st_missing, _, raw_missing = _request(
            srv.port,
            "POST",
            "/api/docindex/query",
            headers={"Content-Type": "application/json"},
            body=json.dumps(
                {
                    "index_id": index_id,
                    "query": "보관",
                    "top_k": 5,
                    "reranker": "onnx",
                    "reranker_model": "",
                }
            ).encode("utf-8"),
        )
        assert st_missing == 422
        assert json.loads(raw_missing.decode("utf-8"))["error_code"] == "missing_reranker_model"

        missing_onnx = tmp_path / "missing_reranker.onnx"
        st_bad, _, raw_bad = _request(
            srv.port,
            "POST",
            "/api/docindex/query",
            headers={"Content-Type": "application/json"},
            body=json.dumps(
                {
                    "index_id": index_id,
                    "query": "보관",
                    "top_k": 5,
                    "reranker": "onnx",
                    "reranker_model": str(missing_onnx),
                }
            ).encode("utf-8"),
        )
        assert st_bad == 422
        assert json.loads(raw_bad.decode("utf-8"))["error_code"] == "reranker_error"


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


def test_next_spa_tab_subpaths_redirect_to_hash(
    isolated_ui_server: tuple[LocalParserUiServer, Path],
) -> None:
    """`/next/<tab>` 하위 경로는 해시 탭으로 리다이렉트하고 없는 에셋은 404를 유지한다."""
    srv, _ = isolated_ui_server
    for slug in ("extract", "database", "search", "settings"):
        st, headers, _ = _request(srv.port, "GET", f"/next/{slug}")
        assert st == 307
        assert headers.get("location") == f"/next/#{slug}"

    st_missing, _, _ = _request(srv.port, "GET", "/next/assets/missing.js")
    assert st_missing == 404


def test_load_db_hides_masking_key_flags_in_remote_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`allow_non_loopback=True`일 때는 `/api/etl/load-db`도 로컬 키 존재/생성 여부를 숨긴다."""
    key_path = tmp_path / "isolated_masking_key.json"
    monkeypatch.setenv("AUTOETL_MASKING_KEY_FILE", str(key_path))
    get_or_create_masking_key(key_path)

    csv_b64 = base64.b64encode("customer_id,customer_name\n1,김민수\n".encode()).decode("ascii")
    with create_ui_server(host="127.0.0.1", port=0, allow_non_loopback=True) as srv:
        st_a, _, raw_a = _request(
            srv.port,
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
        assert st_a == 200
        session_id = json.loads(raw_a.decode("utf-8"))["session_id"]

        st_l, _, raw_l = _request(
            srv.port,
            "POST",
            "/api/etl/load-db",
            headers={"Content-Type": "application/json"},
            body=json.dumps(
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
            ).encode("utf-8"),
        )
        assert st_l == 200
        payload = json.loads(raw_l.decode("utf-8"))
        assert payload["masking_key_created"] is False
        assert payload["masking_key_available"] is False


def test_load_db_masking_key_created_requires_both_file_transition_and_warning(
    isolated_ui_server: tuple[LocalParserUiServer, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """동시 키 생성(경고 없음)과 기존 키 존재(경고 있음) 모두 `masking_key_created=False`다."""
    from typing import Any

    import autoetl.core.db_loader as db_loader
    import autoetl.ui.server as ui_server

    srv, _ = isolated_ui_server
    csv_b64 = base64.b64encode("customer_id,customer_name\n1,김민수\n".encode()).decode("ascii")
    st_a, _, raw_a = _request(
        srv.port,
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
    assert st_a == 200
    session_id = json.loads(raw_a.decode("utf-8"))["session_id"]

    orig_load = db_loader.load_tables

    # 1) 동시 요청이 키를 만들어 파일은 생겼지만 현재 요청 경고에는 생성 문구가 없는 경우 -> False
    states_1 = iter([False, True])
    monkeypatch.setattr(
        ui_server._ParserUiRequestHandler, "_has_local_masking_key", lambda self: next(states_1)
    )

    def _load_no_warning(*args: Any, **kwargs: Any) -> Any:
        bundle, res = orig_load(*args, **kwargs)
        res.warnings = [w for w in res.warnings if "비밀 키를 만들었습니다" not in w]
        return bundle, res

    monkeypatch.setattr(db_loader, "load_tables", _load_no_warning)
    req_body = json.dumps(
        {
            "session_id": session_id,
            "db_engine": "sqlite",
            "options": {"purpose": "oltp", "decompose_strings": False},
            "overrides": {"columns": []},
            "notes": "",
        }
    ).encode("utf-8")
    st_1, _, raw_1 = _request(
        srv.port,
        "POST",
        "/api/etl/load-db",
        headers={"Content-Type": "application/json"},
        body=req_body,
    )
    assert st_1 == 200
    assert json.loads(raw_1.decode("utf-8"))["masking_key_created"] is False

    # 2) 경고는 있지만 요청 시작 시 이미 키 파일이 존재했던 경우 -> False
    monkeypatch.setattr(
        ui_server._ParserUiRequestHandler, "_has_local_masking_key", lambda self: True
    )

    def _load_with_warning(*args: Any, **kwargs: Any) -> Any:
        bundle, res = orig_load(*args, **kwargs)
        res.warnings = ["새 가리기 비밀 키를 만들었습니다."]
        return bundle, res

    monkeypatch.setattr(db_loader, "load_tables", _load_with_warning)
    st_2, _, raw_2 = _request(
        srv.port,
        "POST",
        "/api/etl/load-db",
        headers={"Content-Type": "application/json"},
        body=req_body,
    )
    assert st_2 == 200
    assert json.loads(raw_2.decode("utf-8"))["masking_key_created"] is False

    # 3) 요청 전에는 키가 없고 뒤에는 있으며 생성 경고도 있으면 -> True
    states_3 = iter([False, True])
    monkeypatch.setattr(
        ui_server._ParserUiRequestHandler, "_has_local_masking_key", lambda self: next(states_3)
    )
    st_3, _, raw_3 = _request(
        srv.port,
        "POST",
        "/api/etl/load-db",
        headers={"Content-Type": "application/json"},
        body=req_body,
    )
    assert st_3 == 200
    payload_3 = json.loads(raw_3.decode("utf-8"))
    assert payload_3["masking_key_created"] is True
    assert payload_3["masking_key_available"] is True
