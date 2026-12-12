"""Keep published provision snapshots independent and bounded."""

from __future__ import annotations

import shutil
import sqlite3
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Event

import pytest

from autoetl.ui import provision_snapshots
from autoetl.ui.provision_snapshots import ProvisionSnapshotStore


@pytest.fixture
def store() -> Iterator[ProvisionSnapshotStore]:
    cache = ProvisionSnapshotStore(max_items=2, ttl_seconds=10)
    try:
        yield cache
    finally:
        cache.close()


def _write(payload: bytes) -> Callable[[Path], None]:
    def write(path: Path) -> None:
        path.write_bytes(payload)

    return write


def test_download_tokens_keep_independent_sqlite_snapshots(
    store: ProvisionSnapshotStore, tmp_path: Path
) -> None:
    live = tmp_path / "live.sqlite"
    with closing(sqlite3.connect(live)) as conn:
        conn.execute("CREATE TABLE dates (start_date TEXT)")
        conn.execute("INSERT INTO dates VALUES ('2040-01-01')")
        conn.commit()

    def write_snapshot(path: Path) -> None:
        shutil.copyfile(live, path)

    first = store.create(write_snapshot)
    with closing(sqlite3.connect(live)) as conn:
        conn.execute("UPDATE dates SET start_date = '2040-02-01'")
        conn.commit()
    second = store.create(write_snapshot)

    assert first != second
    for token, expected in ((first, "2040-01-01"), (second, "2040-02-01")):
        original = store.read(token)
        assert original is not None
        downloaded = tmp_path / "downloaded.sqlite"
        downloaded.write_bytes(original)
        with closing(sqlite3.connect(downloaded)) as conn:
            assert conn.execute("SELECT start_date FROM dates").fetchone() == (expected,)


def test_expiry_starts_after_producer_finishes_and_purges_on_access(
    store: ProvisionSnapshotStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = 0.0
    monkeypatch.setattr(provision_snapshots, "monotonic", lambda: clock)
    paths: list[Path] = []

    def write_snapshot(path: Path) -> None:
        nonlocal clock
        paths.append(path)
        path.write_bytes(b"fictional snapshot")
        clock = 50.0

    token = store.create(write_snapshot)
    clock = 59.0
    assert store.read(token) == b"fictional snapshot"
    clock = 60.0
    assert store.read("not a token") is None
    assert store.read(token) is None
    assert not paths[0].exists()


def test_full_store_preserves_unexpired_tokens_and_reuses_expired_slots(
    store: ProvisionSnapshotStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = 0.0
    monkeypatch.setattr(provision_snapshots, "monotonic", lambda: clock)
    first = store.create(_write(b"first"))
    clock = 1.0
    second = store.create(_write(b"second"))

    def unexpected_write(_path: Path) -> None:
        pytest.fail("A full cache must reject creation before running the producer")

    with pytest.raises(RuntimeError):
        store.create(unexpected_write)
    assert store.read(first) == b"first"
    assert store.read(second) == b"second"

    clock = 10.0
    third = store.create(_write(b"third"))
    assert store.read(first) is None
    assert store.read(second) == b"second"
    assert store.read(third) == b"third"


def test_producer_error_removes_partial_files_and_releases_its_slot() -> None:
    store = ProvisionSnapshotStore(max_items=1)
    paths: list[Path] = []

    def fail_snapshot(path: Path) -> None:
        paths.append(path)
        path.write_bytes(b"partial")
        path.with_suffix(".sqlite-wal").write_bytes(b"partial journal")
        raise OSError("synthetic write failure")

    try:
        with pytest.raises(OSError, match="synthetic write failure"):
            store.create(fail_snapshot)
        assert not paths[0].parent.exists()
        token = store.create(_write(b"replacement"))
        assert store.read(token) == b"replacement"
    finally:
        store.close()


def test_producer_without_a_file_cannot_publish_a_token(store: ProvisionSnapshotStore) -> None:
    with pytest.raises(RuntimeError, match="did not create a file"):
        store.create(lambda _: None)


def test_in_flight_snapshot_counts_toward_capacity(monkeypatch: pytest.MonkeyPatch) -> None:
    store = ProvisionSnapshotStore(max_items=1, ttl_seconds=1)
    clock = 0.0
    monkeypatch.setattr(provision_snapshots, "monotonic", lambda: clock)
    started = Event()
    release = Event()

    def slow_snapshot(path: Path) -> None:
        path.write_bytes(b"first")
        started.set()
        assert release.wait(5)

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            pending = pool.submit(store.create, slow_snapshot)
            try:
                assert started.wait(5)
                clock = 2.0
                blocked = pool.submit(store.create, _write(b"second"))
                with pytest.raises(RuntimeError):
                    blocked.result(timeout=5)
            finally:
                release.set()
            token = pending.result(timeout=5)
        assert store.read(token) == b"first"
    finally:
        store.close()


def test_close_retires_published_snapshots_and_leaves_open_producers_to_finish(
    store: ProvisionSnapshotStore,
) -> None:
    ready = store.create(_write(b"ready"))
    started = Event()
    release = Event()
    paths: list[Path] = []

    def slow_snapshot(path: Path) -> None:
        paths.append(path)
        with path.open("wb") as stream:
            started.set()
            assert release.wait(5)
            stream.write(b"discarded")

    with ThreadPoolExecutor(max_workers=2) as pool:
        pending = pool.submit(store.create, slow_snapshot)
        try:
            assert started.wait(5)
            pool.submit(store.close).result(timeout=5)
            assert store.read(ready) is None
            assert paths[0].exists()
        finally:
            release.set()
        with pytest.raises(RuntimeError):
            pending.result(timeout=5)
    assert not paths[0].parent.exists()
    assert not paths[0].parent.parent.exists()
