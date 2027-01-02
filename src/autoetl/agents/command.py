"""`autoetl mcp` 명령. 에이전트가 켜서 표준 입출력으로 말한다."""

from __future__ import annotations

import argparse
import contextlib
import io
import os
import sys
import threading
from typing import TYPE_CHECKING, BinaryIO

from autoetl import __version__
from autoetl.agents.catalog import INSTRUCTIONS, TOOLS
from autoetl.agents.permissions import agent_name
from autoetl.agents.protocol import McpServer, ServerCard
from autoetl.agents.tools import AgentTools
from autoetl.core.errors import InputError
from autoetl.error_reporting import report_current_exception

if TYPE_CHECKING:
    from autoetl.folder.watch import FolderWatcher

_CLOSE_WAIT_SECONDS = 1.0
_BY_HAND = (
    "에이전트가 켜서 쓰는 명령입니다. 이대로 두면 에이전트의 말을 기다립니다. "
    "끝내려면 Ctrl+C를 눌러 주세요."
)


class _BackgroundFolder:
    """에이전트에게 답하는 동안 뒤에서 자료 폴더를 정리한다.

    다른 창이나 에이전트가 이미 정리하고 있으면 잠금을 얻지 못해 아무것도 하지 않는다.
    """

    def __init__(self) -> None:
        self._watcher: FolderWatcher | None = None
        # 불러오는 데 오래 걸리는 코드라, 연결에 먼저 답하도록 뒤에서 부른다.
        self._opening = threading.Thread(target=self._open, name="autoetl-open-folder", daemon=True)

    def start(self) -> None:
        self._opening.start()

    def _open(self) -> None:
        try:
            from autoetl.folder.watch import FolderWatcher

            # 몇 GB짜리 모델이 모르는 사이에 켜지지 않게, 이 컴퓨터의 AI는 화면에서만 쓴다.
            watcher = FolderWatcher(uses_ai=False)
            watcher.start()
            self._watcher = watcher
        except Exception:
            report_current_exception("agents.folder")

    def progress(self) -> str:
        """폴더를 정리하는 일이 어디까지 되었는지. 다 되었으면 비어 있다."""
        if self._watcher is not None:
            return self._watcher.progress()
        return "자료 폴더를 여는 중입니다." if self._opening.is_alive() else ""

    def close(self) -> bool:
        """잠깐 기다려 멈추고, 멈췄는지 돌려준다."""
        self._opening.join(timeout=_CLOSE_WAIT_SECONDS)
        if self._watcher is None:
            return not self._opening.is_alive()
        return self._watcher.close(wait_seconds=_CLOSE_WAIT_SECONDS)


def _take_streams() -> tuple[BinaryIO, BinaryIO]:
    """표준 입출력을 에이전트와 말하는 데만 쓴다.

    다른 코드가 화면에 적는 글이 답 사이에 끼면 연결이 끊긴다. 그래서 그런 글은 표준 오류로
    보내고, 켜는 다른 프로그램이 입력을 가로채지 못하게 빈 입력을 물려준다.
    """
    reader = os.fdopen(os.dup(0), "rb")
    writer = os.fdopen(os.dup(1), "wb")
    nothing = os.open(os.devnull, os.O_RDONLY)
    os.dup2(nothing, 0)
    os.close(nothing)
    os.dup2(2, 1)
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    return reader, writer


def run_mcp_command(args: argparse.Namespace) -> int:
    """입력이 닫힐 때까지 에이전트에게 답한다."""
    try:
        agent = agent_name(args.agent) if args.agent else ""
    except InputError as exc:
        print(exc, file=sys.stderr)
        return 1
    if sys.stdin is not None and sys.stdin.isatty():
        print(_BY_HAND, file=sys.stderr)
    reader, writer = _take_streams()
    folder = _BackgroundFolder()
    folder.start()
    card = ServerCard("automatics", __version__, INSTRUCTIONS, TOOLS)
    with contextlib.suppress(KeyboardInterrupt):
        McpServer(card, AgentTools(agent, folder.progress).call).serve(reader, writer)
    if not folder.close():
        # 읽던 큰 파일을 기다리지 않는다. 쓰던 것은 다음에 열 때 SQLite가 앞 내용으로 되돌린다.
        sys.stderr.flush()
        os._exit(0)
    return 0


__all__ = ["run_mcp_command"]
