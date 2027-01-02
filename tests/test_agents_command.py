"""에이전트가 켜는 `autoetl mcp` 명령. 진짜로 켜서 표준 입출력으로 말한다."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import time
from argparse import Namespace
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from autoetl import cli
from autoetl.agents import command
from autoetl.folder import sync
from autoetl.folder.ai_background import BackgroundLabeler
from autoetl.folder.lock import writer_lock
from autoetl.folder.places import workspace_for
from autoetl.folder.state import FolderState
from autoetl.folder.watch import FolderWatcher
from tests._folder_helpers import Desk

_WAIT_SECONDS = 60


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """표 하나가 들어 있는, 지금 고른 자료 폴더."""
    monkeypatch.setenv("AUTOETL_FOLDERS_DIR", str(tmp_path / "stores"))
    monkeypatch.setenv("PYTHONPATH", str(Path(cli.__file__).parents[1]))
    folder = tmp_path / "자료"
    folder.mkdir()
    rows = "".join(f"2031-01-{day:02},{day * 100}\n" for day in range(1, 20))
    (folder / "매출.csv").write_text("날짜,금액\n" + rows, encoding="utf-8")
    (tmp_path / "stores").mkdir()
    settings = json.dumps({"folder": str(folder)})
    (tmp_path / "stores" / "settings.json").write_text(settings, encoding="utf-8")
    return folder


class _Agent:
    """MCP 서버를 켜서 쓰는 에이전트."""

    def __init__(self, *arguments: str) -> None:
        self._process = subprocess.Popen(
            [sys.executable, "-m", "autoetl.cli", "mcp", *arguments],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self._number = 0
        self.ask("initialize", protocolVersion="2025-06-18", capabilities={})

    def ask(self, method: str, **params: Any) -> Any:
        assert self._process.stdin is not None
        assert self._process.stdout is not None
        self._number += 1
        asked = {"jsonrpc": "2.0", "id": self._number, "method": method, "params": params}
        self._process.stdin.write(json.dumps(asked).encode() + b"\n")
        self._process.stdin.flush()
        answer = json.loads(self._process.stdout.readline())
        assert answer["id"] == self._number
        return answer["result"]

    def call(self, name: str, **arguments: Any) -> tuple[bool, str]:
        result = self.ask("tools/call", name=name, arguments=arguments)
        return result["isError"], result["content"][0]["text"]

    def leave(self) -> int:
        """입력을 닫고, 끝날 때까지 기다린다. 남은 출력은 없어야 한다."""
        rest, _ = self._process.communicate(timeout=_WAIT_SECONDS)
        assert rest == b""
        return self._process.returncode

    def kill(self) -> None:
        self._process.kill()
        self._process.communicate()


@pytest.fixture
def agent(folder: Path) -> Iterator[_Agent]:
    agent = _Agent("--agent", "codex")
    yield agent
    agent.kill()


def _wait_for_tables(agent: _Agent) -> dict[str, Any]:
    deadline = time.monotonic() + _WAIT_SECONDS
    while time.monotonic() < deadline:
        failed, text = agent.call("list_tables")
        if not failed and (found := json.loads(text))["tables"]:
            assert isinstance(found, dict)
            return found
        time.sleep(0.2)
    raise AssertionError("자료 폴더를 정리하지 않았다")


def test_the_folder_is_sorted_while_only_an_agent_runs(agent: _Agent) -> None:
    (table,) = _wait_for_tables(agent)["tables"]
    assert (table["name"], table["rows"]) == ("매출", 19)
    failed, text = agent.call("query_tables", sql="SELECT sum(금액) AS 합계 FROM 매출")
    assert not failed
    assert json.loads(text) == {"columns": ["합계"], "rows": [[19000.0]]}
    failed, text = agent.call("get_outline")
    assert failed
    assert "허락이 없습니다" in text
    assert agent.leave() == 0


def test_an_agent_only_reads_while_another_program_sorts(folder: Path) -> None:
    workspace = workspace_for(folder)
    workspace.store.mkdir(parents=True)
    with writer_lock(workspace.lock_file) as locked:
        assert locked
        agent = _Agent()
        try:
            failed, text = agent.call("list_tables")
            assert failed
            assert "아직 정리하지 않았습니다" in text
            time.sleep(1.5)
            assert not workspace.data_db.exists()
            assert agent.leave() == 0
        finally:
            agent.kill()


def test_a_wrong_agent_name_is_refused(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["mcp", "--agent", "한글"]) == 1
    printed = capsys.readouterr()
    assert printed.out == ""
    assert "에이전트 이름" in printed.err


def test_a_person_who_runs_it_is_told_what_it_is(
    folder: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    class Terminal(io.StringIO):
        def isatty(self) -> bool:
            return True

    said = io.BytesIO()
    asked = b'{"jsonrpc": "2.0", "id": 1, "method": "initialize"}\n'
    monkeypatch.setattr(sys, "stdin", Terminal())
    monkeypatch.setattr(command, "_take_streams", lambda: (io.BytesIO(asked), said))
    monkeypatch.setattr(os, "_exit", lambda _code: None)
    assert command.run_mcp_command(Namespace(agent="")) == 0
    assert "에이전트가 켜서 쓰는 명령입니다" in capsys.readouterr().err
    assert json.loads(said.getvalue())["result"]["serverInfo"]["name"] == "automatics"


# 자료 폴더를 함께 쓰기


def test_an_agent_sorts_without_turning_on_the_ai(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started: list[bool] = []
    monkeypatch.setattr(BackgroundLabeler, "start", lambda _self: started.append(True))
    watcher = FolderWatcher(uses_ai=False)
    assert watcher.progress() == "자료 폴더를 살피기 시작했습니다."
    watcher.start()
    assert watcher.close(wait_seconds=_WAIT_SECONDS)
    assert started == []


def test_progress_is_empty_once_everything_is_in(folder: Path, tmp_path: Path) -> None:
    watcher = FolderWatcher(uses_ai=False)
    watcher.look_once()
    assert watcher.progress() == ""
    folder.rename(tmp_path / "옮김")
    watcher.look_once()
    assert "찾을 수 없어" in watcher.progress()


def test_an_older_version_leaves_newer_work_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk = Desk(tmp_path)
    desk.put_sales("매출.csv", range(1, 20))
    monkeypatch.setattr(sync, "_METHOD_VERSION", 3)
    desk.tidy()
    monkeypatch.setattr(sync, "_METHOD_VERSION", 2)
    assert desk.sync.run_once().changed == []
    # 파일이 바뀌면 옛 버전도 다시 넣는다.
    desk.put_sales("매출.csv", range(1, 25))
    assert desk.sync.run_once().changed == ["매출.csv"]
    with FolderState(desk.workspace.state_db) as state:
        assert state.files()["매출.csv"].made_with.startswith("2")
    monkeypatch.setattr(sync, "_METHOD_VERSION", 3)
    assert desk.sync.run_once().changed == ["매출.csv"]
