"""어느 에이전트가 문서의 글을 읽어도 되는지. 사용자가 켠 것만 읽는다."""

from __future__ import annotations

import json
import re
from pathlib import Path

from autoetl.core.errors import InputError
from autoetl.folder.lock import writer_lock
from autoetl.folder.places import private_dir, stores_dir

_FILE = "agents.json"
_KEY = "documents"
_WAIT_SECONDS = 5.0
_NAME_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")


def agent_name(written: str) -> str:
    """에이전트를 가리키는 이름. 소문자로 맞춘다."""
    name = written.strip().lower()
    if _NAME_RE.fullmatch(name) is None:
        raise InputError(
            "에이전트 이름은 영어 소문자와 숫자, `-`, `_`로 40자까지 적어 주세요(예: codex)."
        )
    return name


def _path() -> Path:
    return stores_dir() / _FILE


def _allowed() -> set[str]:
    """문서를 읽어도 되는 에이전트. 읽을 수 없거나 모르는 모양이면 아무도 아니다."""
    try:
        raw = json.loads(_path().read_text(encoding="utf-8"))
        names = raw[_KEY]
    except (OSError, ValueError, KeyError, TypeError):
        return set()
    return {name for name in names if isinstance(name, str)} if isinstance(names, list) else set()


def may_read_documents(agent: str) -> bool:
    """그 에이전트가 문서의 글을 읽어도 되는가. 이름을 밝히지 않았으면 안 된다."""
    return bool(agent) and agent in _allowed()


def let_read_documents(agent: str, allowed: bool) -> None:
    """문서를 읽게 하거나 못 읽게 한다. 켜져 있는 에이전트에도 바로 쓰인다."""
    target = private_dir(stores_dir()) / _FILE
    with writer_lock(target.with_name(f"{_FILE}.lock"), wait_seconds=_WAIT_SECONDS) as locked:
        if not locked:
            raise InputError("다른 프로그램이 설정을 바꾸고 있습니다. 잠시 뒤 다시 해 주세요.")
        names = _allowed()
        if allowed:
            names.add(agent)
        else:
            names.discard(agent)
        staging = target.with_name(f".{_FILE}.new")
        staging.write_text(json.dumps({_KEY: sorted(names)}) + "\n", encoding="utf-8")
        staging.replace(target)


__all__ = ["agent_name", "let_read_documents", "may_read_documents"]
