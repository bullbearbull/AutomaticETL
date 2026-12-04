"""소켓 없는 웹 UI API 실행기(`autoetl.ui.inprocess`) 테스트.

브라우저 안 체험판은 이 실행기로 `/api/*` 요청을 처리하므로, 로컬 서버와 같은 처리기·검사를
그대로 거치는지와 실행기 바깥으로 새는 것이 없는지를 확인한다.
"""

from __future__ import annotations

import base64
import io
import json
import sqlite3
import zipfile
from collections.abc import Iterator
from pathlib import Path

import pytest

from autoetl.ui.inprocess import InProcessResponse, InProcessUiApp


def _mini_docx_bytes(text: str = "체험판 실행기 문장입니다.") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            "word/document.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f"<w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body>"
            "</w:document>",
        )
    return buf.getvalue()


def _json_body(payload: object) -> bytes:
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


@pytest.fixture
def app() -> Iterator[InProcessUiApp]:
    with InProcessUiApp() as runner:
        yield runner


def test_get_doctor_runs_real_handler(app: InProcessUiApp) -> None:
    """GET `/api/doctor`가 로컬 서버 처리기의 JSON과 보안 헤더를 그대로 돌려준다."""
    res = app.handle("GET", "/api/doctor")
    assert res.status == 200
    assert res.content_type == "application/json; charset=utf-8"
    headers = dict(res.headers)
    assert headers["Cache-Control"] == "no-store"
    assert headers["X-Content-Type-Options"] == "nosniff"
    data = json.loads(res.body)
    assert ".docx" in data["supported_extensions"]


def test_method_is_case_insensitive(app: InProcessUiApp) -> None:
    assert app.handle("get", "/api/doctor").status == 200


def test_parse_docx_then_download_bundle(app: InProcessUiApp) -> None:
    """문서 추출 → 결과 묶음 내려받기가 실행기 안에서 끝난다."""
    body = _json_body(
        {"filename": "안내문.docx", "content_base64": _b64(_mini_docx_bytes()), "options": {}}
    )
    res = app.handle("POST", "/api/parse", body)
    assert res.status == 200, res.body
    parsed = json.loads(res.body)
    assert "체험판 실행기 문장입니다." in parsed["markdown"]

    dl = app.handle("GET", f"/api/download/{parsed['bundle_id']}")
    assert dl.status == 200
    assert dl.content_type == "application/zip"
    with zipfile.ZipFile(io.BytesIO(dl.body)) as zf:
        assert zf.namelist()


def test_tables_analyze_load_sqlite_and_download(app: InProcessUiApp, tmp_path: Path) -> None:
    """CSV 표 분석 → SQLite 적재 → DB 파일 내려받기가 실행기 안에서 끝난다."""
    customers = "customer_id,customer_name\n1,김철수\n2,이영희\n".encode()
    orders = b"order_id,customer_id,amount\n10,1,5000\n11,2,7000\n12,1,3000\n"
    files = [
        {"filename": "customers.csv", "content_base64": _b64(customers)},
        {"filename": "orders.csv", "content_base64": _b64(orders)},
    ]
    res = app.handle("POST", "/api/analyze-tables", _json_body({"files": files}))
    assert res.status == 200, res.body
    session_id = json.loads(res.body)["session_id"]

    res = app.handle(
        "POST", "/api/etl/load-db", _json_body({"session_id": session_id, "db_engine": "sqlite"})
    )
    assert res.status == 200, res.body
    loaded = json.loads(res.body)
    assert loaded["load_result"]["total_rows_loaded"] == 5

    dl = app.handle("GET", f"/api/download/{loaded['download_token']}")
    assert dl.status == 200
    db_path = tmp_path / "demo.sqlite"
    db_path.write_bytes(dl.body)
    con = sqlite3.connect(str(db_path))
    try:
        row = con.execute("SELECT COUNT(*) FROM orders").fetchone()
    finally:
        con.close()
    assert row == (3,)


def test_real_handler_checks_still_apply(app: InProcessUiApp) -> None:
    """Content-Type·경로 검사는 로컬 서버 처리기가 그대로 한다."""
    res = app.handle("POST", "/api/parse", b"{}", content_type="text/plain")
    assert res.status == 415

    res = app.handle("POST", "/api/no-such-api", b"{}")
    assert res.status == 404
    assert json.loads(res.body)["error"] == "알 수 없는 API 경로다."

    res = app.handle("GET", "/api/no-such-api")
    assert res.status == 404


@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/next/",
        "/next/app.js",
        "api/doctor",
        "/api/doc tor",
        "/api/doctor\r\nX-Injected: 1",
        "/api/문서",
    ],
)
def test_rejects_paths_outside_api(app: InProcessUiApp, path: str) -> None:
    """화면 파일 경로와 요청 줄을 깨뜨릴 수 있는 경로는 처리기에 넘기지 않는다."""
    res = app.handle("GET", path)
    assert res.status == 404
    assert res.content_type == "application/json; charset=utf-8"


@pytest.mark.parametrize("method", ["PUT", "DELETE", "OPTIONS", "HEAD"])
def test_rejects_other_methods(app: InProcessUiApp, method: str) -> None:
    assert app.handle(method, "/api/doctor").status == 405


def test_rejects_content_type_with_control_characters(app: InProcessUiApp) -> None:
    """Content-Type 값에 줄바꿈을 넣어 헤더를 끼워 넣지 못한다."""
    res = app.handle(
        "POST", "/api/parse", b"{}", content_type="application/json\r\nX-AutoETL-Token: x"
    )
    assert res.status == 400


def test_runners_do_not_share_results() -> None:
    """실행기마다 저장소가 따로라서 다른 실행기의 결과 묶음을 내려받지 못한다."""
    body = _json_body({"filename": "a.docx", "content_base64": _b64(_mini_docx_bytes())})
    with InProcessUiApp() as first, InProcessUiApp() as second:
        res = first.handle("POST", "/api/parse", body)
        bundle_id = json.loads(res.body)["bundle_id"]
        assert first.handle("GET", f"/api/download/{bundle_id}").status == 200
        assert second.handle("GET", f"/api/download/{bundle_id}").status == 404


def test_close_removes_temp_dirs_and_refuses_requests() -> None:
    """닫으면 임시 폴더를 지우고, 그 뒤 요청은 503으로 답한다. 두 번 닫아도 된다."""
    runner = InProcessUiApp()
    body = _json_body({"filename": "a.docx", "content_base64": _b64(_mini_docx_bytes())})
    assert runner.handle("POST", "/api/parse", body).status == 200
    store_dirs = [
        runner._server.bundle_store._dir,
        runner._server.docindex_store._dir,
        runner._server.etl_session_store._dir,
    ]
    assert all(Path(d).exists() for d in store_dirs)

    runner.close()
    runner.close()

    assert not any(Path(d).exists() for d in store_dirs)
    assert runner.handle("GET", "/api/doctor").status == 503


def test_response_content_type_defaults_to_empty() -> None:
    res = InProcessResponse(status=204, headers=(("X-Test", "1"),), body=b"")
    assert res.content_type == ""
