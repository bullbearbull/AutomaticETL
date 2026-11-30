"""로컬 웹 UI 서버의 파일 이력 조회·추가·선택·고정·정책·삭제 API 테스트."""

from __future__ import annotations

import base64
import http.client
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from autoetl.parser.ui import create_ui_server
from autoetl.ui.server import LocalParserUiServer

_CSV_V1 = b"a,b\n1,2\n"
_CSV_V2 = b"a,b\n3,4\n"


@pytest.fixture
def isolated_ui_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[LocalParserUiServer, Path, Path]]:
    history_dir = tmp_path / "history"
    key_path = tmp_path / "isolated_masking_key.json"
    monkeypatch.setenv("AUTOETL_HISTORY_DIR", str(history_dir))
    monkeypatch.setenv("AUTOETL_MASKING_KEY_FILE", str(key_path))
    with create_ui_server(host="127.0.0.1", port=0) as srv:
        yield srv, history_dir, key_path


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


def _post_json(port: int, path: str, payload: dict[str, Any]) -> tuple[int, dict[str, Any], bytes]:
    status, _, raw = _request(
        port,
        "POST",
        path,
        headers={"Content-Type": "application/json"},
        body=json.dumps(payload).encode("utf-8"),
    )
    return status, json.loads(raw.decode("utf-8")), raw


def _get_json(port: int, path: str) -> tuple[int, dict[str, Any], bytes]:
    status, _, raw = _request(port, "GET", path)
    return status, json.loads(raw.decode("utf-8")), raw


def _add(port: int, name: str, data: bytes) -> dict[str, Any]:
    status, payload, _ = _post_json(
        port,
        "/api/history/add",
        {"filename": name, "content_base64": base64.b64encode(data).decode("ascii")},
    )
    assert status == 200, payload
    version: dict[str, Any] = payload["version"]
    return version


def _stored_files(history_dir: Path) -> list[Path]:
    files = history_dir / "files"
    if not files.is_dir():
        return []
    return sorted(path for path in files.iterdir() if path.is_file())


def test_add_list_get_latest_and_by_insert_date(
    isolated_ui_server: tuple[LocalParserUiServer, Path, Path],
) -> None:
    """같은 이름을 두 번 추가하면 두 버전이 남고, 기본 조회는 최신, 시각 지정은 그 버전을 고른다."""
    srv, history_dir, _ = isolated_ui_server
    port = srv.port

    first = _add(port, "report.csv", _CSV_V1)
    second = _add(port, "report.csv", _CSV_V2)
    assert first["version_id"] != second["version_id"]
    assert first["insert_date_ms"] < second["insert_date_ms"]

    st, listing, raw_list = _get_json(port, "/api/history")
    assert st == 200
    assert listing["policy"] == "latest"
    assert [group["name"] for group in listing["names"]] == ["report.csv"]
    versions = listing["names"][0]["versions"]
    assert [v["version_id"] for v in versions] == [second["version_id"], first["version_id"]]
    assert listing["names"][0]["pinned"] is None
    # 보관 경로 전체(폴더)는 어떤 응답에도 노출하지 않는다.
    assert str(history_dir) not in raw_list.decode("utf-8")
    stored_names = {v["stored_file"] for v in versions}
    assert all("/" not in name and "\\" not in name for name in stored_names)

    st, latest, _ = _post_json(port, "/api/history/get", {"name": "report.csv"})
    assert st == 200
    assert latest["version"]["version_id"] == second["version_id"]
    assert base64.b64decode(latest["content_base64"]) == _CSV_V2

    st, earlier, _ = _post_json(
        port,
        "/api/history/get",
        {"name": "report.csv", "insert_date_ms": first["insert_date_ms"]},
    )
    assert st == 200
    assert earlier["version"]["version_id"] == first["version_id"]
    assert base64.b64decode(earlier["content_base64"]) == _CSV_V1

    assert len(_stored_files(history_dir)) == 2

    st, _missing, _ = _post_json(
        port,
        "/api/history/get",
        {"name": "report.csv", "insert_date_ms": first["insert_date_ms"] + 1},
    )
    assert st == 404
    st, _unknown, _ = _post_json(port, "/api/history/get", {"name": "missing.csv"})
    assert st == 404


def test_pin_policy_delete_and_usage(
    isolated_ui_server: tuple[LocalParserUiServer, Path, Path],
) -> None:
    """고정과 정책이 기본 조회에 반영되고, 삭제·전체 삭제가 보관 파일과 사용량에 반영된다."""
    srv, history_dir, _ = isolated_ui_server
    port = srv.port

    first = _add(port, "표.csv", _CSV_V1)
    second = _add(port, "표.csv", _CSV_V2)

    st, pinned_payload, _ = _post_json(
        port, "/api/history/pin", {"name": "표.csv", "version_id": first["version_id"]}
    )
    assert st == 200
    assert pinned_payload["pinned"] == first["version_id"]
    st, latest, _ = _post_json(port, "/api/history/get", {"name": "표.csv"})
    assert st == 200 and latest["version"]["version_id"] == first["version_id"]

    st, _, raw_list = _get_json(port, "/api/history")
    assert st == 200
    assert json.loads(raw_list.decode("utf-8"))["names"][0]["pinned"] == first["version_id"]

    st, policy_payload, _ = _post_json(port, "/api/history/policy", {"policy": "oldest"})
    assert st == 200
    assert policy_payload["policy"] == "oldest"
    st, oldest_listing, _ = _get_json(port, "/api/history")
    assert oldest_listing["policy"] == "oldest"

    # 고정을 풀면 정책(oldest)에 따라 가장 오래된 버전을 고른다.
    st, _, _ = _post_json(port, "/api/history/pin", {"name": "표.csv", "version_id": None})
    assert st == 200
    st, picked, _ = _post_json(port, "/api/history/get", {"name": "표.csv"})
    assert st == 200 and picked["version"]["version_id"] == first["version_id"]

    st, usage, raw_usage = _get_json(port, "/api/history/usage")
    assert st == 200
    assert usage["path"] == str(history_dir)
    assert usage["file_count"] == 2
    assert usage["total_bytes"] == len(_CSV_V1) + len(_CSV_V2)
    assert raw_usage.decode("utf-8").count(str(history_dir)) == 1

    st, deleted, _ = _post_json(port, "/api/history/delete", {"version_id": second["version_id"]})
    assert st == 200 and deleted == {"deleted": True}
    st, again, _ = _post_json(port, "/api/history/delete", {"version_id": second["version_id"]})
    assert st == 200 and again == {"deleted": False}
    st, usage, _ = _get_json(port, "/api/history/usage")
    assert usage["file_count"] == 1

    st, emptied, _ = _post_json(port, "/api/history/delete-all", {})
    assert st == 200 and emptied == {}
    st, listing, _ = _get_json(port, "/api/history")
    assert listing == {"names": [], "policy": "oldest"}
    assert _stored_files(history_dir) == []
    st, usage, _ = _get_json(port, "/api/history/usage")
    assert usage["file_count"] == 0 and usage["total_bytes"] == 0


def test_history_persists_across_server_restart(
    isolated_ui_server: tuple[LocalParserUiServer, Path, Path],
) -> None:
    """같은 폴더로 서버를 다시 띄워도 버전·정책·고정 설정이 남는다."""
    srv, history_dir, key_path = isolated_ui_server
    first = _add(srv.port, "data.csv", _CSV_V1)
    second = _add(srv.port, "data.csv", _CSV_V2)
    st, _, _ = _post_json(
        srv.port, "/api/history/pin", {"name": "data.csv", "version_id": first["version_id"]}
    )
    assert st == 200
    st, _, _ = _post_json(srv.port, "/api/history/policy", {"policy": "oldest"})
    assert st == 200
    srv.close()

    with create_ui_server(host="127.0.0.1", port=0) as restarted:
        st, listing, _ = _get_json(restarted.port, "/api/history")
        assert st == 200
        assert listing["policy"] == "oldest"
        group = listing["names"][0]
        assert [v["version_id"] for v in group["versions"]] == [
            second["version_id"],
            first["version_id"],
        ]
        assert group["pinned"] == first["version_id"]
        st, found, _ = _post_json(restarted.port, "/api/history/get", {"name": "data.csv"})
        assert st == 200
        assert found["version"]["version_id"] == first["version_id"]
        assert base64.b64decode(found["content_base64"]) == _CSV_V1
    assert key_path.parent == history_dir.parent


def test_starting_server_does_not_create_history_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """서버를 띄우기만 해서는 사용자 이력 폴더를 만들지 않고, 첫 요청에서 만든다."""
    history_dir = tmp_path / "lazy_history"
    key_path = tmp_path / "isolated_masking_key.json"
    monkeypatch.setenv("AUTOETL_HISTORY_DIR", str(history_dir))
    monkeypatch.setenv("AUTOETL_MASKING_KEY_FILE", str(key_path))

    with create_ui_server(host="127.0.0.1", port=0) as srv:
        assert not history_dir.exists()
        st, _, _ = _request(srv.port, "GET", "/")
        assert st == 200
        assert not history_dir.exists()

        st, listing, _ = _get_json(srv.port, "/api/history")
        assert st == 200
        assert listing == {"names": [], "policy": "latest"}
    assert history_dir.is_dir()


def test_history_api_rejects_invalid_values(
    isolated_ui_server: tuple[LocalParserUiServer, Path, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """잘못된 Base64·과대 업로드·빈 이름·부울 시각·잘못된 정책/버전은 400으로 거절한다."""
    from autoetl.ui import server as ui_server

    srv, history_dir, _ = isolated_ui_server
    port = srv.port
    tiny_limit = 4
    _real_limit = ui_server._MAX_UPLOAD_BYTES

    st, payload, _ = _post_json(
        port, "/api/history/add", {"filename": "bad.csv", "content_base64": "!!!not-base64"}
    )
    assert st == 400
    assert "Base64" in payload["error"]

    # 실제 50MB 상한은 만들지 않고, 같은 코드 경로를 작은 상한으로 확인한다.
    monkeypatch.setattr(ui_server, "_MAX_UPLOAD_BYTES", tiny_limit)
    st, payload, _ = _post_json(
        port,
        "/api/history/add",
        {"filename": "big.csv", "content_base64": base64.b64encode(b"12345").decode("ascii")},
    )
    assert st == 400
    assert "상한" in payload["error"]
    monkeypatch.setattr(ui_server, "_MAX_UPLOAD_BYTES", _real_limit)

    version = _add(port, "ok.csv", _CSV_V1)
    assert len(_stored_files(history_dir)) == 1

    for bad_body in (
        {"filename": "", "content_base64": base64.b64encode(b"x").decode("ascii")},
        {"content_base64": base64.b64encode(b"x").decode("ascii")},
    ):
        st, payload, _ = _post_json(port, "/api/history/add", bad_body)
        assert st == 400, payload

    st, payload, _ = _post_json(port, "/api/history/get", {"name": ""})
    assert st == 400
    for bad_ms in (True, False, "1700000000000", 1.5):
        st, payload, _ = _post_json(
            port, "/api/history/get", {"name": "ok.csv", "insert_date_ms": bad_ms}
        )
        assert st == 400, bad_ms

    st, payload, _ = _post_json(port, "/api/history/policy", {"policy": "newest"})
    assert st == 400
    st, payload, _ = _post_json(port, "/api/history/pin", {"name": "ok.csv", "version_id": "nope"})
    assert st == 400
    assert str(history_dir) not in payload["error"]
    st, payload, _ = _post_json(port, "/api/history/pin", {"name": "ok.csv", "version_id": 123})
    assert st == 400
    st, payload, _ = _post_json(port, "/api/history/delete", {"version_id": ""})
    assert st == 400
    assert version["version_id"] in json.dumps(_get_json(port, "/api/history")[1])


def test_history_get_reports_corrupt_index_without_exposing_path(
    isolated_ui_server: tuple[LocalParserUiServer, Path, Path],
) -> None:
    """손상된 색인은 서버 기동 시 격리되어 경로·원문 없이 404로 응답하고, 이어서 정상 동작한다."""
    srv, history_dir, _ = isolated_ui_server
    (history_dir / "files").mkdir(parents=True)
    (history_dir / "index.json").write_bytes(b"\xff\xfe-not-json")

    st, _payload, raw = _post_json(srv.port, "/api/history/get", {"name": "x.csv"})
    assert st == 404
    text = raw.decode("utf-8")
    assert str(history_dir) not in text
    assert "not-json" not in text
    assert "Traceback" not in text
    assert len(list(history_dir.glob("index.json.broken-*"))) == 1

    version = _add(srv.port, "x.csv", _CSV_V1)
    st, found, _ = _post_json(srv.port, "/api/history/get", {"name": "x.csv"})
    assert st == 200
    assert found["version"]["version_id"] == version["version_id"]


def test_history_api_enforces_host_and_origin(
    isolated_ui_server: tuple[LocalParserUiServer, Path, Path],
) -> None:
    """다른 Host 헤더나 다른 Origin에서 온 파일 이력 요청은 403으로 거절한다."""
    srv, _, _ = isolated_ui_server
    port = srv.port

    st, _, _ = _request(port, "GET", "/api/history", host=f"evil.example:{port}")
    assert st == 403
    st, _, _ = _request(port, "GET", "/api/history/usage", host=f"evil.example:{port}")
    assert st == 403

    for path in ("/api/history/add", "/api/history/get", "/api/history/pin"):
        st, _, _ = _request(
            port,
            "POST",
            path,
            host=f"evil.example:{port}",
            headers={"Content-Type": "application/json"},
            body=b"{}",
        )
        assert st == 403, path

    st, _, _ = _request(
        port,
        "POST",
        "/api/history/delete-all",
        headers={"Content-Type": "application/json", "Origin": "http://evil.example"},
        body=b"{}",
    )
    assert st == 403


def test_history_api_blocked_when_allow_non_loopback_enabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """원격 접속 허용 모드에서는 파일 이력 API 전체를 403으로 막고 원본을 돌려주지 않는다."""
    history_dir = tmp_path / "history"
    key_path = tmp_path / "isolated_masking_key.json"
    monkeypatch.setenv("AUTOETL_HISTORY_DIR", str(history_dir))
    monkeypatch.setenv("AUTOETL_MASKING_KEY_FILE", str(key_path))
    marker = base64.b64encode(b"secret-original-bytes").decode("ascii")
    history_dir.mkdir()
    (history_dir / "files").mkdir()
    (history_dir / "index.json").write_text(
        json.dumps(
            {
                "version": 1,
                "names": {
                    "secret.csv": [
                        {
                            "version_id": "v1",
                            "name": "secret.csv",
                            "insert_date_ms": 1,
                            "size": len(b"secret-original-bytes"),
                            "sha256": "0" * 64,
                            "stored_file": "v1.csv",
                        }
                    ]
                },
                "settings": {"policy": "latest", "pinned": {}},
            }
        ),
        encoding="utf-8",
    )
    (history_dir / "files" / "v1.csv").write_bytes(b"secret-original-bytes")

    with create_ui_server(host="127.0.0.1", port=0, allow_non_loopback=True) as srv:
        st, _, raw = _request(srv.port, "GET", "/api/history")
        assert st == 403
        assert "원격 접속" in json.loads(raw.decode("utf-8"))["error"]
        st, _, raw = _request(srv.port, "GET", "/api/history/usage")
        assert st == 403
        assert str(history_dir) not in raw.decode("utf-8")

        for path, body in (
            ("/api/history/add", {"filename": "x.csv", "content_base64": marker}),
            ("/api/history/get", {"name": "secret.csv"}),
            ("/api/history/pin", {"name": "secret.csv", "version_id": "v1"}),
            ("/api/history/policy", {"policy": "oldest"}),
            ("/api/history/delete", {"version_id": "v1"}),
            ("/api/history/delete-all", {}),
        ):
            st, payload, raw = _post_json(srv.port, path, body)
            assert st == 403, path
            assert "원격 접속" in payload["error"]
            assert marker not in raw.decode("utf-8")
            assert str(history_dir) not in raw.decode("utf-8")

    # 차단된 요청은 삭제·정책 변경 같은 부수 효과도 남기지 않는다.
    assert (history_dir / "files" / "v1.csv").is_file()
    index_doc = json.loads((history_dir / "index.json").read_text(encoding="utf-8"))
    assert index_doc["settings"]["policy"] == "latest"
    assert "secret.csv" in index_doc["names"]


def test_history_api_reports_unusable_files_folder_as_conflict(
    isolated_ui_server: tuple[LocalParserUiServer, Path, Path],
) -> None:
    """`files` 폴더가 실제 폴더가 아니면(심볼릭 링크) 500 대신 409로 안내한다."""
    srv, history_dir, _ = isolated_ui_server
    version = _add(srv.port, "linked.csv", _CSV_V1)

    # 실제 폴더를 밖으로 옮기고 그 자리에 심볼릭 링크를 둔다.
    outside = history_dir.parent / "outside_files"
    (history_dir / "files").rename(outside)
    (history_dir / "files").symlink_to(outside, target_is_directory=True)

    assert outside.is_dir()
    marker = base64.b64encode(_CSV_V2).decode("ascii")
    # 원본을 읽거나 쓰는 엔드포인트는 저장소의 OSError를 409로 옮긴다.
    for method, path, body in (
        ("GET", "/api/history/usage", None),
        ("POST", "/api/history/add", {"filename": "linked.csv", "content_base64": marker}),
        ("POST", "/api/history/get", {"name": "linked.csv"}),
        ("POST", "/api/history/delete", {"version_id": version["version_id"]}),
        ("POST", "/api/history/delete-all", {}),
    ):
        status, _, raw = _request(
            srv.port,
            method,
            path,
            headers={"Content-Type": "application/json"} if body is not None else None,
            body=json.dumps(body).encode("utf-8") if body is not None else None,
        )
        assert status == 409, (path, status, raw)
        payload = json.loads(raw.decode("utf-8"))
        assert "실제 폴더" in payload["error"], path
        assert str(history_dir) not in raw.decode("utf-8")
        assert "Traceback" not in raw.decode("utf-8")

    # 거절된 요청은 링크 너머의 원본·색인을 건드리지 않는다.
    assert sorted(p.name for p in outside.iterdir()) == [version["stored_file"]]
    index_doc = json.loads((history_dir / "index.json").read_text(encoding="utf-8"))
    assert "linked.csv" in index_doc["names"]

    # `files`가 보통 파일이어도 같은 409로 안내한다.
    (history_dir / "files").unlink()
    (history_dir / "files").write_bytes(b"")
    st, payload, raw = _post_json(srv.port, "/api/history/get", {"name": "linked.csv"})
    assert st == 409
    assert "실제 폴더" in payload["error"]
    assert str(history_dir) not in raw.decode("utf-8")
