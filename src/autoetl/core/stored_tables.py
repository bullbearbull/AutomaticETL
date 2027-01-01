"""이어서 저장할 DB에 이미 있는 표의 열 형식, 키, 자동 번호, 유일 제약, 표 연결을 읽는다.

새 파일만 보고 정한 키와 열 형식은 앞서 만든 표와 다를 수 있다. 저장 계획을 앞서 만든 표에
맞추려면 DB가 실제로 지키는 구조를 알아야 한다. 여기서는 조회만 하고 표도 값도 바꾸지 않는다.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Protocol

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from autoetl.contracts import PhysicalType
from autoetl.core.context import quote_identifier
from autoetl.core.naming import ascii_lower

_COLUMN_REGISTRY = "_etl_column_registry"
_DATASETS = "_etl_datasets"
_BATCHES = "_etl_load_batches"
_KEY_HASHES = "_etl_key_hash_columns"
_NUMBER_ROLE = "surrogate_key"
_PIECE_ROLE = "extracted_slot"
_SEQUENCE_DEFAULT = "nextval("
_DUCKDB_TABLE = "database_name=current_database() AND schema_name='main' AND table_name=?"
_INTEGER_ENDINGS = ("int", "integer")
_TEXT = "text"
_DOUBLE = "double precision"
# 세 DB가 쓰는 형식 이름과, 저장 계획이 쓰는 이름. 괄호 안의 한도는 떼고 찾는다.
_TYPE_NAMES: dict[str, tuple[PhysicalType, str]] = {
    "smallint": (PhysicalType.INTEGER, "smallint"),
    "int": (PhysicalType.INTEGER, "int"),
    "integer": (PhysicalType.INTEGER, "int"),
    "bigint": (PhysicalType.INTEGER, "bigint"),
    "decimal": (PhysicalType.DECIMAL, "decimal"),
    "numeric": (PhysicalType.DECIMAL, "decimal"),
    "real": (PhysicalType.FLOAT, "real"),
    "float": (PhysicalType.FLOAT, "real"),
    "double": (PhysicalType.FLOAT, _DOUBLE),
    _DOUBLE: (PhysicalType.FLOAT, _DOUBLE),
    "boolean": (PhysicalType.BOOLEAN, "boolean"),
    "date": (PhysicalType.DATE, "date"),
    "time": (PhysicalType.TIME, "time"),
    "time without time zone": (PhysicalType.TIME, "time"),
    "timestamp": (PhysicalType.TIMESTAMP, "timestamp"),
    "timestamp without time zone": (PhysicalType.TIMESTAMP, "timestamp"),
    "timestamptz": (PhysicalType.TIMESTAMPTZ, "timestamptz"),
    "timestamp with time zone": (PhysicalType.TIMESTAMPTZ, "timestamptz"),
    "varchar": (PhysicalType.STRING, "varchar"),
    "character varying": (PhysicalType.STRING, "varchar"),
    _TEXT: (PhysicalType.STRING, _TEXT),
}
_INTEGER_BITS = {"smallint": 15, "int": 31, "bigint": 63}
# 적재기가 SQLite 열에 적는 형식과, 그 열에 담을 수 있는 값의 종류.
_SQLITE_KINDS = {
    "integer": {PhysicalType.INTEGER, PhysicalType.BOOLEAN},
    "real": {PhysicalType.DECIMAL, PhysicalType.FLOAT},
    _TEXT: {
        PhysicalType.STRING,
        PhysicalType.DATE,
        PhysicalType.TIME,
        PhysicalType.TIMESTAMP,
        PhysicalType.TIMESTAMPTZ,
    },
}


class Catalog(Protocol):
    """표 구조를 읽는 데 쓰는 DB 연결. 적재기의 DB 어댑터가 이 모양을 갖춘다."""

    engine: str

    def fetchall(self, sql: str, params: Sequence[Any] = ()) -> list[tuple[Any, ...]]: ...

    def table_exists(self, table_name: str) -> bool: ...

    def required_columns(self, table_name: str) -> list[str]: ...

    def sqlite_single_identity_pk(self, table_name: str, col_name: str) -> bool: ...

    def index_signature(
        self, table_name: str, index_name: str
    ) -> tuple[tuple[str, ...], bool] | None: ...


@dataclass(frozen=True)
class ColumnType:
    """열의 형식과 그 열에 담을 수 있는 한도."""

    kind: PhysicalType
    # 저장 계획과 열 사전에 적는 이름.
    label: str
    # 글자 수, 정수의 비트 수, 또는 숫자의 전체 자릿수와 소수 자릿수. 한도가 없으면 비어 있다.
    size: tuple[int, ...] = ()
    # 형식에 맞지 않는 값도 그대로 받는 열인지(SQLite).
    flexible: bool = False


def _type_size(numbers: str) -> tuple[int, ...] | None:
    """괄호 안의 한도를 읽는다. 숫자가 아닌 한도가 섞이면 None이다."""
    parts = [part.strip() for part in numbers.split(",")]
    if any(not part.isascii() or not part.isdigit() or len(part) > 9 for part in parts):
        return None
    return tuple(int(part) for part in parts)


def _fits_kind(kind: PhysicalType, size: tuple[int, ...]) -> bool:
    """괄호 안 숫자의 개수와 값이 그 형식에 맞는지 본다."""
    if kind is PhysicalType.STRING:
        return len(size) <= 1 and (not size or size[0] != 0)
    if kind is PhysicalType.DECIMAL and size:
        return len(size) <= 2 and size[0] != 0
    return True


def parse_column_type(label: str) -> ColumnType | None:
    """형식 이름을 읽는다. 적재기가 만들지 않는 형식이면 None이다."""
    name, opening, rest = label.strip().lower().partition("(")
    numbers, closing, ending = rest.partition(")")
    found = _TYPE_NAMES.get(" ".join(f"{name} {ending}".split()))
    if found is None or "(" in ending or ")" in ending:
        return None
    kind, short = found
    size = _type_size(numbers) if opening else ()
    if size is None or (opening and not closing):
        return None
    if not _fits_kind(kind, size):
        return None
    if kind is PhysicalType.INTEGER:
        return ColumnType(kind, short, (_INTEGER_BITS[short],))
    if kind not in {PhysicalType.STRING, PhysicalType.DECIMAL}:
        return ColumnType(kind, short)
    if kind is PhysicalType.DECIMAL and len(size) == 1:
        # 소수 자릿수를 적지 않으면 0이다.
        size = (*size, 0)
    if size:
        return ColumnType(kind, f"{short}({', '.join(map(str, size))})", size)
    return ColumnType(kind, _TEXT if kind is PhysicalType.STRING else short)


@dataclass(frozen=True)
class StoredPiece:
    """다른 열의 글에서 일부를 떼어 채운 열."""

    # 떼어 온 글이 든 열.
    source: str
    # 떼는 규칙을 적은 글.
    rule: str
    # 처음 저장할 때 적어 둔 열 형식의 이름.
    label: str
    # 떼어 낸 값이 가리키는 다른 표의 열(`표(열)`). 표를 만든 뒤에 더한 열이면 DB는 이 연결을
    # 지키지 않고 기록만 남아 있다.
    link: str | None = None

    @property
    def parent(self) -> tuple[str, str] | None:
        """떼어 낸 값이 가리키는 다른 표와 그 열. 잇지 않은 조각이면 None이다."""
        if self.link is None:
            return None
        table, _, column = self.link.partition("(")
        return table, column.removesuffix(")")


@dataclass(frozen=True)
class StoredTable:
    """이미 있는 표에서 DB가 지키는 구조."""

    name: str
    # 열 이름과 소문자 형식 이름. 차례는 표의 열 차례다.
    types: Mapping[str, str]
    # 대소문자까지 같아야 같은 이름으로 보는 DB인지(PostgreSQL).
    exact_names: bool = False
    primary_key: tuple[str, ...] = ()
    # 값을 주지 않으면 행을 더할 수 없는 열.
    required: frozenset[str] = frozenset()
    # 값을 주지 않으면 DB가 번호를 매기는 키 열.
    numbered_by_db: frozenset[str] = frozenset()
    # 앞서 저장할 때 적재기가 번호를 매긴 키 열.
    numbered_by_loader: frozenset[str] = frozenset()
    # DB만 값을 정하는 열(계산 열, 늘 자동으로 매기는 번호).
    computed: frozenset[str] = frozenset()
    # 키 말고 따로 걸린 유일 제약의 열 묶음.
    unique_sets: tuple[tuple[str, ...], ...] = ()
    # 다른 표를 가리키는 열과 그 대상(표, 열). 여러 열을 묶은 연결은 넣지 않는다.
    links: Mapping[str, tuple[str, str]] = field(default_factory=dict)
    # 적재기가 번호를 매겼는지 파일에서 왔는지 알 수 없는 정수 키 열(기록이 없는 표).
    maybe_numbered: frozenset[str] = frozenset()
    # 앞서 키로 해시해 저장한 열과, 그때 값을 맞춘 형식(형식, 통화 표시를 떼었는지).
    key_hashes: Mapping[str, tuple[PhysicalType, bool]] = field(default_factory=dict)
    # 값을 맞출 수 있는 열의 형식. 적재기가 만들지 않는 형식의 열은 넣지 않는다.
    column_types: Mapping[str, ColumnType] = field(default_factory=dict)
    # 앞서 다른 열의 글에서 떼어 채운 열. 차례는 표의 열 차례다.
    pieces: Mapping[str, StoredPiece] = field(default_factory=dict)

    @property
    def numbered(self) -> frozenset[str]:
        """파일에 없어도 번호를 매길 수 있는 키 열."""
        return self.numbered_by_db | self.numbered_by_loader

    def column(self, name: str) -> str | None:
        """DB가 `name`과 같은 열로 보는 열의 저장된 이름을 찾는다."""
        if name in self.types:
            return name
        if self.exact_names:
            return None
        key = ascii_lower(name)
        return next((stored for stored in self.types if ascii_lower(stored) == key), None)


def read_stored_tables(catalog: Catalog, names: Iterable[str]) -> dict[str, StoredTable]:
    """`names` 가운데 DB에 이미 있는 표의 구조를 읽는다."""
    read = _READERS[catalog.engine]
    tables: dict[str, StoredTable] = {}
    for name in names:
        if not catalog.table_exists(name):
            continue
        table = read(catalog, name)
        types = {column: parse_column_type(label) for column, label in table.types.items()}
        if catalog.engine == "sqlite":
            types = _sqlite_column_types(catalog, name, table.types)
        hashes = _key_hashes(catalog, name)
        tables[name] = replace(
            table,
            key_hashes=hashes,
            column_types={column: found for column, found in types.items() if found is not None},
            pieces=_recorded_pieces(catalog, table, hashes),
        )
    return tables


def _mark(catalog: Catalog) -> str:
    return "%s" if catalog.engine == "postgres" else "?"


def _key_hashes(catalog: Catalog, table: str) -> dict[str, tuple[PhysicalType, bool]]:
    if not catalog.table_exists(_KEY_HASHES):
        return {}
    rows = catalog.fetchall(
        f'SELECT "target_column", "source_type", "currency_integer" FROM "{_KEY_HASHES}" '
        f'WHERE "target_table" = {_mark(catalog)}',
        (table,),
    )
    # 형식 이름 뒤에는 값을 맞추는 방식의 판이 `-`로 붙을 수 있다.
    return {
        str(column): (PhysicalType(str(label).split("-", 1)[0]), bool(currency))
        for column, label, currency in rows
    }


def _recorded_roles(catalog: Catalog, table: str) -> dict[str, set[str]]:
    """앞서 저장할 때 적어 둔 열의 역할을 `{열: 역할들}`로 읽는다. 기록이 없으면 비어 있다."""
    if not catalog.table_exists(_COLUMN_REGISTRY):
        return {}
    roles: dict[str, set[str]] = {}
    for column, role in catalog.fetchall(
        f'SELECT DISTINCT "target_column", "data_role" FROM "{_COLUMN_REGISTRY}" '
        f'WHERE "target_table" = {_mark(catalog)}',
        (table,),
    ):
        roles.setdefault(str(column), set()).add(str(role))
    return roles


def _recorded_pieces(
    catalog: Catalog, table: StoredTable, key_hashes: Iterable[str]
) -> dict[str, StoredPiece]:
    """앞서 저장할 때 다른 열의 글에서 떼어 채운 열과 그 규칙을 찾는다.

    같은 열을 여러 번 채웠으면 처음 적은 규칙을 따른다. 되돌린 적재는 남긴 값이 없으므로 보지
    않는다. 가려서 저장한 열은 다른 표와 잇는 키로 해시했을 때만 다시 채울 수 있다.
    """
    if not all(catalog.table_exists(name) for name in (_COLUMN_REGISTRY, _DATASETS, _BATCHES)):
        return {}
    rows = catalog.fetchall(
        'SELECT r."target_column", r."data_role", r."dataset_id", r."source_column", '
        'r."transform_rule", r."db_type", r."foreign_key_ref", r."masking_policy" '
        f'FROM "{_COLUMN_REGISTRY}" r '
        f'JOIN "{_DATASETS}" d ON r."dataset_id" = d."dataset_id" '
        f'JOIN "{_BATCHES}" b ON d."batch_id" = b."batch_id" '
        f'WHERE r."target_table" = {_mark(catalog)} '
        "AND b.\"status\" IN ('succeeded', 'partial') "
        'ORDER BY d."loaded_at", r."column_order"',
        (table.name,),
    )
    first: dict[str, tuple[Any, ...]] = {}
    for row in rows:
        first.setdefault(str(row[0]), row)
    saved_as = {(row[2], row[3]): str(row[0]) for row in rows if row[1] != _PIECE_ROLE}
    masked = {str(row[0]) for row in rows if row[-1] != "none"}.difference(key_hashes)
    pieces: dict[str, StoredPiece] = {}
    for column in table.types:
        if column not in first or column in masked or column in table.computed:
            continue
        _, role, dataset, origin, rule, label, link, _ = first[column]
        source = saved_as.get((dataset, origin), "")
        if role == _PIECE_ROLE and source in table.types:
            pieces[column] = StoredPiece(source, str(rule), str(label), link)
    return pieces


def _numbered_by_loader(key: Sequence[str], roles: Mapping[str, set[str]]) -> frozenset[str]:
    return frozenset(column for column in key if _NUMBER_ROLE in roles.get(column, ()))


def _maybe_numbered(
    key: Sequence[str], types: Mapping[str, str], known: Iterable[str]
) -> frozenset[str]:
    """값이 어디서 오는지(`known`: 기록, 기본값, 자동 번호) 알 수 없는 정수 키 열을 찾는다."""
    return frozenset(
        c for c in set(key).difference(known) if c in types and types[c].endswith(_INTEGER_ENDINGS)
    )


def _unique_sets(
    catalog: Catalog, table: str, indexes: Iterable[str], key: tuple[str, ...]
) -> list[tuple[str, ...]]:
    """유일 인덱스의 열 묶음을 모은다. 일부 행에만 걸리거나 식으로 만든 인덱스는 뺀다."""
    signatures = (catalog.index_signature(table, index) for index in indexes)
    return [found[0] for found in signatures if found is not None and found[1] and found[0] != key]


def _read_sqlite(catalog: Catalog, table: str) -> StoredTable:
    quoted = quote_identifier(table)
    # cid, 이름, 형식, NOT NULL, 기본값, 키 차례, 숨김(2와 3은 계산 열)
    rows = catalog.fetchall(f"PRAGMA table_xinfo({quoted})")
    key = tuple(str(r[1]) for r in sorted(rows, key=lambda r: int(r[5])) if int(r[5]) > 0)
    roles = _recorded_roles(catalog, table)
    numbered = _sqlite_numbered(catalog, table, key, roles)
    required = set(catalog.required_columns(table))
    # SQLite는 정수가 아닌 키에 빈칸을 받아 준다. 빈 키로는 행을 구분할 수 없으니 값이 있어야 한다.
    required.update(
        str(r[1]) for r in rows if int(r[5]) > 0 and r[4] is None and str(r[1]) not in numbered
    )
    indexes = [
        str(r[1])
        for r in catalog.fetchall(f"PRAGMA index_list({quoted})")
        if int(r[2]) and str(r[3]) != "pk"
    ]
    types = {str(r[1]): str(r[2]).strip().lower() for r in rows}
    defaults = [str(r[1]) for r in rows if r[4] is not None]
    return StoredTable(
        name=table,
        types=types,
        primary_key=key,
        required=frozenset(required),
        numbered_by_db=numbered,
        numbered_by_loader=_numbered_by_loader(key, roles),
        computed=frozenset(str(r[1]) for r in rows if int(r[6]) in (2, 3)),
        unique_sets=tuple(_unique_sets(catalog, table, indexes, key)),
        links=_sqlite_links(catalog, table),
        maybe_numbered=_maybe_numbered(key, types, [*numbered, *defaults, *roles]),
    )


def _sqlite_column_types(
    catalog: Catalog, table: str, declared: Mapping[str, str]
) -> dict[str, ColumnType | None]:
    """SQLite 열에 담기로 한 값의 형식을 읽는다.

    SQLite에는 날짜나 예/아니오 형식이 없어, 적재기가 그 열을 처음 만들 때 적어 둔 형식을 본다.
    기록이 없는 글자 열은 날짜인지 글인지 알 수 없으므로 뺀다.
    """
    recorded: dict[str, str] = {}
    if catalog.table_exists(_COLUMN_REGISTRY):
        for column, label in catalog.fetchall(
            f'SELECT "target_column", "db_type" FROM "{_COLUMN_REGISTRY}" '
            'WHERE "target_table" = ? ORDER BY rowid',
            (table,),
        ):
            recorded.setdefault(str(column), str(label))
    types: dict[str, ColumnType | None] = {}
    for column, label in declared.items():
        found = parse_column_type(recorded.get(column, ""))
        if found is None or found.kind not in _SQLITE_KINDS.get(label, ()):
            found = parse_column_type(label) if label in {"integer", "real"} else None
        if found is None:
            continue
        # SQLite는 글자 수와 자릿수를 지키지 않고, 정수는 모두 64비트로 담는다.
        size = (_INTEGER_BITS["bigint"],) if found.kind is PhysicalType.INTEGER else ()
        # 행 번호로 쓰는 정수 키만은 다른 형식의 값을 거절한다.
        flexible = not catalog.sqlite_single_identity_pk(table, column)
        types[column] = replace(found, size=size, flexible=flexible)
    return types


def _sqlite_numbered(
    catalog: Catalog, table: str, key: tuple[str, ...], roles: Mapping[str, set[str]]
) -> frozenset[str]:
    """값을 주지 않으면 SQLite가 번호를 매기는 키 열을 찾는다.

    파일에서 온 정수 키도 SQLite는 번호를 매길 수 있지만, 그러면 원본에 없는 번호를 지어내게
    된다. 적재기는 파일에서 온 키에만 NOT NULL을 붙이므로 기록과 함께 보고 가려낸다.
    """
    if len(key) != 1 or not catalog.sqlite_single_identity_pk(table, key[0]):
        return frozenset()
    definition = str(
        catalog.fetchall("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,))[
            0
        ][0]
    )
    not_null = any(
        str(r[1]) == key[0] and int(r[3])
        for r in catalog.fetchall(f"PRAGMA table_info({quote_identifier(table)})")
    )
    counts_up = _sqlite_counts_up(definition, key[0])
    came_from_file = not_null and not counts_up and key[0] in roles
    return frozenset() if came_from_file else frozenset(key)


def _sqlite_counts_up(definition: str, column: str) -> bool:
    """키 열에 AUTOINCREMENT가 붙었는지 본다. 열 이름이나 기본값의 글자는 세지 않는다."""
    try:
        tree = sqlglot.parse_one(definition, read="sqlite")
    except SqlglotError:
        tree = None
    if not isinstance(tree, exp.Create):
        return re.search(r"\bAUTOINCREMENT\b", definition, re.IGNORECASE) is not None
    return any(
        ascii_lower(found.name) == ascii_lower(column)
        and found.find(exp.AutoIncrementColumnConstraint) is not None
        for found in tree.find_all(exp.ColumnDef)
    )


def _sqlite_links(catalog: Catalog, table: str) -> dict[str, tuple[str, str]]:
    # 번호, 차례, 대상 표, 열, 대상 열(대상의 키를 이름 없이 가리키면 비어 있다)
    by_link: dict[int, list[tuple[Any, ...]]] = {}
    for row in catalog.fetchall(f"PRAGMA foreign_key_list({quote_identifier(table)})"):
        by_link.setdefault(int(row[0]), []).append(row)
    links: dict[str, tuple[str, str]] = {}
    for rows in by_link.values():
        if len(rows) != 1:
            continue
        found = catalog.fetchall(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=? COLLATE NOCASE",
            (rows[0][2],),
        )
        if not found:
            continue
        parent = str(found[0][0])
        targets = [rows[0][4]]
        if targets[0] is None:
            info = catalog.fetchall(f"PRAGMA table_info({quote_identifier(parent)})")
            targets = [r[1] for r in info if int(r[5]) > 0]
        if len(targets) == 1:
            links[str(rows[0][3])] = (parent, str(targets[0]))
    return links


def _read_duckdb(catalog: Catalog, table: str) -> StoredTable:
    columns = catalog.fetchall(
        f"SELECT column_name, data_type, column_default FROM duckdb_columns() "
        f"WHERE {_DUCKDB_TABLE} ORDER BY column_index",
        (table,),
    )
    types = {str(name): str(label).strip().lower() for name, label, _ in columns}
    defaults = {str(name): str(value) for name, _, value in columns if value is not None}
    constraints = catalog.fetchall(
        f"SELECT constraint_type, constraint_column_names, referenced_table, "
        f"referenced_column_names FROM duckdb_constraints() WHERE {_DUCKDB_TABLE}",
        (table,),
    )
    key = next((tuple(map(str, c[1])) for c in constraints if c[0] == "PRIMARY KEY"), ())
    indexes = catalog.fetchall(
        f"SELECT index_name FROM duckdb_indexes() WHERE {_DUCKDB_TABLE} AND is_unique", (table,)
    )
    roles = _recorded_roles(catalog, table)
    return StoredTable(
        name=table,
        types=types,
        primary_key=key,
        required=frozenset(catalog.required_columns(table)),
        numbered_by_db=frozenset(
            c for c in key if defaults.get(c, "").lower().startswith(_SEQUENCE_DEFAULT)
        ),
        numbered_by_loader=_numbered_by_loader(key, roles),
        computed=_duckdb_computed(catalog, table),
        unique_sets=(
            *(tuple(map(str, c[1])) for c in constraints if c[0] == "UNIQUE"),
            *_unique_sets(catalog, table, [str(r[0]) for r in indexes], key),
        ),
        links={
            str(c[1][0]): (str(c[2]), str(c[3][0]))
            for c in constraints
            if c[0] == "FOREIGN KEY" and len(c[1]) == 1
        },
        maybe_numbered=_maybe_numbered(key, types, [*defaults, *roles]),
    )


def _duckdb_computed(catalog: Catalog, table: str) -> frozenset[str]:
    """계산 열을 표를 만든 문장에서 찾는다. DuckDB의 열 목록은 계산식을 기본값처럼 보여 준다."""
    rows = catalog.fetchall(f"SELECT sql FROM duckdb_tables() WHERE {_DUCKDB_TABLE}", (table,))
    definition = str(rows[0][0]) if rows else ""
    if "GENERATED ALWAYS AS" not in definition.upper():
        return frozenset()
    try:
        tree = sqlglot.parse_one(definition, dialect="duckdb")
    except SqlglotError:
        return frozenset()
    return frozenset(
        column.name
        for column in tree.find_all(exp.ColumnDef)
        if column.find(exp.GeneratedAsIdentityColumnConstraint, exp.ComputedColumnConstraint)
    )


def _read_postgres(catalog: Catalog, table: str) -> StoredTable:
    columns = catalog.fetchall(
        "SELECT c.column_name, format_type(a.atttypid, a.atttypmod), c.column_default, "
        "c.identity_generation, c.is_generated "
        "FROM information_schema.columns c "
        "JOIN pg_namespace n ON n.nspname = c.table_schema "
        "JOIN pg_class t ON t.relnamespace = n.oid AND t.relname = c.table_name "
        "JOIN pg_attribute a ON a.attrelid = t.oid AND a.attname = c.column_name "
        "WHERE c.table_schema = current_schema() AND c.table_name = %s "
        "ORDER BY c.ordinal_position",
        (table,),
    )
    # 여러 열을 묶은 제약은 열마다 한 줄씩 나온다. 다른 스키마의 표는 이름을 비워 둔다.
    constraints = catalog.fetchall(
        "SELECT c.contype::text, c.conname, a.attname, p.relname, pa.attname "
        "FROM pg_constraint c "
        "JOIN pg_class t ON t.oid = c.conrelid "
        "JOIN pg_namespace n ON n.oid = t.relnamespace "
        "CROSS JOIN LATERAL unnest(c.conkey) WITH ORDINALITY AS k(attnum, ord) "
        "JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.attnum "
        "LEFT JOIN pg_class p ON p.oid = c.confrelid AND p.relnamespace = t.relnamespace "
        "LEFT JOIN pg_attribute pa ON pa.attrelid = c.confrelid AND pa.attnum = c.confkey[k.ord] "
        "WHERE n.nspname = current_schema() AND t.relname = %s AND c.contype IN ('p', 'f') "
        "ORDER BY c.contype, c.conname, k.ord",
        (table,),
    )
    key = tuple(str(r[2]) for r in constraints if r[0] == "p")
    links: dict[str, list[tuple[Any, ...]]] = {}
    for row in constraints:
        if row[0] == "f":
            links.setdefault(str(row[1]), []).append(row)
    indexes = catalog.fetchall(
        "SELECT indexname FROM pg_indexes WHERE schemaname = current_schema() AND tablename = %s",
        (table,),
    )
    numbered = {
        str(name)
        for name, _, default, identity, _ in columns
        if identity is not None or str(default or "").lower().startswith(_SEQUENCE_DEFAULT)
    }
    types = {str(r[0]): str(r[1]).strip().lower() for r in columns}
    roles = _recorded_roles(catalog, table)
    known = [str(name) for name, _, default, identity, _ in columns if default or identity]
    return StoredTable(
        name=table,
        types=types,
        exact_names=True,
        primary_key=key,
        required=frozenset(catalog.required_columns(table)),
        numbered_by_db=frozenset(c for c in key if c in numbered),
        numbered_by_loader=_numbered_by_loader(key, roles),
        computed=frozenset(
            str(name)
            for name, _, _, identity, generated in columns
            if identity == "ALWAYS" or generated == "ALWAYS"
        ),
        unique_sets=tuple(_unique_sets(catalog, table, [str(r[0]) for r in indexes], key)),
        links={
            str(rows[0][2]): (str(rows[0][3]), str(rows[0][4]))
            for rows in links.values()
            if len(rows) == 1 and rows[0][3] is not None
        },
        maybe_numbered=_maybe_numbered(key, types, [*known, *roles]),
    )


_READERS: dict[str, Callable[[Catalog, str], StoredTable]] = {
    "sqlite": _read_sqlite,
    "duckdb": _read_duckdb,
    "postgres": _read_postgres,
}
