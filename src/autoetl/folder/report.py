"""자료 폴더를 정리한 결과를 화면과 명령에 보여 줄 모양으로 모은다."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from autoetl.folder.doc_rules import type_label
from autoetl.folder.labels import HIDE, ColumnNames, column_names
from autoetl.folder.places import Workspace
from autoetl.folder.questions import Question, open_questions, question_id
from autoetl.folder.state import (
    FileEntry,
    FolderState,
    Label,
    LabelMaker,
    TableEntry,
    column_key,
    column_subject,
    shown,
)


@dataclass(frozen=True)
class NameTag:
    """붙인 이름표 하나와 누가 붙였는지. ``value``는 사람에게 보일 말이다."""

    value: str
    made_by: LabelMaker


@dataclass(frozen=True)
class ColumnReport:
    """읽기 쉬운 이름을 붙였거나, 이름표로 더 가리는 열."""

    name: str
    label: NameTag | None = None
    is_hidden: bool = False
    # 규칙이 아니라 AI나 사용자가 가리기로 한 열이면 누가 정했는지.
    hidden_by: LabelMaker | None = None


@dataclass(frozen=True)
class TableReport:
    """DB의 표 하나와 거기 든 파일."""

    name: str
    files: tuple[str, ...]
    rows: int
    # 읽었지만 담지 못해 따로 적어 둔 행의 수.
    held_rows: int
    masked_columns: tuple[str, ...]
    label: NameTag | None = None
    columns: tuple[ColumnReport, ...] = ()


@dataclass(frozen=True)
class FileReport:
    """파일 하나와 알릴 말.

    ``path``는 디스크에 있는 이름 그대로여서 답할 때 그대로 쓴다. 보여 줄 때만 한글을 합친다.
    """

    path: str
    note: str = ""
    # 다시 읽게 하면 들어갈 수도 있는 파일인지. 읽지 못하는 형식은 다시 해도 같다.
    can_retry: bool = False


@dataclass(frozen=True)
class DocumentReport(FileReport):
    """색인에 넣은 문서 하나. 아직 정하지 못한 종류와 날짜는 ``None``이다."""

    type: NameTag | None = None
    date: NameTag | None = None


@dataclass(frozen=True)
class AnswerReport:
    """열이 같은 파일들을 어떻게 하기로 했는지. ``id``로 다시 고를 수 있다."""

    id: str
    choice: str
    tables: tuple[str, ...]


@dataclass(frozen=True)
class FolderReport:
    """자료 폴더의 지금 모습. 경로는 모두 자료 폴더에서부터의 경로다."""

    folder: str
    data_db: str
    documents_db: str
    tables: tuple[TableReport, ...]
    documents: tuple[DocumentReport, ...]
    questions: tuple[Question, ...]
    not_loaded: tuple[FileReport, ...]
    waiting: tuple[FileReport, ...]
    copies: tuple[FileReport, ...]
    kept: tuple[FileReport, ...]
    answers: tuple[AnswerReport, ...]


def _tag(label: Label | None) -> NameTag | None:
    """쓰고 있는 이름표만 보여 준다. 권하기만 한 것은 확인할 것에 나온다."""
    if label is None or label.standing != "used" or not label.value:
        return None
    value = type_label(label.value) if label.kind == "type" else label.value
    return NameTag(value, label.made_by)


def _columns(
    table: TableEntry, names: ColumnNames, masks: dict[str, Label]
) -> tuple[ColumnReport, ...]:
    """읽을 이름이 따로 있거나, 규칙이 아니라 이름표로 가리는 열만 모은다."""
    hidden = {column_key(column) for column in table.masking}
    found: list[ColumnReport] = []
    for column in table.columns:
        label = _tag(names.find(table.header_key, column))
        mask = masks.get(column_subject(table.header_key, column))
        # 가리기로 했어도 아직 다시 읽지 않은 표의 열은 가렸다고 하지 않는다.
        is_hidden = column_key(column) in hidden
        hides = is_hidden and mask is not None and mask.value == HIDE
        if label or hides:
            hidden_by = mask.made_by if mask is not None and hides else None
            found.append(ColumnReport(shown(column), label, is_hidden, hidden_by))
    return tuple(found)


def _tables(state: FolderState) -> tuple[TableReport, ...]:
    together: dict[str, list[TableEntry]] = {}
    for table in state.tables():
        together.setdefault(table.joined or table.name, []).append(table)
    called, masks = state.labels("table"), state.labels("mask")
    names = column_names(state)
    return tuple(
        TableReport(
            name=name,
            files=tuple(shown(member.label) for member in members),
            rows=sum(member.rows for member in members),
            held_rows=sum(member.held_rows for member in members),
            masked_columns=tuple(dict.fromkeys(key for one in members for key in one.masking)),
            label=_tag(called.get(name)),
            columns=_columns(members[0], names, masks),
        )
        for name, members in sorted(together.items())
    )


def _answers(state: FolderState) -> tuple[AnswerReport, ...]:
    alike: dict[str, list[str]] = {}
    for table in state.tables():
        alike.setdefault(table.header_key, []).append(shown(table.joined or table.name))
    return tuple(
        AnswerReport(question_id("join", key), choice, tuple(dict.fromkeys(alike[key])))
        for key, choice in state.answers("join").items()
        if key in alike
    )


def _documents(state: FolderState, files: Iterable[FileEntry]) -> tuple[DocumentReport, ...]:
    types, dates = state.labels("type"), state.labels("date")
    return tuple(
        DocumentReport(
            entry.path,
            " ".join(entry.notes),
            type=_tag(types.get(entry.path)),
            date=_tag(dates.get(entry.path)),
        )
        for entry in files
        if entry.doc_id
    )


def _listed(files: Iterable[FileEntry], *statuses: str) -> tuple[FileReport, ...]:
    return tuple(
        FileReport(entry.path, entry.reason, can_retry=entry.status == "failed")
        for entry in files
        if entry.status in statuses
    )


def folder_report(workspace: Workspace) -> FolderReport:
    """지금까지 넣은 것과 물을 것을 모은다. 폴더를 다시 살피지는 않는다."""
    with FolderState(workspace.state_db) as state:
        files = list(state.files().values())
        return FolderReport(
            folder=str(workspace.folder),
            data_db=str(workspace.data_db),
            documents_db=str(workspace.documents_db),
            tables=_tables(state),
            documents=_documents(state, files),
            questions=tuple(open_questions(state)),
            not_loaded=_listed(files, "failed", "unsupported"),
            waiting=_listed(files, "reading", "retry"),
            copies=tuple(
                FileReport(entry.path, shown(entry.duplicate_of))
                for entry in files
                if entry.status == "duplicate"
            ),
            kept=tuple(FileReport(entry.path) for entry in files if entry.kept),
            answers=_answers(state),
        )


__all__ = [
    "AnswerReport",
    "ColumnReport",
    "DocumentReport",
    "FileReport",
    "FolderReport",
    "NameTag",
    "TableReport",
    "folder_report",
]
