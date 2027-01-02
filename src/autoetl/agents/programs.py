"""설치된 에이전트를 찾고, 그 프로그램의 명령으로 이 프로그램을 연결하거나 끊는다.

설정 파일은 읽기만 한다. 쓰는 일은 에이전트마다의 `mcp add`와 `mcp remove`에 맡긴다.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import yaml

from autoetl.agents.launch import check_starts, launch_command, launch_env
from autoetl.agents.permissions import let_read_documents, may_read_documents
from autoetl.core.errors import InputError

#: 에이전트에 적어 두는 이 서버의 이름.
SERVER_NAME = "automatics"

Key = Literal["claude-code", "codex", "hermes"]
#: 없음, 연결 안 함, 연결함, 같은 이름의 다른 서버가 있음.
Standing = Literal["absent", "off", "on", "taken"]

_COMMAND_SECONDS = 90.0
_SAID_CHARS = 300
_OWN_WORDS = ("automatics", "automaticetl", "autoetl")
_COLORS = re.compile(r"\x1b\[[0-9;]*m")
_NOT_INSTALLED = "{}가 이 컴퓨터에 없거나 명령 `{}`을 찾지 못했습니다."
_TAKEN = (
    "{}에 이름이 같은 다른 서버(" + SERVER_NAME + ")가 이미 있어 그대로 두었습니다. "
    "그 서버를 지우거나 이름을 바꾼 뒤 다시 해 주세요."
)
_FAILED = "{}의 명령이 끝나지 않았거나 실패했습니다: {}"


@dataclass(frozen=True)
class Program:
    """연결할 수 있는 에이전트 하나."""

    key: Key
    title: str
    command: str


PROGRAMS = (
    Program("claude-code", "Claude Code", "claude"),
    Program("codex", "Codex", "codex"),
    Program("hermes", "Hermes", "hermes"),
)


@dataclass(frozen=True)
class ProgramStatus:
    """에이전트 하나의 지금 모습."""

    program: Program
    standing: Standing
    reads_documents: bool


def program_of(key: str) -> Program:
    """이름으로 에이전트를 찾는다."""
    found = next((program for program in PROGRAMS if program.key == key), None)
    if found is None:
        names = ", ".join(program.key for program in PROGRAMS)
        raise InputError(f"모르는 에이전트입니다: {key}. 연결할 수 있는 에이전트: {names}")
    return found


def _usual_places() -> list[Path]:
    """화면을 켠 곳의 PATH에는 없을 수 있는, 에이전트가 흔히 설치되는 자리."""
    home = Path.home()
    if sys.platform == "win32":
        roaming = os.environ.get("APPDATA") or str(home / "AppData" / "Roaming")
        return [Path(roaming) / "npm", home / ".local" / "bin"]
    return [home / ".local" / "bin", Path("/opt/homebrew/bin"), Path("/usr/local/bin")]


def _find(program: Program) -> str | None:
    places = os.pathsep.join(map(str, _usual_places()))
    return shutil.which(program.command) or shutil.which(program.command, path=places)


def _run(path: str, *arguments: str) -> subprocess.CompletedProcess[str]:
    """에이전트의 명령을 돌린다. 물어보는 것에는 기본 답(Enter)을 준다."""
    return subprocess.run(
        [path, *arguments],
        input="\n" * 3,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=_COMMAND_SECONDS,
        check=False,
        # 파이썬으로 만든 에이전트는 윈도우에서 화면의 글자 모음에 없는 글자를 적다 멈춘다.
        env={**os.environ, "PYTHONIOENCODING": "utf-8", "NO_COLOR": "1"},
    )


# 지금 등록된 것 읽기


def _claude_entry(_path: str) -> Any:
    moved = os.environ.get("CLAUDE_CONFIG_DIR")
    settings = (Path(moved) if moved else Path.home()) / ".claude.json"
    return json.loads(settings.read_text(encoding="utf-8"))["mcpServers"][SERVER_NAME]


def _codex_entry(path: str) -> Any:
    said = _run(path, "mcp", "get", SERVER_NAME, "--json")
    found = json.loads(said.stdout)
    return {**found["transport"], "enabled": found.get("enabled", True)}


def _hermes_entry(path: str) -> Any:
    # 프로필을 쓰면 설정 파일의 자리가 달라져 Hermes에게 묻는다.
    settings = Path(_run(path, "config", "path").stdout.strip())
    return yaml.safe_load(settings.read_text(encoding="utf-8"))["mcp_servers"][SERVER_NAME]


_ENTRY_READERS = {"claude-code": _claude_entry, "codex": _codex_entry, "hermes": _hermes_entry}


def _entry(program: Program, path: str) -> Mapping[str, Any] | None:
    """에이전트에 등록된 이 이름의 서버. 없거나 읽지 못하면 없는 것으로 본다."""
    try:
        found = _ENTRY_READERS[program.key](path)
    except (OSError, ValueError, KeyError, TypeError, yaml.YAMLError, subprocess.SubprocessError):
        return None
    return found if isinstance(found, dict) else {}


def _standing(entry: Mapping[str, Any] | None) -> Standing:
    if entry is None:
        return "off"
    arguments = entry.get("args")
    words = [str(entry.get("command", "")), *map(str, arguments if arguments else ())]
    if "mcp" not in words or not any(own in word for word in words for own in _OWN_WORDS):
        return "taken"
    return "on" if entry.get("enabled", True) else "off"


def status_of(program: Program) -> ProgramStatus:
    """에이전트가 설치되었는지, 연결되었는지, 문서도 읽는지."""
    path = _find(program)
    standing = _standing(_entry(program, path)) if path else "absent"
    return ProgramStatus(program, standing, may_read_documents(program.key))


# 연결하고 끊기


def _add_arguments(key: Key, command: Sequence[str], env: Mapping[str, str]) -> list[str]:
    """에이전트마다의 `mcp add`에 줄 인자."""
    pairs = [f"{name}={value}" for name, value in env.items()]
    if key == "hermes":
        given = ["--env", *pairs] if pairs else []
        program, *arguments = command
        return ["mcp", "add", SERVER_NAME, "--command", program, *given, "--args", *arguments]
    given = [word for pair in pairs for word in ("--env", pair)]
    scope = ["--scope", "user"] if key == "claude-code" else []
    return ["mcp", "add", *scope, SERVER_NAME, *given, "--", *command]


def _remove(program: Program, path: str) -> None:
    scope = ["--scope", "user"] if program.key == "claude-code" else []
    _change(program, path, ["mcp", "remove", *scope, SERVER_NAME], wanted="off")


def _change(program: Program, path: str, arguments: Sequence[str], *, wanted: Standing) -> None:
    """에이전트의 명령으로 바꾸고, 정말 바뀌었는지 다시 읽어 본다.

    실패해도 성공했다고 끝나는 명령이 있어 끝난 번호는 믿지 않는다.
    """
    try:
        done = _run(path, *arguments)
    except (OSError, subprocess.SubprocessError) as exc:
        raise InputError(_FAILED.format(program.title, type(exc).__name__)) from None
    if _standing(_entry(program, path)) != wanted:
        said = " ".join(_COLORS.sub("", f"{done.stderr}\n{done.stdout}").split())
        raise InputError(_FAILED.format(program.title, said[-_SAID_CHARS:] or done.returncode))


def _installed(program: Program) -> str:
    path = _find(program)
    if path is None:
        raise InputError(_NOT_INSTALLED.format(program.title, program.command))
    return path


def connect(program: Program, *, documents: bool) -> ProgramStatus:
    """에이전트에 이 프로그램을 등록한다. 앞서 등록한 것이 있으면 새로 적는다."""
    path = _installed(program)
    before = _entry(program, path)
    if _standing(before) == "taken":
        raise InputError(_TAKEN.format(program.title))
    command, env = launch_command(program.key), launch_env()
    check_starts(command, env)
    # 전에 켜 둔 허락이 남아 있어도 이번에 고른 대로만 쓴다.
    let_read_documents(program.key, False)
    if before is not None:
        _remove(program, path)
    _change(program, path, _add_arguments(program.key, command, env), wanted="on")
    let_read_documents(program.key, documents)
    return status_of(program)


def disconnect(program: Program) -> ProgramStatus:
    """에이전트에서 이 프로그램을 빼고 문서를 읽는 허락도 거둔다."""
    let_read_documents(program.key, False)
    path = _installed(program)
    entry = _entry(program, path)
    if entry is not None and _standing(entry) != "taken":
        _remove(program, path)
    return status_of(program)


__all__ = [
    "PROGRAMS",
    "SERVER_NAME",
    "Program",
    "ProgramStatus",
    "connect",
    "disconnect",
    "program_of",
    "status_of",
]
