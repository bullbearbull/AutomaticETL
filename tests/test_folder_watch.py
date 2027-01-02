"""화면이 켜져 있는 동안 자료 폴더를 저절로 살피는 일과, 화면이 쓰는 주소."""

from __future__ import annotations

import http.client
import json
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from functools import partial
from pathlib import Path
from typing import Any

import pytest

from autoetl.core.errors import InputError
from autoetl.folder import data_store, places, scan, sync, watch
from autoetl.folder.lock import writer_lock
from autoetl.folder.places import FolderSettings, change_settings, default_folder, read_settings
from autoetl.folder.watch import FolderWatcher
from autoetl.ui import create_ui_server, server
from autoetl.ui.server import LocalParserUiServer
from tests._folder_helpers import write_docx

_WAIT_SECONDS = 60


@pytest.fixture(autouse=True)
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setenv("AUTOETL_FOLDERS_DIR", str(tmp_path / "stores"))
    monkeypatch.setenv("AUTOETL_AI_DIR", str(tmp_path / "ai"))
    monkeypatch.setattr(watch, "FolderSync", partial(sync.FolderSync, settle_seconds=0.0))
    return home


@pytest.fixture
def watcher(home: Path) -> FolderWatcher:
    watcher = FolderWatcher(every_seconds=0.02)
    watcher.look_once()
    return watcher


def _put(name: str, days: range, folder: Path | None = None) -> Path:
    path = (folder or default_folder()) / name
    rows = "".join(f"2031-01-{day:02},{day * 100}\n" for day in days)
    path.write_text("날짜,금액\n" + rows, encoding="utf-8")
    return path


def _tables(view: dict[str, Any]) -> dict[str, int]:
    return {table["name"]: table["rows"] for table in view["report"]["tables"]}


def _until(reached: Callable[[], bool]) -> None:
    deadline = time.monotonic() + _WAIT_SECONDS
    while not reached():
        assert time.monotonic() < deadline
        time.sleep(0.01)


def test_the_first_look_makes_the_default_folder(home: Path) -> None:
    watcher = FolderWatcher()
    view = watcher.view()
    assert view.pop("ai")["state"] == "off"
    assert view.pop("document_types")
    assert view == {
        "folder": str(home / "Automatics" / "자료"),
        "is_default": True,
        "state": "starting",
        "reading": None,
        "notice": "",
        "changing": [],
        "report": None,
    }
    assert not default_folder().exists()
    watcher.look_once()
    assert default_folder().is_dir()
    view = watcher.view()
    assert (view["state"], view["is_default"]) == ("ready", True)
    assert view["report"]["tables"] == ()


def test_a_file_put_in_while_running_goes_in_by_itself(home: Path) -> None:
    watcher = FolderWatcher(every_seconds=0.02)
    watcher.start()
    try:
        _until(default_folder().is_dir)
        _put("매출.csv", range(1, 4))
        _until(lambda: bool(watcher.view()["report"]) and _tables(watcher.view()) == {"매출": 3})
        _put("매출.csv", range(1, 3))
        _until(lambda: _tables(watcher.view()) == {"매출": 2})
    finally:
        watcher.close()


def test_a_file_still_being_copied_is_shown(
    watcher: FolderWatcher, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(watch, "FolderSync", partial(sync.FolderSync, settle_seconds=3600.0))
    change_settings(folder=default_folder(), mask_personal=False)
    _put("매출.csv", range(1, 4))
    watcher.look_once()
    assert watcher.view()["changing"] == ["매출.csv"]


def test_an_answer_does_not_wait_for_every_file(
    watcher: FolderWatcher, monkeypatch: pytest.MonkeyPatch
) -> None:
    for month in (1, 2):
        _put(f"매출_{month}월.csv", range(month, month + 3))
    watcher.look_once()
    (question,) = watcher.view()["report"]["questions"]
    for number in range(5):
        (default_folder() / f"기타{number}.csv").write_text(f"열{number},값\n1,2\n", "utf-8")

    reading, go_on = threading.Event(), threading.Event()
    real = data_store.stage_file
    read: list[str] = []

    def slow(source: Path, *args: Any, **options: Any) -> Any:
        read.append(source.name)
        reading.set()
        assert go_on.wait(_WAIT_SECONDS)
        return real(source, *args, **options)

    monkeypatch.setattr(sync, "stage_file", slow)
    watcher.start()
    try:
        assert reading.wait(_WAIT_SECONDS)
        view = watcher.view()
        assert view["state"] == "reading"
        assert view["reading"] == {"path": "기타0.csv", "number": 1, "total": 5}
        answering = threading.Thread(
            target=watcher.answer,
            args=(watcher.view()["folder"], question["id"], "together"),
        )
        answering.start()
        _until(lambda: watcher._asked == 1)
        # 답을 적을 때까지 파일을 더 읽었는지 본다.
        read_before: list[int] = []
        real_answer = sync.FolderSync.answer

        def noted(self: sync.FolderSync, *args: Any, **options: Any) -> None:
            read_before.append(len(read))
            real_answer(self, *args, **options)

        monkeypatch.setattr(sync.FolderSync, "answer", noted)
        go_on.set()
        answering.join(_WAIT_SECONDS)
        assert read_before == [1]
        _until(lambda: len(_tables(watcher.view())) == 6)
    finally:
        go_on.set()
        watcher.close()
    assert _tables(watcher.view())["매출"] == 6


def test_a_long_read_does_not_put_off_the_next_look(
    watcher: FolderWatcher, monkeypatch: pytest.MonkeyPatch
) -> None:
    _put("큰 파일.csv", range(1, 4))
    real = data_store.stage_file

    def slow(source: Path, *args: Any, **options: Any) -> Any:
        time.sleep(0.5)
        return real(source, *args, **options)

    monkeypatch.setattr(sync, "stage_file", slow)
    watcher.look_once()
    assert list(_tables(watcher.view())) == ["큰_파일"]
    # 읽은 시간까지 셌다면 5초 넘게 쉰다.
    assert watcher._rest_seconds() < 5


def test_a_folder_slow_to_scan_is_looked_at_less_often(
    watcher: FolderWatcher, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = scan.scan_folder

    def slow(root: Path) -> Any:
        time.sleep(0.1)
        return real(root)

    monkeypatch.setattr(sync, "scan_folder", slow)
    watcher.look_once()
    # 윈도우의 `sleep`은 조금 일찍 깨기도 한다.
    assert watcher._rest_seconds() > 0.5
    monkeypatch.setattr(watch, "_LONGEST_REST_SECONDS", 0.5)
    assert watcher._rest_seconds() == 0.5


def test_an_answer_gives_up_on_a_very_long_file(
    watcher: FolderWatcher, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(watch, "_ANSWER_WAIT_SECONDS", 0.01)
    folder = watcher.view()["folder"]
    with watcher._turn, pytest.raises(InputError, match="큰 파일을 읽고"):
        watcher.retry(folder)
    watcher.retry(folder)


def test_choosing_another_folder(watcher: FolderWatcher, tmp_path: Path) -> None:
    _put("매출.csv", range(1, 4))
    watcher.look_once()
    other = tmp_path / "다른 자료"
    other.mkdir()
    _put("지출.csv", range(1, 3), other)

    watcher.choose(f'  "{other}" ')
    watcher.look_once()
    view = watcher.view()
    assert (view["folder"], view["is_default"]) == (str(other.resolve()), False)
    assert _tables(view) == {"지출": 2}
    assert read_settings() == FolderSettings(other.resolve())

    watcher.choose("")
    watcher.look_once()
    assert watcher.view()["is_default"]
    assert _tables(watcher.view()) == {"매출": 3}


@pytest.mark.parametrize(
    ("written", "why"),
    [("자료/표", "전체 경로"), ("~", "홈 폴더"), ("~/없는 폴더", "폴더가 없습니다")],
)
def test_a_folder_that_cannot_be_used_is_refused(
    watcher: FolderWatcher, monkeypatch: pytest.MonkeyPatch, home: Path, written: str, why: str
) -> None:
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    with pytest.raises(InputError, match=why):
        watcher.choose(written)
    assert read_settings().folder == default_folder()


@pytest.mark.parametrize(
    ("name", "quote"), [("영희's 자료'", ""), ("자료", "'"), ("'자료'", ""), ("자료'", '"')]
)
def test_only_quotes_around_the_whole_path_are_dropped(
    watcher: FolderWatcher, tmp_path: Path, name: str, quote: str
) -> None:
    folder = tmp_path / name
    folder.mkdir()
    watcher.choose(f"{quote}{folder}{quote}")
    assert read_settings().folder == folder.resolve()


def test_work_asked_for_another_folder_is_not_done(
    watcher: FolderWatcher, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = watcher.view()["folder"]
    other = tmp_path / "다른 창에서 고른 폴더"
    other.mkdir()
    change_settings(folder=other)
    done: list[str] = []
    for work in ("answer", "retry", "rebuild"):
        monkeypatch.setattr(sync.FolderSync, work, lambda *_args, **_options: done.append("함"))
    asks: list[Callable[[], None]] = [
        partial(watcher.answer, seen, "gone", "remove"),
        partial(watcher.retry, seen),
        partial(watcher.rebuild, seen),
    ]
    for ask in asks:
        with pytest.raises(InputError, match="자료 폴더가 바뀌어서"):
            ask()
    assert not done
    watcher.rebuild(watcher.view()["folder"])
    assert done


def test_masking_goes_with_the_folder_it_was_set_for(
    watcher: FolderWatcher, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = tmp_path / "가릴 자료"
    other.mkdir()
    change_settings(folder=default_folder(), mask_personal=False)
    before = read_settings()
    # 설정을 읽자마자 명령이 폴더와 가리기를 함께 바꾼 때.
    change_settings(folder=other, mask_personal=True)
    monkeypatch.setattr(watch, "read_settings", lambda: before)
    opened = watcher._opened()
    assert opened.workspace.folder == other.resolve()
    assert opened._mask


def test_a_folder_changed_by_the_command_is_followed(
    watcher: FolderWatcher, tmp_path: Path
) -> None:
    other = tmp_path / "명령으로 고른 폴더"
    other.mkdir()
    change_settings(folder=other)
    watcher.look_once()
    assert watcher.view()["folder"] == str(other.resolve())


def test_retrying_removing_and_rebuilding(watcher: FolderWatcher) -> None:
    broken = default_folder() / "깨짐.csv"
    broken.write_bytes(b"\xff\xfe\x00")
    kept = _put("매출.csv", range(1, 4))
    watcher.look_once()
    (default_folder() / "사진.heic").write_bytes(b"0")
    watcher.look_once()
    not_loaded = watcher.view()["report"]["not_loaded"]
    # 읽지 못하는 형식은 다시 해도 같다.
    assert {file["path"]: file["can_retry"] for file in not_loaded} == {
        "깨짐.csv": True,
        "사진.heic": False,
    }

    watcher.retry(watcher.view()["folder"], ["깨짐.csv"])
    with sqlite3.connect(watcher._opened().workspace.state_db) as conn:
        assert conn.execute("SELECT made_with FROM files ORDER BY path").fetchall()[0] == ("",)

    kept.unlink()
    watcher.look_once()
    (question,) = watcher.view()["report"]["questions"]
    watcher.answer(watcher.view()["folder"], question["id"], "remove")
    assert _tables(watcher.view()) == {}

    _put("지출.csv", range(1, 3))
    watcher.look_once()
    watcher.rebuild(watcher.view()["folder"])
    assert _tables(watcher.view()) == {}
    watcher.look_once()
    assert _tables(watcher.view()) == {"지출": 2}


def test_trouble_is_shown_and_the_next_look_goes_on(
    watcher: FolderWatcher, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    other = tmp_path / "외장 디스크"
    other.mkdir()
    watcher.choose(str(other))
    other.rmdir()
    watcher.look_once()
    assert watcher.view()["state"] == "missing"

    change_settings(folder=Path.home())
    watcher.look_once()
    view = watcher.view()
    assert view["state"] == "stopped"
    assert "홈 폴더" in view["notice"]

    watcher.choose("")
    with monkeypatch.context() as patched:
        patched.setattr(sync, "scan_folder", lambda _folder: 1 / 0)
        watcher.look_once()
    assert "ZeroDivisionError" in watcher.view()["notice"]

    with writer_lock(watcher._opened().workspace.lock_file) as locked:
        assert locked
        watcher.look_once()
        assert watcher.view()["state"] == "busy"
    watcher.look_once()
    assert watcher.view()["state"] == "ready"


def test_a_state_that_cannot_be_read_is_said(
    watcher: FolderWatcher, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(_workspace: places.Workspace) -> None:
        raise sqlite3.DatabaseError

    monkeypatch.setattr(watch, "folder_report", broken)
    view = watcher.view()
    assert view["report"] is None
    assert "DatabaseError" in view["notice"]


# 폴더 열기


@pytest.mark.parametrize(
    ("platform", "found", "command"),
    [
        ("darwin", None, ["/usr/bin/open", "-a", "Finder"]),
        ("linux", "/usr/bin/xdg-open", ["/usr/bin/xdg-open"]),
    ],
)
def test_showing_the_folder(
    watcher: FolderWatcher,
    monkeypatch: pytest.MonkeyPatch,
    platform: str,
    found: str | None,
    command: list[str],
) -> None:
    started: list[list[str]] = []
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(shutil, "which", lambda _name: found)
    monkeypatch.setattr(subprocess, "Popen", lambda args, **_options: started.append(args))
    watcher.show()
    assert started == [[*command, str(default_folder().resolve())]]


def test_showing_the_folder_on_windows(
    watcher: FolderWatcher, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[Path] = []
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr("os.startfile", opened.append, raising=False)
    watcher.show()
    assert opened == [default_folder().resolve()]


def test_a_folder_that_cannot_be_shown(
    watcher: FolderWatcher, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    with pytest.raises(InputError, match="찾지 못했습니다"):
        watcher.show()

    def refused(*_: object, **__: object) -> None:
        raise PermissionError

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(subprocess, "Popen", refused)
    with pytest.raises(InputError, match="찾지 못했습니다"):
        watcher.show()
    default_folder().rmdir()
    with pytest.raises(InputError, match="폴더가 없습니다"):
        watcher.show()


# 화면이 쓰는 주소


@pytest.fixture
def ui(home: Path) -> Iterator[LocalParserUiServer]:
    with create_ui_server(host="127.0.0.1", port=0) as srv:
        yield srv


def _ask(srv: LocalParserUiServer, path: str, body: object = None) -> tuple[int, dict[str, Any]]:
    conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=_WAIT_SECONDS)
    headers = {"X-AutoETL-Token": srv.access_token, "Content-Type": "application/json"}
    method = "GET" if body is None else "POST"
    try:
        conn.request(method, path, None if body is None else json.dumps(body), headers)
        response = conn.getresponse()
        answer: dict[str, Any] = json.loads(response.read())
        return response.status, answer
    finally:
        conn.close()


def test_without_watching_there_is_no_folder(ui: LocalParserUiServer) -> None:
    assert _ask(ui, "/api/folder")[0] == 404
    assert _ask(ui, "/api/folder/retry", {})[0] == 404
    assert not default_folder().exists()


def test_the_screen_tidies_the_folder(
    ui: LocalParserUiServer, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    ui.watch_folder()
    _until(lambda: _ask(ui, "/api/folder")[1]["state"] == "ready")
    for month in (1, 2):
        _put(f"매출_{month}월.csv", range(month, month + 3))
    write_docx(default_folder() / "안내.docx", "지어낸 글")
    place = {"folder": _ask(ui, "/api/folder")[1]["folder"]}
    status, _ = _ask(ui, "/api/folder/retry", {**place, "paths": []})
    assert status == 200

    def loaded() -> bool:
        report = _ask(ui, "/api/folder")[1]["report"]
        return len(report["tables"]) == 2 and len(report["documents"]) == 1

    _until(loaded)
    (question,) = _ask(ui, "/api/folder")[1]["report"]["questions"]
    answer = {**place, "id": question["id"], "choice": "together", "name": "월별매출"}
    status, view = _ask(ui, "/api/folder/answer", answer)
    assert status == 200
    assert _tables(view) == {"월별매출": 6}

    monkeypatch.setattr(watch, "show_folder", lambda _folder: None)
    assert _ask(ui, "/api/folder/open", {})[0] == 200
    assert _ask(ui, "/api/folder/rebuild", place)[0] == 200
    other = tmp_path / "다른 자료"
    other.mkdir()
    assert _ask(ui, "/api/folder/choose", {"folder": str(other)})[1]["folder"] == str(
        other.resolve()
    )


def test_a_request_that_cannot_be_done_says_why(
    ui: LocalParserUiServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    ui.watch_folder()
    _until(lambda: _ask(ui, "/api/folder")[1]["state"] == "ready")
    place = {"folder": _ask(ui, "/api/folder")[1]["folder"]}
    for action, body, why in (
        ("answer", {**place, "id": "join-없음", "choice": "together"}, "그런 물음이 없습니다"),
        ("answer", {**place, "id": 3}, "문자열이어야"),
        ("retry", {**place, "paths": "매출.csv"}, "문자열 목록이어야"),
        ("retry", {**place, "paths": [1]}, "문자열 목록이어야"),
        ("retry", {}, "`folder`는 문자열이어야"),
        ("rebuild", {"folder": "/다른 폴더"}, "자료 폴더가 바뀌어서"),
        ("choose", {}, "`folder`는 문자열이어야"),
        ("choose", {"folder": "없는 폴더"}, "전체 경로"),
    ):
        status, answer = _ask(ui, f"/api/folder/{action}", body)
        assert status == 422
        assert why in answer["error"]
    monkeypatch.setattr(FolderWatcher, "rebuild", lambda _self, _folder: 1 / 0)
    status, answer = _ask(ui, "/api/folder/rebuild", place)
    assert status == 500
    assert "Zero" not in answer["error"]


def test_the_ui_command_watches_the_folder(monkeypatch: pytest.MonkeyPatch) -> None:
    def until_ready(srv: LocalParserUiServer) -> None:
        _until(default_folder().is_dir)
        raise KeyboardInterrupt

    monkeypatch.setattr(LocalParserUiServer, "serve_forever", until_ready)
    server.serve_ui(port=0, open_browser=False)
    assert not [one for one in threading.enumerate() if one.name == "autoetl-folder"]
