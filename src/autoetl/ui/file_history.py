"""파일 이력을 디스크에 보관하는 저장소 모듈.

같은 이름으로 여러 번 넣은 파일의 원본을 버전별로 남겨 두고, 이름·삽입 시각·고정(pin)·
정책(latest/oldest)에 따라 하나의 버전을 골라 준다. 웹 화면의 `frontend/src/lib/fileHistory.ts`
모델과 같은 규칙을 쓰며, 표준 라이브러리만 사용한다.

저장 위치(기본값)는 마스킹 키와 같은 사용자 설정 폴더 아래 `autoetl/history/`이다.
`AUTOETL_HISTORY_DIR` 환경 변수를 지정하면 그 폴더를 쓴다.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import unicodedata
import uuid
from collections.abc import Iterable, Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any, Literal, TypeAlias, TypedDict, cast

HistoryPolicy: TypeAlias = Literal["latest", "oldest"]
_Entry: TypeAlias = dict[str, Any]


class VersionInfo(TypedDict):
    """One stored version as kept in the index."""

    version_id: str
    name: str
    insert_date_ms: int
    size: int
    sha256: str
    stored_file: str


class NameGroup(TypedDict):
    """Versions of one name, newest first, plus the pinned version id."""

    name: str
    name_key: str
    versions: list[VersionInfo]
    pinned: str | None


class HistoryListing(TypedDict):
    """The whole history in first-inserted order with the active policy."""

    names: list[NameGroup]
    policy: HistoryPolicy


class HistoryUsage(TypedDict):
    """Storage folder with the number of stored originals and their total size."""

    path: str
    file_count: int
    total_bytes: int


_INDEX_VERSION = 1
_INDEX_FILE = "index.json"
_FILES_DIR = "files"
_POLICIES: tuple[str, ...] = ("latest", "oldest")
# Stored files must be creatable everywhere, so only plain ASCII extensions are kept.
_EXTENSION_PATTERN = re.compile(r"\.[a-z0-9]{1,16}")
_VERSION_FIELDS: tuple[str, ...] = (
    "version_id",
    "name",
    "insert_date_ms",
    "size",
    "sha256",
    "stored_file",
)


# One lock per resolved history folder, shared by every store object in this process.
_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def _platform_config_dir() -> Path:
    """Return the per-user configuration folder, following the platform convention."""
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support"
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        return Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
    xdg_config = os.environ.get("XDG_CONFIG_HOME")
    return Path(xdg_config) if xdg_config else Path.home() / ".config"


def history_dir() -> Path:
    """Return the override folder or the platform-specific default history folder."""
    override = os.environ.get("AUTOETL_HISTORY_DIR")
    if override:
        return Path(override).expanduser()
    return _platform_config_dir() / "autoetl" / "history"


def name_key(name: str) -> str:
    """Normalize a name the same way as `nameKey` in the frontend model."""
    return unicodedata.normalize("NFC", name.strip())


def _stored_extension(name: str) -> str:
    """Return the safe lowercase extension for a stored file, or an empty string.

    The extension comes from the normalized name so trailing spaces and newlines never
    reach the file name, and it is kept only when it is plain ASCII: Windows rejects
    file names whose extension ends in a space or dot.
    """
    extension = Path(name_key(name)).suffix.lower()
    return extension if _EXTENSION_PATTERN.fullmatch(extension) else ""


def _is_int(value: object) -> bool:
    return type(value) is int


def _valid_version(entry: object) -> bool:
    if not isinstance(entry, dict):
        return False
    if not all(field in entry for field in _VERSION_FIELDS):
        return False
    stored_file = entry["stored_file"]
    return (
        isinstance(entry["version_id"], str)
        and bool(entry["version_id"])
        and isinstance(entry["name"], str)
        and _is_int(entry["insert_date_ms"])
        and entry["insert_date_ms"] >= 0
        and _is_int(entry["size"])
        and entry["size"] >= 0
        and isinstance(entry["sha256"], str)
        and isinstance(stored_file, str)
        and bool(stored_file)
        and "\x00" not in stored_file
        and not Path(stored_file).is_absolute()
    )


def _parse_index(
    document: object,
) -> tuple[dict[str, list[_Entry]], HistoryPolicy, dict[str, str]]:
    """Validate an index document, raising ValueError when its shape is wrong."""
    if not isinstance(document, dict):
        raise ValueError("index is not an object")
    if not _is_int(document.get("version")) or document.get("version") != _INDEX_VERSION:
        raise ValueError("unsupported index version")

    raw_names = document.get("names")
    if not isinstance(raw_names, dict):
        raise ValueError("names is not an object")
    names: dict[str, list[_Entry]] = {}
    for key, versions in raw_names.items():
        if not isinstance(key, str) or not isinstance(versions, list):
            raise ValueError("invalid name group")
        for entry in versions:
            if not _valid_version(entry):
                raise ValueError("invalid version entry")
        # Dict comprehension keeps the first-inserted order of the file.
        names[key] = [dict(entry) for entry in versions]

    raw_settings = document.get("settings", {})
    if not isinstance(raw_settings, dict):
        raise ValueError("settings is not an object")
    policy = raw_settings.get("policy", "latest")
    if policy not in _POLICIES:
        raise ValueError("invalid policy")
    raw_pinned = raw_settings.get("pinned", {})
    if not isinstance(raw_pinned, dict):
        raise ValueError("pinned is not an object")

    pinned: dict[str, str] = {}
    for key, version_id in raw_pinned.items():
        if not isinstance(key, str) or not isinstance(version_id, str):
            raise ValueError("invalid pin")
        group = names.get(key)
        if group is not None and any(entry["version_id"] == version_id for entry in group):
            pinned[key] = version_id
    return names, policy, pinned


def _index_stamp(index: Path) -> tuple[int, int] | None:
    """Return the modification time and size of the index, or None when it is absent."""
    try:
        status = index.stat()
    except OSError:
        return None
    return status.st_mtime_ns, status.st_size


def _unique(values: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for value in values:
        if value not in seen:
            seen.add(value)
            ordered.append(value)
    return ordered


def _shared_lock(root: Path) -> threading.Lock:
    """Return the one lock every store object for `root` shares.

    Without it, two objects opened on the same folder would each write the whole index
    from their own memory and drop the other's entries.
    """
    key = str(root.resolve())
    with _LOCKS_GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = _LOCKS[key] = threading.Lock()
        return lock


class FileHistoryStore:
    """Versioned original files kept under `<root>/files` with a JSON index."""

    def __init__(self, root: Path | None = None) -> None:
        self._root = Path(root) if root is not None else history_dir()
        self._files = self._root / _FILES_DIR
        self._index = self._root / _INDEX_FILE
        self._lock = _shared_lock(self._root)
        # Modification time and size of the index last read into memory.
        self._stamp: tuple[int, int] | None = None
        with self._lock:
            self._prepare()
            self._refresh()

    # 저장 위치 -----------------------------------------------------------

    def _prepare(self) -> None:
        self._root.mkdir(parents=True, exist_ok=True)
        self._files.mkdir(parents=True, exist_ok=True)
        if os.name == "posix":
            for folder in (self._root, self._files):
                # 마운트 설정으로 권한이 고정된 저장 장치에서는 그대로 둔다.
                with suppress(OSError):
                    os.chmod(folder, 0o700)

    def _refresh(self) -> None:
        """Re-read the index from disk unless it is unchanged since the last read.

        Called while holding `self._lock`, so the other store objects on the same folder
        cannot write between the read and the following mutation.
        """
        stamp = _index_stamp(self._index)
        if stamp is not None and stamp == self._stamp:
            return
        self._names, self._policy, self._pinned = self._load()
        self._stamp = _index_stamp(self._index)

    def _load(self) -> tuple[dict[str, list[_Entry]], HistoryPolicy, dict[str, str]]:
        try:
            with self._index.open(encoding="utf-8") as stream:
                document: object = json.load(stream)
        except FileNotFoundError:
            return {}, "latest", {}
        except (ValueError, RecursionError):
            self._quarantine_index()
            return {}, "latest", {}
        try:
            return _parse_index(document)
        except (ValueError, TypeError):
            self._quarantine_index()
            return {}, "latest", {}

    def _quarantine_index(self) -> None:
        """Move a broken index aside so it is kept, raising when it cannot be moved."""
        broken = self._root / f"{_INDEX_FILE}.broken-{time.time_ns() // 1_000_000}"
        try:
            os.replace(self._index, broken)
        except FileNotFoundError:
            return
        except OSError as error:
            # Overwriting the only copy with an empty state would lose the history.
            raise OSError(f"cannot move the corrupt history index aside: {self._index}") from error

    @contextmanager
    def _atomic_path(self, destination: Path) -> Iterator[Path]:
        """Yield a temp path in the destination folder, swapping it in on success."""
        fd, staging_name = tempfile.mkstemp(
            prefix=f".{destination.name}-", suffix=".tmp", dir=destination.parent
        )
        os.close(fd)
        staging = Path(staging_name)
        try:
            yield staging
        except BaseException:
            staging.unlink(missing_ok=True)
            raise
        try:
            os.replace(staging, destination)
        finally:
            staging.unlink(missing_ok=True)

    def _write_bytes(self, path: Path, data: bytes) -> None:
        with self._atomic_path(path) as staging:
            staging.write_bytes(data)

    def _save(self) -> None:
        document = {
            "version": _INDEX_VERSION,
            "names": self._names,
            "settings": {"policy": self._policy, "pinned": self._pinned},
        }
        payload = json.dumps(document, ensure_ascii=False, indent=2) + "\n"
        with (
            self._atomic_path(self._index) as staging,
            staging.open("w", encoding="utf-8") as stream,
        ):
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        # Our own write is now the state on disk, so no re-read is needed next time.
        self._stamp = _index_stamp(self._index)

    # 원본 파일 확인 -----------------------------------------------------

    def _stored_path(self, stored_file: object) -> Path | None:
        """Map a stored file name to a path inside `<root>/files`, else None."""
        if not isinstance(stored_file, str) or not stored_file:
            return None
        # A NUL byte cannot appear in a path; Path.resolve() rejects it with ValueError.
        if "\x00" in stored_file:
            return None
        if Path(stored_file).name != stored_file or stored_file in {".", ".."}:
            return None
        candidate = self._files / stored_file
        try:
            if candidate.resolve().parent != self._files.resolve():
                return None
        except (OSError, RuntimeError, ValueError):
            return None
        return candidate

    def _read_original(self, entry: _Entry) -> bytes | None:
        path = self._stored_path(entry.get("stored_file"))
        if path is None:
            return None
        try:
            return path.read_bytes()
        except OSError:
            return None

    def _remove_original(self, entry: _Entry) -> None:
        """Delete a stored original, leaving it behind when the platform refuses."""
        path = self._stored_path(entry.get("stored_file"))
        if path is not None:
            with suppress(OSError):
                path.unlink(missing_ok=True)

    # 내부 상태 -----------------------------------------------------------

    @staticmethod
    def _sorted_versions(versions: list[_Entry]) -> list[_Entry]:
        return sorted(versions, key=lambda entry: entry["insert_date_ms"], reverse=True)

    def _group(self, name: str) -> list[_Entry] | None:
        return self._names.get(name_key(name))

    def _resolve(self, name: str, insert_date_ms: int | None = None) -> _Entry | None:
        group = self._group(name)
        if not group:
            return None
        if insert_date_ms is not None:
            for entry in group:
                if entry["insert_date_ms"] == insert_date_ms:
                    return entry
            return None
        key = name_key(name)
        pinned_id = self._pinned.get(key)
        if pinned_id is not None:
            for entry in group:
                if entry["version_id"] == pinned_id:
                    return entry
        ordered = self._sorted_versions(group)
        return ordered[-1] if self._policy == "oldest" else ordered[0]

    # 공개 메서드 ---------------------------------------------------------

    def add(self, name: str, data: bytes) -> VersionInfo:
        """Store a new version of `name` without touching earlier versions."""
        key = name_key(name)
        with self._lock:
            self._refresh()
            group = self._names.setdefault(key, [])
            used = {entry["insert_date_ms"] for entry in group}
            insert_date_ms = time.time_ns() // 1_000_000
            while insert_date_ms in used:
                insert_date_ms += 1
            version_id = uuid.uuid4().hex
            extension = _stored_extension(name)
            stored_file = f"{version_id}{extension}"
            entry: _Entry = {
                "version_id": version_id,
                "name": name,
                "insert_date_ms": insert_date_ms,
                "size": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
                "stored_file": stored_file,
            }
            try:
                self._write_bytes(self._files / stored_file, data)
                group.append(entry)
                self._save()
            except BaseException:
                if entry in group:
                    group.remove(entry)
                if not group:
                    self._names.pop(key, None)
                # Never leave a version id on disk whose entry was not recorded.
                if self._stored_path(stored_file) is not None:
                    (self._files / stored_file).unlink(missing_ok=True)
                raise
            return cast(VersionInfo, dict(entry))

    def list(self) -> HistoryListing:
        """Return every name in first-inserted order with its newest-first versions."""
        with self._lock:
            self._refresh()
            names: list[NameGroup] = [
                {
                    "name": versions[0]["name"],
                    "name_key": key,
                    "versions": [
                        cast(VersionInfo, dict(entry)) for entry in self._sorted_versions(versions)
                    ],
                    "pinned": self._pinned.get(key),
                }
                for key, versions in self._names.items()
                if versions
            ]
            return {"names": names, "policy": self._policy}

    def get(self, name: str, insert_date_ms: int | None = None) -> tuple[VersionInfo, bytes] | None:
        """Return the chosen version's info and original bytes, or None."""
        with self._lock:
            self._refresh()
            entry = self._resolve(name, insert_date_ms)
            if entry is None:
                return None
            data = self._read_original(entry)
            if data is None:
                return None
            return cast(VersionInfo, dict(entry)), data

    def set_pinned(self, name: str, version_id: str | None) -> None:
        """Pin one version of `name`, or unpin when `version_id` is None."""
        key = name_key(name)
        with self._lock:
            self._refresh()
            previous_pinned = dict(self._pinned)
            if version_id is None:
                if key not in self._pinned:
                    return
                self._pinned.pop(key)
                try:
                    self._save()
                except BaseException:
                    # Restore the pin, or a retry would skip the save and report success.
                    self._pinned = previous_pinned
                    raise
                return
            for other_key, entries in self._names.items():
                if other_key == key:
                    continue
                if any(entry["version_id"] == version_id for entry in entries):
                    raise ValueError("version belongs to another name")
            group = self._group(name)
            if group is None or not any(entry["version_id"] == version_id for entry in group):
                raise ValueError("unknown version")
            if self._pinned.get(key) == version_id:
                return
            self._pinned[key] = version_id
            try:
                self._save()
            except BaseException:
                self._pinned = previous_pinned
                raise

    def set_policy(self, policy: str) -> None:
        """Switch the default lookup policy between latest and oldest."""
        if policy not in _POLICIES:
            raise ValueError(f"unsupported policy: {policy!r}")
        with self._lock:
            self._refresh()
            previous = self._policy
            self._policy = "oldest" if policy == "oldest" else "latest"
            try:
                self._save()
            except BaseException:
                self._policy = previous
                raise

    def delete(self, version_id: str) -> bool:
        """Remove one version's entry, returning whether it existed.

        The index is written before the original is unlinked so a failed save keeps the
        previous state. A leftover original after a successful save is only an orphan.
        """
        with self._lock:
            self._refresh()
            for key, versions in self._names.items():
                for position, entry in enumerate(versions):
                    if entry["version_id"] != version_id:
                        continue
                    group_removed = len(versions) == 1
                    pinned_removed = self._pinned.get(key) == version_id
                    versions.remove(entry)
                    if group_removed:
                        self._names.pop(key, None)
                    if pinned_removed:
                        self._pinned.pop(key, None)
                    try:
                        self._save()
                    except BaseException:
                        if group_removed:
                            self._names[key] = versions
                        versions.insert(position, entry)
                        if pinned_removed:
                            self._pinned[key] = version_id
                        raise
                    # A failed removal leaves an orphan that `delete_all` cleans up.
                    self._remove_original(entry)
                    return True
            return False

    def delete_all(self) -> None:
        """Empty every stored original and version while keeping the policy.

        The emptied index is saved first; only then are files removed, and a failed
        removal leaves an orphan instead of an index entry without an original.
        """
        with self._lock:
            self._refresh()
            names, pinned = self._names, self._pinned
            self._names = {}
            self._pinned = {}
            try:
                self._save()
            except BaseException:
                self._names = names
                self._pinned = pinned
                raise
            for entry in self._files.iterdir() if self._files.exists() else []:
                with suppress(OSError):
                    if entry.is_dir() and not entry.is_symlink():
                        shutil.rmtree(entry, ignore_errors=True)
                    else:
                        entry.unlink(missing_ok=True)

    def usage(self) -> HistoryUsage:
        """Report the storage folder, stored file count, and total size in bytes."""
        with self._lock:
            self._refresh()
            file_count = 0
            total_bytes = 0
            if self._files.exists():
                for entry in self._files.iterdir():
                    if entry.is_dir() and not entry.is_symlink():
                        continue
                    try:
                        total_bytes += entry.stat().st_size
                    except OSError:
                        continue
                    file_count += 1
            return {"path": str(self._root), "file_count": file_count, "total_bytes": total_bytes}
