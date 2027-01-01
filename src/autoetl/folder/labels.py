"""문서와 표, 열에 붙이는 이름표. 규칙, AI, 사용자의 순서로 정한다.

- 규칙이 정한 것은 AI에게 묻지 않고, AI의 답으로 바꾸지 않는다.
- 사용자가 정한 것은 언제나 먼저 쓴다. 비슷한 문서와 제목이 같은 열에도 그대로 쓴다.
- 이름표는 보여 줄 때만 쓴다. DB의 표 이름과 열 이름은 바꾸지 않는다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from hashlib import sha256
from pathlib import Path, PurePosixPath

from autoetl.core.errors import InputError
from autoetl.folder.doc_rules import (
    date_by_rule,
    find_dates,
    text_lines,
    type_by_rule,
    type_key,
)
from autoetl.folder.documents import DocumentEnds, read_ends
from autoetl.folder.masking import by_key
from autoetl.folder.state import (
    FileEntry,
    FolderState,
    Label,
    LabelStanding,
    TableEntry,
    column_key,
    column_subject,
    shown,
)
from autoetl.folder.table_names import without_numbers

#: 가리기 이름표의 값. 키로 쓰는 열도 가려지는 방법이라야 한다.
HIDE = "hash"
SHOW = "none"
NO_DATE = "none"

_LONGEST_NAME = 40
_HANGUL_RE = re.compile(r"[가-힣]")
_LETTER_RE = re.compile(r"[^\W\d_]")
_UNTITLED_RE = re.compile(r"col_\d+")
_FEWEST_LETTERS = 2


def needs_name(name: str) -> bool:
    """`CUST_NM`처럼 한글이 없어 읽기 어려운 이름인가. 제목이 없던 열은 읽을 것도 없다."""
    plain = shown(name)
    if _HANGUL_RE.search(plain) or _UNTITLED_RE.fullmatch(plain):
        return False
    return _LETTER_RE.search(plain) is not None


def series_of(path: str, text: str) -> str:
    """비슷한 문서를 알아보는 값. 번호와 날짜를 뺀 파일 이름과 첫 줄이 같으면 같다.

    `견적_0312.pdf`와 `견적_0401.pdf`처럼 이어지는 문서만 같게 본다. 이름이나 첫 줄에 글자가
    거의 없으면 비슷한지 알 수 없어 비운다.
    """
    lines = text_lines(text)
    parts = [PurePosixPath(shown(path)).stem, lines[0] if lines else ""]
    letters = ["".join(_LETTER_RE.findall(without_numbers(part))).casefold() for part in parts]
    if any(len(part) < _FEWEST_LETTERS for part in letters):
        return ""
    return sha256("/".join(letters).encode()).hexdigest()[:16]


# 규칙으로 정하기


def _is_current(label: Label | None, entry: FileEntry) -> bool:
    return label is not None and (label.made_by == "user" or label.basis == entry.sha256)


def _type_label(entry: FileEntry, ends: DocumentEnds, learned: dict[str, Label]) -> Label:
    series = series_of(entry.path, ends.head)
    before = learned.get(series)
    value = before.value if before else type_by_rule(ends.head)
    standing: LabelStanding = "used" if value else "waiting"
    return Label(
        "type",
        entry.path,
        value or "",
        made_by="rule",
        standing=standing,
        basis=entry.sha256,
        series=series,
    )


def _date_label(entry: FileEntry, ends: DocumentEnds) -> Label:
    dates = find_dates(f"{ends.head}\n{ends.tail}")
    value = date_by_rule(dates)
    # 날짜가 여럿이라 고르지 못했으면 AI를 기다린다.
    otherwise: LabelStanding = "waiting" if dates else "none"
    standing: LabelStanding = "used" if value else otherwise
    return Label(
        "date",
        entry.path,
        value or "",
        made_by="rule",
        standing=standing,
        basis=entry.sha256,
    )


def label_by_rules(state: FolderState, documents_db: Path) -> None:
    """새로 넣었거나 내용이 바뀐 문서의 종류와 날짜를 규칙으로 정한다."""
    types, dates = state.labels("type"), state.labels("date")
    due = [
        entry
        for entry in state.files().values()
        # 바뀐 내용을 읽지 못한 문서는 색인에 앞의 내용이 있다. 읽은 뒤에 정한다.
        if entry.doc_id
        and entry.status == "done"
        and not all(_is_current(labels.get(entry.path), entry) for labels in (types, dates))
    ]
    if not due:
        return
    learned = state.labels("type_like")
    texts = read_ends(documents_db, [entry.doc_id for entry in due])
    made: list[Label] = []
    for entry in due:
        ends = texts.get(entry.doc_id)
        if ends is None:
            continue
        if not _is_current(types.get(entry.path), entry):
            made.append(_type_label(entry, ends, learned))
        if not _is_current(dates.get(entry.path), entry):
            made.append(_date_label(entry, ends))
    state.save_labels(made)


# 이름표 찾기


@dataclass(frozen=True)
class ColumnNames:
    """열에 붙인 이름. 그 표에서 정한 것이 먼저고, 제목이 같은 열에서 배운 것이 다음이다."""

    by_subject: dict[str, Label]
    learned: dict[str, Label]

    def find(self, header: str, column: str) -> Label | None:
        """열에 붙인 이름표. 아직 묻지 않았으면 ``None``."""
        own = self.by_subject.get(column_subject(header, column))
        if own is not None and own.made_by == "user":
            return own
        return self.learned.get(column_key(column)) or own


def column_names(state: FolderState) -> ColumnNames:
    """열에 붙인 이름을 한 번에 읽는다."""
    return ColumnNames(state.labels("column"), state.labels("column_like"))


def added_masking(state: FolderState) -> dict[str, dict[str, str]]:
    """규칙 말고 이름표로 더 가릴 열. 열 제목이 같은 표(`header_key`)마다 모은다."""
    found: dict[str, dict[str, str]] = {}
    for label in state.labels("mask").values():
        if label.standing == "used" and label.value == HIDE:
            header, _, column = label.subject.partition("/")
            found.setdefault(header, {})[column] = HIDE
    return found


# 사용자가 정하기


def _plain_name(name: str) -> str:
    plain = " ".join(shown(name).split())
    if not plain or len(plain) > _LONGEST_NAME:
        raise InputError(f"이름은 1글자에서 {_LONGEST_NAME}글자까지 적어 주세요.")
    return plain


def _known_document(state: FolderState, path: str) -> FileEntry:
    entry = state.file(path)
    if entry is None or not entry.doc_id:
        raise InputError(f"색인에 넣은 문서가 아닙니다: {shown(path)}")
    return entry


def set_type(state: FolderState, path: str, said: str) -> None:
    """문서의 종류를 사용자가 정한 것으로 바꾸고, 비슷한 문서에도 쓴다."""
    entry = _known_document(state, path)
    key = type_key(said)
    if key is None:
        raise InputError(f"그런 문서 종류가 없습니다: {said}")
    before = state.label("type", path)
    series = before.series if before else ""
    label = Label("type", path, key, made_by="user", basis=entry.sha256, series=series)
    if not series:
        state.save_labels([label])
        return
    state.save_labels([label, Label("type_like", series, key, made_by="user")])
    state.label_series(series, key)


def set_date(state: FolderState, path: str, said: str) -> None:
    """문서의 날짜를 사용자가 정한 것으로 바꾼다. ``none``이면 날짜가 없는 문서다."""
    entry = _known_document(state, path)
    value = ""
    if said != NO_DATE:
        try:
            value = date.fromisoformat(said).isoformat()
        except ValueError:
            raise InputError("날짜는 2031-03-05처럼 적어 주세요.") from None
    standing: LabelStanding = "used" if value else "none"
    state.save_labels([Label("date", path, value, "user", standing, basis=entry.sha256)])


def tables_called(state: FolderState, name: str) -> list[TableEntry]:
    """DB의 표 이름으로 찾은 표. 이은 표면 거기 든 파일마다 하나씩이다."""
    wanted = shown(name)
    return [table for table in state.tables() if shown(table.joined or table.name) == wanted]


def set_table_name(state: FolderState, name: str, said: str) -> None:
    """표의 이름표를 사용자가 정한 것으로 바꾼다."""
    (table, *_) = _known(state, name)
    label = Label("table", table.joined or table.name, _plain_name(said), made_by="user")
    state.save_labels([label])


def set_column_name(state: FolderState, name: str, column: str, said: str) -> None:
    """열의 이름표를 사용자가 정한 것으로 바꾸고, 제목이 같은 다른 표의 열에도 쓴다."""
    table, title = _known_column(state, name, column)
    plain = _plain_name(said)
    subject = column_subject(table.header_key, title)
    state.save_labels(
        [
            Label("column", subject, plain, made_by="user"),
            Label("column_like", column_key(title), plain, made_by="user"),
        ]
    )


def set_masking(state: FolderState, header: str, column: str, *, hide: bool) -> None:
    """규칙이 가리지 않은 열을 가릴지 정한다. 다음에 살필 때 그 표에 쓴다."""
    if not hide:
        _stop_hiding(state, header, column_key(column))
    value = HIDE if hide else SHOW
    state.save_labels([Label("mask", column_subject(header, column), value, made_by="user")])


def _stop_hiding(state: FolderState, header: str, key: str) -> None:
    """이은 표의 기록에서 더 가린 열을 뺀다. 남겨 두면 다시 읽은 파일도 그대로 가린다."""
    if key not in added_masking(state).get(header, {}):
        return
    tables = [table for table in state.tables() if table.header_key == header]
    gone = {entry.path for entry in state.files().values() if entry.gone}
    if any(table.path in gone and key in by_key(table.masking) for table in tables):
        raise InputError(
            "폴더에서 없어진 파일은 다시 읽을 수 없어, 가린 값을 되돌릴 수 없습니다. "
            "없어진 파일을 먼저 DB에서 빼 주세요."
        )
    joined = state.joins().get(header)
    if joined is None:
        return
    members = [table for table in tables if table.joined]
    state.save_join(joined.having(masking=_without(joined.masking, key)))
    state.save_masking(member.having(masking=_without(member.masking, key)) for member in members)


def _without(masking: dict[str, str], key: str) -> dict[str, str]:
    return {name: policy for name, policy in masking.items() if column_key(name) != key}


def _known(state: FolderState, name: str) -> list[TableEntry]:
    tables = tables_called(state, name)
    if not tables:
        raise InputError(f"그런 표가 없습니다: {name}")
    return tables


def _known_column(state: FolderState, name: str, column: str) -> tuple[TableEntry, str]:
    wanted = column_key(column)
    for table in _known(state, name):
        for title in table.columns:
            if column_key(title) == wanted:
                return table, title
    raise InputError(f"`{shown(name)}` 표에 그런 열이 없습니다: {column}")


def hide_column(state: FolderState, name: str, column: str, *, hide: bool) -> None:
    """표 이름과 열 제목으로 골라 가릴지 정한다."""
    table, title = _known_column(state, name, column)
    header, key = table.header_key, column_key(title)
    hidden = {column_key(one) for member in _known(state, name) for one in member.masking}
    if not hide and key in hidden and key not in added_masking(state).get(header, {}):
        raise InputError(
            "규칙이 개인정보로 본 열은 하나씩 풀 수 없습니다. 모두 그대로 넣으려면 "
            "`autoetl folder set --no-mask-pii`를 써 주세요."
        )
    set_masking(state, header, title, hide=hide)


__all__ = [
    "HIDE",
    "NO_DATE",
    "SHOW",
    "ColumnNames",
    "added_masking",
    "column_names",
    "hide_column",
    "label_by_rules",
    "needs_name",
    "series_of",
    "set_column_name",
    "set_date",
    "set_masking",
    "set_table_name",
    "set_type",
    "tables_called",
]
