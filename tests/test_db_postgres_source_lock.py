"""PostgreSQL concurrency regression for one source loaded under two name schemes."""

from __future__ import annotations

import hashlib
import importlib
import os
import threading
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit
from uuid import uuid4

import pytest

from autoetl.contracts import SchemaOverrideSpec
from autoetl.core import db_loader
from autoetl.core.db_loader import _DbAdapter, load_tables
from autoetl.core.errors import InputError

_DSN_ENV = "AUTOETL_TEST_POSTGRES_DSN"
_CUSTOMER_CSV = (
    "고객번호,고객명,이메일\n1001,가온,gaon@example.invalid\n1002,나래,narae@example.invalid\n"
)
_MEMO_CSV = "메모번호,내용\n1,가온\n"


def _postgres_dsn() -> str | None:
    try:
        importlib.import_module("psycopg")
    except ImportError:
        return None
    return os.environ.get(_DSN_ENV) or None


def _schema_dsn(dsn: str, schema: str) -> str:
    parts = urlsplit(dsn)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query["options"] = f"-c search_path={schema}"
    return urlunsplit(parts._replace(query=urlencode(query, quote_via=quote)))


@pytest.fixture
def postgres_target() -> Iterator[str]:
    dsn = _postgres_dsn()
    if dsn is None:
        pytest.skip(f"{_DSN_ENV} is not set or psycopg is not installed")
    psycopg = importlib.import_module("psycopg")
    schema = f"autoetl_test_{uuid4().hex[:12]}"
    with psycopg.connect(dsn) as admin:
        admin.execute(f'CREATE SCHEMA "{schema}"')
    try:
        yield _schema_dsn(dsn, schema)
    finally:
        with psycopg.connect(dsn) as admin:
            admin.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')


class _RecordingLockAdapter(_DbAdapter):
    def __init__(self, target: str | Path, engine: str, *, read_only: bool = False) -> None:
        super().__init__(target, engine, read_only=read_only)
        self.locked_keys: list[int] = []

    def execute(self, sql: str, params: Sequence[Any] = ()) -> Any:
        if sql == "SELECT pg_advisory_xact_lock(%s)":
            self.locked_keys.append(int(params[0]))
            return None
        return super().execute(sql, params)


def test_source_locks_use_sorted_unique_sha_keys(tmp_path: Path) -> None:
    adapter = _RecordingLockAdapter(tmp_path / "locks.sqlite", "sqlite")
    try:
        adapter.engine = "postgres"
        adapter.lock_postgres_source_hashes(("ff" * 32, "00" * 32, "ff" * 32, ""))
    finally:
        adapter.close()

    digests = sorted({"ff" * 32, "00" * 32})
    expected = [
        int.from_bytes(
            hashlib.sha256(f"autoetl:source:{digest}".encode()).digest()[:8],
            "big",
            signed=True,
        )
        for digest in digests
    ]
    assert adapter.locked_keys == expected
    assert len(adapter.locked_keys) == 2


def test_concurrent_name_styles_load_one_source_once(
    tmp_path: Path, postgres_target: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "고객목록.csv"
    source.write_text(_CUSTOMER_CSV, encoding="utf-8")
    seed = tmp_path / "메모.csv"
    seed.write_text(_MEMO_CSV, encoding="utf-8")
    # 관리 테이블을 미리 만들어 동시 적재의 DDL 경합을 없앤다.
    _, seeded = load_tables([seed], db_path=postgres_target, engine="postgres")
    assert seeded.status == "succeeded"

    # 두 적재가 사전 별칭 이력 확인을 모두 통과한 뒤에만 적재를 시작하게 한다.
    barrier = threading.Barrier(2, timeout=30)
    original_begin = _DbAdapter.begin

    def synchronized_begin(self: _DbAdapter) -> None:
        if self.engine == "postgres":
            barrier.wait()
        original_begin(self)

    monkeypatch.setattr(_DbAdapter, "begin", synchronized_begin)

    outcomes: dict[str, str | Exception] = {}
    outcomes_lock = threading.Lock()

    def run(name_style: str) -> None:
        try:
            _, result = load_tables(
                [source],
                db_path=postgres_target,
                engine="postgres",
                name_style=name_style,
            )
            outcome: str | Exception = result.status
        except Exception as exc:
            outcome = exc
        with outcomes_lock:
            outcomes[name_style] = outcome

    threads = [threading.Thread(target=run, args=(style,)) for style in ("english", "original")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=90)

    assert len(outcomes) == 2
    failures = [value for value in outcomes.values() if isinstance(value, Exception)]
    assert [value for value in outcomes.values() if value == "succeeded"] == ["succeeded"]
    assert len(failures) == 1
    assert isinstance(failures[0], InputError)
    assert "이전 이름" in str(failures[0])

    adapter = _DbAdapter(postgres_target, "postgres", read_only=True)
    try:
        loaded = [table for table in ("customer_list", "고객목록") if adapter.table_exists(table)]
    finally:
        adapter.close()
    assert len(loaded) == 1


def test_load_tables_acquires_source_locks_within_postgres_transaction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "고객목록.csv"
    source.write_text(_CUSTOMER_CSV, encoding="utf-8")
    events: list[str] = []

    class OrderingAdapter(_DbAdapter):
        def __init__(self, target: str | Path, engine: str, *, read_only: bool = False) -> None:
            super().__init__(target, "sqlite", read_only=read_only)

        def lock_postgres_target_names(self, table_names: Sequence[str]) -> None:
            events.append("targets")

        def lock_postgres_source_hashes(self, source_hashes: Sequence[str]) -> None:
            events.append("sources")

        def begin(self) -> None:
            events.append("begin")
            super().begin()

    monkeypatch.setattr(db_loader, "_DbAdapter", OrderingAdapter)
    overrides = SchemaOverrideSpec(include_management_tables=False, include_audit_columns=False)
    _, result = load_tables(
        [source],
        db_path=tmp_path / "ordering.sqlite",
        engine="postgres",
        overrides=overrides,
        name_style="english",
    )
    assert result.status == "succeeded"
    assert events[:3] == ["begin", "targets", "sources"]
