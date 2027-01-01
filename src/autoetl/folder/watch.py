"""화면이 켜져 있는 동안 자료 폴더를 저절로 살피는 일.

한 번 살피고 잠시 쉬기를 되풀이한다. 화면에서 답하거나 폴더를 바꾸면 읽던 파일 하나만 마치고
비켜 준 뒤 곧바로 다시 살핀다.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Collection, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

from autoetl.core.errors import InputError
from autoetl.error_reporting import report_current_exception
from autoetl.folder.desktop import show_folder
from autoetl.folder.places import (
    FolderSettings,
    change_settings,
    check_folder,
    default_folder,
    open_folder,
    read_settings,
)
from autoetl.folder.report import folder_report
from autoetl.folder.sync import FolderSync, SyncResult

WatchState = Literal["starting", "ready", "reading", "busy", "missing", "stopped"]

_EVERY_SECONDS = 3.0
# 파일이 아주 많은 폴더에서는 훑는 데 든 시간의 이 배만큼 쉰다.
_REST_RATIO = 10
_LONGEST_REST_SECONDS = 30.0
_ANSWER_WAIT_SECONDS = 60.0
_CLOSE_WAIT_SECONDS = 5.0
_READING = "큰 파일을 읽고 있습니다. 잠시 뒤 다시 해 주세요."
_FAILED = "자료 폴더를 살피는 중에 문제가 생겼습니다({})."
_FOLDER_CHANGED = "그사이 자료 폴더가 바뀌어서 하지 않았습니다. 지금 폴더를 보고 다시 해 주세요."
_NOT_ABSOLUTE = "폴더의 전체 경로를 적어 주세요."


def _unquoted(written: str) -> str:
    """윈도우의 "경로로 복사"가 앞뒤에 붙인 따옴표를 뗀다."""
    text = written.strip()
    quoted = len(text) > 1 and text[0] == text[-1] and text[0] in "\"'"
    return text[1:-1].strip() if quoted else text


@dataclass(frozen=True)
class Reading:
    """지금 읽는 파일과, 이번에 읽을 파일 가운데 몇 번째인지."""

    path: str
    number: int
    total: int


class FolderWatcher:
    """고른 자료 폴더를 살피고, 화면의 답을 받아 정리한다."""

    def __init__(self, *, every_seconds: float = _EVERY_SECONDS) -> None:
        self._every = every_seconds
        self._thread: threading.Thread | None = None
        self._closing = threading.Event()
        self._wake = threading.Event()
        # 살피기와 답하기는 한 번에 하나씩 한다.
        self._turn = threading.Lock()
        self._asked = 0
        self._asked_lock = threading.Lock()
        self._sync: FolderSync | None = None
        self._settings: FolderSettings | None = None
        self._result: SyncResult | None = None
        self._reading: Reading | None = None
        self._trouble = ""

    # 살피기

    def start(self) -> None:
        """뒤에서 살피기 시작한다."""
        self._thread = threading.Thread(target=self._run, name="autoetl-folder", daemon=True)
        self._thread.start()

    def close(self) -> None:
        """살피기를 멈춘다. 읽던 파일이 오래 걸리면 기다리지 않는다(DB는 앞 내용 그대로다)."""
        self._closing.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=_CLOSE_WAIT_SECONDS)

    def _run(self) -> None:
        while not self._closing.is_set():
            with self._turn:
                self.look_once()
            self._wake.wait(self._rest_seconds())
            self._wake.clear()

    def _rest_seconds(self) -> float:
        """다음에 살필 때까지 쉴 시간. 파일을 읽은 시간은 세지 않는다."""
        scan_seconds = self._result.scan_seconds if self._result else 0.0
        return max(self._every, min(scan_seconds * _REST_RATIO, _LONGEST_REST_SECONDS))

    def look_once(self) -> None:
        """폴더를 한 번 살핀다. 무엇이 잘못되어도 다음에 다시 살필 수 있게 한다."""
        try:
            self._result = self._opened().run_once(self._interrupted, self._note_reading)
            self._trouble = ""
        except InputError as exc:
            self._trouble = str(exc)
        except Exception as exc:
            report_current_exception("folder.watch")
            self._trouble = _FAILED.format(type(exc).__name__)
        finally:
            self._reading = None

    def _interrupted(self) -> bool:
        return self._closing.is_set() or self._asked > 0

    def _note_reading(self, path: str, number: int, total: int) -> None:
        self._reading = Reading(path, number, total)

    def _opened(self) -> FolderSync:
        """지금 고른 폴더를 정리하는 프로그램. 명령으로 폴더를 바꿔도 따라간다."""
        if self._sync is None or read_settings() != self._settings:
            workspace, settings = open_folder()
            self._sync = FolderSync(workspace, mask_personal=settings.mask_personal)
            self._settings = settings
            self._result = None
        return self._sync

    # 화면에서 시키는 일

    @contextmanager
    def _my_turn(self) -> Iterator[None]:
        """살피기를 잠시 멈추고 일을 한다. 끝나면 바로 다시 살피게 한다."""
        with self._asked_lock:
            self._asked += 1
        try:
            if not self._turn.acquire(timeout=_ANSWER_WAIT_SECONDS):
                raise InputError(_READING)
            try:
                yield
            finally:
                self._turn.release()
        finally:
            with self._asked_lock:
                self._asked -= 1
            self._wake.set()

    @contextmanager
    def _my_turn_in(self, folder: str) -> Iterator[FolderSync]:
        """화면이 보던 폴더에서 일을 한다. 그사이 다른 폴더로 바뀌었으면 하지 않는다."""
        with self._my_turn():
            sync = self._opened()
            if str(sync.workspace.folder) != folder:
                raise InputError(_FOLDER_CHANGED)
            yield sync

    def answer(
        self, folder: str, asked: str, choice: str, *, name: str = "", items: Collection[str] = ()
    ) -> None:
        """확인할 것에 답한다."""
        with self._my_turn_in(folder) as sync:
            sync.answer(asked, choice, name=name, items=items)

    def retry(self, folder: str, paths: Collection[str] = ()) -> None:
        """넣지 못한 파일을 다시 읽게 한다. 고르지 않으면 모두다."""
        with self._my_turn_in(folder) as sync:
            sync.retry(paths)

    def rebuild(self, folder: str) -> None:
        """DB와 색인을 지우고 폴더의 파일로 새로 만들게 한다."""
        with self._my_turn_in(folder) as sync:
            sync.rebuild()

    def choose(self, written: str) -> None:
        """자료 폴더를 바꾼다. 비워 두면 기본 폴더로 돌아간다."""
        text = _unquoted(written)
        folder = Path(text).expanduser() if text else default_folder()
        if not folder.is_absolute():
            raise InputError(_NOT_ABSOLUTE)
        with self._my_turn():
            if folder == default_folder():
                folder.mkdir(parents=True, exist_ok=True)
            else:
                folder = check_folder(folder)
            change_settings(folder=folder)
            self._opened()

    def show(self) -> None:
        """자료 폴더를 파일 관리자에서 연다."""
        show_folder(read_settings().folder.expanduser().resolve())

    # 화면에 보여 줄 모습

    def _state(self, result: SyncResult | None) -> WatchState:
        if self._trouble:
            return "stopped"
        if self._reading is not None:
            return "reading"
        if result is None:
            return "starting"
        if result.folder_missing:
            return "missing"
        return "busy" if result.busy else "ready"

    def view(self) -> dict[str, Any]:
        """자료 폴더의 지금 모습. 화면이 몇 초마다 물어본다."""
        sync, result, reading = self._sync, self._result, self._reading
        folder = read_settings().folder if sync is None else sync.workspace.folder
        seen: dict[str, Any] = {
            "folder": str(folder),
            "is_default": folder == default_folder().resolve(),
            "state": self._state(result),
            "reading": asdict(reading) if reading else None,
            "notice": self._trouble or (result.notice if result else ""),
            "changing": result.waiting if result else [],
            "report": None,
        }
        if sync is not None:
            try:
                seen["report"] = asdict(folder_report(sync.workspace))
            except sqlite3.Error as exc:
                seen["notice"] = seen["notice"] or _FAILED.format(type(exc).__name__)
        return seen


__all__ = ["FolderWatcher", "Reading"]
