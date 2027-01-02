"""화면의 "내 자료"가 보내는 요청을 자료 폴더를 살피는 일에 잇는다."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import asdict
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


def _answer_labels(watcher: FolderWatcher, req: _Request) -> None:
    answers = req.get("answers")
    if not isinstance(answers, dict) or not all(isinstance(one, str) for one in answers.values()):
        raise InputError("`answers`는 번호마다의 답이어야 합니다.")
    watcher.answer_labels(_folder(req), answers)


def _correct_document(watcher: FolderWatcher, req: _Request) -> None:
    watcher.correct_document(
        _folder(req),
        _text(req, "path"),
        kind=_text(req, "type", ""),
        date=_text(req, "date", ""),
    )


def _correct_table(watcher: FolderWatcher, req: _Request) -> None:
    hide = req.get("hide")
    if hide is not None and not isinstance(hide, bool):
        raise InputError("`hide`는 참이나 거짓이어야 합니다.")
    watcher.correct_table(
        _folder(req),
        _text(req, "table"),
        column=_text(req, "column", ""),
        name=_text(req, "name", ""),
        hide=hide,
    )


# 요청 경로의 끝 이름마다 하는 일. 돌려주는 것이 없으면 그 뒤의 폴더 모습을 답으로 보낸다.
FOLDER_ACTIONS: Mapping[str, Callable[[FolderWatcher, _Request], dict[str, Any] | None]] = {
    "answer": _answer,
    "retry": lambda watcher, req: watcher.retry(_folder(req), _texts(req, "paths")),
    "choose": lambda watcher, req: watcher.choose(_folder(req)),
    "open": lambda watcher, _req: watcher.show(),
    "rebuild": lambda watcher, req: watcher.rebuild(_folder(req)),
    "answer-labels": _answer_labels,
    "correct-document": _correct_document,
    "correct-table": _correct_table,
    "offer-ai": lambda watcher, req: asdict(watcher.offer_ai(_text(req, "url", ""))),
    "use-ai": lambda watcher, req: watcher.use_ai(_text(req, "url"), _text(req, "model")),
    "get-ai": lambda watcher, req: watcher.get_ai(_text(req, "model")),
    "drop-ai": lambda watcher, _req: watcher.drop_ai(),
    "remove-ai-files": lambda watcher, _req: watcher.remove_ai_files(),
    "ask-ai-again": lambda watcher, _req: watcher.ask_again(),
}

__all__ = ["FOLDER_ACTIONS"]
