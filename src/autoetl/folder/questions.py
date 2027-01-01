"""사용자에게 물을 것만 모은다.

- ``join``: 열이 같은 파일들을 한 표로 이을까.
- ``form``: 표로 보기 어려운 엑셀을 어떻게 할까.
- ``gone``: 폴더에서 지운 파일을 DB와 색인에서도 뺄까.

이 컴퓨터의 AI를 쓸 때는 AI가 정하지 못한 것과, 권한 것을 써도 될지도 묻는다.

- ``type``: 문서의 종류.
- ``date``: 문서의 날짜.
- ``mask``: 개인정보가 들어 있을 수 있는 열을 가릴까.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from hashlib import sha256
from typing import Literal

from autoetl.core.naming import ascii_lower, original_ident
from autoetl.folder.doc_rules import DOCUMENT_TYPES, OTHER, type_label
from autoetl.folder.labels import NO_DATE, column_names
from autoetl.folder.state import (
    FileEntry,
    FolderState,
    Label,
    TableEntry,
    column_key,
    column_subject,
    shown,
)
from autoetl.folder.table_names import base_name, common_name, without_numbers

QuestionKind = Literal["join", "form", "gone", "type", "date", "mask"]

_UNTITLED_RE = re.compile(r"col_\d+")
_GONE_ID = "gone"
_JOIN_CHOICES = (("together", "한 표로 잇기"), ("apart", "따로 두기"))
_FORM_CHOICES = (
    ("table", "표로 넣기"),
    ("document", "문서로 검색하기"),
    ("leave", "넣지 않기"),
)
_GONE_CHOICES = (("remove", "DB와 검색에서 빼기"), ("keep", "그대로 두기"))
_MASK_CHOICES = (("hide", "가리기"), ("show", "그대로 두기"))


@dataclass(frozen=True)
class Choice:
    """고를 수 있는 답 하나."""

    value: str
    label: str


#: 고를 수 있는 문서의 종류.
TYPE_CHOICES = tuple(Choice(key, type_label(key)) for key in (*DOCUMENT_TYPES, OTHER))


@dataclass(frozen=True)
class Question:
    """사용자에게 묻는 것 하나. ``subject``는 답을 기억하는 열쇠다.

    ``gone``의 ``items``는 답할 때 그대로 돌려줄 파일 이름이다. 보여 줄 때만 한글을 합친다.
    ``suggested``는 권하는 답이고, ``suggested_by``는 누가 권하는지다. 없으면 비어 있다.
    ``about``은 사람에게 보일 문서나 열의 이름이다.
    """

    id: str
    kind: QuestionKind
    subject: str
    title: str
    items: tuple[str, ...]
    choices: tuple[Choice, ...]
    suggested_name: str = ""
    suggested: str = ""
    suggested_by: Literal["", "rule", "ai"] = ""
    about: str = ""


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
    found: list[Question] = []
    for key, tables in alike.items():
        if key in answered or not _can_join(tables):
            continue
        # 번호와 날짜만 다른 이름이면 이어지는 파일이다.
        is_series = len({without_numbers(base_name(shown(table.path))) for table in tables}) == 1
        found.append(
            Question(
                id=question_id("join", key),
                kind="join",
                subject=key,
                title=f"열이 같은 표 {len(tables)}개를 한 표로 이을까요?",
                items=tuple(shown(table.label) for table in tables),
                choices=_choices(_JOIN_CHOICES),
                suggested_name=joined_name(tables, taken),
                suggested="together" if is_series else "",
                suggested_by="rule" if is_series else "",
            )
        )
    return found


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


def _offered(label: Label) -> tuple[str, Literal["", "ai"]]:
    """AI가 권한 답. 권하지 않았으면 비어 있다."""
    return (label.value, "ai") if label.standing == "offered" else ("", "")


def _label_questions(state: FolderState, files: Iterable[FileEntry]) -> list[Question]:
    """AI가 정하지 못한 문서의 종류와, 권하기만 한 종류와 날짜."""
    types, dates = state.labels("type"), state.labels("date")
    found: list[Question] = []
    for entry in files:
        if not entry.doc_id:
            continue
        kind, day = types.get(entry.path), dates.get(entry.path)
        if kind is not None and kind.standing in {"offered", "open"}:
            suggested, by = _offered(kind)
            found.append(
                Question(
                    id=question_id("type", entry.path),
                    kind="type",
                    subject=entry.path,
                    title=f"어떤 문서인가요? ({shown(entry.path)})",
                    items=(),
                    choices=TYPE_CHOICES,
                    suggested=suggested,
                    suggested_by=by,
                    about=shown(entry.path),
                )
            )
        if day is not None and day.standing == "offered":
            found.append(
                Question(
                    id=question_id("date", entry.path),
                    kind="date",
                    subject=entry.path,
                    title=f"문서의 날짜가 {day.value}인가요? ({shown(entry.path)})",
                    items=(),
                    choices=_choices([(day.value, "맞음"), (NO_DATE, "날짜 없음")]),
                    suggested=day.value,
                    suggested_by="ai",
                    about=shown(entry.path),
                )
            )
    return found


def _mask_questions(state: FolderState) -> list[Question]:
    """읽는 방법에 따라 개인정보로 보이기도 하고 아니기도 한 열.

    가리기를 끄고 넣은 표는 묻지 않는다. 가리기를 켜고 다시 넣으면 묻는다.
    """
    asked = {key for key, label in state.labels("mask").items() if label.standing == "open"}
    if not asked:
        return []
    names = column_names(state)
    where: dict[str, tuple[str, str, list[str]]] = {}
    plain = {entry.path for entry in state.files().values() if entry.is_plain}
    for table in state.tables():
        if table.path in plain:
            continue
        for column in table.columns:
            subject = column_subject(table.header_key, column)
            if subject in asked:
                label = names.find(table.header_key, column)
                title = shown(column)
                called = f"{title}({label.value})" if label and label.value else title
                _, _, tables = where.setdefault(subject, (subject, called, []))
                tables.append(shown(table.joined or table.name))
    return [
        Question(
            id=question_id("mask", subject),
            kind="mask",
            subject=subject,
            title=f"`{called}` 열에 개인정보가 들어 있을 수 있습니다. 가릴까요?",
            items=tuple(dict.fromkeys(tables)),
            choices=_choices(_MASK_CHOICES),
            about=called,
        )
        for subject, called, tables in where.values()
    ]


def open_questions(state: FolderState) -> list[Question]:
    """아직 답하지 않은 것을 모두 모은다."""
    files = state.files().values()
    return [
        *_join_questions(state),
        *_form_questions(state, files),
        *_gone_question(files),
        *_mask_questions(state),
        *_label_questions(state, files),
    ]


__all__ = [
    "TYPE_CHOICES",
    "Choice",
    "Question",
    "QuestionKind",
    "joined_name",
    "open_questions",
    "question_id",
    "taken_names",
]
