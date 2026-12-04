"""손상된 SQLite 입력 파일 처리 회귀 테스트.

SQLite 헤더만 흉내 낸 손상 파일은 쓰기·읽기 모두 사용자 입력 오류(종료 코드 1)로 끝나야
하고, 원본 파일 바이트는 어떤 경우에도 바뀌지 않아야 한다. DuckDB엔진에 DB가 아닌
파일을 주는 경우도 같은 입력 오류로 정리되는지 확인한다.
"""

from __future__ import annotations

import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import duckdb
import pytest

from autoetl.cli import main as cli_main
from autoetl.core.db_loader import (
    _DbAdapter,
    inspect_db_catalog,
    render_management_tables_ddl,
    rollback_batch,
)
from autoetl.core.errors import InputError

_CORRUPT_SQLITE_BYTES = b"SQLite format 3\x00" + bytes(200)
_SQLITE = "sqlite"
_DUCKDB = "duckdb"
_CATALOG = "catalog"


def _write_corrupt_sqlite(path: Path) -> bytes:
    path.write_bytes(_CORRUPT_SQLITE_BYTES)
    return _CORRUPT_SQLITE_BYTES


@pytest.fixture
def corrupt_db(tmp_path: Path) -> Path:
    return tmp_path / "broken.db"


@pytest.fixture
def sample_csv(tmp_path: Path) -> Path:
    csv_path = tmp_path / "table.csv"
    csv_path.write_text("이름,금액\n가,10\n나,20\n", encoding="utf-8")
    return csv_path


@pytest.mark.parametrize("read_only", [False, True])
def test_adapter_rejects_corrupt_sqlite_file(corrupt_db: Path, read_only: bool) -> None:
    original = _write_corrupt_sqlite(corrupt_db)

    with pytest.raises(InputError):
        _DbAdapter(corrupt_db, _SQLITE, read_only=read_only)

    assert corrupt_db.read_bytes() == original


def test_adapter_keeps_locking_errors_unchanged(tmp_path: Path) -> None:
    """잠금 오류(OperationalError)는 입력 오류로 바꾸지 않고 그대로 전파한다."""
    db_path = tmp_path / "locked.db"
    with sqlite3.connect(db_path) as setup:
        setup.execute("CREATE TABLE t (a INTEGER)")
    locker = sqlite3.connect(db_path, isolation_level=None)
    try:
        locker.execute("BEGIN EXCLUSIVE")
        with pytest.raises(sqlite3.OperationalError):
            _DbAdapter(db_path, _SQLITE)
    finally:
        locker.execute("ROLLBACK")
        locker.close()


def test_catalog_cli_rejects_corrupt_sqlite(corrupt_db: Path) -> None:
    original = _write_corrupt_sqlite(corrupt_db)

    assert cli_main([_CATALOG, str(corrupt_db)]) == 1

    assert corrupt_db.read_bytes() == original


def test_catalog_rollback_cli_rejects_corrupt_sqlite(corrupt_db: Path) -> None:
    original = _write_corrupt_sqlite(corrupt_db)

    assert cli_main([_CATALOG, str(corrupt_db), "--rollback", "x"]) == 1

    assert corrupt_db.read_bytes() == original


def test_load_cli_rejects_corrupt_sqlite(corrupt_db: Path, sample_csv: Path) -> None:
    original = _write_corrupt_sqlite(corrupt_db)

    assert cli_main(["load", str(sample_csv), "--db", str(corrupt_db)]) == 1

    assert corrupt_db.read_bytes() == original


def test_duckdb_engine_rejects_non_db_file(tmp_path: Path) -> None:
    db_path = tmp_path / "notes.duckdb"
    original = b"just some plain text, not a database\n"
    db_path.write_bytes(original)

    assert cli_main([_CATALOG, str(db_path), "--engine", _DUCKDB]) == 1

    assert db_path.read_bytes() == original


def test_duckdb_engine_rejects_foreign_format_file(tmp_path: Path) -> None:
    """다른 DB 형식(SQLite 머리글) 파일도 조회 단계에서 입력 오류(종료 코드 1)로 정리된다."""
    db_path = tmp_path / "foreign.duckdb"
    original = _CORRUPT_SQLITE_BYTES
    db_path.write_bytes(original)

    with pytest.raises(InputError):
        inspect_db_catalog(db_path, engine=_DUCKDB)

    assert db_path.read_bytes() == original


def _hold_duckdb_file(path: Path) -> subprocess.Popen[str]:
    """다른 프로세스에서 DuckDB 파일을 열어 잠금을 잡고 대기하는 프로세스를 띄운다."""
    script = (
        "import sys, time\n"
        "import duckdb\n"
        "duckdb.connect(sys.argv[1])\n"
        "print('ready', flush=True)\n"
        "time.sleep(60)\n"
    )
    holder = subprocess.Popen(
        [sys.executable, "-c", script, str(path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert holder.stdout is not None
    if holder.stdout.readline().strip() != "ready":
        holder.kill()
        holder.wait()
        pytest.skip("다른 프로세스가 DuckDB 파일을 열지 못했다")
    return holder


def test_duckdb_lock_error_is_not_reported_as_corruption(tmp_path: Path) -> None:
    """다른 프로세스가 잡은 정상 DuckDB 파일의 잠금 오류는 입력 오류로 바꾸지 않는다."""
    db_path = tmp_path / "locked.duckdb"
    writer = duckdb.connect(str(db_path))
    writer.execute("CREATE TABLE t (a INTEGER)")
    writer.close()

    holder = _hold_duckdb_file(db_path)
    try:
        try:
            inspect_db_catalog(db_path, engine=_DUCKDB)
        except duckdb.IOException:
            pass
        except Exception as exc:
            raise AssertionError(
                f"잠금 오류를 입력 오류로 바꾸면 안 된다: {type(exc).__name__}: {exc}"
            ) from exc
        else:
            pytest.skip("이 DuckDB 빌드는 여러 프로세스의 동시 접근을 허용한다")
    finally:
        holder.kill()
        holder.wait()


def test_duckdb_lock_io_error_keeps_original_exception(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """매직 마커가 있는 파일의 잠금 IOException은 원래 예외 그대로 전파한다."""
    db_path = tmp_path / "valid.duckdb"
    writer = duckdb.connect(str(db_path))
    writer.close()
    lock_message = "Could not set lock on file: Conflicting lock is held"

    def _raise_lock(*_args: object, **_kwargs: object) -> object:
        raise duckdb.IOException(lock_message)

    monkeypatch.setattr(duckdb, "connect", _raise_lock)

    with pytest.raises(duckdb.IOException, match="Could not set lock"):
        _DbAdapter(db_path, _DUCKDB)


def _overwrite_table_root_page(path: Path, table: str) -> None:
    """테이블 루트 페이지 바이트를 훼손해 머리글은 정상이지만 표 페이지가 깨지게 한다."""
    with closing(sqlite3.connect(path)) as connection, connection:
        root = connection.execute(
            "SELECT rootpage FROM sqlite_master WHERE name = ?", (table,)
        ).fetchone()
        assert root is not None
        page_size = int(connection.execute("PRAGMA page_size").fetchone()[0])
    root_page = int(root[0])
    data = bytearray(path.read_bytes())
    start = (root_page - 1) * page_size
    data[start : start + page_size] = b"\xff" * page_size
    path.write_bytes(bytes(data))


def test_catalog_cli_rejects_corrupted_table_page(tmp_path: Path) -> None:
    """머리글이 정상인 SQLite 파일도 표 페이지가 깨지면 종료 코드 1로 끝난다."""
    db_path = tmp_path / "page_broken.sqlite"
    with closing(sqlite3.connect(db_path)) as connection, connection:
        connection.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, label TEXT)")
        connection.executemany("INSERT INTO items (label) VALUES (?)", [("row",)] * 50)
    _overwrite_table_root_page(db_path, "items")

    assert cli_main([_CATALOG, str(db_path)]) == 1


def test_rollback_converts_corrupted_table_page_to_input_error(tmp_path: Path) -> None:
    """롤백 중 표 페이지 손상도 같은 입력 오류로 정리된다."""
    db_path = tmp_path / "page_broken_rollback.sqlite"
    with closing(sqlite3.connect(db_path)) as connection, connection:
        for statement in render_management_tables_ddl(_SQLITE).split(";"):
            if statement.strip():
                connection.execute(statement)
        connection.execute(
            'INSERT INTO "_etl_load_batches" ('
            '"batch_id", "loaded_at", "purpose", "selected_candidate_id", "db_engine", '
            '"status", "table_count", "total_rows_read", "total_rows_loaded", '
            '"total_rows_quarantined", "overrides_json", "notes") '
            "VALUES ('b0', '2024-01-01T00:00:00Z', 'standalone', 'c', 'sqlite', "
            "'succeeded', 1, 50, 50, 0, '{}', '')"
        )
        connection.execute(
            "CREATE TABLE items (id INTEGER PRIMARY KEY, label TEXT, _etl_batch_id TEXT)"
        )
        connection.executemany(
            "INSERT INTO items (label, _etl_batch_id) VALUES (?, 'b0')", [("row",)] * 50
        )
        connection.execute(
            'INSERT INTO "_etl_datasets" ('
            '"dataset_id", "batch_id", "load_order_index", "target_table", "dataset_kind", '
            '"source_name", "source_format", "source_encoding", "source_sha256", '
            '"schema_fingerprint", "increment_mode", "primary_key_columns", "rows_read", '
            '"rows_loaded", "rows_quarantined", "schema_drift_detected", "loaded_at") '
            "VALUES ('ds', 'b0', 0, 'items', 'standalone', 'items.csv', 'csv', 'utf-8', "
            "NULL, 'fp', 'append', '[\"id\"]', 50, 50, 0, 0, '2024-01-01T00:00:00Z')"
        )
    _overwrite_table_root_page(db_path, "items")

    with pytest.raises(InputError, match="손상됐다"):
        rollback_batch(db_path, "b0")


_HOT_JOURNAL_SCRIPT = (
    "import os, signal, sqlite3, sys\n"
    "connection = sqlite3.connect(sys.argv[1], isolation_level=None)\n"
    "connection.execute('BEGIN')\n"
    "connection.execute('INSERT INTO items (label) VALUES (1)')\n"
    "connection.execute('INSERT INTO items (label) VALUES (2)')\n"
    "print('dirty', flush=True)\n"
    "os.kill(os.getpid(), signal.SIGKILL)\n"
)


def test_rollback_recovers_a_hot_journal_left_by_a_crashed_process(tmp_path: Path) -> None:
    """이전 프로세스가 남긴 핫 저널은 쓰기 연결이 복구하므로 읽기 전용 검사로 막지 않는다."""
    db_path = tmp_path / "hot_journal.sqlite"
    with closing(sqlite3.connect(db_path)) as connection, connection:
        connection.execute("CREATE TABLE items (label INTEGER)")

    crashed = subprocess.run(
        [sys.executable, "-c", _HOT_JOURNAL_SCRIPT, str(db_path)],
        capture_output=True,
        text=True,
    )
    assert crashed.returncode != 0
    assert Path(f"{db_path}-journal").is_file()

    # 관리 테이블이 없어 롤백은 입력 오류(종료 코드 1)로 끝나지만, 읽기 전용 연결이
    # 핫 저널을 복구하지 못해 내부 오류(종료 코드 3)가 되면 안 된다.
    assert cli_main([_CATALOG, str(db_path), "--rollback", "synthetic-batch"]) == 1
