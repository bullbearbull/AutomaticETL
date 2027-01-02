"""자료 폴더에서 만든 표를 에이전트에게 읽기 전용으로 보여 준다.

표마다 임시 뷰를 만들고 에이전트의 SQL은 그 뷰만 읽게 한다. 뷰에는 관리용 열이 없고,
가리지 않고 저장한 개인정보 열과 글 속의 개인정보는 가린 값으로 나온다. 쓰기, 다른 파일
붙이기(`ATTACH`), 확장 불러오기는 SQLite가 SQL을 읽는 단계에서 거절한다.
"""

from __future__ import annotations

import json
import secrets
import sqlite3
import sys
import threading
from collections.abc import Iterable, Iterator, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass, replace
from itertools import islice
from math import isfinite
from typing import Any

from autoetl.agents.cells import PersonalCells, cleaned, quoted
from autoetl.agents.limits import PAGE_BYTES, TimeLimit, fitting_row, one_page, short_text, size_of
from autoetl.agents.masking import hide_personal
from autoetl.agents.protocol import ToolError
from autoetl.contracts import MaskingPolicy, SensitiveType
from autoetl.core.db_loader import AUDIT_COLUMNS, DEFAULT_MANAGEMENT_TABLES, mask_value
from autoetl.folder.data_store import SOURCE_FILE_ROLE
from autoetl.folder.labels import added_masking, column_names
from autoetl.folder.places import Workspace
from autoetl.folder.report import TableReport
from autoetl.folder.state import FolderState, column_key, shown

_REGISTRY = DEFAULT_MANAGEMENT_TABLES[2]
_OWN_PREFIX = "_etl_"
_HIDE = "autoetl_hide"
_PERSONAL_LEVELS = frozenset({"L2", "L3"})
_MASTER_TABLES = frozenset({"sqlite_master", "sqlite_schema"})
# SQLite에 들어 있는, 글을 표로 펴 주는 함수.
_JSON_TABLES = frozenset({"json_each", "json_tree"})
_NOT_COUNTED = (_OWN_PREFIX, "sqlite_", "pragma_")
_REFUSED_FUNCTIONS = frozenset({"load_extension", "fts3_tokenizer"})
# 원본에 없고 이 프로그램이 더한 열.
_OWN_ROLES = {SOURCE_FILE_ROLE: "원본 파일의 이름", "surrogate_key": "행마다 붙인 번호"}
_BUSY_SECONDS = 10.0
_LONGEST_VALUE = 1_000_000
_EXAMPLE_ROWS = 50
_EXAMPLES = 3
_EXAMPLE_CHARS = 40
_LONGEST_TITLE = 200
_NAMED_TABLES = 30

_READ_ONLY = (
    "읽는 SQL(SELECT 하나)만 쓸 수 있습니다. 쓰기, PRAGMA, ATTACH, 여러 문장, `main.`을 붙인 "
    "이름은 되지 않습니다. 열은 describe_table로 봐 주세요."
)
_NOT_A_READ = ("not authorized", "prohibited", "one statement", "cannot modify")
_BUSY = "지금 자료를 넣고 있어 읽지 못했습니다. 잠시 뒤 다시 불러 주세요."
_NO_TABLES = "아직 넣은 표가 없습니다."
_MASKED_NOTE = (
    "가린 열(hidden: mask)은 서로 다른 값이 같은 글자가 될 수 있으니 사람을 세거나 표를 이을 때 "
    "쓰지 마세요. 코드로 바꾼 열(hidden: code)은 같은 값이 같은 코드라 잇고 셀 수 있습니다."
)

# 가리지 않고 저장한 키 열을 이 프로그램이 도는 동안만 쓰는 코드로 바꾼다.
_CODE_KEY = secrets.token_bytes(32)
_PERSONAL_CELLS = PersonalCells()
# 표의 이름이 SQL에 적혀 있는지 볼 때 빼고 보는 글자.
_QUOTES = str.maketrans("", "", "\"'")


@dataclass(frozen=True)
class Column:
    """DB의 열 하나."""

    name: str
    title: str
    kind: str
    role: str = ""
    is_key: bool = False
    refers_to: str = ""
    # 저장할 때 가린 방법. 가리지 않았으면 비어 있다.
    stored_hidden: str = ""
    # 가리지 않고 저장한 개인정보라 에이전트에게는 가려서 보여 줄 열.
    is_bare_personal: bool = False
    personal_type: SensitiveType | None = None

    @property
    def hides_as(self) -> MaskingPolicy | None:
        """에이전트에게 보일 때 더 가리는 방법."""
        if not self.is_bare_personal:
            return None
        return MaskingPolicy.HASH if self.is_key else MaskingPolicy.MASK

    @property
    def hidden(self) -> str:
        """에이전트가 보는 값이 어떻게 가려졌는지."""
        policy = self.hides_as
        how = policy.value if policy else self.stored_hidden
        return {"mask": "mask", "hash": "code"}.get(how, "")


def _hide(value: Any, policy: str, kind: str) -> Any:
    if value is None or value == "":
        return value
    found = SensitiveType(kind) if kind else None
    return mask_value(str(value), found, MaskingPolicy(policy), hash_key=_CODE_KEY)


def _first_type(raw: str) -> SensitiveType | None:
    known = {kind.value: kind for kind in SensitiveType}
    return next((known[name] for name in json.loads(raw or "[]") if name in known), None)


def _to_hide(state: FolderState) -> set[tuple[str, str]]:
    """규칙이 아니라 사용자나 AI가 가리기로 한 (표, 열)."""
    added = added_masking(state)
    return {
        (table.joined or table.name, key)
        for table in state.tables()
        for key in added.get(table.header_key, {})
    }


def _registered(
    conn: sqlite3.Connection, to_hide: set[tuple[str, str]]
) -> dict[str, dict[str, Column]]:
    """컬럼 사전에 적힌 열. 이은 표는 파일마다 적혀 있어 한 번이라도 개인정보면 그렇게 본다."""
    found: dict[str, dict[str, Column]] = {}
    rows = conn.execute(
        'SELECT "target_table", "target_column", "source_column", "data_role", "is_primary_key", '
        '"is_unique", "foreign_key_ref", "pii_level", "pii_types", "masking_policy" '
        f'FROM {quoted(_REGISTRY)} ORDER BY "column_order"'
    )
    for table, name, title, role, primary, unique, refers_to, level, types, policy in rows:
        is_stored_hidden = policy != MaskingPolicy.NONE.value
        is_personal = level in _PERSONAL_LEVELS or (table, column_key(title)) in to_hide
        column = Column(
            name=name,
            title=title,
            kind="",
            role=role,
            is_key=bool(primary or unique or refers_to),
            refers_to=refers_to or "",
            stored_hidden=policy if is_stored_hidden else "",
            is_bare_personal=is_personal and not is_stored_hidden,
            personal_type=_first_type(types),
        )
        before = found.setdefault(table, {}).get(name)
        if before is None or (column.is_bare_personal and not before.is_bare_personal):
            found[table][name] = column
    return found


def _read_columns(
    conn: sqlite3.Connection, to_hide: set[tuple[str, str]]
) -> dict[str, list[Column]]:
    """업무 표마다의 열. 관리용 표와 열은 뺀다."""
    names = [
        name
        for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        if not name.startswith((_OWN_PREFIX, "sqlite_"))
    ]
    registered = _registered(conn, to_hide) if names else {}
    found: dict[str, list[Column]] = {}
    for table in names:
        known = registered.get(table, {})
        rows = conn.execute(f"PRAGMA main.table_info({quoted(table)})").fetchall()
        found[table] = [
            replace(known.get(name, Column(name, "", "")), kind=kind or "TEXT")
            for _, name, kind, *_ in rows
            if name not in AUDIT_COLUMNS
        ]
    return found


def _read_as(column: Column, to_clean: set[str]) -> str:
    """뷰에서 열 하나를 읽는 SQL."""
    name = quoted(column.name)
    if policy := column.hides_as:
        kind = column.personal_type.value if column.personal_type else ""
        return f"{_HIDE}({name}, '{policy.value}', '{kind}') AS {name}"
    return f"{cleaned(column.name)} AS {name}" if column.name in to_clean else name


def _make_views(
    conn: sqlite3.Connection,
    tables: dict[str, list[Column]],
    to_clean: dict[str, set[str]],
    secret: str,
) -> None:
    """표마다 안쪽 뷰와, 표와 이름이 같은 바깥 뷰를 만든다.

    원본 표는 안쪽 뷰를 거칠 때만 읽게 한다. SQLite는 `WITH` 절의 이름도 뷰의 이름처럼 알려
    주므로, 안쪽 뷰의 이름은 연결마다 새로 정해 흉내 낼 수 없게 한다.
    """
    conn.create_function(_HIDE, 3, _hide, deterministic=True)
    for number, (table, columns) in enumerate(tables.items()):
        picked = ", ".join(_read_as(column, to_clean.get(table, set())) for column in columns)
        inner = quoted(f"{secret}{number}")
        conn.execute(f"CREATE TEMP VIEW {inner} AS SELECT {picked} FROM main.{quoted(table)}")
        conn.execute(f"CREATE TEMP VIEW {quoted(table)} AS SELECT * FROM temp.{inner}")


class _Guard:
    """SQL이 읽어도 되는 것만 허락한다. SQLite가 SQL을 풀 때 쓰려는 것마다 묻는다."""

    def __init__(self, secret: str) -> None:
        self._secret = secret
        # `VACUUM`은 묻지 않고 돈다. 그래서 SELECT라고 알려 온 것만 돌린다.
        self.saw_select = False

    def __call__(
        self,
        action: int,
        first: str | None,
        second: str | None,
        schema: str | None,
        source: str | None,
    ) -> int:
        if action == sqlite3.SQLITE_SELECT:
            self.saw_select = True
            is_allowed = True
        elif action == sqlite3.SQLITE_FUNCTION:
            is_allowed = (second or "").lower() not in _REFUSED_FUNCTIONS
        elif action == sqlite3.SQLITE_READ:
            is_allowed = self._may_read((first or "").lower(), second, schema, source or "")
        else:
            is_allowed = action == sqlite3.SQLITE_RECURSIVE
        return sqlite3.SQLITE_OK if is_allowed else sqlite3.SQLITE_DENY

    def _may_read(self, table: str, column: str | None, schema: str | None, source: str) -> bool:
        if column == "":
            # `count(*)`처럼 열은 읽지 않고 행만 셀 때. SQLite는 뷰를 거쳐도 원본 표의 이름을 준다.
            return not table.startswith(_NOT_COUNTED)
        if schema == "temp":
            return not table.startswith("sqlite_")
        return source.startswith(self._secret) or table in _MASTER_TABLES | _JSON_TABLES


def _shown_value(value: Any, longest: int = _EXAMPLE_CHARS) -> Any:
    """표의 한 칸을 에이전트에게 보일 모양으로 바꾼다."""
    if value is None or isinstance(value, int):
        return value
    if isinstance(value, float) and isfinite(value):
        return value
    if isinstance(value, bytes):
        return f"(글자가 아닌 값 {len(value):,}바이트)"
    return short_text(hide_personal(str(value)), longest)


def _title(title: str) -> str:
    """원본의 열 제목. 첫 줄이 제목이 아니라 자료인 파일도 있어 개인정보를 가린다."""
    return short_text(hide_personal(shown(title)), _LONGEST_TITLE)


def _examples(rows: Sequence[Sequence[Any]], place: int) -> list[Any]:
    """열에 어떤 값이 들었는지 보여 줄 서로 다른 값 몇 개."""
    values = (row[place] for row in rows if row[place] not in (None, ""))
    return list(islice(dict.fromkeys(map(_shown_value, values)), _EXAMPLES))


def _is_named(table: str, sql: str) -> bool:
    return table.translate(_QUOTES).casefold() in sql.translate(_QUOTES).casefold()


def _guard(
    conn: sqlite3.Connection, tables: dict[str, list[Column]], to_clean: dict[str, set[str]]
) -> _Guard:
    """이제부터 ``tables``의 뷰만 읽게 한다."""
    secret = f"read_{secrets.token_hex(16)}_"
    _make_views(conn, tables, to_clean, secret)
    conn.execute("PRAGMA query_only = ON")
    if sys.version_info >= (3, 11):
        conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, _LONGEST_VALUE)
        conn.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)
    guard = _Guard(secret)
    conn.set_authorizer(guard)
    return guard


class Tables:
    """자료 폴더 하나의 표를 읽는다. 부를 때마다 DB를 열고 닫는다."""

    def __init__(self, workspace: Workspace) -> None:
        self._workspace = workspace

    @contextmanager
    def _open(self) -> Iterator[tuple[sqlite3.Connection, dict[str, list[Column]]]]:
        """읽기 전용으로 연 연결과 업무 표의 열. 닫을 때까지 DB는 한 모습으로 보인다."""
        if not self._workspace.data_db.exists():
            raise ToolError(_NO_TABLES)
        with FolderState(self._workspace.state_db) as state:
            to_hide = _to_hide(state)
        address = f"{self._workspace.data_db.as_uri()}?mode=ro"
        try:
            with closing(sqlite3.connect(address, uri=True, timeout=_BUSY_SECONDS)) as conn:
                conn.execute("BEGIN")
                yield conn, _read_columns(conn, to_hide)
        except sqlite3.OperationalError as exc:
            if "locked" in str(exc) or "busy" in str(exc):
                raise ToolError(_BUSY) from None
            raise

    def _to_clean(
        self, conn: sqlite3.Connection, tables: dict[str, list[Column]]
    ) -> dict[str, set[str]]:
        """표마다 글 속에 개인정보가 든 열."""
        bare = {
            table: [column.name for column in columns if not column.hides_as]
            for table, columns in tables.items()
        }
        return _PERSONAL_CELLS.find(conn, self._workspace.data_db, bare)

    def describe(self, report: TableReport, offset: int) -> dict[str, Any]:
        """표의 열마다 이름, 원본 제목, 형식, 가렸는지와 값 몇 개."""
        with FolderState(self._workspace.state_db) as state:
            names = column_names(state)
            headers = {
                table.header_key
                for table in state.tables()
                if (table.joined or table.name) == report.name
            }
        with self._open() as (conn, tables):
            columns = tables.get(report.name)
            if columns is None:
                raise ToolError(_BUSY)
            # 칸을 그대로 보여 주므로 글 속의 개인정보는 보여 줄 때 가려도 된다.
            _guard(conn, {report.name: columns}, {})
            rows = conn.execute(
                f"SELECT * FROM {quoted(report.name)} LIMIT {_EXAMPLE_ROWS}"
            ).fetchall()
        described: list[dict[str, Any]] = []
        for place, column in enumerate(columns[offset:], start=offset):
            labels = (names.find(header, column.title) for header in headers)
            label = next((one.value for one in labels if one and one.standing == "used"), "")
            is_own = column.role in _OWN_ROLES
            found = {
                "name": column.name,
                "title": "" if is_own or column.title == column.name else _title(column.title),
                "label": label,
                # 가려서 보여 주는 값은 글자다.
                "type": "TEXT" if column.hides_as else column.kind,
                "holds": _OWN_ROLES.get(column.role, ""),
                "refers_to": column.refers_to,
                "hidden": column.hidden,
                "examples": _examples(rows, place),
            }
            described.append({key: value for key, value in found.items() if value})
        page, has_more = one_page(described)
        result: dict[str, Any] = {"columns": page}
        if has_more:
            result["next_offset"] = offset + len(page)
        if any("hidden" in column for column in page):
            result["note"] = _MASKED_NOTE
        return result

    def query(
        self, sql: str, *, offset: int, limit: int, cancelled: threading.Event
    ) -> dict[str, Any]:
        """SELECT 하나를 돌려 ``offset``번째 행부터 보여 준다."""
        clock = TimeLimit(cancelled)
        with self._open() as (conn, tables):
            # 이름이 적히지 않은 표는 뷰를 만들지 않는다. 원본 표는 어차피 읽지 못한다.
            named = {table: columns for table, columns in tables.items() if _is_named(table, sql)}
            try:
                with clock.stopping(conn.interrupt):
                    guard = _guard(conn, named, self._to_clean(conn, named))
                    # 돌리지 않고 풀어만 보아 SELECT인지 본다.
                    conn.execute(f"EXPLAIN {sql}").close()
                    if not guard.saw_select:
                        raise ToolError(_READ_ONLY)
                    cursor = conn.execute(sql)
                    rows = list(islice(cursor, offset, offset + limit + 1))
            except (sqlite3.Error, sqlite3.Warning) as exc:
                raise ToolError(_explained(exc, clock, tables)) from None
        columns = [name for name, *_ in cursor.description or ()]
        return paged_rows(columns, rows, offset=offset, limit=limit)


def paged_rows(
    columns: Sequence[str], rows: Sequence[Sequence[Any]], *, offset: int, limit: int
) -> dict[str, Any]:
    """조회한 행을 한 번에 넘길 수 있는 만큼만 담는다. ``rows``는 한 행 더 읽어 온 것이다."""
    room = PAGE_BYTES - size_of(columns)
    cells = (fitting_row(row, _shown_value, room) for row in rows[:limit])
    page, has_more = one_page(cells, room)
    result: dict[str, Any] = {"columns": list(columns), "rows": page}
    if has_more or len(rows) > limit:
        result["next_offset"] = offset + len(page)
    return result


def _explained(exc: Exception, clock: TimeLimit, tables: Iterable[str]) -> str:
    """SQL이 실패한 까닭과 고칠 방법."""
    said = str(exc)
    if clock.is_over:
        return clock.too_long
    if any(part in said for part in _NOT_A_READ):
        return _READ_ONLY
    if "locked" in said:
        return _BUSY
    if said.startswith("no such table"):
        names = ", ".join(islice(tables, _NAMED_TABLES))
        return f"그런 표가 없습니다({said}). 있는 표: {names}"
    if said.startswith("no such column"):
        return f"그런 열이 없습니다({said}). describe_table로 열 이름을 봐 주세요."
    return f"SQL을 실행하지 못했습니다: {said}"


__all__ = ["Column", "Tables", "paged_rows"]
