"""Exercise provision document APIs on the running loopback HTTP server."""

from __future__ import annotations

import base64
import http.client
import io
import json
import sqlite3
import zipfile
from collections.abc import Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Event
from typing import Any
from xml.sax.saxutils import escape

import pytest

from autoetl.docindex import DocumentIndex
from autoetl.docindex.contracts import IndexedProvision, IndexedProvisionReference
from autoetl.parser.pipeline import parse_document
from autoetl.parser.ui import create_ui_server
from autoetl.ui import server as ui_server
from autoetl.ui.server import _MAX_REQUEST_BYTES, LocalParserUiServer

_BUILD = "/api/docindex/build"
_PROVISIONS = "/api/docindex/provisions"
_DATES = "/api/docindex/provision-dates"
# Only catches a hang. Shared CI machines can stall for tens of seconds.
_WAIT_SECONDS = 60
_START = "2041-02-03"
_END = "2042-11-30"
_RULES = (
    "달종이 놀이 내규",
    "제1장 준비",
    "제1조(첫 준비) 종이를 반으로 접는다.",
    "① 제2조에 따라 파란 상자를 고른다.",
    "제2조(상자) 모형을 파란 상자에 놓는다.",
    "제3조(정리) 남은 달종이는 서랍에 둔다.",
    "부칙",
    "이 규정은 2041년 2월 3일부터 시행한다.",
    "이 규정은 2042년 11월 30일까지 효력을 가진다.",
)


@pytest.fixture
def server() -> Iterator[LocalParserUiServer]:
    with create_ui_server(host="127.0.0.1", port=0) as srv:
        yield srv


def _docx_file(lines: Sequence[str] = _RULES) -> dict[str, str]:
    document = (
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>"
        + "".join(f"<w:p><w:r><w:t>{escape(line)}</w:t></w:r></w:p>" for line in lines)
        + "</w:body></w:document>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("word/document.xml", document)
    return {
        "filename": "moon-paper-rules.docx",
        "content_base64": base64.b64encode(buffer.getvalue()).decode("ascii"),
    }


def _post(
    server: LocalParserUiServer,
    path: str,
    payload: Mapping[str, object],
    *,
    expected: int = 200,
    authenticated: bool = True,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    request_headers = {"Content-Type": "application/json"}
    if authenticated:
        request_headers["X-AutoETL-Token"] = server.access_token
    request_headers.update(headers or {})
    connection = http.client.HTTPConnection(server.host, server.port, timeout=_WAIT_SECONDS)
    try:
        connection.request("POST", path, json.dumps(dict(payload)).encode(), request_headers)
        response = connection.getresponse()
        body = response.read().decode("utf-8")
        assert response.status == expected, body
        assert response.getheader("Content-Type", "").startswith("application/json")
    finally:
        connection.close()
    result: dict[str, Any] = json.loads(body)
    if expected != 200:
        assert isinstance(result["error"], str)
        assert server.access_token not in body
        assert "autoetl_ui_docbuild_" not in body
    return result


def _download(server: LocalParserUiServer, token: str) -> bytes:
    connection = http.client.HTTPConnection(server.host, server.port, timeout=_WAIT_SECONDS)
    try:
        connection.request(
            "GET", f"/api/download/{token}", headers={"X-AutoETL-Token": server.access_token}
        )
        response = connection.getresponse()
        content = response.read()
        assert response.status == 200
        return content
    finally:
        connection.close()


def _download_dates(
    server: LocalParserUiServer, token: str, provision_id: str, tmp_path: Path
) -> tuple[str, str, str, str]:
    content = _download(server, token)
    downloaded = tmp_path / f"{token}.sqlite"
    downloaded.write_bytes(content)
    with closing(sqlite3.connect(downloaded)) as db:
        row = db.execute(
            "SELECT effective_start_date, start_source, effective_end_date, end_source "
            "FROM provisions WHERE provision_id = ?",
            (provision_id,),
        ).fetchone()
    assert row is not None
    return row[0], row[1], row[2], row[3]


def _build(
    server: LocalParserUiServer, *, doc_type: str | None = None, lines: Sequence[str] = _RULES
) -> tuple[str, dict[str, Any]]:
    request: dict[str, object] = {"files": [_docx_file(lines)]}
    if doc_type is not None:
        request["doc_type"] = doc_type
    built = _post(server, _BUILD, request)
    assert {"download_token", "summary", "sections", "tables"} <= built.keys()
    (document,) = built["documents"]
    return str(built["index_id"]), document


def _assert_indexed_fields(payload: dict[str, Any]) -> IndexedProvision:
    fields = {key: payload[key] for key in IndexedProvision.model_fields}
    return IndexedProvision.model_validate(fields)


def _article_edit_request(
    server: LocalParserUiServer, index_id: str, doc_id: str
) -> dict[str, str]:
    result = _post(server, _PROVISIONS, {"index_id": index_id, "doc_id": doc_id})
    article = next(row for row in result["provisions"] if row["label"] == "제2조")
    return {"index_id": index_id, "provision_id": str(article["provision_id"])}


def test_build_automatically_indexes_provisions_and_returns_tree_and_references(
    server: LocalParserUiServer,
) -> None:
    index_id, document = _build(server)

    assert document["doc_type"] == "provision"
    assert document["detection"] == {
        "doc_type": "provision",
        "article_count": 3,
        "has_supplement": True,
        "has_enforcement_cue": True,
        "article_ratio": pytest.approx(3 / len(_RULES)),
    }
    assert document["detected_start_date"] == _START
    assert document["detected_end_date"] == _END
    assert document["needs_review"] is False

    doc_id = document["doc_id"]
    result = _post(server, _PROVISIONS, {"index_id": index_id, "doc_id": doc_id})
    assert result["doc_id"] == doc_id
    rows = result["provisions"]
    assert [row["label"] for row in rows] == ["제1장", "제1조", "제1항", "제2조", "제3조", "부칙"]
    chapter, first, paragraph, second, _, _ = map(_assert_indexed_fields, rows)
    assert first.doc_id == doc_id
    assert first.parent_id == chapter.provision_id
    assert paragraph.parent_id == first.provision_id
    assert first.category_path == ["준비"]
    assert (first.effective_start_date, first.effective_end_date) == (_START, _END)
    assert (first.start_source, first.end_source, first.needs_review) == ("auto", "auto", False)
    (reference,) = map(IndexedProvisionReference.model_validate, rows[2]["references"])
    assert reference.from_id == paragraph.provision_id
    assert reference.target_id == second.provision_id
    assert reference.target_label == reference.raw_text == "제2조"
    assert reference.external_law is None
    assert rows[0]["references"] == []

    chapter_node, supplement_node = result["tree"]
    assert chapter_node["provision_id"] == chapter.provision_id
    assert supplement_node["label"] == "부칙"
    assert [child["label"] for child in chapter_node["children"]] == ["제1조", "제2조", "제3조"]
    first_node = chapter_node["children"][0]
    (paragraph_node,) = first_node["children"]
    assert paragraph_node["provision_id"] == paragraph.provision_id
    assert paragraph_node["references"] == rows[2]["references"]
    assert paragraph_node["children"] == []


def test_explicit_type_can_override_automatic_detection(server: LocalParserUiServer) -> None:
    _, automatic = _build(server, doc_type="auto")
    assert automatic["doc_type"] == automatic["detection"]["doc_type"] == "provision"

    index_id, general = _build(server, doc_type="general")
    assert general["doc_type"] == "general"
    assert general["detection"] == automatic["detection"]
    doc_id = general["doc_id"]
    assert _post(server, _PROVISIONS, {"index_id": index_id, "doc_id": doc_id}) == {
        "doc_id": doc_id,
        "provisions": [],
        "tree": [],
    }

    _, provision = _build(
        server,
        doc_type="provision",
        lines=("제1조(준비) 달종이를 접는다.", "부칙", "이 규정은 공포한 날부터 시행한다."),
    )
    assert provision["doc_type"] == "provision"
    assert provision["detection"]["doc_type"] == "general"
    assert provision["detection"]["article_count"] == 1
    assert provision["detected_start_date"] is None
    assert provision["detected_end_date"] is None
    assert provision["needs_review"] is True

    for invalid in ("unknown", False, {"chosen": "general"}):
        _post(server, _BUILD, {"files": [_docx_file()], "doc_type": invalid}, expected=400)


def test_provision_date_edits_pin_clear_and_preserve_omitted_fields(
    server: LocalParserUiServer,
    tmp_path: Path,
) -> None:
    index_id, document = _build(server)
    doc_id = document["doc_id"]
    selection = {"index_id": index_id, "doc_id": doc_id}
    original = _post(server, _PROVISIONS, selection)
    article = next(row for row in original["provisions"] if row["label"] == "제2조")
    request: dict[str, object] = {"index_id": index_id, "provision_id": article["provision_id"]}

    tokens: list[str] = []

    def edit(**changes: object) -> IndexedProvision:
        result = _post(server, _DATES, {**request, **changes})
        tokens.append(str(result["download_token"]))
        edited = IndexedProvision.model_validate(result["provision"])
        assert edited.provision_id == article["provision_id"]
        return edited

    new_start, new_end = "2041-04-05", "2042-01-20"
    first = edit(start_date=new_start)
    assert (first.effective_start_date, first.start_source) == (new_start, "user")
    assert (first.effective_end_date, first.end_source) == (_END, "auto")
    both = edit(end_date=new_end)
    assert (both.effective_start_date, both.start_source) == (new_start, "user")
    assert (both.effective_end_date, both.end_source) == (new_end, "user")
    downloaded = _download_dates(server, tokens[-1], str(article["provision_id"]), tmp_path)
    assert downloaded == (new_start, "user", new_end, "user")

    path_marker = str(tmp_path / "fictional-private.sqlite")
    for changes in (
        {},
        {"start_date": 20410203},
        {"end_date": "2042-02-30"},
        {"start_date": "2041-2-3"},
        {"end_date": path_marker},
        {"start_date": "2043-01-01"},
    ):
        error = _post(server, _DATES, {**request, **changes}, expected=400)
        assert path_marker not in error["error"]

    after_errors = _post(server, _PROVISIONS, selection)
    saved = next(row for row in after_errors["provisions"] if row["label"] == "제2조")
    assert _assert_indexed_fields(saved) == both

    restored_start = edit(start_date=None)
    assert (restored_start.effective_start_date, restored_start.start_source) == (_START, "auto")
    assert (restored_start.effective_end_date, restored_start.end_source) == (new_end, "user")
    restored_all = edit(end_date=None)
    assert (restored_all.effective_start_date, restored_all.start_source) == (_START, "auto")
    assert (restored_all.effective_end_date, restored_all.end_source) == (_END, "auto")
    downloaded = _download_dates(server, tokens[-1], str(article["provision_id"]), tmp_path)
    assert downloaded == (_START, "auto", _END, "auto")
    after_reset = _post(server, _PROVISIONS, selection)
    saved = next(row for row in after_reset["provisions"] if row["label"] == "제2조")
    assert _assert_indexed_fields(saved) == restored_all

    for route, missing in (
        (_PROVISIONS, {"index_id": path_marker, "doc_id": doc_id}),
        (_PROVISIONS, {"index_id": index_id, "doc_id": path_marker}),
        (_DATES, {**request, "index_id": path_marker, "start_date": new_start}),
        (_DATES, {**request, "provision_id": path_marker, "start_date": new_start}),
    ):
        error = _post(server, route, missing, expected=404)
        assert path_marker not in error["error"]


def test_provision_routes_inherit_loopback_request_guards(server: LocalParserUiServer) -> None:
    request: dict[str, object] = {"index_id": "missing", "doc_id": "missing"}
    for route in (_PROVISIONS, _DATES):
        _post(server, route, request, expected=401, authenticated=False)

    _post(server, _DATES, request, headers={"Host": "foreign.invalid"}, expected=403)
    _post(server, _PROVISIONS, request, headers={"Origin": "http://foreign.invalid"}, expected=403)
    _post(server, _PROVISIONS, request, headers={"Content-Type": "text/plain"}, expected=415)
    _post(
        server,
        _DATES,
        request,
        headers={"Content-Length": str(_MAX_REQUEST_BYTES + 1)},
        expected=413,
    )


@pytest.mark.parametrize("failure_stage", ["snapshot", "publish"])
def test_snapshot_failure_still_reports_the_saved_date(
    server: LocalParserUiServer, monkeypatch: pytest.MonkeyPatch, failure_stage: str
) -> None:
    index_id, document = _build(server)
    selection = {"index_id": index_id, "doc_id": document["doc_id"]}
    listed = _post(server, _PROVISIONS, selection)
    article = next(row for row in listed["provisions"] if row["label"] == "제2조")

    def fail(*_args: object, **_kwargs: object) -> None:
        raise OSError("fictional snapshot failure")

    if failure_stage == "snapshot":
        monkeypatch.setattr("autoetl.ui.server._snapshot_sqlite", fail)
    else:
        snapshots = server._httpd.docindex_store.provision_snapshots
        monkeypatch.setattr(snapshots, "create", fail)
    result = _post(
        server,
        _DATES,
        {
            "index_id": index_id,
            "provision_id": article["provision_id"],
            "start_date": "2041-06-07",
        },
    )

    assert result["provision"]["effective_start_date"] == "2041-06-07"
    assert result["download_token"] is None
    assert isinstance(result["download_error"], str)
    assert "fictional snapshot failure" not in result["download_error"]
    stored = _post(server, _PROVISIONS, selection)
    saved = next(row for row in stored["provisions"] if row["label"] == "제2조")
    assert _assert_indexed_fields(saved) == IndexedProvision.model_validate(result["provision"])


def test_date_edit_download_includes_changes_held_in_the_write_ahead_log(
    server: LocalParserUiServer, tmp_path: Path
) -> None:
    index_id, document = _build(server)
    listed = _post(server, _PROVISIONS, {"index_id": index_id, "doc_id": document["doc_id"]})
    article = next(row for row in listed["provisions"] if row["label"] == "제2조")
    db_path = server._httpd.docindex_store.get(index_id)
    assert db_path is not None
    new_start = "2041-06-07"

    with closing(sqlite3.connect(db_path)) as reader:
        reader.execute("BEGIN")
        reader.execute("SELECT COUNT(*) FROM provisions").fetchone()
        result = _post(
            server,
            _DATES,
            {
                "index_id": index_id,
                "provision_id": article["provision_id"],
                "start_date": new_start,
            },
        )
        downloaded = _download_dates(
            server, str(result["download_token"]), str(article["provision_id"]), tmp_path
        )
        reader.rollback()

    assert downloaded[:2] == (new_start, "user")


def test_concurrent_edits_each_download_their_own_committed_date(
    server: LocalParserUiServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    index_id, document = _build(server)
    request = _article_edit_request(server, index_id, document["doc_id"])
    first_copy = Event()
    second_copy = Event()
    real_snapshot = ui_server._snapshot_sqlite

    def pause_first_snapshot(source: Path, target: Path) -> None:
        if first_copy.is_set():
            second_copy.set()
        else:
            first_copy.set()
            second_copy.wait(timeout=2)
        real_snapshot(source, target)

    monkeypatch.setattr(ui_server, "_snapshot_sqlite", pause_first_snapshot)
    start_dates = ("2041-04-01", "2041-09-01")
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(_post, server, _DATES, {**request, "start_date": start_dates[0]})
        assert first_copy.wait(timeout=_WAIT_SECONDS)
        second = pool.submit(_post, server, _DATES, {**request, "start_date": start_dates[1]})
        results = (first.result(timeout=_WAIT_SECONDS), second.result(timeout=_WAIT_SECONDS))

    assert results[0]["download_token"] != results[1]["download_token"]
    for result, expected_start in zip(results, start_dates, strict=True):
        assert result["provision"]["effective_start_date"] == expected_start
        snapshot = _download_dates(
            server, result["download_token"], request["provision_id"], tmp_path
        )
        assert snapshot[:2] == (expected_start, "user")


@pytest.mark.parametrize("capacity", [1, 2])
def test_build_never_evicts_an_index_while_its_edit_snapshot_is_pending(
    server: LocalParserUiServer, monkeypatch: pytest.MonkeyPatch, capacity: int
) -> None:
    store = server._httpd.docindex_store
    monkeypatch.setattr(store, "_max_items", capacity)
    active_id, active_doc = _build(server)
    active = _article_edit_request(server, active_id, active_doc["doc_id"])
    idle_selection = None
    if capacity == 2:
        idle_id, idle_doc = _build(server)
        idle_selection = {"index_id": idle_id, "doc_id": idle_doc["doc_id"]}
    copying = Event()
    release = Event()
    real_snapshot = ui_server._snapshot_sqlite

    def pause_snapshot(source: Path, target: Path) -> None:
        copying.set()
        if not release.wait(timeout=_WAIT_SECONDS):
            raise TimeoutError("fictional snapshot was not released")
        real_snapshot(source, target)

    monkeypatch.setattr(ui_server, "_snapshot_sqlite", pause_snapshot)
    with ThreadPoolExecutor(max_workers=1) as pool:
        edit = pool.submit(_post, server, _DATES, {**active, "start_date": "2041-04-01"})
        try:
            assert copying.wait(timeout=_WAIT_SECONDS)
            if idle_selection is None:
                result = _post(server, _BUILD, {"files": [_docx_file()]}, expected=503)
                assert "사용 중" in result["error"]
            else:
                _post(server, _PROVISIONS, idle_selection)
                _build(server)
                _post(server, _PROVISIONS, idle_selection, expected=404)
        finally:
            release.set()
        edited = edit.result(timeout=_WAIT_SECONDS)

    assert edited["download_error"] is None
    selection = {"index_id": active_id, "doc_id": active_doc["doc_id"]}
    stored = _post(server, _PROVISIONS, selection)
    saved = next(row for row in stored["provisions"] if row["label"] == "제2조")
    assert saved["effective_start_date"] == "2041-04-01"
    if capacity == 1:
        _build(server)
        _post(server, _PROVISIONS, selection, expected=404)


def test_build_keeps_indexed_documents_when_one_analysis_fails(
    server: LocalParserUiServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("fictional analysis failure")

    monkeypatch.setattr("autoetl.docindex.store._analyse_indexed_document", fail)
    built = _post(server, _BUILD, {"files": [_docx_file()]})

    (document,) = built["documents"]
    assert document["doc_id"]
    assert "doc_type" not in document
    assert built["summary"]["warnings"]


def test_date_edit_reports_review_changes_on_the_preceding_version(
    server: LocalParserUiServer, tmp_path: Path
) -> None:
    index_id, first_doc = _build(server)
    first_request = _article_edit_request(server, index_id, first_doc["doc_id"])
    revised_lines = [line.replace("2041년 2월 3일", "2042년 1월 1일") for line in _RULES]
    revised = _docx_file(revised_lines)
    path = tmp_path / revised["filename"]
    path.write_bytes(base64.b64decode(revised["content_base64"]))
    db_path = server._httpd.docindex_store.get(index_id)
    assert db_path is not None
    with DocumentIndex(db_path) as index:
        revised_id, indexed, *_ = index.index_parsed_document(parse_document(path))
    assert indexed
    request = _article_edit_request(server, index_id, revised_id)

    edited = _post(server, _DATES, {**request, "start_date": _START})

    assert edited["provision"]["effective_start_date"] == _START
    assert edited["review_changed_provision_ids"] == [first_request["provision_id"]]
    previous = _post(server, _PROVISIONS, {"index_id": index_id, "doc_id": first_doc["doc_id"]})
    article = next(row for row in previous["provisions"] if row["label"] == "제2조")
    assert article["effective_end_date"] == "2041-02-02"
    assert article["needs_review"] is True

    restored = _post(server, _DATES, {**request, "start_date": None})

    assert restored["review_changed_provision_ids"] == [first_request["provision_id"]]


@pytest.mark.parametrize(
    ("source", "start"), [("original", "2041-03-04"), ("version_fallback", _START)]
)
def test_start_date_unpin_reports_whether_the_baseline_existed(
    server: LocalParserUiServer, source: str, start: str
) -> None:
    lines = (*_RULES, "다만, 제2조는 2041년 3월 4일부터 시행한다.")
    index_id, document = _build(server, lines=lines)
    request = _article_edit_request(server, index_id, document["doc_id"])
    pinned = _post(server, _DATES, {**request, "start_date": "2041-04-01"})
    if source == "version_fallback":
        db_path = server._httpd.docindex_store.get(index_id)
        assert db_path is not None
        with closing(sqlite3.connect(db_path)) as db, db:
            db.execute(
                "DELETE FROM provision_start_baselines WHERE provision_id = ?",
                (request["provision_id"],),
            )

    cleared = _post(server, _DATES, {**request, "start_date": None})

    assert cleared["start_restore_source"] == source
    assert cleared["provision"]["effective_start_date"] == start
    assert cleared["provision"]["start_source"] == "auto"
    assert pinned["start_restore_source"] is None
    already_auto = _post(server, _DATES, {**request, "start_date": None})
    assert already_auto["start_restore_source"] is None


def test_edit_downloads_do_not_evict_the_zip_or_change_earlier_snapshots(
    server: LocalParserUiServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    index_id, document = _build(server)
    request = _article_edit_request(server, index_id, document["doc_id"])
    bundles = server._httpd.bundle_store
    monkeypatch.setattr(bundles, "_max_items", 1)
    snapshots = server._httpd.docindex_store.provision_snapshots
    monkeypatch.setattr(snapshots, "_max_items", 2)
    bundle_dir = tmp_path / "fictional-bundle"
    bundle_dir.mkdir()
    (bundle_dir / "note.txt").write_text("Paper model", encoding="utf-8")
    zip_token = bundles.put_zip(bundle_dir, "paper-model.zip")

    first = _post(server, _DATES, {**request, "start_date": "2041-04-01"})
    second = _post(server, _DATES, {**request, "start_date": "2041-09-01"})
    at_capacity = _post(server, _DATES, {**request, "start_date": "2041-10-01"})

    assert at_capacity["provision"]["effective_start_date"] == "2041-10-01"
    assert at_capacity["download_token"] is None
    assert isinstance(at_capacity["download_error"], str)
    with zipfile.ZipFile(io.BytesIO(_download(server, zip_token))) as archive:
        assert archive.read("note.txt") == b"Paper model"
    assert first["download_token"] != second["download_token"]
    for edited in (first, second):
        snapshot = _download_dates(
            server, edited["download_token"], request["provision_id"], tmp_path
        )
        assert snapshot[0] == edited["provision"]["effective_start_date"]
