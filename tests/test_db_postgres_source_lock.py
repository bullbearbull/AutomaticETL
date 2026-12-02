"""PostgreSQL concurrency regression for one source loaded under two name schemes."""

from __future__ import annotations

import hashlib
import importlib
import os
import threading
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from autoetl.contracts import SchemaOverrideSpec
from autoetl.core import db_loader
from autoetl.core.db_loader import _DbAdapter, load_tables
from autoetl.core.errors import InputError

_DSN_ENV = "AUTOETL_TEST_POSTGRES_DSN"
_FAKE_SCHEMA = "autoetl_test_schema"
_ISOLATION_OPTIONS = [
    pytest.param(None, id="default-isolation"),
    pytest.param(r"-c default_transaction_isolation=repeatable\ read", id="repeatable-read"),
]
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


def _schema_dsn(dsn: str, schema: str, *, options: str | None = None) -> str:
    """Add search_path and options to a DSN without dropping its keyword/value parameters."""
    conninfo = importlib.import_module("psycopg.conninfo")
    params = conninfo.conninfo_to_dict(dsn)
    additions = [f"-c search_path={schema}"]
    if options:
        additions.insert(0, options)
    existing = params.get("options")
    params["options"] = " ".join(value for value in [existing, *additions] if value)
    return str(conninfo.make_conninfo(**params))


def test_schema_dsn_keeps_keyword_value_parameters_and_existing_options() -> None:
    psycopg = pytest.importorskip("psycopg")
    dsn = _schema_dsn(
        "dbname=autoetl host=db.example.invalid user=tester options='-c statement_timeout=5s'",
        "autoetl_test_abc",
    )
    params = psycopg.conninfo.conninfo_to_dict(dsn)
    assert params["dbname"] == "autoetl"
    assert params["host"] == "db.example.invalid"
    assert params["user"] == "tester"
    assert params["options"] == "-c statement_timeout=5s -c search_path=autoetl_test_abc"


@pytest.fixture(params=_ISOLATION_OPTIONS)
def postgres_target(request: pytest.FixtureRequest) -> Iterator[str]:
    dsn = _postgres_dsn()
    if dsn is None:
        pytest.skip(f"{_DSN_ENV} is not set or psycopg is not installed")
    psycopg = importlib.import_module("psycopg")
    schema = f"autoetl_test_{uuid4().hex[:12]}"
    with psycopg.connect(dsn) as admin:
        admin.execute(f'CREATE SCHEMA "{schema}"')
    try:
        yield _schema_dsn(dsn, schema, options=request.param)
    finally:
        with psycopg.connect(dsn) as admin:
            admin.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')


class _StopAfterLocks(Exception):
    """Stop a load once the advisory lock stage has been observed."""


class _RecordingLockAdapter(_DbAdapter):
    def __init__(self, target: str | Path, engine: str, *, read_only: bool = False) -> None:
        super().__init__(target, engine, read_only=read_only)
        self.locked_keys: list[int] = []

    def execute(self, sql: str, params: Sequence[Any] = ()) -> Any:
        if sql == "SELECT current_schema()":
            return super().execute(f"SELECT '{_FAKE_SCHEMA}'")
        if sql == "SELECT pg_advisory_xact_lock(%s)":
            self.locked_keys.append(int(params[0]))
            return None
        return super().execute(sql, params)


def test_source_locks_use_schema_in_sorted_unique_sha_keys(tmp_path: Path) -> None:
    adapter = _RecordingLockAdapter(tmp_path / "locks.sqlite", "sqlite")
    try:
        adapter.engine = "postgres"
        adapter.lock_postgres_source_hashes(("ff" * 32, "00" * 32, "ff" * 32, ""))
        adapter.lock_postgres_source_hashes(())
    finally:
        adapter.close()

    digests = {"ff" * 32, "00" * 32}
    expected = sorted(
        int.from_bytes(
            hashlib.sha256(f"autoetl:source:{_FAKE_SCHEMA}:{digest}".encode()).digest()[:8],
            "big",
            signed=True,
        )
        for digest in digests
    )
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


@pytest.mark.parametrize(
    ("include_management_tables", "expected_events"),
    [
        pytest.param(True, ["begin", "targets", "sources"], id="managed"),
        pytest.param(False, ["begin", "targets"], id="unmanaged"),
    ],
)
def test_load_tables_takes_source_locks_only_with_management_tables(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    include_management_tables: bool,
    expected_events: list[str],
) -> None:
    source = tmp_path / "고객목록.csv"
    source.write_text(_CUSTOMER_CSV, encoding="utf-8")
    events: list[str] = []

    class OrderingAdapter(_DbAdapter):
        def __init__(self, target: str | Path, engine: str, *, read_only: bool = False) -> None:
            super().__init__(target, "sqlite", read_only=read_only)
            self.began = False

        def lock_postgres_target_names(self, table_names: Sequence[str]) -> None:
            events.append("targets")

        def lock_postgres_source_hashes(self, source_hashes: Sequence[str]) -> None:
            events.append("sources")

        def begin(self) -> None:
            events.append("begin")
            self.began = True
            super().begin()

    original_reject = db_loader._reject_alias_history_sources

    def reject_after_locks(adapter: _DbAdapter, *args: Any, **kwargs: Any) -> None:
        # 사전 확인은 적재 트랜잭션 밖에서 돌므로 잠금 뒤의 재확인에서만 멈춘다.
        if getattr(adapter, "began", False):
            raise _StopAfterLocks
        original_reject(adapter, *args, **kwargs)

    monkeypatch.setattr(db_loader, "_DbAdapter", OrderingAdapter)
    monkeypatch.setattr(db_loader, "_reject_alias_history_sources", reject_after_locks)
    overrides = SchemaOverrideSpec(
        include_management_tables=include_management_tables,
        include_audit_columns=False,
    )
    with pytest.raises(_StopAfterLocks):
        load_tables(
            [source],
            db_path=tmp_path / "ordering.sqlite",
            engine="postgres",
            overrides=overrides,
            name_style="english",
        )
    assert events == expected_events


def test_load_tables_acquires_source_locks_within_postgres_transaction(
    tmp_path: Path, postgres_target: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "고객목록.csv"
    source.write_text(_CUSTOMER_CSV, encoding="utf-8")
    events: list[str] = []

    class OrderingAdapter(_DbAdapter):
        def lock_postgres_target_names(self, table_names: Sequence[str]) -> None:
            events.append("targets")
            super().lock_postgres_target_names(table_names)

        def lock_postgres_source_hashes(self, source_hashes: Sequence[str]) -> None:
            events.append("sources")
            super().lock_postgres_source_hashes(source_hashes)

        def begin(self) -> None:
            events.append("begin")
            super().begin()

    monkeypatch.setattr(db_loader, "_DbAdapter", OrderingAdapter)
    _, result = load_tables(
        [source],
        db_path=postgres_target,
        engine="postgres",
        name_style="english",
    )
    assert result.status == "succeeded"
    assert events[:3] == ["begin", "targets", "sources"]
