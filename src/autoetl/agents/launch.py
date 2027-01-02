"""에이전트에 적어 둘, 이 프로그램을 켜는 명령과 그 명령이 정말 켜지는지 보는 일."""

from __future__ import annotations

import contextlib
import json
import os
import queue
import shutil
import subprocess
import sys
import sysconfig
import threading
from collections.abc import Sequence
from pathlib import Path

from autoetl.agents.protocol import LEGACY_VERSIONS
from autoetl.core.errors import InputError
from autoetl.edition import is_npm_edition
from autoetl.folder.places import stores_dir
from autoetl.security.masking_key import masking_key_path

#: npm의 패키지를 처음 내려받을 때까지 기다린다.
START_SECONDS = 90.0
_STOP_SECONDS = 5.0
_STORES_ENV = "AUTOETL_FOLDERS_DIR"
_KEY_ENV = "AUTOETL_MASKING_KEY_FILE"
_NO_NPX = "npx를 찾지 못했습니다. Node.js를 설치한 뒤 다시 해 주세요."
_DOES_NOT_START = "에이전트가 쓸 명령이 켜지지 않아 연결하지 않았습니다: {}"


def _installed_script() -> str | None:
    """PyPI판을 설치할 때 생긴 `autoetl` 명령의 자리."""
    places = [Path(sys.argv[0]).parent, Path(sys.executable).parent, sysconfig.get_path("scripts")]
    return shutil.which("autoetl", path=os.pathsep.join(str(place) for place in places))


def _own_command() -> list[str]:
    if is_npm_edition():
        return ["npx", "-y", "automatics"]
    if "archive-v0" in Path(sys.prefix).parts:
        # uvx가 잠깐 만든 환경이라 자리를 적어 두면 나중에 없어진다.
        return ["uvx", "automaticetl"]
    if script := _installed_script():
        return [os.path.abspath(script)]
    # 에이전트가 연 폴더의 파일을 모듈로 잘못 불러오지 않게 한다.
    safely = ["-P"] if sys.version_info >= (3, 11) else []
    return [sys.executable, *safely, "-m", "autoetl.cli"]


def launch_command(agent: str) -> list[str]:
    """에이전트 ``agent``에 적어 둘 명령."""
    return [*_own_command(), "mcp", "--agent", agent]


def launch_env() -> dict[str, str]:
    """에이전트에 함께 적어 둘 환경변수.

    에이전트는 제 환경변수를 거의 넘겨주지 않으므로, 설정 폴더를 옮겨 쓰는 사람의 것은 적어 둔다.
    비밀 키는 자리만 적는다. 키를 찾지 못하면 에이전트만 켜져 있을 때 새 파일을 넣지 못한다.
    """
    if not any(os.environ.get(name) for name in (_STORES_ENV, _KEY_ENV, "XDG_CONFIG_HOME")):
        return {}
    return {_STORES_ENV: str(stores_dir()), _KEY_ENV: os.path.abspath(masking_key_path())}


def _hello() -> bytes:
    asked = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": LEGACY_VERSIONS[0],
            "capabilities": {},
            "clientInfo": {"name": "automatics-check", "version": "1"},
        },
    }
    return json.dumps(asked).encode() + b"\n"


def _answers(line: bytes) -> bool:
    try:
        return bool(json.loads(line)["result"]["serverInfo"])
    except (ValueError, KeyError, TypeError):
        return False


def _greets(process: subprocess.Popen[bytes]) -> bool:
    """첫인사를 보내고 답을 기다린다."""
    assert process.stdin is not None and process.stdout is not None
    lines: queue.SimpleQueue[bytes] = queue.SimpleQueue()
    answer = process.stdout
    # 윈도우에서는 파이프를 시간을 정해 읽을 수 없어 따로 읽는다.
    threading.Thread(target=lambda: lines.put(answer.readline()), daemon=True).start()
    try:
        process.stdin.write(_hello())
        process.stdin.flush()
        return _answers(lines.get(timeout=START_SECONDS))
    except (OSError, queue.Empty):
        return False


def _stop(process: subprocess.Popen[bytes]) -> None:
    assert process.stdin is not None
    with contextlib.suppress(OSError):
        process.stdin.close()
    try:
        process.wait(timeout=_STOP_SECONDS)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def check_starts(command: Sequence[str], env: dict[str, str]) -> None:
    """명령을 한 번 켜 첫인사에 답하는지 본다. npm판은 이때 내려받아 둔다."""
    program = shutil.which(command[0])
    if program is None:
        raise InputError(_NO_NPX if command[0] == "npx" else _DOES_NOT_START.format(command[0]))
    process = subprocess.Popen(
        [program, *command[1:]],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env={**os.environ, **env},
    )
    try:
        is_well = _greets(process)
    finally:
        # 입력을 닫으면 npx가 켠 프로그램까지 스스로 끝난다.
        _stop(process)
    if not is_well:
        raise InputError(_DOES_NOT_START.format(" ".join(command)))


__all__ = ["START_SECONDS", "check_starts", "launch_command", "launch_env"]
