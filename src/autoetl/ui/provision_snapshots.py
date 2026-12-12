"""Bounded storage for immutable provision-download snapshots."""

from __future__ import annotations

import secrets
import shutil
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from time import monotonic


@dataclass
class _Snapshot:
    path: Path
    expires_at: float | None = None


class ProvisionSnapshotStore:
    """Keep committed SQLite snapshots available until their download tokens expire."""

    def __init__(self, *, max_items: int = 10, ttl_seconds: float = 900) -> None:
        self._dir = Path(tempfile.mkdtemp(prefix="autoetl_ui_provision_snapshots_"))
        self._max_items = max_items
        self._ttl_seconds = ttl_seconds
        self._lock = Lock()
        self._items: dict[str, _Snapshot] = {}
        self._sequence = 0
        self._closed = False

    def create(self, write_snapshot: Callable[[Path], None]) -> str:
        """Reserve space and publish a token after the producer closes the snapshot."""
        token, snapshot = self._reserve()
        try:
            write_snapshot(snapshot.path)
            if not snapshot.path.is_file():
                raise RuntimeError("Snapshot producer did not create a file")
            with self._lock:
                if self._closed:
                    raise RuntimeError("Provision snapshot store is closed")
                snapshot.expires_at = monotonic() + self._ttl_seconds
        except BaseException:
            with self._lock:
                self._discard_locked(token)
                self._remove_closed_directory_locked()
            raise
        return token

    def read(self, token: str) -> bytes | None:
        """Read a live snapshot while holding the lock against expiry and shutdown."""
        with self._lock:
            self._purge_expired_locked()
            snapshot = self._items.get(token)
            if snapshot is None or snapshot.expires_at is None:
                return None
            try:
                return snapshot.path.read_bytes()
            except FileNotFoundError:
                self._discard_locked(token)
                return None

    def close(self) -> None:
        """Close downloads immediately and let active producers release their own files."""
        with self._lock:
            self._closed = True
            for token, snapshot in list(self._items.items()):
                if snapshot.expires_at is not None:
                    self._discard_locked(token)
            self._remove_closed_directory_locked()

    def _reserve(self) -> tuple[str, _Snapshot]:
        with self._lock:
            if self._closed:
                raise RuntimeError("Provision snapshot store is closed")
            self._purge_expired_locked()
            if len(self._items) >= self._max_items:
                raise RuntimeError("Provision snapshot store is full")

            # Each token is unique across this store's lifetime, including after expiry.
            self._sequence += 1
            token = f"{secrets.token_hex(16)}{self._sequence:016x}"
            directory = Path(tempfile.mkdtemp(dir=self._dir))
            snapshot = _Snapshot(directory / "snapshot.sqlite")
            self._items[token] = snapshot
            return token, snapshot

    def _purge_expired_locked(self) -> None:
        now = monotonic()
        for token, snapshot in list(self._items.items()):
            if snapshot.expires_at is not None and snapshot.expires_at <= now:
                self._discard_locked(token)

    def _discard_locked(self, token: str) -> None:
        snapshot = self._items.pop(token)
        shutil.rmtree(snapshot.path.parent, ignore_errors=True)

    def _remove_closed_directory_locked(self) -> None:
        if self._closed and not self._items:
            shutil.rmtree(self._dir, ignore_errors=True)
