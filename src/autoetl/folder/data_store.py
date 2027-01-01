"""표를 넣는 SQLite DB. 파일 하나의 표를 통째로 바꾸고, 열이 같은 표를 잇는다.

파일은 먼저 임시 DB에 `load_tables`로 저장한 뒤 한 트랜잭션으로 옮긴다. 읽다가 실패하면 이
DB는 건드리지 않은 것이고, 옮기다가 실패하면 앞의 내용으로 돌아간다. 그래서 표에는 언제나
파일 하나의 온전한 내용이 들어 있다. 관리 표의 형식은 `autoetl load`가 만든 DB와 같다.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator, Mapping, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from autoetl.contracts import ColumnOverride, IncrementMode, MaskingPolicy, SchemaOverrideSpec
from autoetl.core.db_loader import (
    AUDIT_COLUMNS,
    DEFAULT_MANAGEMENT_TABLES,
    load_tables,
    masking_key_id_for_database,
    prepare_masking_key,
    render_management_tables_ddl,
)
from autoetl.core.errors import InputError
from autoetl.core.naming import original_ident
from autoetl.folder.masking import by_key, hide_row, hide_value, stronger
from autoetl.folder.state import JoinedTable, TableEntry, column_key
from autoetl.folder.table_names import FileTableNaming
from autoetl.security.masking_key import read_masking_key

SOURCE_COLUMN = "원본_파일"
#: 이은 표의 원본 파일 열이 컬럼 사전(`_etl_column_registry`)에 적히는 모양.
SOURCE_FILE_ROLE = "source_file"
SOURCE_FILE_MARK = "__source_file__"

_BATCHES, _DATASETS, _REGISTRY, _QUARANTINE = DEFAULT_MANAGEMENT_TABLES
_KEYS = "_etl_masking_keys"
_KEY_COLUMNS = "_etl_key_hash_columns"
_SURROGATE_ROLE = "surrogate_key"
_KEY_CHANGED = (
    "이 컴퓨터의 가리기 비밀 키가 DB를 만들 때와 다릅니다. 백업한 키를 가져오거나 "
    "`autoetl folder rebuild`로 DB를 새로 만들어 주세요."
)
_CANNOT_READ = (
    "표를 넣은 DB를 읽을 수 없습니다. DB를 쓰는 프로그램이 없는데도 이 말이 계속 나오면 "
    "`autoetl folder rebuild`로 DB를 새로 만들어 주세요."
)
# 앞의 형식으로 만든 열에 뒤의 형식을 넣으면 값이 바뀔 수 있다(`007`이 7이 된다).
_WIDTHS = {"INTEGER": 0, "REAL": 1, "NUMERIC": 2, "TEXT": 3}
# 이보다 큰 정수를 REAL 열에 넣으면 끝자리가 바뀐다.
_EXACT_IN_REAL = 2**53
# 열에 무엇이 들었는지 볼 때 읽는 행과 값의 수.
_LOOKED_ROWS = 2000
_SAMPLE_VALUES = 200


class MaskingKeyChangedError(InputError):
    """DB를 만든 비밀 키와 지금 이 컴퓨터의 비밀 키가 다르다."""


@dataclass(frozen=True)
class Staged:
    """임시 DB에 저장해 둔 파일 하나."""

    db: Path
    tables: tuple[TableEntry, ...]


@dataclass
class Stored:
    """파일 하나의 표를 바꾼 결과."""

    tables: list[TableEntry] = field(default_factory=list)
    # 열과 가리는 방법이 정해진 이은 표.
    joins: dict[str, JoinedTable] = field(default_factory=dict)
    # 함께 이은 다른 파일의 표 가운데 이번에 더 가린 것.
    hidden: list[TableEntry] = field(default_factory=list)


@dataclass(frozen=True)
class Sample:
    """열 하나의 값 가운데 서로 다른 것 몇 개."""

    values: tuple[str, ...] = ()
    is_text: bool = True


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _listed(names: Sequence[str]) -> str:
    return ", ".join(map(_q, names))


def _exists(conn: sqlite3.Connection, table: str, schema: str = "main") -> bool:
    found = conn.execute(
        f"SELECT 1 FROM {schema}.sqlite_master WHERE type = 'table' AND name = ?", (table,)
    )
    return found.fetchone() is not None


def _column_types(conn: sqlite3.Connection, table: str, schema: str = "main") -> dict[str, str]:
    rows = conn.execute(f"PRAGMA {schema}.table_info({_q(table)})").fetchall()
    return {row[1]: row[2] or "TEXT" for row in rows}


def _width(kind: str) -> int:
    return _WIDTHS.get(kind, _WIDTHS["TEXT"])


def _has_long_integer(conn: sqlite3.Connection, table: str, column: str) -> bool:
    found = conn.execute(
        f"SELECT 1 FROM main.{_q(table)} WHERE {_q(column)} NOT BETWEEN ? AND ? LIMIT 1",
        (-_EXACT_IN_REAL, _EXACT_IN_REAL),
    )
    return found.fetchone() is not None


def _moved(column: str, kind: str, wanted: str) -> str:
    """형식이 다른 열로 옮길 때 쓰는 식. SQLite는 소수를 글자로 바꾸며 끝자리를 버린다."""
    if wanted != "TEXT" or kind not in {"REAL", "NUMERIC"}:
        return _q(column)
    return f"CASE typeof({_q(column)}) WHEN 'real' THEN exact({_q(column)}) ELSE {_q(column)} END"


def _label(path: str, part: str) -> str:
    return f"{path}::{part}" if part else path


def stage_file(
    snapshot: Path,
    db: Path,
    path: str,
    naming: FileTableNaming,
    *,
    mask_personal: bool,
    forced: Mapping[str, Mapping[str, str]] | None = None,
) -> Staged:
    """파일 하나를 분석해 임시 DB에 저장한다. ``forced``는 표마다 꼭 가릴 원본 열이다."""
    overrides = SchemaOverrideSpec(
        columns=[
            ColumnOverride(table=table, source_column=column, masking=MaskingPolicy(policy))
            for table, columns in (forced or {}).items()
            for column, policy in columns.items()
        ]
    )
    _bundle, result = load_tables(
        [snapshot],
        db_path=db,
        auto_mask_pii=mask_personal,
        # 원본에 없는 열을 더하지 않고, 짝이 없다는 까닭으로 행을 빼지 않는다.
        decompose_strings=False,
        min_inclusion_rate=1.0,
        overrides=overrides,
        naming=naming,
    )
    tables: list[TableEntry] = []
    with closing(sqlite3.connect(db)) as conn:
        for outcome in result.tables:
            rows = conn.execute(
                f'SELECT "source_column", "masking_policy" FROM "{_REGISTRY}" '
                'WHERE "dataset_id" = ? AND "data_role" <> ? ORDER BY "column_order"',
                (outcome.dataset_id, _SURROGATE_ROLE),
            ).fetchall()
            part = naming.parts[outcome.target_table]
            tables.append(
                TableEntry(
                    path=path,
                    part=part,
                    name=outcome.target_table,
                    label=_label(path, part),
                    dataset_id=outcome.dataset_id,
                    columns=tuple(source for source, _ in rows),
                    masking={source: policy for source, policy in rows if policy != "none"},
                    rows=outcome.rows_loaded,
                    held_rows=outcome.rows_read - outcome.rows_loaded,
                )
            )
    return Staged(db, tuple(tables))


class DataStore:
    """자료 폴더의 표를 담는 DB."""

    def __init__(self, path: Path) -> None:
        self._path = path

    def check_masking_key(self) -> None:
        """이 컴퓨터의 가리기 비밀 키가 DB를 만들 때의 키인지 본다."""
        try:
            ours = masking_key_id_for_database(self._path) if self._path.exists() else None
        except InputError as exc:
            raise InputError(_CANNOT_READ) from exc
        if ours is None:
            return
        key = read_masking_key()
        if key is None or key.key_id != ours:
            raise MaskingKeyChangedError(_KEY_CHANGED)

    def sample(self, table: TableEntry) -> dict[str, Sample]:
        """표의 열 제목마다 담긴 값 몇 개. 가려 저장한 열은 가린 값이다."""
        name = table.joined or table.name
        found: dict[str, Sample] = {}
        with closing(sqlite3.connect(f"{self._path.as_uri()}?mode=ro", uri=True)) as conn:
            kinds = _column_types(conn, name)
            rows = conn.execute(
                f'SELECT "source_column", "target_column" FROM "{_REGISTRY}" '
                'WHERE "dataset_id" = ? AND "data_role" NOT IN (?, ?)',
                (table.dataset_id, _SURROGATE_ROLE, SOURCE_FILE_ROLE),
            ).fetchall()
            for source, target in rows:
                if target not in kinds:
                    continue
                column = _q(target)
                values = conn.execute(
                    f"SELECT DISTINCT {column} FROM (SELECT {column} FROM {_q(name)} "
                    f"WHERE {column} IS NOT NULL AND {column} <> '' LIMIT {_LOOKED_ROWS}) "
                    f"LIMIT {_SAMPLE_VALUES}"
                )
                found[source] = Sample(
                    tuple(str(value) for (value,) in values), is_text=kinds[target] == "TEXT"
                )
        return found

    @contextmanager
    def _writing(self, staged: Path | None = None) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self._path, timeout=30, isolation_level=None)) as conn:
            # 표를 통째로 바꾸므로 표 사이의 연결은 지우는 순서를 막지 않게 한다.
            conn.execute("PRAGMA foreign_keys = OFF")
            # 지운 행의 글자가 파일에 남지 않게 한다.
            conn.execute("PRAGMA secure_delete = ON")
            conn.create_function("exact", 1, str, deterministic=True)
            if staged is not None:
                conn.execute("ATTACH DATABASE ? AS staged", (str(staged),))
            conn.execute("BEGIN IMMEDIATE")
            try:
                for statement in render_management_tables_ddl("sqlite").split(";"):
                    if statement.strip():
                        conn.execute(statement)
                yield conn
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")

    # 파일 하나의 표 바꾸기

    def replace_file(
        self,
        staged: Staged | None,
        *,
        old: Sequence[TableEntry],
        joins: Mapping[str, JoinedTable],
        members: Sequence[TableEntry] = (),
    ) -> Stored:
        """파일의 앞선 표를 빼고 새 표를 넣는다. ``joins``에 든 표는 이은 표에 넣는다.

        ``members``는 이미 이은 다른 파일의 표다. 새 표 때문에 가릴 열이 늘면 함께 가린다.
        """
        stored = Stored()
        with self._writing(staged.db if staged else None) as conn:
            for table in old:
                self._remove(conn, table, table.joined)
            if staged:
                stored = self._store(conn, staged, joins)
            for member in members:
                joined = stored.joins.get(member.header_key)
                if joined and (hidden := self._hide_member(conn, member, joined)) is not member:
                    stored.hidden.append(hidden)
            self._drop_empty_records(conn)
        return stored

    def _store(
        self, conn: sqlite3.Connection, staged: Staged, joins: Mapping[str, JoinedTable]
    ) -> Stored:
        self._check_staged_key(conn)
        for table in staged.tables:
            # 기록을 남기기 전에 꺼졌다면 같은 파일의 행이 이미 있을 수 있다.
            joined = joins.get(table.header_key)
            self._remove(conn, table, joined.name if joined else "")
            conn.execute(f"DROP TABLE IF EXISTS main.{_q(table.name)}")
        self._copy_records(conn)
        for table in staged.tables:
            self._copy_table(conn, table.name)
        stored = Stored()
        for table in staged.tables:
            key = table.header_key
            joined = stored.joins.get(key) or joins.get(key)
            if joined is None:
                stored.tables.append(table)
                continue
            entry, stored.joins[key] = self._join(conn, table, joined)
            stored.tables.append(entry)
        return stored

    def _check_staged_key(self, conn: sqlite3.Connection) -> None:
        if not (_exists(conn, _KEYS) and _exists(conn, _KEYS, "staged")):
            return
        ours, theirs = (
            conn.execute(f'SELECT "key_id" FROM {schema}."{_KEYS}"').fetchall()
            for schema in ("main", "staged")
        )
        if ours and theirs and ours != theirs:
            raise MaskingKeyChangedError(_KEY_CHANGED)

    def _copy_records(self, conn: sqlite3.Connection) -> None:
        for table in (_BATCHES, _DATASETS, _REGISTRY, _QUARANTINE, _KEYS, _KEY_COLUMNS):
            if not _exists(conn, table, "staged"):
                continue
            if not _exists(conn, table):
                ddl = conn.execute(
                    "SELECT sql FROM staged.sqlite_master WHERE type = 'table' AND name = ?",
                    (table,),
                ).fetchone()
                conn.execute(ddl[0])
            names = [
                name for name in _column_types(conn, table, "staged") if name != "quarantine_id"
            ]
            conn.execute(
                f"INSERT OR IGNORE INTO main.{_q(table)} ({_listed(names)}) "
                f"SELECT {_listed(names)} FROM staged.{_q(table)}"
            )

    def _copy_table(self, conn: sqlite3.Connection, table: str) -> None:
        statements = conn.execute(
            "SELECT sql FROM staged.sqlite_master WHERE tbl_name = ? AND sql IS NOT NULL "
            "ORDER BY type = 'table' DESC",
            (table,),
        ).fetchall()
        conn.execute(statements[0][0])
        conn.execute(f"INSERT INTO main.{_q(table)} SELECT * FROM staged.{_q(table)}")
        for (statement,) in statements[1:]:
            conn.execute(statement)

    def _remove(self, conn: sqlite3.Connection, table: TableEntry, joined: str) -> None:
        """파일의 표를 지운다. ``joined``가 있으면 그 이은 표에서 이 파일의 행만 지운다."""
        dataset_ids = {table.dataset_id}
        if joined and _exists(conn, joined):
            source = self._source_column(conn, joined)
            found = conn.execute(
                f'SELECT DISTINCT "_etl_dataset_id" FROM {_q(joined)} WHERE {_q(source)} = ?',
                (table.label,),
            )
            dataset_ids.update(row[0] for row in found.fetchall())
            conn.execute(f"DELETE FROM {_q(joined)} WHERE {_q(source)} = ?", (table.label,))
            if conn.execute(f"SELECT 1 FROM {_q(joined)} LIMIT 1").fetchone() is None:
                conn.execute(f"DROP TABLE {_q(joined)}")
                self._forget_key_columns(conn, joined)
        elif not joined:
            found = conn.execute(
                f'SELECT "dataset_id" FROM "{_DATASETS}" WHERE "target_table" = ?', (table.name,)
            )
            dataset_ids.update(row[0] for row in found.fetchall())
            conn.execute(f"DROP TABLE IF EXISTS main.{_q(table.name)}")
            self._forget_key_columns(conn, table.name)
        for dataset_id in dataset_ids:
            for records in (_REGISTRY, _QUARANTINE, _DATASETS):
                conn.execute(f'DELETE FROM "{records}" WHERE "dataset_id" = ?', (dataset_id,))

    @staticmethod
    def _forget_key_columns(conn: sqlite3.Connection, table: str) -> None:
        if _exists(conn, _KEY_COLUMNS):
            conn.execute(f'DELETE FROM "{_KEY_COLUMNS}" WHERE "target_table" = ?', (table,))

    @staticmethod
    def _drop_empty_records(conn: sqlite3.Connection) -> None:
        """이제 아무 표도 남지 않은 배치의 기록을 지운다."""
        conn.execute(
            f'DELETE FROM "{_BATCHES}" WHERE "batch_id" NOT IN '
            f'(SELECT "batch_id" FROM "{_DATASETS}")'
        )

    # 열이 같은 표 잇기

    def join_tables(
        self, tables: Sequence[TableEntry], joined: JoinedTable
    ) -> tuple[list[TableEntry], JoinedTable]:
        """이미 넣은 표들을 한 표로 잇는다. 모두 잇거나 하나도 잇지 않는다."""
        if joined.masking:
            self.check_masking_key()
        entries: list[TableEntry] = []
        with self._writing() as conn:
            for table in tables:
                entry, joined = self._join(conn, table, joined)
                entries.append(entry)
        return entries, joined

    def split_tables(self, tables: Sequence[TableEntry], joined: JoinedTable) -> None:
        """이은 표를 파일마다의 표로 되돌린다. 이미 되돌렸으면 아무것도 하지 않는다."""
        with self._writing() as conn:
            if not _exists(conn, joined.name):
                return
            self._undo_join(conn, tables, joined)

    def _undo_join(
        self, conn: sqlite3.Connection, tables: Sequence[TableEntry], joined: JoinedTable
    ) -> None:
        for table in tables:
            self._split(conn, table, joined)
        conn.execute(f"DROP TABLE IF EXISTS main.{_q(joined.name)}")
        self._forget_key_columns(conn, joined.name)

    def hide_stored(
        self, table: TableEntry, joined: JoinedTable | None, wanted: Mapping[str, str]
    ) -> TableEntry:
        """원본을 다시 읽지 않고, 넣어 둔 값에서 ``wanted``의 열(`column_key`)을 마저 가린다.

        ``joined``는 이 파일의 행이 든 이은 표다.
        """
        if MaskingPolicy.HASH.value in wanted.values():
            prepare_masking_key(self._path)
        with self._writing() as conn:
            # 가린 뒤 기록을 남기기 전에 꺼졌어도 가린 값을 또 가리지 않도록 DB의 기록을 본다.
            table = table.having(masking=self._masking_of(conn, table))
            if not stronger(by_key(table.masking), wanted) or not _exists(
                conn, joined.name if joined else table.name
            ):
                return table
            if joined:
                return self._hide_member(conn, table, joined.having(masking=dict(wanted)))
            # 대표 키가 된 열에는 가린 글자를 넣을 수 없다. 이었다가 되돌리면 대표 키가 빠진다.
            passing = JoinedTable(table.header_key, f"{table.name}__hidden", "", {}, dict(wanted))
            moved, passing = self._join(conn, table, passing)
            self._undo_join(conn, [moved], passing)
            return moved.having(joined="")

    @staticmethod
    def _masking_of(conn: sqlite3.Connection, table: TableEntry) -> dict[str, str]:
        rows = conn.execute(
            f'SELECT "source_column", "masking_policy" FROM "{_REGISTRY}" '
            'WHERE "dataset_id" = ? AND "masking_policy" <> ?',
            (table.dataset_id, MaskingPolicy.NONE.value),
        )
        return dict(rows.fetchall())

    @staticmethod
    def _source_column(conn: sqlite3.Connection, table: str) -> str:
        row = conn.execute(
            f'SELECT "target_column" FROM "{_REGISTRY}" '
            'WHERE "target_table" = ? AND "data_role" = ? LIMIT 1',
            (table, SOURCE_FILE_ROLE),
        ).fetchone()
        return str(row[0]) if row else SOURCE_COLUMN

    @staticmethod
    def _ready_to_hide(conn: sqlite3.Connection, policies: Mapping[str, str]) -> None:
        """값과 행을 가리는 함수를 SQL에서 쓰게 한다."""
        found = read_masking_key() if MaskingPolicy.HASH.value in policies.values() else None
        key = found.key if found else None
        conn.create_function("hidden", 2, lambda value, policy: hide_value(value, policy, key))
        conn.create_function("hidden_row", 1, lambda raw: hide_row(raw, policies, key))

    @staticmethod
    def _note_hidden(
        conn: sqlite3.Connection, table: TableEntry, policies: Mapping[str, str]
    ) -> TableEntry:
        """더 가린 열을 기록에 적고, 담지 못해 따로 적어 둔 행에서도 가린다."""
        conn.execute(
            f'UPDATE "{_QUARANTINE}" SET "raw_row_json" = hidden_row("raw_row_json") '
            'WHERE "dataset_id" = ?',
            (table.dataset_id,),
        )
        more = {
            column: policies[column_key(column)]
            for column in table.columns
            if column_key(column) in policies
        }
        conn.executemany(
            f'UPDATE "{_REGISTRY}" SET "masking_policy" = ? '
            'WHERE "dataset_id" = ? AND "source_column" = ?',
            [(policy, table.dataset_id, column) for column, policy in more.items()],
        )
        return table.having(masking={**table.masking, **more})

    def _hide_member(
        self, conn: sqlite3.Connection, member: TableEntry, joined: JoinedTable
    ) -> TableEntry:
        """이미 이은 파일의 행에서 덜 가린 열을 마저 가린다. 없으면 받은 기록을 돌려준다."""
        policies = stronger(by_key(member.masking), joined.masking)
        if not policies:
            return member
        self._ready_to_hide(conn, policies)
        for key, policy in policies.items():
            column = _q(joined.columns[key])
            conn.execute(
                f"UPDATE main.{_q(joined.name)} SET {column} = hidden({column}, ?) "
                f"WHERE {_q(joined.source_column)} = ?",
                (policy, member.label),
            )
        return self._note_hidden(conn, member, policies)

    def _join(
        self, conn: sqlite3.Connection, table: TableEntry, joined: JoinedTable
    ) -> tuple[TableEntry, JoinedTable]:
        """파일 하나의 표를 이은 표로 옮기고, 그 표의 기록도 이은 표를 가리키게 한다."""
        rows = conn.execute(
            f'SELECT "source_column", "target_column", "masking_policy" FROM "{_REGISTRY}" '
            'WHERE "dataset_id" = ? AND "data_role" NOT IN (?, ?) ORDER BY "column_order"',
            (table.dataset_id, _SURROGATE_ROLE, SOURCE_FILE_ROLE),
        ).fetchall()
        own = {column_key(source): target for source, target, _ in rows}
        columns = joined.columns or own
        moved_before = not _exists(conn, table.name)
        source_column = joined.source_column or (
            self._source_column(conn, joined.name)
            if moved_before
            else original_ident(SOURCE_COLUMN, kind="column", used=set(columns.values()))
        )
        joined = joined.having(columns=dict(columns), source_column=source_column)
        if moved_before:
            # 옮긴 뒤 이 프로그램의 기록을 남기기 전에 꺼졌다.
            masking = {source: policy for source, _, policy in rows if policy != "none"}
            return table.having(joined=joined.name, masking=masking), joined

        policies = stronger(by_key(table.masking), joined.masking)
        self._ready_to_hide(conn, policies)
        kinds = _column_types(conn, table.name)
        # 가린 값은 글자다.
        kinds.update({own[key]: "TEXT" for key in policies})
        types = self._fit_joined(
            conn, joined, table.name, {columns[key]: (own[key], kinds[own[key]]) for key in own}
        )
        # 원래 표에는 대표 키가 있어 그 자리에서 가릴 수 없다. 옮기면서 가린다.
        moved = [
            f"hidden({_q(target)}, ?)"
            if key in policies
            else _moved(target, kinds[target], types[columns[key]])
            for key, target in own.items()
        ]
        targets = [columns[key] for key in own]
        conn.execute(
            f"INSERT INTO main.{_q(joined.name)} "
            f"({_listed([source_column, *targets, *AUDIT_COLUMNS])}) "
            f"SELECT ?, {', '.join(moved)}, {_listed(AUDIT_COLUMNS)} FROM main.{_q(table.name)}",
            (table.label, *(policies[key] for key in own if key in policies)),
        )
        self._point_records(conn, table, joined, own)
        conn.execute(f"DROP TABLE main.{_q(table.name)}")
        if policies:
            table = self._note_hidden(conn, table, policies)
        return table.having(joined=joined.name), joined

    def _fit_joined(
        self,
        conn: sqlite3.Connection,
        joined: JoinedTable,
        table: str,
        own: Mapping[str, tuple[str, str]],
    ) -> dict[str, str]:
        """이은 표를 만들거나, 값이 바뀌지 않게 열의 형식을 넓힌다.

        ``own``은 이은 표의 열마다 ``table``에서의 열 이름과 형식이다. 정한 형식을 돌려준다.
        """
        current = _column_types(conn, joined.name)
        types: dict[str, str] = {}
        for name, (column, kind) in own.items():
            before = current.get(name, kind)
            types[name] = max(kind, before, key=_width)
            if {kind, before} == {"INTEGER", "REAL"}:
                whole = (table, column) if kind == "INTEGER" else (joined.name, name)
                if _has_long_integer(conn, *whole):
                    types[name] = "NUMERIC"
        if current and all(current[name] == kind for name, kind in types.items()):
            return types
        order = {joined.source_column: "TEXT", **types, **dict.fromkeys(AUDIT_COLUMNS, "TEXT")}
        staging = f"{joined.name}__new"
        columns = ", ".join(f"{_q(name)} {kind}" for name, kind in order.items())
        conn.execute(f"CREATE TABLE main.{_q(staging)} ({columns})")
        if current:
            moved = ", ".join(_moved(name, current[name], kind) for name, kind in order.items())
            conn.execute(
                f"INSERT INTO main.{_q(staging)} ({_listed(list(order))}) "
                f"SELECT {moved} FROM main.{_q(joined.name)}"
            )
            conn.execute(f"DROP TABLE main.{_q(joined.name)}")
        conn.execute(f"ALTER TABLE main.{_q(staging)} RENAME TO {_q(joined.name)}")
        conn.execute(
            f"CREATE INDEX main.{_q(f'idx_{joined.name}_source')} "
            f"ON {_q(joined.name)} ({_q(joined.source_column)})"
        )
        return types

    def _point_records(
        self,
        conn: sqlite3.Connection,
        table: TableEntry,
        joined: JoinedTable,
        own: Mapping[str, str],
    ) -> None:
        dataset = (table.dataset_id,)
        conn.execute(
            f'DELETE FROM "{_REGISTRY}" WHERE "dataset_id" = ? AND "data_role" = \'surrogate_key\'',
            dataset,
        )
        # 열 이름이 서로 자리를 바꾸는 때에도 겹치지 않도록 두 번에 나누어 고친다.
        for key, target in own.items():
            conn.execute(
                f'UPDATE "{_REGISTRY}" SET "target_table" = ?, "target_column" = ?, '
                '"is_primary_key" = 0, "is_unique" = 0, "foreign_key_ref" = NULL '
                'WHERE "dataset_id" = ? AND "target_column" = ?',
                (joined.name, f"~{joined.columns[key]}", table.dataset_id, target),
            )
        conn.execute(
            f'UPDATE "{_REGISTRY}" SET "target_column" = substr("target_column", 2) '
            'WHERE "dataset_id" = ?',
            dataset,
        )
        conn.execute(
            f'INSERT INTO "{_REGISTRY}" ("dataset_id", "target_table", "column_order", '
            '"source_column", "target_column", "data_role", "db_type", "is_primary_key", '
            '"is_unique", "transform_rule", "pii_level", "pii_types", "masking_policy") '
            "VALUES (?, ?, 0, ?, ?, ?, 'text', 0, 0, 'identity', 'L0', '[]', 'none')",
            (
                table.dataset_id,
                joined.name,
                SOURCE_FILE_MARK,
                joined.source_column,
                SOURCE_FILE_ROLE,
            ),
        )
        conn.execute(
            f'UPDATE "{_DATASETS}" SET "target_table" = ?, "primary_key_columns" = \'[]\', '
            '"increment_mode" = ? WHERE "dataset_id" = ?',
            (joined.name, IncrementMode.APPEND.value, table.dataset_id),
        )
        conn.execute(
            f'UPDATE "{_QUARANTINE}" SET "target_table" = ? WHERE "dataset_id" = ?',
            (joined.name, table.dataset_id),
        )
        if _exists(conn, _KEY_COLUMNS):
            for key, target in own.items():
                conn.execute(
                    f'UPDATE OR REPLACE "{_KEY_COLUMNS}" SET "target_table" = ?, '
                    '"target_column" = ? WHERE "target_table" = ? AND "target_column" = ?',
                    (joined.name, joined.columns[key], table.name, target),
                )

    def _split(self, conn: sqlite3.Connection, table: TableEntry, joined: JoinedTable) -> None:
        types = _column_types(conn, joined.name)
        types.pop(joined.source_column, None)
        columns = ", ".join(f"{_q(name)} {kind}" for name, kind in types.items())
        names = _listed(list(types))
        conn.execute(f"DROP TABLE IF EXISTS main.{_q(table.name)}")
        conn.execute(f"CREATE TABLE main.{_q(table.name)} ({columns})")
        conn.execute(
            f"INSERT INTO main.{_q(table.name)} ({names}) SELECT {names} "
            f"FROM main.{_q(joined.name)} WHERE {_q(joined.source_column)} = ?",
            (table.label,),
        )
        conn.execute(
            f'DELETE FROM "{_REGISTRY}" WHERE "dataset_id" = ? AND "data_role" = ?',
            (table.dataset_id, SOURCE_FILE_ROLE),
        )
        for records in (_REGISTRY, _DATASETS, _QUARANTINE):
            conn.execute(
                f'UPDATE "{records}" SET "target_table" = ? WHERE "dataset_id" = ?',
                (table.name, table.dataset_id),
            )
        if _exists(conn, _KEY_COLUMNS):
            conn.execute(
                f'INSERT OR IGNORE INTO "{_KEY_COLUMNS}" SELECT ?, "target_column", '
                f'"source_type", "currency_integer" FROM "{_KEY_COLUMNS}" '
                'WHERE "target_table" = ?',
                (table.name, joined.name),
            )


__all__ = [
    "SOURCE_COLUMN",
    "SOURCE_FILE_MARK",
    "SOURCE_FILE_ROLE",
    "DataStore",
    "MaskingKeyChangedError",
    "Sample",
    "Staged",
    "Stored",
    "stage_file",
]
