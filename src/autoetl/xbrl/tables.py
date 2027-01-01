"""공시를 담는 표 둘과 뷰 하나.

표의 이름과 칸은 정해져 있다. 원본에서 자동으로 고르지 않는다.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Collection, Sequence
from datetime import date, datetime
from decimal import Decimal
from functools import partial
from typing import Any, Literal, NamedTuple

from autoetl.contracts import MaskingPolicy, SensitiveType
from autoetl.core.db_loader import AUDIT_COLUMNS, _DbAdapter, _qi, mask_value
from autoetl.core.errors import InputError
from autoetl.xbrl.models import FilingInfo, FilingKey, OpenedFiling

FILINGS_TABLE = "xbrl_filings"
FACTS_TABLE = "xbrl_facts"
LATEST_VIEW = "xbrl_latest_filings"

ColumnKind = Literal["text", "date", "integer", "boolean", "number"]

#: DuckDB의 숫자 칸이 담는 정수 자릿수와 소수 자릿수.
_DUCKDB_INTEGER_DIGITS = 28
_DUCKDB_FRACTION_DIGITS = 10

#: 실수형은 쓰지 않는다. SQLite에는 십진수 형식이 없어 숫자 칸의 형식을 비워 두고, 정수는
#: INTEGER로, 소수는 적힌 그대로의 글자로 넣는다. 형식을 NUMERIC으로 두면 실수로 바뀐다.
COLUMN_TYPES: dict[str, dict[ColumnKind, str]] = {
    "sqlite": {
        "text": "TEXT",
        "date": "TEXT",
        "integer": "INTEGER",
        "boolean": "INTEGER",
        "number": "",
    },
    "duckdb": {
        "text": "VARCHAR",
        "date": "DATE",
        "integer": "BIGINT",
        "boolean": "BOOLEAN",
        "number": f"DECIMAL({_DUCKDB_INTEGER_DIGITS + _DUCKDB_FRACTION_DIGITS}, "
        f"{_DUCKDB_FRACTION_DIGITS})",
    },
    "postgres": {
        "text": "TEXT",
        "date": "DATE",
        "integer": "BIGINT",
        "boolean": "BOOLEAN",
        "number": "NUMERIC",
    },
}


class Column(NamedTuple):
    """표의 칸 하나."""

    name: str
    kind: ColumnKind
    #: 컬럼 사전에 적는 역할(`data_role`).
    role: str
    required: bool = False


FILING_COLUMNS = (
    Column("format", "integer", "discrete_numeric"),
    Column("source", "text", "categorical_nominal", required=True),
    Column("filing_id", "text", "code_identifier", required=True),
    Column("company_id", "text", "code_identifier"),
    Column("company_name", "text", "categorical_nominal"),
    Column("report", "text", "categorical_nominal"),
    Column("amended", "boolean", "boolean"),
    Column("period_end", "date", "temporal"),
    Column("filed_at", "date", "temporal"),
    Column("received_at", "text", "temporal"),
    Column("source_urls", "text", "free_text"),
    Column("zip_bytes", "integer", "discrete_numeric", required=True),
    Column("zip_sha256", "text", "code_identifier", required=True),
    Column("taxonomy", "text", "categorical_nominal"),
)
FACT_COLUMNS = (
    Column("source", "text", "categorical_nominal", required=True),
    Column("filing_id", "text", "code_identifier", required=True),
    Column("company_id", "text", "code_identifier"),
    Column("account_id", "text", "code_identifier", required=True),
    Column("account_name", "text", "categorical_nominal"),
    Column("account_origin", "text", "categorical_nominal", required=True),
    Column("period_start", "date", "temporal"),
    Column("period_end", "date", "temporal"),
    Column("consolidation", "text", "categorical_nominal"),
    Column("dimensions", "text", "structured_string"),
    Column("unit", "text", "categorical_nominal"),
    Column("value_number", "number", "continuous_numeric"),
    Column("value_text", "text", "free_text"),
    Column("lang", "text", "categorical_nominal"),
    Column("decimals", "text", "categorical_nominal"),
)
KEY_COLUMNS = ("source", "filing_id")
TABLES: dict[str, tuple[Column, ...]] = {
    FILINGS_TABLE: FILING_COLUMNS,
    FACTS_TABLE: FACT_COLUMNS,
}
_AUDIT_COLUMNS = tuple(Column(name, "text", "", required=True) for name in AUDIT_COLUMNS)

_INDEXES = {
    "xbrl_facts_filing_idx": KEY_COLUMNS,
    "xbrl_facts_account_idx": ("company_id", "account_id", "period_end"),
}
_INSERT_ROWS = 20_000

_EMAIL = re.compile(r"[\w.+-]{1,64}@(?:[\w-]{1,63}\.){1,8}[A-Za-z]{2,24}", re.ASCII)
#: 재무 숫자를 전화번호로 잘못 보지 않게, 지역 번호가 빈칸으로만 떨어진 것은 보지 않는다.
_PHONE = re.compile(
    r"(?<![\w.,-])(?:1[568]\d{2}-\d{4}"
    r"|(?:\+\d{1,3}[-. ])?(?:\(\d{2,4}\) ?|\d{1,4}[-.])\d{3,4}[-.]\d{4})(?![\w-])",
    re.ASCII,
)


def schema_fingerprint(table: str) -> str:
    """칸의 이름과 형식으로 만든 열여섯 자리."""
    shape = [[column.name, column.kind, column.required] for column in TABLES[table]]
    return hashlib.sha256(json.dumps(shape).encode()).hexdigest()[:16]


class AuditStamp(NamedTuple):
    """행마다 적는 이력. 표마다 데이터셋이 다르다."""

    batch_id: str
    dataset_ids: dict[str, str]
    loaded_at: str

    def values(self, table: str) -> tuple[str, str, str]:
        return self.batch_id, self.dataset_ids[table], self.loaded_at


class SavedFiling(NamedTuple):
    """공시 하나를 저장한 결과."""

    facts: int
    #: 앞서 저장한 같은 공시를 지우고 다시 넣었는가.
    replaced: bool
    #: 숫자 칸에 담을 수 없어 글자 칸에 넣은 숫자.
    numbers_as_text: int


class FilingTables:
    """DB에 있는 공시 표. 트랜잭션은 부르는 쪽이 열고 닫는다."""

    def __init__(self, adapter: _DbAdapter) -> None:
        self._adapter = adapter
        self._insert_columns: dict[str, tuple[Column, ...]] = {}

    def lock(self) -> None:
        """PostgreSQL에서 같은 공시를 동시에 넣지 않게 한다."""
        self._adapter.lock_postgres_target_names([FACTS_TABLE, FILINGS_TABLE])

    def known(self) -> set[FilingKey]:
        """이미 저장한 공시."""
        if not self._check_columns(FILINGS_TABLE):
            return set()
        rows = self._adapter.fetchall(f'SELECT "source", "filing_id" FROM "{FILINGS_TABLE}"')
        return {FilingKey(source, filing_id) for source, filing_id in rows}

    def prepare(self, *, audit: bool) -> None:
        """표가 없으면 만들고 뷰는 지금 정의로 바꾼다. 이력 열은 이미 있는 표를 따른다."""
        for table, columns in TABLES.items():
            if not self._check_columns(table):
                wanted = (*columns, *_AUDIT_COLUMNS) if audit else columns
                self._adapter.execute(self._table_ddl(table, wanted))
            existing = set(self._adapter.existing_columns(table))
            self._insert_columns[table] = tuple(
                column for column in (*columns, *_AUDIT_COLUMNS) if column.name in existing
            )
        if self._adapter.engine != "duckdb":
            # DuckDB는 인덱스가 있으면 넣는 속도가 크게 느려지고, 없어도 훑는 속도가 빠르다.
            for name, keys in _INDEXES.items():
                listed = ", ".join(_qi(key) for key in keys)
                self._adapter.execute(
                    f'CREATE INDEX IF NOT EXISTS "{name}" ON "{FACTS_TABLE}" ({listed})'
                )
        self._create_view()

    def has(self, key: FilingKey) -> bool:
        p = self._adapter.placeholder
        row = self._adapter.fetchone(
            f'SELECT 1 FROM "{FILINGS_TABLE}" WHERE "source" = {p} AND "filing_id" = {p}',
            (key.source, key.filing_id),
        )
        return row is not None

    def hides_contacts(self) -> bool:
        """앞서 글 속의 이메일과 전화번호를 가려 저장한 적이 있는가."""
        if not self._adapter.table_exists("_etl_column_registry"):
            return False
        p = self._adapter.placeholder
        row = self._adapter.fetchone(
            f'SELECT 1 FROM "_etl_column_registry" WHERE "target_table" = {p} '
            f'AND "target_column" = {p} AND "masking_policy" = {p} LIMIT 1',
            (FACTS_TABLE, "value_text", MaskingPolicy.MASK.value),
        )
        return row is not None

    def save(self, filing: OpenedFiling, stamp: AuditStamp, *, mask_contacts: bool) -> SavedFiling:
        """공시 하나를 넣는다. 이미 있으면 지우고 다시 넣는다."""
        info = filing.info
        key = FilingKey(info.source, info.filing_id)
        replaced = self.has(key)
        if replaced:
            p = self._adapter.placeholder
            for table in (FACTS_TABLE, FILINGS_TABLE):
                self._adapter.execute(
                    f'DELETE FROM "{table}" WHERE "source" = {p} AND "filing_id" = {p}',
                    (key.source, key.filing_id),
                )
        self._insert(FILINGS_TABLE, [_filing_row(info)], stamp)
        rows: list[tuple[Any, ...]] = []
        numbers_as_text = 0
        for fact in filing.facts:
            number, text = self._number(fact.value_number), fact.value_text
            if number is None and fact.value_number is not None:
                text = format(fact.value_number, "f")
                numbers_as_text += 1
            elif text is not None and mask_contacts:
                text = hide_contacts(text)
            rows.append(
                (
                    info.source,
                    info.filing_id,
                    info.company_id,
                    fact.account_id,
                    fact.account_name,
                    fact.account_origin,
                    fact.period_start,
                    fact.period_end,
                    fact.consolidation,
                    fact.dimensions,
                    fact.unit,
                    number,
                    text,
                    fact.lang,
                    fact.decimals,
                )
            )
        self._insert(FACTS_TABLE, rows, stamp)
        return SavedFiling(len(rows), replaced, numbers_as_text)

    def _check_columns(self, table: str) -> bool:
        """표가 있으면 True. 이름만 같은 다른 표면 거절한다."""
        existing = self._adapter.existing_columns(table)
        if not existing:
            return False
        missing = [column.name for column in TABLES[table] if column.name not in existing]
        if missing:
            raise InputError(
                f"이 DB에 이름이 `{table}`이지만 공시 표가 아닌 표가 있습니다"
                f"(없는 칸: {', '.join(missing)}). 다른 DB에 저장하거나 그 표의 이름을 바꿔 주세요."
            )
        return True

    def _table_ddl(self, table: str, columns: Collection[Column]) -> str:
        types = COLUMN_TYPES[self._adapter.engine]
        lines = [
            " ".join(
                part
                for part in (
                    _qi(column.name),
                    types[column.kind],
                    "NOT NULL" if column.required else "",
                )
                if part
            )
            for column in columns
        ]
        if table == FILINGS_TABLE:
            lines.append(f"PRIMARY KEY ({', '.join(_qi(key) for key in KEY_COLUMNS)})")
        return f'CREATE TABLE "{table}" (\n    ' + ",\n    ".join(lines) + "\n)"

    def _create_view(self) -> None:
        # 앞서 만든 뷰가 옛 정의로 남아 있으면 고친 규칙이 닿지 않으므로 바꾼다.
        if not self._may_replace_view():
            return
        if self._adapter.engine == "sqlite":
            self._adapter.execute(f'DROP VIEW IF EXISTS "{LATEST_VIEW}"')
            guard = ""
        else:
            guard = "OR REPLACE "
        self._adapter.execute(f'CREATE {guard}VIEW "{LATEST_VIEW}" AS\n{latest_filings_sql()}')

    def _may_replace_view(self) -> bool:
        """그 이름이 비었거나 내 뷰일 때만 바꾼다. 표나 남의 뷰를 바꾸려 하면 오류가 난다."""
        if not self._adapter.table_exists(LATEST_VIEW):
            return True
        if self._adapter.engine == "sqlite":
            # SQLite의 table_exists는 표만 보므로 같은 이름의 표가 있다는 뜻이다.
            return False
        p = self._adapter.placeholder
        if self._adapter.engine == "duckdb":
            query = (
                "SELECT 1 FROM information_schema.tables WHERE table_schema = 'main' "
                f"AND table_name = {p} AND table_type = 'VIEW'"
            )
        else:
            query = (
                "SELECT 1 FROM pg_views WHERE schemaname = current_schema() "
                f"AND viewname = {p} AND pg_has_role(viewowner, 'USAGE')"
            )
        return self._adapter.fetchone(query, (LATEST_VIEW,)) is not None

    def _insert(self, table: str, rows: Sequence[tuple[Any, ...]], stamp: AuditStamp) -> None:
        if not rows:
            return
        columns = self._insert_columns[table]
        if len(columns) > len(TABLES[table]):
            # 기존 표에 이력 열이 일부만 있으면 있는 열의 값만 붙인다.
            audit = dict(zip(AUDIT_COLUMNS, stamp.values(table), strict=True))
            extra = tuple(audit[column.name] for column in columns[len(TABLES[table]) :])
            rows = [(*row, *extra) for row in rows]
        names = ", ".join(_qi(column.name) for column in columns)
        if self._adapter.engine == "sqlite":
            rows = [
                tuple(cell.isoformat() if isinstance(cell, date) else cell for cell in row)
                for row in rows
            ]
        if self._adapter.engine != "duckdb":
            marks = ", ".join([self._adapter.placeholder] * len(columns))
            self._adapter.executemany(f'INSERT INTO "{table}" ({names}) VALUES ({marks})', rows)
            return
        # DuckDB는 행마다 넣으면 수십 배 느리다. 칸마다 목록 하나로 묶어 한꺼번에 넣는다.
        types = COLUMN_TYPES["duckdb"]
        values = ", ".join(
            f"CAST(unnest(CAST(? AS VARCHAR[])) AS {types['number']})"
            if column.kind == "number"
            else f"unnest(CAST(? AS {types[column.kind]}[]))"
            for column in columns
        )
        for start in range(0, len(rows), _INSERT_ROWS):
            chunk = rows[start : start + _INSERT_ROWS]
            self._adapter.execute(
                f'INSERT INTO "{table}" ({names}) SELECT {values}',
                [list(cells) for cells in zip(*chunk, strict=True)],
            )

    def _number(self, value: Decimal | None) -> Decimal | int | str | None:
        """숫자를 DB에 넣을 모양으로 바꾼다. 숫자 칸에 담을 수 없으면 None."""
        if value is None or self._adapter.engine == "postgres":
            return value
        text = format(value, "f")
        whole, _, fraction = text.partition(".")
        fraction = fraction.rstrip("0")
        if self._adapter.engine == "duckdb":
            fits = (
                len(whole.lstrip("+-0")) <= _DUCKDB_INTEGER_DIGITS
                and len(fraction) <= _DUCKDB_FRACTION_DIGITS
            )
            return text if fits else None
        if not fraction and -(2**63) <= int(whole) < 2**63:
            return int(whole)
        return text


def latest_filings_sql() -> str:
    """같은 회사, 보고서, 기간의 공시 가운데 재무 숫자가 든 가장 최근 것을 고르는 문장.

    회사, 보고서, 기간 가운데 하나라도 모르면 다른 공시와 견주지 않고 그대로 둔다. 낸 날을
    모르는 정정공시는 원본을 고친 것으로 보고 날짜 있는 공시보다 앞에 둔다. 숫자는 단위가
    있는 값으로 알아본다. 숫자 칸에 담지 못해 글자 칸에 넣은 숫자도 있기 때문이다.
    """
    columns = ", ".join(_qi(column.name) for column in FILING_COLUMNS)
    return (
        f"SELECT {columns}\n"
        "FROM (\n"
        "    SELECT f.*, ROW_NUMBER() OVER (\n"
        '        PARTITION BY f."source", f."company_id", f."report", f."period_end",\n'
        '            CASE WHEN f."company_id" IS NULL OR f."report" IS NULL\n'
        '                OR f."period_end" IS NULL THEN f."filing_id" END\n'
        '        ORDER BY CASE WHEN f."amended" AND f."filed_at" IS NULL THEN 0\n'
        '            WHEN f."filed_at" IS NOT NULL THEN 1 ELSE 2 END, f."filed_at" DESC,\n'
        '            CASE WHEN f."amended" THEN 0 ELSE 1 END, f."filing_id" DESC\n'
        '    ) AS "newest"\n'
        f'    FROM "{FILINGS_TABLE}" AS f\n'
        "    WHERE EXISTS (\n"
        f'        SELECT 1 FROM "{FACTS_TABLE}" AS v\n'
        '        WHERE v."source" = f."source" AND v."filing_id" = f."filing_id"\n'
        '            AND v."unit" IS NOT NULL\n'
        "    )\n"
        ") AS ranked\n"
        'WHERE "newest" = 1'
    )


def hide_contacts(text: str) -> str:
    """글 속의 이메일과 전화번호를 표의 `mask`와 같게 가린다. 사람의 이름은 찾지 못한다."""
    for pattern, kind in ((_EMAIL, SensitiveType.EMAIL), (_PHONE, SensitiveType.PHONE_NUMBER)):
        text = pattern.sub(partial(_mask, kind), text)
    return text


def _mask(kind: SensitiveType, found: re.Match[str]) -> str:
    return mask_value(found[0], kind, MaskingPolicy.MASK)


def _filing_row(info: FilingInfo) -> tuple[Any, ...]:
    return (
        info.format,
        info.source,
        info.filing_id,
        info.company_id,
        info.company_name,
        info.report,
        info.amended,
        info.period_end,
        info.filed_at,
        _utc_text(info.received_at),
        json.dumps(info.source_urls, ensure_ascii=False) if info.source_urls else None,
        info.zip_bytes,
        info.zip_sha256,
        info.taxonomy,
    )


def _utc_text(moment: datetime | None) -> str | None:
    """`2031-04-01T09:15:00Z` 모양. 관리 표의 시각과 같게 적는다."""
    return None if moment is None else moment.strftime("%Y-%m-%dT%H:%M:%SZ")
