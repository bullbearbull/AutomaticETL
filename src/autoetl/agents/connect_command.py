"""`autoetl agent` 명령. 에이전트에 연결하고 끊는다."""

from __future__ import annotations

import argparse
import shlex
import sys

from autoetl.agents.launch import launch_command
from autoetl.agents.permissions import agent_name, let_read_documents
from autoetl.agents.programs import (
    PROGRAMS,
    ProgramStatus,
    Standing,
    connect,
    disconnect,
    program_of,
    status_of,
)
from autoetl.core.errors import InputError

_NOTICE = (
    "에이전트가 읽은 내용은 그 AI 회사로 전송될 수 있습니다.\n"
    "에이전트에게 원본 폴더를 열라고 하면 가리지 않은 원본을 읽습니다."
)
_DOCUMENTS_NOTICE = (
    "문서의 전화번호, 주민등록번호, 이메일은 가리지만 글 속의 이름 같은 개인정보는 남을 수 "
    "있습니다."
)
_ASK_DOCUMENTS = "{}에게 문서의 글도 읽게 할까요? [y/N] "
_ONLY_BY_HAND = (
    "문서를 읽게 하는 것은 사람이 터미널에서 직접 켜야 합니다. 에이전트라면 사용자에게 부탁하세요."
)
_STANDINGS: dict[Standing, str] = {
    "absent": "설치되지 않음",
    "off": "연결 안 함",
    "on": "연결함",
    "taken": "이름이 같은 다른 서버가 있음",
}


def _line(status: ProgramStatus) -> str:
    said = _STANDINGS[status.standing]
    if status.standing == "on":
        said += ", 표와 문서를 읽음" if status.reads_documents else ", 표만 읽음"
    return f"{status.program.title} ({status.program.key}): {said}"


def _show_all() -> None:
    for program in PROGRAMS:
        print(_line(status_of(program)))
    print("\n다른 에이전트에는 MCP 서버로 이 명령을 적어 주세요(이름은 마음대로).")
    print(f"  {shlex.join(launch_command('NAME'))}")


def _agrees_to_documents(name: str) -> bool:
    """사람에게 직접 묻는다. 에이전트가 제 허락을 스스로 켜지 않게 한다."""
    print(_DOCUMENTS_NOTICE)
    if not sys.stdin.isatty():
        raise InputError(_ONLY_BY_HAND)
    return input(_ASK_DOCUMENTS.format(name)).strip().lower() in {"y", "yes"}


def _run(args: argparse.Namespace) -> None:
    if args.agent_command == "connect":
        program = program_of(args.name)
        print(_NOTICE)
        documents = args.documents and _agrees_to_documents(program.title)
        print(_line(connect(program, documents=documents)))
        print("새로 여는 대화부터 쓸 수 있습니다.")
    elif args.agent_command == "disconnect":
        print(_line(disconnect(program_of(args.name))))
    elif args.agent_command == "documents":
        name = agent_name(args.name)
        allowed = args.choice == "on" and _agrees_to_documents(name)
        let_read_documents(name, allowed)
        print(f"{name}: {'문서의 글도 읽습니다.' if allowed else '문서의 글은 읽지 못합니다.'}")
    else:
        _show_all()


def run_agent_command(args: argparse.Namespace) -> int:
    """`agent` 아래 명령 하나를 돌린다."""
    try:
        _run(args)
    except InputError as exc:
        print(f"오류: {exc}", file=sys.stderr)
        return 1
    return 0


__all__ = ["run_agent_command"]
