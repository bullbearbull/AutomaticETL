"""`autoetl mcp`와 `autoetl agent` 명령의 인자. 일을 하는 코드는 부르지 않는다."""

from __future__ import annotations

import argparse

_PROGRAM_HELP = "에이전트: claude-code, codex, hermes"


def add_agent_commands(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """에이전트 연결에 쓰는 명령을 더한다."""
    mcp = subparsers.add_parser(
        "mcp", help="에이전트(Claude Code, Codex 등)가 켜는 MCP 서버. 표준 입출력으로 말한다"
    )
    mcp.add_argument("--agent", default="", help="켜는 에이전트의 이름(예: codex)")

    agent = subparsers.add_parser(
        "agent", help="Claude Code, Codex, Hermes가 자료 폴더를 읽게 연결하고 끊기"
    )
    commands = agent.add_subparsers(dest="agent_command")
    commands.add_parser("status", help="설치된 에이전트와 연결된 것 보기(기본)")

    connect = commands.add_parser("connect", help="에이전트에 연결하기")
    connect.add_argument("name", help=_PROGRAM_HELP)
    connect.add_argument(
        "--documents", action="store_true", help="문서의 글도 읽게 하기(기본: 표만 읽음)"
    )

    disconnect = commands.add_parser("disconnect", help="연결 끊기")
    disconnect.add_argument("name", help=_PROGRAM_HELP)

    documents = commands.add_parser("documents", help="문서의 글을 읽게 할지 바꾸기")
    documents.add_argument("name", help="연결할 때 `--agent`에 적은 이름(예: codex)")
    documents.add_argument("choice", choices=("on", "off"), help="on은 읽게, off는 못 읽게")


__all__ = ["add_agent_commands"]
