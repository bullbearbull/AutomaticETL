"""사용자에게 물을 것만 모은다. 묻는 것은 세 가지다.

- ``join``: 열이 같은 파일들을 한 표로 이을까.
- ``form``: 표로 보기 어려운 엑셀을 어떻게 할까.
- ``gone``: 폴더에서 지운 파일을 DB와 색인에서도 뺄까.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from hashlib import sha256
from typing import Literal

from autoetl.core.naming import ascii_lower, original_ident
from autoetl.folder.state import FileEntry, FolderState, TableEntry, column_key, shown
from autoetl.folder.table_names import base_name, common_name

QuestionKind = Literal["join", "form", "gone"]

_UNTITLED_RE = re.compile(r"col_\d+")
_GONE_ID = "gone"
_JOIN_CHOICES = (("together", "한 표로 잇기"), ("apart", "따로 두기"))
_FORM_CHOICES = (
    ("table", "표로 넣기"),
    ("document", "문서로 검색하기"),
    ("leave", "넣지 않기"),
)
_GONE_CHOICES = (("remove", "DB와 검색에서 빼기"), ("keep", "그대로 두기"))


@dataclass(frozen=True)
class Choice:
    """고를 수 있는 답 하나."""

    value: str
    label: str


@dataclass(frozen=True)
class Question:
    """사용자에게 묻는 것 하나. ``subject``는 답을 기억하는 열쇠다.

    ``gone``의 ``items``는 답할 때 그대로 돌려줄 파일 이름이다. 보여 줄 때만 한글을 합친다.
    """

    id: str
    kind: QuestionKind
    subject: str
    title: str
    items: tuple[str, ...]
    choices: tuple[Choice, ...]
    suggested_name: str = ""


def question_id(kind: QuestionKind, subject: str) -> str:
    """짧고 바뀌지 않는 번호."""
    return f"{kind}-{sha256(subject.encode('utf-8', 'surrogatepass')).hexdigest()[:6]}"


def _choices(pairs: Iterable[tuple[str, str]]) -> tuple[Choice, ...]:
    return tuple(Choice(value, label) for value, label in pairs)


def _can_join(tables: Collection[TableEntry]) -> bool:
    columns = next(iter(tables)).columns
    titled = {column_key(name) for name in columns if not _UNTITLED_RE.fullmatch(name)}
    # 대소문자만 다른 제목이 함께 있으면 어느 열끼리 이을지 알 수 없다.
    alike = len({column_key(name) for name in columns}) < len(columns)
    return len(tables) > 1 and len(titled) > 1 and not alike


def joined_name(tables: Collection[TableEntry], taken: Collection[str], given: str = "") -> str:
    """이은 표의 이름. 정해 주지 않으면 파일 이름에서 같은 낱말을 쓴다."""
    names = [base_name(table.path) for table in tables]
    raw = given.strip() or common_name(names) or f"{names[0]}_모음"
    if not given and ascii_lower(raw) in set(map(ascii_lower, taken)):
        raw = f"{raw}_전체"
    return original_ident(raw, kind="table", used=set(taken))


def taken_names(state: FolderState) -> set[str]:
    """이미 쓰는 표 이름. 이은 표의 이름도 들어 있다."""
    return {table.name for table in state.tables()} | {
        joined.name for joined in state.joins().values()
    }


def _join_questions(state: FolderState) -> list[Question]:
    answered = state.answers("join")
    alike: dict[str, list[TableEntry]] = {}
    for table in state.tables():
        alike.setdefault(table.header_key, []).append(table)
    taken = taken_names(state)
    return [
        Question(
            id=question_id("join", key),
            kind="join",
            subject=key,
            title=f"열이 같은 표 {len(tables)}개를 한 표로 이을까요?",
            items=tuple(shown(table.label) for table in tables),
            choices=_choices(_JOIN_CHOICES),
            suggested_name=joined_name(tables, taken),
        )
        for key, tables in alike.items()
        if key not in answered and _can_join(tables)
    ]


def _form_questions(state: FolderState, files: Iterable[FileEntry]) -> list[Question]:
    answered = state.answers("form")
    return [
        Question(
            id=question_id("form", entry.path),
            kind="form",
            subject=entry.path,
            title=f"표로 보기 어려운 엑셀입니다. 어떻게 할까요? ({shown(entry.path)})",
            items=tuple(map(shown, entry.forms)),
            choices=_choices(_FORM_CHOICES),
        )
        for entry in files
        if entry.forms and entry.path not in answered
    ]


def _gone_question(files: Iterable[FileEntry]) -> list[Question]:
    gone = [entry.path for entry in files if entry.gone and not entry.kept]
    if not gone:
        return []
    return [
        Question(
            id=_GONE_ID,
            kind="gone",
            subject="",
            title=f"폴더에서 없어진 파일 {len(gone)}개를 DB와 검색에서도 뺄까요?",
            items=tuple(gone),
            choices=_choices(_GONE_CHOICES),
        )
    ]


def open_questions(state: FolderState) -> list[Question]:
    """아직 답하지 않은 것을 모두 모은다."""
    files = state.files().values()
    return [*_join_questions(state), *_form_questions(state, files), *_gone_question(files)]


__all__ = [
    "Choice",
    "Question",
    "QuestionKind",
    "joined_name",
    "open_questions",
    "question_id",
    "taken_names",
]
