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
from typing import Any

import duckdb
import pytest

from autoetl.cli import main as cli_main
from autoetl.core import db_loader
from autoetl.core.db_loader import (
    _MEMORY_DB_TARGET,
    _DbAdapter,
    _duckdb_connect_guard,
    _translate_sqlite_corruption,
    inspect_db_catalog,
    render_management_tables_ddl,
    rollback_batch,
)
from autoetl.core.errors import InputError

_CORRUPT_SQLITE_BYTES = b"SQLite format 3\x00" + bytes(200)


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
        _DbAdapter(corrupt_db, "sqlite", read_only=read_only)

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
            _DbAdapter(db_path, "sqlite")
    finally:
        locker.execute("ROLLBACK")
        locker.close()


def test_adapter_closes_connection_when_verification_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """연결 확인이 실패하면 그 연결을 닫고 원래 예외를 그대로 전파한다(연결을 반환하지 않는다)."""
    db_path = tmp_path / "verify.db"
    opened: list[sqlite3.Connection] = []
    original_connect = sqlite3.connect

    def _record_connect(*args: Any, **kwargs: Any) -> sqlite3.Connection:
        conn: sqlite3.Connection = original_connect(*args, **kwargs)
        opened.append(conn)
        return conn

    def _fail_verify(conn: sqlite3.Connection, _db_path: Path) -> None:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(sqlite3, "connect", _record_connect)
    monkeypatch.setattr(db_loader, "_verify_sqlite_readable", _fail_verify)

    with pytest.raises(sqlite3.OperationalError, match="database is locked"):
        _DbAdapter(db_path, "sqlite")

    assert len(opened) == 1
    with pytest.raises(sqlite3.ProgrammingError):
        opened[0].execute("SELECT 1")


def test_catalog_cli_rejects_corrupt_sqlite(corrupt_db: Path) -> None:
    original = _write_corrupt_sqlite(corrupt_db)

    assert cli_main(["catalog", str(corrupt_db)]) == 1

    assert corrupt_db.read_bytes() == original


def test_catalog_rollback_cli_rejects_corrupt_sqlite(corrupt_db: Path) -> None:
    original = _write_corrupt_sqlite(corrupt_db)

    assert cli_main(["catalog", str(corrupt_db), "--rollback", "x"]) == 1

    assert corrupt_db.read_bytes() == original


def test_load_cli_rejects_corrupt_sqlite(corrupt_db: Path, sample_csv: Path) -> None:
    original = _write_corrupt_sqlite(corrupt_db)

    assert cli_main(["load", str(sample_csv), "--db", str(corrupt_db)]) == 1

    assert corrupt_db.read_bytes() == original


def test_duckdb_engine_rejects_non_db_file(tmp_path: Path) -> None:
    db_path = tmp_path / "notes.duckdb"
    original = b"just some plain text, not a database\n"
    db_path.write_bytes(original)

    assert cli_main(["catalog", str(db_path), "--engine", "duckdb"]) == 1

    assert db_path.read_bytes() == original


def test_duckdb_engine_rejects_foreign_format_file(tmp_path: Path) -> None:
    """다른 DB 형식(SQLite 머리글) 파일도 조회 단계에서 입력 오류(종료 코드 1)로 정리된다."""
    db_path = tmp_path / "foreign.duckdb"
    original = _CORRUPT_SQLITE_BYTES
    db_path.write_bytes(original)

    with pytest.raises(InputError):
        inspect_db_catalog(db_path, engine="duckdb")

    assert db_path.read_bytes() == original


def _hold_duckdb_file(path: Path) -> subprocess.Popen[str]:
    """다른 프로세스에서 DuckDB 파일을 열어 잠금을 잡고 대기하는 프로세스를 띄운다."""
    script = (
        "import sys, time\n"
        "import duckdb\n"
        "holder = duckdb.connect(sys.argv[1])\n"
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
            inspect_db_catalog(db_path, engine="duckdb")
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
        _DbAdapter(db_path, "duckdb")


def test_duckdb_lock_path_containing_corrupt_text_is_not_input_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """잠금 오류 메시지 속 경로에 손상 문구가 있어도 입력 오류로 바꾸지 않는다."""
    db_path = tmp_path / "locked.duckdb"
    writer = duckdb.connect(str(db_path))
    writer.close()
    lock_message = (
        'IO Error: Could not set lock on file "/x/Corrupt database file.duckdb": '
        "Conflicting lock is held"
    )

    def _raise_lock(*_args: object, **_kwargs: object) -> object:
        raise duckdb.IOException(lock_message)

    monkeypatch.setattr(duckdb, "connect", _raise_lock)

    with pytest.raises(duckdb.IOException, match="Could not set lock"):
        _DbAdapter(db_path, "duckdb")


def test_duckdb_2x_checksum_corruption_becomes_input_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """duckdb 2.x가 ``Error``로 올리는 체크섬 손상은 입력 오류로 바꾼다."""
    db_path = tmp_path / "valid.duckdb"
    writer = duckdb.connect(str(db_path))
    writer.close()
    corrupt_message = (
        "Corrupt database file: computed checksum 1 does not match "
        "stored checksum 2 in block at location 12288"
    )

    def _raise_corrupt(*_args: object, **_kwargs: object) -> object:
        raise duckdb.Error(corrupt_message)

    monkeypatch.setattr(duckdb, "connect", _raise_corrupt)

    with pytest.raises(InputError):
        _DbAdapter(db_path, "duckdb")


_DUCKDB_CORRUPT_OFFSET = 12288
_DUCKDB_CORRUPT_LEN = 512


def _write_corrupted_duckdb(path: Path) -> None:
    """행이 있는 실제 DuckDB 파일을 만든 뒤 블록 체크섬이 깨지도록 바이트를 뒤집는다."""
    writer = duckdb.connect(str(path))
    try:
        writer.execute("CREATE TABLE t (i INTEGER)")
        writer.execute("INSERT INTO t VALUES (1)")
    finally:
        writer.close()
    data = bytearray(path.read_bytes())
    end = min(len(data), _DUCKDB_CORRUPT_OFFSET + _DUCKDB_CORRUPT_LEN)
    for index in range(_DUCKDB_CORRUPT_OFFSET, end):
        data[index] ^= 0xFF
    path.write_bytes(bytes(data))


def test_catalog_cli_rejects_checksum_corrupted_duckdb(tmp_path: Path) -> None:
    """체크섬이 깨진 DuckDB 파일은 내부 오류가 아니라 입력 오류(종료 코드 1)로 끝난다."""
    db_path = tmp_path / "checksum_broken.duckdb"
    _write_corrupted_duckdb(db_path)
    original = db_path.read_bytes()

    assert cli_main(["catalog", str(db_path), "--engine", "duckdb"]) == 1

    assert db_path.read_bytes() == original


def test_adapter_rejects_checksum_corrupted_duckdb(tmp_path: Path) -> None:
    """체크섬이 깨진 DuckDB 파일은 어댑터 생성 단계에서 입력 오류로 정리된다."""
    db_path = tmp_path / "checksum_broken_adapter.duckdb"
    _write_corrupted_duckdb(db_path)

    with pytest.raises(InputError):
        _DbAdapter(db_path, "duckdb")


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

    assert cli_main(["catalog", str(db_path)]) == 1


def test_rollback_converts_corrupted_table_page_to_input_error(tmp_path: Path) -> None:
    """롤백 중 표 페이지 손상도 같은 입력 오류로 정리된다."""
    db_path = tmp_path / "page_broken_rollback.sqlite"
    with closing(sqlite3.connect(db_path)) as connection, connection:
        for statement in render_management_tables_ddl("sqlite").split(";"):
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


def _fk_violation_dataset_row(dataset_id: str, batch_id: str, snapshot_json: str) -> str:
    return (
        'INSERT INTO "_etl_datasets" ('
        '"dataset_id", "batch_id", "load_order_index", "target_table", "dataset_kind", '
        '"source_name", "source_format", "source_encoding", "source_sha256", '
        '"schema_fingerprint", "increment_mode", "primary_key_columns", "rows_read", '
        '"rows_loaded", "rows_quarantined", "schema_drift_detected", "loaded_at", '
        '"rollback_snapshots_json") '
        f"VALUES ('{dataset_id}', '{batch_id}', 0, 'parent', 'standalone', 'p.csv', 'csv', "
        f"'utf-8', NULL, 'fp', 'append', '[\"id\"]', 1, 1, 0, 0, '2024-01-01T00:00:00Z', "
        f"'{snapshot_json}')"
    )


def test_rollback_keeps_foreign_key_violation_message(tmp_path: Path) -> None:
    """롤백 중 외래 키 위반(IntegrityError)은 손상 오류로 바꾸지 않고 원래 메시지를 남긴다."""
    db_path = tmp_path / "fk_violation.sqlite"
    with closing(sqlite3.connect(db_path)) as connection, connection:
        connection.execute("PRAGMA foreign_keys = ON")
        for statement in render_management_tables_ddl("sqlite").split(";"):
            if statement.strip():
                connection.execute(statement)
        connection.execute(
            'INSERT INTO "_etl_load_batches" ('
            '"batch_id", "loaded_at", "purpose", "selected_candidate_id", "db_engine", '
            '"status", "table_count", "total_rows_read", "total_rows_loaded", '
            '"total_rows_quarantined", "overrides_json", "notes") '
            "VALUES ('b0', '2024-01-01T00:00:00Z', 'standalone', 'c', 'sqlite', "
            "'succeeded', 1, 1, 1, 0, '{}', '')"
        )
        connection.execute(
            'CREATE TABLE "parent" (id INTEGER PRIMARY KEY, code TEXT UNIQUE, _etl_batch_id TEXT)'
        )
        connection.execute(
            'CREATE TABLE "child" ('
            "id INTEGER PRIMARY KEY, "
            'parent_id INTEGER REFERENCES "parent" (id), _etl_batch_id TEXT)'
        )
        # 자식 행은 다른(이미 롤백된) 배치 소유라 이번 롤백에서 지우지 않는다.
        connection.execute(
            "INSERT INTO \"parent\" (id, code, _etl_batch_id) VALUES (1, 'old', 'b0')"
        )
        connection.execute(
            "INSERT INTO \"child\" (id, parent_id, _etl_batch_id) VALUES (1, 1, 'b_old')"
        )
        # b0은 code를 'old' → 'new'로 갱신했다. id=2가 'old'를 이미 쓰는 상태에서 복원하면
        # UNIQUE 제약과 충돌한다.
        connection.execute(_fk_violation_dataset_row("ds", "b0", '[{"id": 1, "code": "old"}]'))
        connection.execute("UPDATE \"parent\" SET code = 'new' WHERE id = 1")
        connection.execute("INSERT INTO \"parent\" (id, code) VALUES (2, 'old')")

    # 갱신 행 복원 중 무결성 위반은 손상 오류("손상됐다")로 바뀌지 않아야 한다. 롤백은 이를
    # 롤백 불가 입력 오류로 감싸므로, 원래 UNIQUE 위반 메시지가 원인으로 남는지 본다.
    with pytest.raises(InputError, match="무결성 제약 충돌") as excinfo:
        rollback_batch(db_path, "b0")
    cause = excinfo.value.__cause__
    assert isinstance(cause, sqlite3.IntegrityError)
    assert "UNIQUE constraint failed" in str(cause)


_HOT_JOURNAL_SCRIPT = (
    "import os, sqlite3, sys\n"
    "connection = sqlite3.connect(sys.argv[1], isolation_level=None)\n"
    "connection.execute('PRAGMA cache_size=1')\n"
    "connection.execute('BEGIN')\n"
    # 한 페이지(4096바이트)를 넘는 쓰기를 여러 번 해 더티 페이지가 DB 파일로 내려가게 한다.
    "for row in range(1, 41):\n"
    "    connection.execute('INSERT INTO items (label) VALUES (?)', ('x' * 4096 + str(row),))\n"
    "print('dirty', flush=True)\n"
    "os._exit(1)\n"
)


def test_rollback_recovers_a_hot_journal_left_by_a_crashed_process(tmp_path: Path) -> None:
    """이전 프로세스가 남긴 핫 저널은 쓰기 연결이 복구하므로 읽기 전용 검사로 막지 않는다."""
    db_path = tmp_path / "hot_journal.sqlite"
    with closing(sqlite3.connect(db_path)) as connection, connection:
        connection.execute("CREATE TABLE items (label TEXT)")
        # 수 MB의 여유 행을 채워 새 INSERT가 이미 쓰인 페이지에만 닿게 한다.
        connection.execute("PRAGMA cache_size=1")
        connection.executemany(
            "INSERT INTO items (label) VALUES (?)",
            (("filler " + "y" * 100 + str(i),) for i in range(5000)),
        )

    crashed = subprocess.run(
        [sys.executable, "-c", _HOT_JOURNAL_SCRIPT, str(db_path)],
        capture_output=True,
        text=True,
    )
    assert crashed.returncode != 0
    assert Path(f"{db_path}-journal").is_file()

    # 읽기 전용 연결은 핫 저널을 복구하지 못하므로 조회가 실패해야 한다. 이 대조 검사가
    # 없으면 읽기 전용 사전 검사가 다시 생겨도 이 테스트가 통과해 버린다.
    read_only = sqlite3.connect(f"{db_path.as_uri()}?mode=ro", uri=True)
    try:
        with pytest.raises(sqlite3.DatabaseError):
            read_only.execute("SELECT COUNT(*) FROM items")
    finally:
        read_only.close()

    # 관리 테이블이 없어 롤백은 입력 오류(종료 코드 1)로 끝나지만, 읽기 전용 연결이
    # 핫 저널을 복구하지 못해 내부 오류(종료 코드 3)가 되면 안 된다.
    assert cli_main(["catalog", str(db_path), "--rollback", "synthetic-batch"]) == 1


@pytest.mark.parametrize("target", [_MEMORY_DB_TARGET, f"{_MEMORY_DB_TARGET}named"])
def test_duckdb_guard_keeps_errors_for_memory_targets(target: str) -> None:
    """메모리 DB 대상은 파일 내용 문제가 아니므로 원래 예외를 그대로 전파한다."""
    with pytest.raises(duckdb.Error, match="memory-only failure"), _duckdb_connect_guard(target):
        raise duckdb.Error("memory-only failure")


def test_duckdb_guard_keeps_exception_when_header_unreadable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """머리글을 읽을 수 없으면(OSError) 마커 없음으로 단정하지 않고 원래 예외를 전파한다.

    Windows에서는 다른 프로세스가 파일을 잡고 있으면 ``open`` 자체가 ``PermissionError``로
    실패하므로, 실제 파일 접근 없이 같은 경로를 monkeypatch로 재현한다.
    """
    db_path = tmp_path / "unreadable.duckdb"
    db_path.write_bytes(b"not a duckdb file")
    original_open = Path.open

    def _raise_os_error(self: Path, *args: Any, **kwargs: Any) -> Any:
        if self == db_path:
            raise PermissionError("file is locked by another process")
        return original_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", _raise_os_error)

    with pytest.raises(duckdb.Error, match="original failure"), _duckdb_connect_guard(db_path):
        raise duckdb.Error("original failure")


@pytest.mark.parametrize("exc_type", [sqlite3.IntegrityError, sqlite3.ProgrammingError])
def test_sqlite_translation_reraises_subclasses_unchanged(exc_type: type[Exception]) -> None:
    """``DatabaseError`` 하위 클래스(무결성·프로그래밍 오류)는 손상 오류로 바꾸지 않는다."""
    error = exc_type("original detail")
    with pytest.raises(exc_type, match="original detail"):
        _raise_via_translation("ignored.db", error)


def _raise_via_translation(db_path: str, exc: Exception) -> None:
    @_translate_sqlite_corruption
    def _raise(_path: str | Path) -> None:
        raise exc

    _raise(db_path)
