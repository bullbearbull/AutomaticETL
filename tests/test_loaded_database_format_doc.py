"""``docs/loaded-database-format.md``가 실제로 만든 DB와 계약 코드에 맞는지 확인한다.

다른 프로그램은 이 문서만 보고 DB와 JSON을 읽는다. 표·열·항목·값이 하나라도 다르면 실패한다.
"""

from __future__ import annotations

import ast
import importlib
import inspect
import os
import re
import shlex
import sqlite3
from collections.abc import Callable, Iterator
from decimal import Decimal
from enum import Enum
from pathlib import Path
from types import ModuleType, NoneType, UnionType
from typing import Annotated, Any, NamedTuple, Union, get_args, get_origin
from uuid import uuid4

import duckdb
import pytest
import sqlglot
from sqlglot import exp

from autoetl.cli import main
from autoetl.contracts import (
    CONTRACTS_VERSION,
    ColumnMapping,
    ColumnRoleCategory,
    DbLoadResult,
    FilingLoadResult,
    MaskingPolicy,
    MultiTableLoadPlan,
    NullHandling,
    PhysicalType,
    SchemaOverrideSpec,
    SensitiveType,
    SensitivityLevel,
    TableAndFilingLoadResult,
    TableSourceKind,
    TargetColumn,
)
from autoetl.contracts.common import ContractModel
from autoetl.core import db_loader, load_planner
from autoetl.core.db_loader import load_tables, mask_value, rollback_batch
from autoetl.core.ddl.postgres import _postgres_type
from autoetl.core.errors import InputError
from autoetl.core.stages.s02_profile import DEFAULT_MISSING_MARKERS
from autoetl.folder.data_store import SOURCE_FILE_ROLE
from autoetl.xbrl.loader import FIXED_TABLES_ID, load_filings
from autoetl.xbrl.sources import find_filings
from autoetl.xbrl.tables import COLUMN_TYPES, LATEST_VIEW, TABLES
from tests import _xbrl_helpers

_DOC = Path(__file__).resolve().parents[1] / "docs" / "loaded-database-format.md"
_FIX = (
    f"docs/{_DOC.name}와 다릅니다. 문서를 함께 고치고, "
    "10절의 규칙대로 형식 버전을 올려야 하는지 확인하세요."
)
_DSN_ENV = "AUTOETL_TEST_POSTGRES_DSN"
_ENGINES = ("sqlite", "duckdb", "postgres")


class DocTable(NamedTuple):
    """문서의 표 하나와, 그 표가 딸린 제목의 이름."""

    name: str
    header: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]


class Column(NamedTuple):
    """문서에 적는 모양으로 바꾼 DB의 열 하나."""

    name: str
    type: str
    null: str
    key: str


# --- 문서 읽기 ---


def _cells(line: str) -> tuple[str, ...]:
    return tuple(cell.strip() for cell in line.strip().strip("|").split("|"))


def _parse_tables(text: str) -> list[DocTable]:
    tables: list[DocTable] = []
    name = ""
    block: list[str] = []
    for line in [*re.sub(r"```.*?```", "", text, flags=re.DOTALL).splitlines(), ""]:
        if line.startswith("|"):
            block.append(line)
            continue
        if block:
            header, _, *rows = map(_cells, block)
            tables.append(DocTable(name, header, tuple(rows)))
            block = []
        if heading := re.match(r"#+ (?:`([^`]+)`)?(.*)", line):
            name = heading[1] or heading[2]
    return tables


_TEXT = _DOC.read_text(encoding="utf-8")
_TABLES = _parse_tables(_TEXT)


def _tables_with(*header: str) -> dict[str, DocTable]:
    return {table.name: table for table in _TABLES if table.header == header}


def _table_with(*header: str) -> DocTable:
    (table,) = _tables_with(*header).values()
    return table


def _code(cell: str) -> str:
    return cell.strip("`")


def _types(engine: str) -> dict[str, str]:
    """4절의 형식 이름(글자·정수·작은 정수)이 DB마다 무엇인지."""
    table = _tables_with("이 절의 형식", "SQLite", "DuckDB", "PostgreSQL")["4. 관리 표"]
    return {row[0]: row[1 + _ENGINES.index(engine)] for row in table.rows}


def _documented_columns(engine: str) -> dict[str, list[Column]]:
    types = _types(engine)
    return {
        name: [Column(_code(row[0]), types[row[1]], row[2], row[3]) for row in table.rows]
        for name, table in _tables_with("열", "형식", "NULL", "키", "뜻").items()
    }


def _documented_row_columns(engine: str) -> list[Column]:
    types = _types(engine)
    table = _table_with("열", "형식", "NULL", "뜻")
    return [Column(_code(row[0]), types[row[1]], row[2], "") for row in table.rows]


# --- 예시 DB 만들기 ---


def _write_example(folder: Path) -> list[Path]:
    """문서에 적힌 CSV 두 개를 그대로 파일로 만든다."""
    paths = []
    for name, content in re.findall(r"`([^`\n]+\.csv)`\n\n```csv\n(.*?)```", _TEXT, re.DOTALL):
        path = folder / name
        path.write_text(content, encoding="utf-8")
        paths.append(path)
    assert [path.name for path in paths] == ["회원.csv", "주문.csv"]
    return paths


@pytest.fixture(params=_ENGINES)
def database(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[tuple[str, str]]:
    """(DB 종류, 저장할 곳). PostgreSQL은 시험용 DSN이 있을 때만 확인한다."""
    engine = str(request.param)
    if engine != "postgres":
        yield engine, str(tmp_path / f"가게.{engine}")
        return
    dsn = os.environ.get(_DSN_ENV)
    if not dsn:
        pytest.skip(f"{_DSN_ENV} is not set")
    psycopg = pytest.importorskip("psycopg")
    schema = f"autoetl_test_{uuid4().hex[:12]}"
    with psycopg.connect(dsn) as admin:
        admin.execute(f'CREATE SCHEMA "{schema}"')
    try:
        conninfo = importlib.import_module("psycopg.conninfo")
        yield engine, str(conninfo.make_conninfo(dsn, options=f"-c search_path={schema}"))
    finally:
        with psycopg.connect(dsn) as admin:
            admin.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')


def _query(engine: str, db: str, sql: str) -> tuple[list[str], list[tuple[Any, ...]]]:
    connect: dict[str, Callable[[str], Any]] = {
        "sqlite": sqlite3.connect,
        "duckdb": lambda path: duckdb.connect(path, read_only=True),
        "postgres": lambda dsn: importlib.import_module("psycopg").connect(dsn),
    }
    connection = connect[engine](db)
    try:
        cursor = connection.execute(sql)
        return [column[0] for column in cursor.description], cursor.fetchall()
    finally:
        connection.close()


def _load_with_codes(folder: Path, engine: str, db: str) -> MultiTableLoadPlan:
    """키 열을 코드로 바꿔 저장해, 비밀 키에 관한 표 두 개까지 모두 만든다."""
    overrides = SchemaOverrideSpec.model_validate(
        {"columns": [{"table": "회원", "source_column": "회원번호", "masking": "hash"}]}
    )
    bundle, result = load_tables(
        _write_example(folder), db_path=db, engine=engine, overrides=overrides
    )
    assert result.status == "partial"
    return bundle.load_plan


# --- DB의 열 읽기 ---

_SQLITE_COLUMNS = """
SELECT m.name, c.name, c.type, c."notnull", c.pk, f."table"
FROM sqlite_master AS m
JOIN pragma_table_info(m.name) AS c
LEFT JOIN pragma_foreign_key_list(m.name) AS f ON f."from" = c.name
WHERE m.type = 'table'
ORDER BY m.name, c.cid
"""
_STANDARD_COLUMNS = """
SELECT c.table_name, c.column_name, upper(c.data_type), c.is_nullable = 'NO',
       EXISTS (
           SELECT 1
           FROM information_schema.key_column_usage AS k
           JOIN information_schema.table_constraints AS t
             ON t.constraint_schema = k.constraint_schema AND t.constraint_name = k.constraint_name
           WHERE t.constraint_type = 'PRIMARY KEY' AND k.table_schema = c.table_schema
             AND k.table_name = c.table_name AND k.column_name = c.column_name
       ),
       (
           SELECT max(p.table_name)
           FROM information_schema.key_column_usage AS k
           JOIN information_schema.referential_constraints AS r
             ON r.constraint_schema = k.constraint_schema AND r.constraint_name = k.constraint_name
           JOIN information_schema.table_constraints AS p
             ON p.constraint_schema = r.unique_constraint_schema
            AND p.constraint_name = r.unique_constraint_name
           WHERE k.table_schema = c.table_schema
             AND k.table_name = c.table_name AND k.column_name = c.column_name
       )
FROM information_schema.columns AS c
WHERE c.table_schema = current_schema()
ORDER BY c.table_name, c.ordinal_position
"""


def _column(name: str, kind: str, required: bool, is_key: bool, parent: str | None) -> Column:
    key = ["기본 키"] if is_key else []
    if parent:
        key.append(f"→ `{parent}`")
    return Column(name, kind, "없음" if required or is_key else "있음", ", ".join(key))


def _actual_columns(engine: str, db: str) -> dict[str, list[Column]]:
    sql = _SQLITE_COLUMNS if engine == "sqlite" else _STANDARD_COLUMNS
    columns: dict[str, list[Column]] = {}
    for table, name, kind, required, is_key, parent in _query(engine, db, sql)[1]:
        columns.setdefault(table, []).append(_column(name, kind, required, is_key, parent))
    return columns


def _created_tables(sql: str) -> Iterator[exp.Schema]:
    for statement in sqlglot.parse(sql, read="postgres"):
        if isinstance(statement, exp.Create) and isinstance(statement.this, exp.Schema):
            yield statement.this


def _type_name(kind: exp.DataType) -> str:
    return "INTEGER" if kind.is_type("INT") else kind.sql()


def _ddl_columns(sql: str) -> dict[str, list[Column]]:
    """PostgreSQL ``CREATE TABLE`` 문장에 적힌 열. PostgreSQL 없이도 확인하려고 쓴다."""
    columns: dict[str, list[Column]] = {}
    for schema in _created_tables(sql):
        shared = {name.name for key in schema.find_all(exp.PrimaryKey) for name in key.expressions}
        columns[schema.this.name] = [
            _column(
                column.name,
                _type_name(column.args["kind"]),
                column.find(exp.NotNullColumnConstraint) is not None,
                column.name in shared or column.find(exp.PrimaryKeyColumnConstraint) is not None,
                next((ref.this.this.name for ref in column.find_all(exp.Reference)), None),
            )
            for column in schema.find_all(exp.ColumnDef)
        ]
    return columns


def test_columns_match_the_database(database: tuple[str, str], tmp_path: Path) -> None:
    engine, db = database
    _load_with_codes(tmp_path, engine, db)
    actual = _actual_columns(engine, db)

    managed = {table: columns for table, columns in actual.items() if table.startswith("_etl_")}
    assert managed == _documented_columns(engine), _FIX
    for table in ("회원", "주문"):
        assert actual[table][-3:] == _documented_row_columns(engine), _FIX


def test_columns_match_the_postgres_statements(tmp_path: Path) -> None:
    db = str(tmp_path / "가게.sqlite")
    plan = _load_with_codes(tmp_path, "sqlite", db)
    # 비밀 키에 관한 표 두 개는 세 DB에 같은 문장으로 만든다.
    _, key_tables = _query(
        "sqlite",
        db,
        "SELECT sql FROM sqlite_master WHERE name IN "
        "('_etl_masking_keys', '_etl_key_hash_columns')",
    )
    statements = [
        db_loader.render_management_tables_ddl("postgres"),
        *(row[0] for row in key_tables),
    ]
    documented = _documented_columns("postgres")
    assert _ddl_columns(";\n".join(statements)) == documented, _FIX

    names = [row[0] for row in _table_with("표", "한 행의 뜻", "있는 때").rows]
    listed = {_code(name) for name in names if name.startswith("`")}
    assert listed == set(documented), _FIX

    (selected,) = [c for c in plan.candidates if c.id == plan.selected_candidate_id]
    strategies = {strategy.target_table: strategy for strategy in plan.table_plans}
    for table in selected.tables:
        sql = db_loader._build_business_table_ddl(
            table, strategies[table.name], {}, engine="postgres", include_audit_columns=True
        )
        assert _ddl_columns(sql)[table.name][-3:] == _documented_row_columns("postgres"), _FIX


def test_links_found_later_are_only_in_the_registry(
    database: tuple[str, str], tmp_path: Path
) -> None:
    engine, db = database
    members, orders = _write_example(tmp_path)
    for sources in ([orders], [members, orders], [orders]):
        load_tables(sources, db_path=db, engine=engine, force_reload=True)

    keys = {column.name: column.key for column in _actual_columns(engine, db)["주문"]}
    assert keys["주문번호"] == "기본 키", _FIX
    assert keys["회원번호"] == "", _FIX
    _, links = _query(
        engine,
        db,
        'SELECT r."foreign_key_ref" FROM "_etl_column_registry" AS r '
        'JOIN "_etl_datasets" AS d ON d."dataset_id" = r."dataset_id" '
        "WHERE r.\"target_table\" = '주문' AND r.\"target_column\" = '회원번호' "
        'ORDER BY d."loaded_at"',
    )
    assert links == [(None,), ("회원(회원번호)",), (None,)], _FIX


# --- 값의 형식 ---


def _stored_types(kind: PhysicalType, engine: str) -> set[str]:
    """길이·자릿수·크기를 바꿔 가며 실제로 고르는 형식을 모은다."""
    found = set()
    for precision, scale, length, largest in ((5, 1, 4, 9.0), (None, None, None, 3e9)):
        column = TargetColumn(
            name="열",
            physical_type=kind,
            precision=precision,
            scale=scale,
            source_columns=["열"],
            nullable=True,
        )
        resolved = _postgres_type(column, length, (0.0, largest), full_scan=True)
        mapping = ColumnMapping(
            source_column="열",
            target_table="표",
            target_column="열",
            type_cast=load_planner._pg_type_cast_label(column, resolved),
            null_handling=NullHandling.NULL,
        )
        stored = db_loader._dialect_col_type(column, mapping, engine)
        if engine == "postgres":
            assert mapping.type_cast == stored.lower()
        found.add(re.sub(r"\(\d+\)", "(n)", re.sub(r"\(\d+, \d+\)", "(p, s)", stored)))
    return found


@pytest.mark.parametrize("engine", _ENGINES)
def test_value_types_match_the_loader(engine: str) -> None:
    table = _table_with("값", "SQLite", "DuckDB", "PostgreSQL")
    documented = {
        _code(row[0]): set(re.split(r", (?![^(]*\))", row[1 + _ENGINES.index(engine)]))
        for row in table.rows
    }
    assert documented == {kind.value: _stored_types(kind, engine) for kind in PhysicalType}, _FIX


# --- JSON의 항목 ---

_JSON_TYPES = {str: "string", int: "integer", float: "number", bool: "boolean"}


def _item_type(annotation: Any) -> str:
    """계약의 형식 표시를 문서에 적는 모양으로 바꾼다."""
    origin, args = get_origin(annotation), get_args(annotation)
    if origin is Annotated:
        return _item_type(args[0])
    if origin in (Union, UnionType):
        (inner,) = [arg for arg in args if arg is not NoneType]
        return f"{_item_type(inner)}?"
    if origin is list:
        return f"{_item_type(args[0])}[]"
    if origin is dict:
        return f"{{{_item_type(args[0])}: {_item_type(args[1])}}}"
    return _JSON_TYPES.get(annotation) or str(annotation.__name__)


def _named_types(annotation: Any) -> Iterator[type]:
    if isinstance(annotation, type) and issubclass(annotation, (ContractModel, Enum)):
        yield annotation
    for arg in get_args(annotation):
        yield from _named_types(arg)


def _reachable(*roots: type) -> dict[str, type]:
    """``roots``에서 이어지는 계약 모델과 정해진 값의 묶음."""
    found: dict[str, type] = {}
    waiting = list(roots)
    while waiting:
        kind = waiting.pop()
        if kind.__name__ in found:
            continue
        found[kind.__name__] = kind
        if issubclass(kind, ContractModel):
            for field in kind.model_fields.values():
                waiting.extend(_named_types(field.annotation))
    return found


_CONTRACTS = _reachable(
    MultiTableLoadPlan,
    DbLoadResult,
    FilingLoadResult,
    TableAndFilingLoadResult,
    SchemaOverrideSpec,
)


def test_json_items_match_the_contracts() -> None:
    documented = {
        name: {_code(row[0]): row[1] for row in table.rows}
        for name, table in _tables_with("항목", "형식", "뜻").items()
    }
    actual = {
        name: {item: _item_type(field.annotation) for item, field in kind.model_fields.items()}
        for name, kind in _CONTRACTS.items()
        if issubclass(kind, ContractModel)
    }
    assert documented == actual, _FIX


# --- 정해진 값 ---


def _text(node: ast.AST | None) -> str | None:
    """글자 상수. f-문자열의 빈자리는 ``<…>``로 적고, 글자가 아니면 ``None``."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(_text(part) or "<…>" for part in node.values)
    return None


def _nodes(module: ModuleType) -> list[ast.AST]:
    return list(ast.walk(ast.parse(inspect.getsource(module))))


def _assigned_texts(module: ModuleType, *names: str) -> set[str]:
    """모듈에서 ``이름 = "글자"``나 ``이름[…] = "글자"``로 넣는 글자."""
    found = set()
    for node in _nodes(module):
        if not isinstance(node, ast.Assign):
            continue
        targets = [t.value if isinstance(t, ast.Subscript) else t for t in node.targets]
        if any(isinstance(target, ast.Name) and target.id in names for target in targets):
            found.add(_text(node.value))
    return {text for text in found if text is not None}


def _transform_names() -> set[str]:
    returned = {
        _text(node.value)
        for node in ast.walk(ast.parse(inspect.getsource(load_planner._default_transform)))
        if isinstance(node, ast.Return)
    }
    names = _assigned_texts(load_planner, "transform", "transforms", "_REDACTED_SLOT_EXTRACT")
    # f-문자열로 만드는 이름은 문서에 적는 모양으로 바꾼다. 새 모양이 생기면 아래에서 걸린다.
    names -= {"pii_<…>", "cast_to_<…>"}
    policies = {f"pii_{policy.value}" for policy in MaskingPolicy if policy != MaskingPolicy.NONE}
    split_out = {"cast_to_<형식>", "NULLIF(regexp_extract(…), '')"}
    return {name for name in returned if name} | names | policies | split_out


def _engine_names() -> set[str]:
    with pytest.raises(InputError, match="지원: ") as raised:
        db_loader._normalize_engine("없는 DB")
    return set(re.findall(r"\w+", str(raised.value).split("지원: ")[1]))


def _batch_statuses(folder: Path) -> set[str]:
    db = str(folder / "되돌리기.sqlite")
    _, result = load_tables(_write_example(folder), db_path=db)
    rollback_batch(db, result.batch_id)
    _, rows = _query("sqlite", db, 'SELECT "status" FROM "_etl_load_batches"')
    pattern = DbLoadResult.model_json_schema()["properties"]["status"]["pattern"]
    return {*re.findall(r"\w+", pattern), *(row[0] for row in rows)}


def test_value_lists_match_the_code(tmp_path: Path) -> None:
    kinds = _CONTRACTS | _reachable(TableSourceKind, SensitivityLevel, SensitiveType)
    actual = {
        name: {str(item.value) for item in kind}
        for name, kind in kinds.items()
        if issubclass(kind, Enum) and kind is not PhysicalType
    }
    roles = {role.value for role in ColumnRoleCategory}
    actual["data_role"] = roles | _assigned_texts(db_loader, "role") | {SOURCE_FILE_ROLE}
    actual["error_category"] = _assigned_texts(db_loader, "err_cat")
    actual["transform"] = _transform_names()
    actual["db_engine"] = _engine_names()
    actual["status"] = _batch_statuses(tmp_path)
    actual["selected_candidate_id"] = {
        text
        for node in _nodes(load_planner)
        if re.fullmatch(r"C\d_[A-Z_]+", text := _text(node) or "")
    } | {FIXED_TABLES_ID}

    documented = {
        name: {_code(row[0]) for row in table.rows}
        for name, table in _tables_with("값", "뜻").items()
    }
    assert documented == actual, _FIX


# --- 공시 표 ---


def test_filing_columns_match_the_code() -> None:
    kinds = {
        "글자": "text",
        "날짜": "date",
        "정수": "integer",
        "예/아니요": "boolean",
        "숫자": "number",
    }
    documented = {
        name: [(_code(row[0]), kinds[row[1]], row[2] == "없음") for row in table.rows]
        for name, table in _tables_with("공시 열", "형식", "빈칸", "뜻").items()
    }
    assert documented == {
        name: [(column.name, column.kind, column.required) for column in columns]
        for name, columns in TABLES.items()
    }, _FIX

    types = _tables_with("이 절의 형식", "SQLite", "DuckDB", "PostgreSQL")["공시 열의 형식"]
    assert {
        engine: {
            kinds[row[0]]: "" if row[index] == "(정하지 않음)" else row[index] for row in types.rows
        }
        for index, engine in enumerate(_ENGINES, start=1)
    } == COLUMN_TYPES, _FIX


def test_filing_example_query_works(tmp_path: Path) -> None:
    body = (
        _xbrl_helpers.context("now", "2099-12-31")
        + _xbrl_helpers.unit("usd", "iso4217:USD")
        + '<us-gaap:Assets contextRef="now" unitRef="usd" decimals="0">5</us-gaap:Assets>'
    )
    _xbrl_helpers.write_sidecar(_xbrl_helpers.sec_zip(tmp_path, body))
    db = str(tmp_path / "공시.sqlite")
    load_filings(db, find_filings([tmp_path]))
    (query,) = re.findall(rf"```sql\n([^`]*{LATEST_VIEW}[^`]*)```", _TEXT)
    _, rows = _query("sqlite", db, query)
    assert rows == [("Acme Example Corp.", "2099-12-31", None, 5, "USD")]


def test_masked_examples_match_the_loader() -> None:
    for kind, original, stored in _table_with("종류", "원래 값", "저장한 값").rows:
        masked = mask_value(original, SensitiveType(_code(kind)), MaskingPolicy.MASK)
        assert masked == stored.replace("\\*", "*"), _FIX


def test_missing_markers_match_the_profiler() -> None:
    (line,) = re.findall(r"^- 빈 칸과 (.+)은 NULL로 저장합니다\.$", _TEXT, re.MULTILINE)
    assert set(re.findall(r"`([^`]+)`", line)) == DEFAULT_MISSING_MARKERS, _FIX


# --- 읽는 예시 ---


def _shown(value: object) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, (int, float, Decimal)):
        return f"{Decimal(str(value)).normalize():f}"
    return str(value)


def _example_command() -> list[str]:
    command = re.search(r"```bash\nautoetl (load .+)\n```", _TEXT)
    assert command is not None
    return shlex.split(command[1])


def test_reading_examples_give_the_documented_rows(
    database: tuple[str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine, db = database
    _write_example(tmp_path)
    monkeypatch.chdir(tmp_path)
    args = _example_command()
    args[args.index("--db") + 1] = db
    assert main([*args, "--engine", engine]) == 0

    examples = re.findall(r"```sql\n(.*?)```\n\n((?:\|[^\n]*\n)+)", _TEXT, re.DOTALL)
    assert len(examples) == 5
    for sql, block in examples:
        (expected,) = _parse_tables(block)
        names, rows = _query(engine, db, sql)
        assert tuple(names) == expected.header
        assert tuple(tuple(map(_shown, row)) for row in rows) == expected.rows, sql


def test_commands_give_the_documented_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    sources = [path.name for path in _write_example(tmp_path)]
    monkeypatch.chdir(tmp_path)

    assert main(["analyze", *sources, "--out", "계획"]) == 0
    MultiTableLoadPlan.model_validate_json(
        (tmp_path / "계획" / "load_plan.json").read_text(encoding="utf-8")
    )
    capsys.readouterr()
    assert main([*_example_command(), "--json"]) == 0
    result = DbLoadResult.model_validate_json(capsys.readouterr().out)

    _, rows = _query("sqlite", "가게.sqlite", 'SELECT "overrides_json" FROM "_etl_load_batches"')
    SchemaOverrideSpec.model_validate_json(rows[0][0])
    assert result.contract_version == CONTRACTS_VERSION


def test_format_version_is_the_current_one() -> None:
    current = re.search(r"지금 형식 버전은 `([^`]+)`입니다", _TEXT)
    assert current is not None
    assert current[1] == CONTRACTS_VERSION, _FIX
    versions = [_code(row[0]) for row in _table_with("형식 버전", "프로그램 버전", "바뀐 것").rows]
    assert CONTRACTS_VERSION in versions, _FIX
