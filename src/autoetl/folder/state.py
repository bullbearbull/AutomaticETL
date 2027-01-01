"""어느 파일을 언제 어떻게 넣었는지와 사용자의 답을 적어 두는 작은 SQLite 파일."""

from __future__ import annotations

import json
import sqlite3
import unicodedata
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from typing import Any, Literal

FileStatus = Literal["reading", "done", "asking", "failed", "retry", "duplicate", "unsupported"]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
    path TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    size INTEGER NOT NULL,
    mtime_ns INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    status TEXT NOT NULL,
    reason TEXT NOT NULL,
    notes_json TEXT NOT NULL,
    duplicate_of TEXT NOT NULL,
    forms_json TEXT NOT NULL,
    attempts INTEGER NOT NULL,
    doc_id TEXT NOT NULL,
    made_with TEXT NOT NULL,
    gone INTEGER NOT NULL,
    kept INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS files_by_content ON files (sha256);
CREATE TABLE IF NOT EXISTS tables (
    path TEXT NOT NULL,
    part TEXT NOT NULL,
    name TEXT NOT NULL,
    label TEXT NOT NULL,
    dataset_id TEXT NOT NULL,
    columns_json TEXT NOT NULL,
    masking_json TEXT NOT NULL,
    row_count INTEGER NOT NULL,
    held_rows INTEGER NOT NULL,
    joined TEXT NOT NULL,
    PRIMARY KEY (path, part)
);
CREATE TABLE IF NOT EXISTS joins (
    header_key TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    source_column TEXT NOT NULL,
    columns_json TEXT NOT NULL,
    masking_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS answers (
    kind TEXT NOT NULL,
    subject TEXT NOT NULL,
    choice TEXT NOT NULL,
    PRIMARY KEY (kind, subject)
);
CREATE TABLE IF NOT EXISTS labels (
    kind TEXT NOT NULL,
    subject TEXT NOT NULL,
    value TEXT NOT NULL,
    made_by TEXT NOT NULL,
    standing TEXT NOT NULL,
    model TEXT NOT NULL,
    basis TEXT NOT NULL,
    series TEXT NOT NULL,
    PRIMARY KEY (kind, subject)
);
"""

#: 이름표를 붙이는 것. ``type``과 ``date``는 문서(경로)에, ``table``은 표(이름)에,
#: ``column``과 ``mask``는 열(`column_subject`)에 붙인다. 끝의 둘은 사용자가 고친 것에서 배운
#: 것으로, 비슷한 문서(`series`)의 종류와 제목이 같은 열의 이름이다.
LabelKind = Literal["type", "date", "table", "column", "mask", "type_like", "column_like"]
LabelMaker = Literal["rule", "ai", "user"]
#: ``used``: 쓰고 있다. ``offered``: AI가 권했고 사용자가 확인하지 않았다. ``open``: 사용자에게
#: 묻는다. ``none``: 붙일 것이 없다. ``waiting``: 규칙으로 정하지 못해 AI를 기다린다.
LabelStanding = Literal["used", "offered", "open", "none", "waiting"]


#: 가리기를 끄고 넣은 파일의 ``made_with``는 이 말로 끝난다.
PLAIN = "plain"

_OF_DOCUMENT = "kind IN ('type', 'date') AND subject = ?"


def shown(name: str) -> str:
    """화면에 보일 이름. 맥에서 자음과 모음이 나뉜 한글을 합친다."""
    return unicodedata.normalize("NFC", name)


def column_key(name: str) -> str:
    """열 제목을 견줄 때 쓰는 글자. 앞뒤 빈칸과 영어 대소문자는 가리지 않는다."""
    return " ".join(shown(name).split()).casefold()


def column_subject(header: str, column: str) -> str:
    """이름표에서 열 하나를 가리키는 말. 열 제목이 같은 표끼리는 같은 열로 본다."""
    return f"{header}/{column_key(column)}"


def header_key(columns: Iterable[str]) -> str:
    """열 제목이 같은 표를 알아보는 값. 열의 순서는 가리지 않는다."""
    keys = sorted(column_key(column) for column in columns)
    return sha256(json.dumps(keys, ensure_ascii=False).encode()).hexdigest()[:16]


@dataclass(frozen=True)
class FileEntry:
    """폴더의 파일 하나를 어떻게 했는지."""

    path: str
    kind: str
    size: int = -1
    mtime_ns: int = -1
    sha256: str = ""
    status: FileStatus = "reading"
    reason: str = ""
    notes: tuple[str, ...] = ()
    duplicate_of: str = ""
    # 표로 보기 어려워 넣지 않은 시트의 이름.
    forms: tuple[str, ...] = ()
    attempts: int = 0
    doc_id: str = ""
    # 어떤 방법으로 넣었는지. 방법이 바뀌면 파일이 그대로여도 다시 넣는다.
    made_with: str = ""
    gone: bool = False
    kept: bool = False

    @property
    def is_plain(self) -> bool:
        """개인정보 가리기를 끄고 넣은 파일인가."""
        return self.made_with.endswith(f":{PLAIN}")

    def having(self, **changes: Any) -> FileEntry:
        """몇 칸만 바꾼 새 기록."""
        values: dict[str, Any] = {**vars(self), **changes}
        return FileEntry(**values)


@dataclass(frozen=True)
class TableEntry:
    """파일에서 만든 표 하나. ``joined``가 있으면 그 표에 이어져 있다."""

    path: str
    part: str
    name: str
    # 이은 표에서 이 파일의 행을 알아보는 글자.
    label: str
    dataset_id: str
    columns: tuple[str, ...] = ()
    masking: dict[str, str] = field(default_factory=dict)
    rows: int = 0
    held_rows: int = 0
    joined: str = ""

    @property
    def header_key(self) -> str:
        """열 제목이 같은 표끼리 같은 값."""
        return header_key(self.columns)

    def having(self, **changes: Any) -> TableEntry:
        """몇 칸만 바꾼 새 기록."""
        values: dict[str, Any] = {**vars(self), **changes}
        return TableEntry(**values)


@dataclass(frozen=True)
class JoinedTable:
    """열이 같은 파일들을 이은 표."""

    header_key: str
    name: str
    source_column: str
    # 열 제목(`column_key`)마다 DB의 열 이름과 가리는 방법.
    columns: dict[str, str] = field(default_factory=dict)
    masking: dict[str, str] = field(default_factory=dict)

    def having(self, **changes: Any) -> JoinedTable:
        """몇 칸만 바꾼 새 기록."""
        values: dict[str, Any] = {**vars(self), **changes}
        return JoinedTable(**values)


@dataclass(frozen=True)
class Label:
    """문서나 표, 열에 붙인 이름표 하나."""

    kind: LabelKind
    subject: str
    value: str = ""
    made_by: LabelMaker = "ai"
    standing: LabelStanding = "used"
    # 답한 모델. 다른 모델로 바꾸면 사용자가 확인하지 않은 것을 다시 묻는다.
    model: str = ""
    # 무엇을 보고 붙였는지. 문서는 내용의 해시다.
    basis: str = ""
    # 비슷한 문서끼리 같은 값. 알 수 없으면 비운다.
    series: str = ""

    def having(self, **changes: Any) -> Label:
        """몇 칸만 바꾼 새 이름표."""
        values: dict[str, Any] = {**vars(self), **changes}
        return Label(**values)


def _dump(value: object) -> str:
    return json.dumps(value, ensure_ascii=False)


def _is_settled_by_rule(label: Label) -> bool:
    return label.made_by == "rule" and label.standing != "waiting"


def _file_from(row: sqlite3.Row) -> FileEntry:
    values: dict[str, Any] = dict(row)
    values["notes"] = tuple(json.loads(values.pop("notes_json")))
    values["forms"] = tuple(json.loads(values.pop("forms_json")))
    values["gone"] = bool(values["gone"])
    values["kept"] = bool(values["kept"])
    return FileEntry(**values)


def _table_from(row: sqlite3.Row) -> TableEntry:
    values: dict[str, Any] = dict(row)
    values["columns"] = tuple(json.loads(values.pop("columns_json")))
    values["masking"] = json.loads(values.pop("masking_json"))
    values["rows"] = values.pop("row_count")
    return TableEntry(**values)


class FolderState:
    """상태 파일을 읽고 쓴다. 고친 것은 부를 때마다 바로 디스크에 남는다."""

    def __init__(self, path: Path) -> None:
        self._conn = sqlite3.connect(path, timeout=30, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(_SCHEMA)

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> FolderState:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    @contextmanager
    def _writing(self) -> Iterator[sqlite3.Connection]:
        # 빠져나올 때 연결이 스스로 마치고, 오류로 나오면 되돌린다.
        with self._conn:
            self._conn.execute("BEGIN IMMEDIATE")
            yield self._conn

    def _put(self, table: str, values: dict[str, object]) -> None:
        names = ", ".join(values)
        marks = ", ".join("?" for _ in values)
        self._conn.execute(
            f"INSERT OR REPLACE INTO {table} ({names}) VALUES ({marks})", tuple(values.values())
        )

    # 파일

    def files(self) -> dict[str, FileEntry]:
        rows = self._conn.execute("SELECT * FROM files ORDER BY path").fetchall()
        return {entry.path: entry for entry in map(_file_from, rows)}

    def file(self, path: str) -> FileEntry | None:
        row = self._conn.execute("SELECT * FROM files WHERE path = ?", (path,)).fetchone()
        return None if row is None else _file_from(row)

    def same_content(self, digest: str) -> list[FileEntry]:
        """내용이 같은 파일의 기록."""
        rows = self._conn.execute("SELECT * FROM files WHERE sha256 = ? ORDER BY path", (digest,))
        return list(map(_file_from, rows.fetchall()))

    def save_file(self, entry: FileEntry) -> None:
        self._put(
            "files",
            {
                "path": entry.path,
                "kind": entry.kind,
                "size": entry.size,
                "mtime_ns": entry.mtime_ns,
                "sha256": entry.sha256,
                "status": entry.status,
                "reason": entry.reason,
                "notes_json": _dump(entry.notes),
                "duplicate_of": entry.duplicate_of,
                "forms_json": _dump(entry.forms),
                "attempts": entry.attempts,
                "doc_id": entry.doc_id,
                "made_with": entry.made_with,
                "gone": int(entry.gone),
                "kept": int(entry.kept),
            },
        )

    def forget_file(self, path: str) -> None:
        with self._writing() as conn:
            conn.execute("DELETE FROM tables WHERE path = ?", (path,))
            conn.execute("DELETE FROM files WHERE path = ?", (path,))
            conn.execute("DELETE FROM answers WHERE kind = 'form' AND subject = ?", (path,))
            conn.execute(f"DELETE FROM labels WHERE {_OF_DOCUMENT}", (path,))

    def move_file(self, old: str, new: str) -> None:
        """이름이 바뀌거나 옮겨진 파일의 기록을 새 경로로 옮긴다."""
        with self._writing() as conn:
            for table in ("tables", "files"):
                conn.execute(f"DELETE FROM {table} WHERE path = ?", (new,))
                conn.execute(f"UPDATE {table} SET path = ? WHERE path = ?", (new, old))
            conn.execute(
                "UPDATE OR REPLACE answers SET subject = ? WHERE kind = 'form' AND subject = ?",
                (new, old),
            )
            conn.execute(
                f"UPDATE OR REPLACE labels SET subject = ? WHERE {_OF_DOCUMENT}", (new, old)
            )

    def redo(self, paths: Iterable[str]) -> None:
        """파일이 그대로여도 다음에 다시 넣게 한다."""
        with self._writing() as conn:
            conn.executemany(
                "UPDATE files SET made_with = '', attempts = 0 WHERE path = ?",
                [(path,) for path in paths],
            )

    # 표

    def tables(self, path: str | None = None) -> list[TableEntry]:
        where, given = ("", ()) if path is None else (" WHERE path = ?", (path,))
        rows = self._conn.execute(f"SELECT * FROM tables{where} ORDER BY path, rowid", given)
        return [_table_from(row) for row in rows.fetchall()]

    def save_tables(self, path: str, tables: Iterable[TableEntry]) -> None:
        """한 파일에서 만든 표의 기록을 모두 바꾼다."""
        with self._writing() as conn:
            conn.execute("DELETE FROM tables WHERE path = ?", (path,))
            for table in tables:
                self._put(
                    "tables",
                    {
                        "path": path,
                        "part": table.part,
                        "name": table.name,
                        "label": table.label,
                        "dataset_id": table.dataset_id,
                        "columns_json": _dump(table.columns),
                        "masking_json": _dump(table.masking),
                        "row_count": table.rows,
                        "held_rows": table.held_rows,
                        "joined": table.joined,
                    },
                )

    def mark_joined(self, tables: Iterable[TableEntry], joined: str) -> None:
        with self._writing() as conn:
            conn.executemany(
                "UPDATE tables SET joined = ? WHERE path = ? AND part = ?",
                [(joined, table.path, table.part) for table in tables],
            )

    def save_masking(self, tables: Iterable[TableEntry]) -> None:
        """이미 넣은 표에서 가리는 열이 늘어난 것을 적는다."""
        with self._writing() as conn:
            conn.executemany(
                "UPDATE tables SET masking_json = ? WHERE path = ? AND part = ?",
                [(_dump(table.masking), table.path, table.part) for table in tables],
            )

    # 이은 표와 답

    def joins(self) -> dict[str, JoinedTable]:
        rows = self._conn.execute("SELECT * FROM joins ORDER BY name").fetchall()
        return {
            row["header_key"]: JoinedTable(
                header_key=row["header_key"],
                name=row["name"],
                source_column=row["source_column"],
                columns=json.loads(row["columns_json"]),
                masking=json.loads(row["masking_json"]),
            )
            for row in rows
        }

    def save_join(self, joined: JoinedTable) -> None:
        self._put(
            "joins",
            {
                "header_key": joined.header_key,
                "name": joined.name,
                "source_column": joined.source_column,
                "columns_json": _dump(joined.columns),
                "masking_json": _dump(joined.masking),
            },
        )

    def forget_join(self, key: str) -> None:
        self._conn.execute("DELETE FROM joins WHERE header_key = ?", (key,))

    def answers(self, kind: str) -> dict[str, str]:
        rows = self._conn.execute("SELECT subject, choice FROM answers WHERE kind = ?", (kind,))
        return {row["subject"]: row["choice"] for row in rows.fetchall()}

    def save_answer(self, kind: str, subject: str, choice: str) -> None:
        self._put("answers", {"kind": kind, "subject": subject, "choice": choice})

    def answer_join(self, key: str, choice: str, joined: JoinedTable | None) -> None:
        """답과 이은 표의 기록을 함께 적는다. 하나만 남으면 DB를 답대로 맞출 수 없다."""
        with self._writing():
            if joined is not None:
                self.save_join(joined)
            self.save_answer("join", key, choice)

    # 이름표

    def labels(self, kind: LabelKind) -> dict[str, Label]:
        rows = self._conn.execute("SELECT * FROM labels WHERE kind = ?", (kind,))
        return {row["subject"]: Label(**dict(row)) for row in rows.fetchall()}

    def label(self, kind: LabelKind, subject: str) -> Label | None:
        row = self._conn.execute(
            "SELECT * FROM labels WHERE kind = ? AND subject = ?", (kind, subject)
        ).fetchone()
        return None if row is None else Label(**dict(row))

    def save_labels(self, labels: Iterable[Label]) -> None:
        with self._writing():
            for label in labels:
                self._put("labels", dict(vars(label)))

    def save_ai_labels(self, labels: Iterable[Label]) -> None:
        """AI의 답을 적는다. 묻는 사이에 사용자나 규칙이 정했거나 문서가 바뀌었으면 버린다."""
        with self._writing():
            for label in labels:
                now = self.label(label.kind, label.subject)
                of_document = label.kind in {"type", "date"}
                if now is None:
                    if of_document:
                        continue
                elif now.made_by == "user" or (
                    of_document and (now.basis != label.basis or _is_settled_by_rule(now))
                ):
                    continue
                self._put("labels", dict(vars(label)))

    def label_series(self, series: str, value: str) -> None:
        """비슷한 문서의 종류를 사용자가 고른 것으로 맞춘다. 사용자가 따로 정한 것은 둔다."""
        self._conn.execute(
            "UPDATE labels SET value = ?, made_by = 'rule', standing = 'used', model = '' "
            "WHERE kind = 'type' AND series = ? AND made_by <> 'user'",
            (value, series),
        )

    def forget_tables(self) -> None:
        """표 DB만 없어졌을 때. 표의 기록을 지우고 폴더의 표 파일을 다시 읽게 한다."""
        with self._writing() as conn:
            conn.execute("DELETE FROM tables")
            conn.execute("DELETE FROM files WHERE gone = 1 AND doc_id = ''")
            conn.execute("UPDATE files SET made_with = '', attempts = 0 WHERE kind = 'table'")

    def forget_documents(self) -> None:
        """색인만 없어졌을 때. 문서의 기록을 지우고 폴더의 문서를 다시 읽게 한다."""
        with self._writing() as conn:
            conn.execute(
                "DELETE FROM files WHERE gone = 1 AND path NOT IN (SELECT path FROM tables)"
            )
            conn.execute(
                "UPDATE files SET made_with = '', attempts = 0, doc_id = '' WHERE doc_id <> ''"
            )

    def start_over(self) -> None:
        """넣은 기록을 지운다. 사용자의 답은 남긴다."""
        with self._writing() as conn:
            conn.execute("DELETE FROM tables")
            conn.execute("DELETE FROM files")


__all__ = [
    "FileEntry",
    "FileStatus",
    "FolderState",
    "JoinedTable",
    "Label",
    "LabelKind",
    "LabelMaker",
    "LabelStanding",
    "TableEntry",
    "column_key",
    "column_subject",
    "header_key",
    "shown",
]
