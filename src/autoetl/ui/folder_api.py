"""화면의 "내 자료"가 보내는 요청을 자료 폴더를 살피는 일에 잇는다."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any

from autoetl.core.errors import InputError

if TYPE_CHECKING:
    from autoetl.folder.watch import FolderWatcher

_Request = Mapping[str, Any]


def _text(req: _Request, key: str, default: str | None = None) -> str:
    """요청의 글자 값. 기본값을 주지 않았으면 꼭 있어야 한다."""
    value = req.get(key, default)
    if not isinstance(value, str):
        raise InputError(f"`{key}`는 문자열이어야 합니다.")
    return value


def _folder(req: _Request) -> str:
    """일을 시킬 때 화면이 보던 폴더."""
    return _text(req, "folder")


def _texts(req: _Request, key: str) -> list[str]:
    values = req.get(key, [])
    if not isinstance(values, list) or not all(isinstance(value, str) for value in values):
        raise InputError(f"`{key}`는 문자열 목록이어야 합니다.")
    return values


def _answer(watcher: FolderWatcher, req: _Request) -> None:
    watcher.answer(
        _folder(req),
        _text(req, "id"),
        _text(req, "choice"),
        name=_text(req, "name", ""),
        items=_texts(req, "items"),
    )


# 요청 경로의 끝 이름마다 하는 일.
FOLDER_ACTIONS: Mapping[str, Callable[[FolderWatcher, _Request], None]] = {
    "answer": _answer,
    "retry": lambda watcher, req: watcher.retry(_folder(req), _texts(req, "paths")),
    "choose": lambda watcher, req: watcher.choose(_folder(req)),
    "open": lambda watcher, _req: watcher.show(),
    "rebuild": lambda watcher, req: watcher.rebuild(_folder(req)),
}

__all__ = ["FOLDER_ACTIONS"]
