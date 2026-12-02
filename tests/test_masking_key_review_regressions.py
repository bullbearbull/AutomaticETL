"""Key replacement reporting and directory durability regressions."""

from __future__ import annotations

import errno
import os
import secrets
import stat
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from threading import Event, current_thread

import pytest

from autoetl.cli import main
from autoetl.core.errors import InputError
from autoetl.security import masking_key


def _create_synthetic_key(
    path: Path, seed: int, monkeypatch: pytest.MonkeyPatch
) -> masking_key.MaskingKey:
    with monkeypatch.context() as isolated:
        isolated.setattr(secrets, "token_bytes", lambda size: bytes([seed]) * size)
        key, created = masking_key.get_or_create_masking_key(path)
    assert created
    return key


def test_cli_reports_the_key_displaced_by_its_own_rotation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    active_path = tmp_path / "active.json"
    original = _create_synthetic_key(active_path, 1, monkeypatch)
    intermediate = _create_synthetic_key(tmp_path / "intermediate.json", 2, monkeypatch)
    incoming = _create_synthetic_key(tmp_path / "incoming.json", 3, monkeypatch)
    monkeypatch.setenv("AUTOETL_MASKING_KEY_FILE", str(active_path))

    cli_thread = current_thread()
    cli_ready = Event()
    other_finished = Event()
    real_lock = masking_key._replacement_lock

    @contextmanager
    def delayed_cli_lock(path: Path) -> Iterator[None]:
        if current_thread() is cli_thread:
            cli_ready.set()
            assert other_finished.wait(5)
        with real_lock(path):
            yield

    def rotate_first() -> None:
        try:
            assert cli_ready.wait(5)
            installed, changed = masking_key.import_masking_key(intermediate.path, replace=True)
            assert changed
            assert installed.key_id == intermediate.key_id
        finally:
            other_finished.set()

    monkeypatch.setattr(masking_key, "_replacement_lock", delayed_cli_lock)
    with ThreadPoolExecutor(max_workers=1) as workers:
        other_rotation = workers.submit(rotate_first)
        assert main(["key", "import", str(incoming.path), "--replace"]) == 0
        other_rotation.result()

    actual_backup = active_path.with_name(f"masking_key.{intermediate.key_id}.bak.json")
    stale_backup = active_path.with_name(f"masking_key.{original.key_id}.bak.json")
    assert actual_backup.is_file()
    assert stale_backup.is_file()
    output = capsys.readouterr().out
    assert str(actual_backup) in output
    assert str(stale_backup) not in output


def test_import_receipt_omits_the_backup_for_an_install_or_no_op(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _create_synthetic_key(tmp_path / "incoming.json", 1, monkeypatch)
    active_path = tmp_path / "active.json"
    monkeypatch.setenv("AUTOETL_MASKING_KEY_FILE", str(active_path))

    active, changed, backup = masking_key.import_masking_key(
        source.path, replace=True, include_backup_path=True
    )
    assert active.path == active_path
    assert active.key_id == source.key_id
    assert changed
    assert backup is None
    same = masking_key.import_masking_key(source.path, replace=True, include_backup_path=True)
    assert same == (active, False, None)


@pytest.mark.skipif(os.name != "posix", reason="POSIX directory synchronization")
@pytest.mark.parametrize(
    ("operation", "error_number", "unsupported"),
    [
        ("open", errno.EIO, False),
        ("open", errno.EACCES, False),
        ("open", errno.ENOSYS, True),
        ("fsync", errno.EIO, False),
        ("fsync", errno.EINVAL, True),
        ("fsync", getattr(errno, "ENOTSUP", errno.EINVAL), True),
    ],
)
def test_key_creation_surfaces_real_directory_sync_errors(
    operation: str,
    error_number: int,
    unsupported: bool,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "keys" / "active.json"
    sentinel = "synthetic filesystem detail"
    injected = Event()
    real_open = os.open
    real_fsync = os.fsync

    def open_directory(
        path: str | bytes | os.PathLike[str] | os.PathLike[bytes],
        flags: int,
        mode: int = 0o777,
        *,
        dir_fd: int | None = None,
    ) -> int:
        if operation == "open" and os.fsdecode(path) == str(source.parent):
            injected.set()
            raise OSError(error_number, sentinel)
        return real_open(path, flags, mode, dir_fd=dir_fd)

    def sync_directory(fd: int) -> None:
        if operation == "fsync" and stat.S_ISDIR(os.fstat(fd).st_mode):
            injected.set()
            raise OSError(error_number, sentinel)
        real_fsync(fd)

    monkeypatch.setattr(os, "open", open_directory)
    monkeypatch.setattr(os, "fsync", sync_directory)
    if unsupported:
        created = _create_synthetic_key(source, 1, monkeypatch)
        assert masking_key.read_masking_key(source) == created
    else:
        with pytest.raises(InputError) as failure:
            _create_synthetic_key(source, 1, monkeypatch)
        assert sentinel not in str(failure.value)
        assert failure.value.__suppress_context__
    assert injected.is_set()
