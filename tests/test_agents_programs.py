"""설치된 에이전트를 찾아 그 프로그램의 명령으로 연결하고 끊는 일."""

from __future__ import annotations

import io
import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

from autoetl import cli
from autoetl.agents import launch, programs
from autoetl.agents.launch import check_starts, launch_command, launch_env
from autoetl.agents.permissions import let_read_documents, may_read_documents
from autoetl.agents.programs import PROGRAMS, Program, connect, disconnect, program_of, status_of
from autoetl.core.errors import InputError
from autoetl.folder.places import stores_dir
from autoetl.security.masking_key import masking_key_path
from tests import _fake_agents

_ALL = tuple(program.command for program in PROGRAMS)


@pytest.fixture(autouse=True)
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """에이전트 셋이 설치된 컴퓨터. 이 컴퓨터의 진짜 에이전트는 보이지 않는다."""
    _fake_agents.install(tmp_path / "bin", _ALL)
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    monkeypatch.setenv("FAKE_AGENTS_HOME", str(tmp_path))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("AUTOETL_FOLDERS_DIR", str(tmp_path / "stores"))
    monkeypatch.setenv("AUTOETL_MASKING_KEY_FILE", str(tmp_path / "key.json"))
    monkeypatch.setattr(programs, "_usual_places", list)
    monkeypatch.setattr(programs, "check_starts", lambda _command, _env: None)
    return tmp_path


@pytest.fixture(params=PROGRAMS, ids=lambda program: program.key)
def program(request: pytest.FixtureRequest) -> Program:
    found = request.param
    assert isinstance(found, Program)
    return found


def _registered(home: Path, program: Program) -> dict[str, Any]:
    if program.key == "claude-code":
        found = json.loads((home / ".claude.json").read_text("utf-8"))["mcpServers"]
    elif program.key == "codex":
        found = json.loads((home / "codex.json").read_text("utf-8"))
    else:
        found = yaml.safe_load((home / "hermes" / "config.yaml").read_text("utf-8"))
        found = found["mcp_servers"]
    return dict(found)


def test_connecting_and_disconnecting(home: Path, program: Program) -> None:
    assert status_of(program).standing == "off"

    status = connect(program, documents=False)
    assert (status.standing, status.reads_documents) == ("on", False)
    entry = _registered(home, program)["automatics"]
    registered = [entry["command"], *entry["args"]]
    assert registered == launch_command(program.key)
    assert entry["args"][-3:] == ["mcp", "--agent", program.key]
    assert entry["env"] == {
        "AUTOETL_FOLDERS_DIR": str(home / "stores"),
        "AUTOETL_MASKING_KEY_FILE": str(home / "key.json"),
    }

    status = disconnect(program)
    assert (status.standing, status.reads_documents) == ("off", False)
    assert _registered(home, program) == {}


def test_documents_are_read_only_when_chosen_this_time(program: Program) -> None:
    assert connect(program, documents=True).reads_documents
    # 다시 연결하며 고르지 않으면 앞의 허락은 남지 않는다.
    status = connect(program, documents=False)
    assert (status.standing, status.reads_documents) == ("on", False)

    let_read_documents(program.key, True)
    disconnect(program)
    assert not may_read_documents(program.key)


def test_an_old_registration_is_replaced(home: Path, program: Program) -> None:
    connect(program, documents=False)
    for path in (home / ".claude.json", home / "codex.json", home / "hermes" / "config.yaml"):
        if path.exists():
            text = path.read_text("utf-8").replace("--agent", "--old")
            path.write_text(text, encoding="utf-8")
    assert "--old" in _registered(home, program)["automatics"]["args"]
    connect(program, documents=False)
    assert "--old" not in _registered(home, program)["automatics"]["args"]


def test_another_server_with_the_same_name_is_left_alone(home: Path) -> None:
    other = {"automatics": {"type": "http", "url": "https://example.com/mcp"}}
    (home / ".claude.json").write_text(json.dumps({"mcpServers": other}), encoding="utf-8")
    claude = program_of("claude-code")
    assert status_of(claude).standing == "taken"
    with pytest.raises(InputError, match="이름이 같은 다른 서버"):
        connect(claude, documents=True)
    assert disconnect(claude).standing == "taken"
    assert _registered(home, claude) == other
    assert not may_read_documents("claude-code")


def test_a_program_that_is_not_installed(
    home: Path, program: Program, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", str(home / "nothing"))
    assert status_of(program).standing == "absent"
    with pytest.raises(InputError, match=program.title):
        connect(program, documents=False)


def test_usual_places_are_searched_too(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(home / "nothing"))
    monkeypatch.setattr(programs, "_usual_places", lambda: [home / "bin"])
    assert status_of(program_of("codex")).standing == "off"


def test_a_failure_that_reports_success_is_noticed(
    program: Program, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_AGENTS_BROKEN", "1")
    with pytest.raises(InputError, match="설정 파일을 쓸 수 없다"):
        connect(program, documents=True)
    assert not may_read_documents(program.key)


def test_nothing_is_registered_when_the_command_does_not_start(
    home: Path, program: Program, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(_command: object, _env: object) -> None:
        raise InputError("켜지지 않아 연결하지 않았습니다")

    monkeypatch.setattr(programs, "check_starts", broken)
    with pytest.raises(InputError, match="켜지지 않아"):
        connect(program, documents=True)
    assert status_of(program).standing == "off"
    assert not any((home / name).exists() for name in (".claude.json", "codex.json", "hermes"))


@pytest.mark.parametrize("text", ["{", "[]", '{"mcpServers": []}'])
def test_settings_that_cannot_be_read_count_as_not_connected(home: Path, text: str) -> None:
    (home / ".claude.json").write_text(text, encoding="utf-8")
    assert status_of(program_of("claude-code")).standing == "off"


# 적어 둘 명령


def test_each_edition_registers_its_own_command(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AUTOETL_EDITION", "npm")
    assert launch_command("codex") == ["npx", "-y", "automatics", "mcp", "--agent", "codex"]

    monkeypatch.delenv("AUTOETL_EDITION")
    monkeypatch.setattr(sys, "prefix", os.path.join("cache", "uv", "archive-v0", "abc"))
    assert launch_command("codex")[:2] == ["uvx", "automaticetl"]

    monkeypatch.setattr(sys, "prefix", "venv")
    monkeypatch.setattr(launch, "_installed_script", lambda: os.path.join("bin", "autoetl"))
    assert launch_command("codex")[0] == os.path.abspath(os.path.join("bin", "autoetl"))

    monkeypatch.setattr(launch, "_installed_script", lambda: None)
    command = launch_command("codex")
    assert command[0] == sys.executable
    # 에이전트가 연 폴더에 있는 파일을 모듈로 불러오지 않는다.
    assert ("-P" in command) == (sys.version_info >= (3, 11))


def test_moved_places_are_written_down(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    names = ("AUTOETL_FOLDERS_DIR", "AUTOETL_MASKING_KEY_FILE", "XDG_CONFIG_HOME")
    for name in names:
        monkeypatch.delenv(name, raising=False)
    assert launch_env() == {}
    for name in names:
        # 하나만 옮겼어도 둘 다 적어, 에이전트가 켠 서버가 같은 DB와 같은 비밀 키를 쓰게 한다.
        with monkeypatch.context() as patched:
            patched.setenv(name, str(tmp_path / "moved"))
            assert launch_env() == {
                "AUTOETL_FOLDERS_DIR": str(stores_dir()),
                "AUTOETL_MASKING_KEY_FILE": str(masking_key_path()),
            }


def test_the_command_is_started_once_before_connecting(home: Path) -> None:
    source = str(Path(cli.__file__).parents[1])
    command = [sys.executable, "-m", "autoetl.cli", "mcp", "--agent", "codex"]
    settings = home / "stores" / "settings.json"
    settings.parent.mkdir()
    settings.write_text(json.dumps({"folder": str(home / "자료")}), encoding="utf-8")
    check_starts(command, {"PYTHONPATH": source, **launch_env()})


@pytest.mark.parametrize("code", ["print('안녕')", "raise SystemExit(3)", "input()"])
def test_a_command_that_does_not_answer_is_noticed(code: str) -> None:
    with pytest.raises(InputError, match="켜지지 않아"):
        check_starts([sys.executable, "-c", code], {})


def test_a_silent_command_is_given_up(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(launch, "START_SECONDS", 0.2)
    monkeypatch.setattr(launch, "_STOP_SECONDS", 0.2)
    with pytest.raises(InputError, match="켜지지 않아"):
        check_starts([sys.executable, "-c", "import time; time.sleep(60)"], {})


def test_a_missing_npx_is_explained(home: Path) -> None:
    with pytest.raises(InputError, match="Node"):
        check_starts(["npx", "-y", "automatics"], {})
    with pytest.raises(InputError, match="nothing"):
        check_starts([str(home / "nothing")], {})


# 명령


class _Typed(io.StringIO):
    """터미널에서 사람이 친 글."""

    def isatty(self) -> bool:
        return True


def test_the_agent_command(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["agent"]) == 0
    shown = capsys.readouterr().out
    assert "Claude Code (claude-code): 연결 안 함" in shown
    assert "mcp --agent NAME" in shown

    assert cli.main(["agent", "connect", "codex"]) == 0
    shown = capsys.readouterr().out
    assert "에이전트가 읽은 내용은 그 AI 회사로 전송될 수 있습니다" in shown
    assert "가리지 않은 원본을 읽습니다" in shown
    assert "Codex (codex): 연결함, 표만 읽음" in shown

    assert cli.main(["agent", "disconnect", "codex"]) == 0
    assert "Codex (codex): 연결 안 함" in capsys.readouterr().out

    assert cli.main(["agent", "connect", "nope"]) == 1
    assert "모르는 에이전트입니다: nope" in capsys.readouterr().err


def test_only_a_person_at_a_terminal_opens_documents(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO("y\n"))
    assert cli.main(["agent", "documents", "codex", "on"]) == 1
    assert "사용자에게 부탁하세요" in capsys.readouterr().err
    assert cli.main(["agent", "connect", "codex", "--documents"]) == 1
    assert status_of(program_of("codex")).standing == "off"

    monkeypatch.setattr(sys, "stdin", _Typed("n\n"))
    assert cli.main(["agent", "documents", "codex", "on"]) == 0
    assert not may_read_documents("codex")

    monkeypatch.setattr(sys, "stdin", _Typed("y\n"))
    assert cli.main(["agent", "connect", "codex", "--documents"]) == 0
    shown = capsys.readouterr().out
    assert "이름 같은 개인정보는 남을 수 있습니다" in shown
    assert "표와 문서를 읽음" in shown

    # 끄는 것은 묻지 않는다.
    monkeypatch.setattr(sys, "stdin", io.StringIO())
    assert cli.main(["agent", "documents", "codex", "off"]) == 0
    assert not may_read_documents("codex")
