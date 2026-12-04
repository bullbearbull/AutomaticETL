"""손상된 SQLite 입력 파일 처리 회귀 테스트.

SQLite 헤더만 흉내 낸 손상 파일은 쓰기·읽기 모두 사용자 입력 오류(종료 코드 1)로 끝나야
하고, 원본 파일 바이트는 어떤 경우에도 바뀌지 않아야 한다. DuckDB엔진에 DB가 아닌
파일을 주는 경우도 같은 입력 오류로 정리되는지 확인한다.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from autoetl.cli import main as cli_main
from autoetl.core.db_loader import _DbAdapter
from autoetl.core.errors import InputError

_CORRUPT_SQLITE_BYTES = b"SQLite format 3\x00" + bytes(200)


def _write_corrupt_sqlite(path: Path) -> bytes:
    path.write_bytes(_CORRUPT_SQLITE_BYTES)
    return _CORRUPT_SQLITE_BYTES


@pytest.fixture()
def corrupt_db(tmp_path: Path) -> Path:
    return tmp_path / "broken.db"


@pytest.fixture()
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
