"""파일 이력을 디스크에 보관하는 저장소 모듈.

같은 이름으로 여러 번 넣은 파일의 원본을 버전별로 남겨 두고, 이름·삽입 시각·기준 날짜(as_of)·
고정(pin)·정책(latest/oldest)에 따라 하나의 버전을 골라 준다. 웹 화면의
`frontend/src/lib/fileHistory.ts` 모델과 같은 규칙을 쓰며, 표준 라이브러리만 사용한다.

버전마다 적용 기간(`effective_start_date`~`effective_end_date`, `YYYY-MM-DD`, 끝 날짜 포함)을
남긴다. 기본 시작 날짜는 그 버전을 넣은 날의 로컬 달력 날짜이고, 끝 날짜는 `2999-12-31`이다.
사용자가 정하지 않은 끝 날짜는 다음 버전 시작 날짜 하루 전으로 이어 붙인다. 사용자가 정한
값은 `effective_start_set`·`effective_end_set`으로 표시하고 자동 계산에서 바꾸지 않는다.

저장 위치(기본값)는 마스킹 키와 같은 사용자 설정 폴더 아래 `autoetl/history/`이다.
`AUTOETL_HISTORY_DIR` 환경 변수를 지정하면 그 폴더를 쓴다.

One history folder is assumed to be used by a single app process; multiple store objects
in the same process share the lock.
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
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal, TypeAlias, TypedDict, cast

HistoryPolicy: TypeAlias = Literal["latest", "oldest"]
_Entry: TypeAlias = dict[str, Any]


class Unset:
    """Marker type for an argument that was not given."""


UNSET = Unset()


class VersionInfo(TypedDict):
    """One stored version as kept in the index."""

    version_id: str
    name: str
    insert_date_ms: int
    size: int
    sha256: str
    stored_file: str
    effective_start_date: str
    effective_end_date: str
    effective_start_set: bool
    effective_end_set: bool


class NameGroup(TypedDict):
    """Versions of one name, newest first, plus the pinned version id."""

    name: str
    name_key: str
    versions: list[VersionInfo]
    pinned: str | None


class HistoryListing(TypedDict):
    """The whole history in first-inserted order with the active policy.

    `broken_index_copies` counts the index files set aside because they could not be
    read. The versions they listed are missing from `names`.
    """

    names: list[NameGroup]
    policy: HistoryPolicy
    broken_index_copies: int


class HistoryUsage(TypedDict):
    """Storage folder with the number of stored originals and their total size."""

    path: str
    file_count: int
    total_bytes: int


_INDEX_VERSION = 2
_INDEX_FILE = "index.json"
_FILES_DIR = "files"
_POLICIES: tuple[str, ...] = ("latest", "oldest")
_OPEN_END_DATE = "2999-12-31"
# The earliest usable start: the empty range of two versions on the same start day ends one
# day before it, and 0001-01-01 has no day before it.
_MIN_START_DATE = date(1, 1, 2)
# Stored files must be creatable everywhere, so only plain ASCII extensions are kept.
_EXTENSION_PATTERN = re.compile(r"\.[a-z0-9]{1,16}")
_EFFECTIVE_FIELDS: tuple[str, ...] = (
    "effective_start_date",
    "effective_end_date",
    "effective_start_set",
    "effective_end_set",
)
_VERSION_FIELDS: tuple[str, ...] = (
    "version_id",
    "name",
    "insert_date_ms",
    "size",
    "sha256",
    "stored_file",
    *_EFFECTIVE_FIELDS,
)
_DATE_PATTERN = re.compile(r"\d{4}-\d{2}-\d{2}")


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


def _local_date(insert_date_ms: int) -> date:
    """Return this PC's local calendar date of an insert timestamp.

    A timestamp the platform cannot convert (too large for the year range, or rejected
    by the C library) is reported as ValueError, so a corrupt timestamp read from the
    index follows the same quarantine path as any other invalid value.
    """
    try:
        return datetime.fromtimestamp(insert_date_ms / 1000).date()
    except (OverflowError, OSError, ValueError) as error:
        raise ValueError(f"invalid insert date: {insert_date_ms!r}") from error


def _format_date(value: date) -> str:
    return value.isoformat()


def _parse_date(value: object) -> date:
    """Parse a `YYYY-MM-DD` string, raising ValueError for anything else."""
    if not isinstance(value, str) or _DATE_PATTERN.fullmatch(value) is None:
        raise ValueError(f"invalid date: {value!r}")
    try:
        return date.fromisoformat(value)
    except ValueError as error:
        raise ValueError(f"invalid date: {value!r}") from error


def _is_date_text(value: object) -> bool:
    try:
        _parse_date(value)
    except ValueError:
        return False
    return True


def _parse_start_date(value: object) -> date:
    """Parse a `YYYY-MM-DD` effective start date, refusing a day before 0001-01-02.

    The same-day-start rule ends one version one day before its start, so a start of
    0001-01-01 cannot be chained and is refused instead of failing later with
    OverflowError.
    """
    parsed = _parse_date(value)
    if parsed < _MIN_START_DATE:
        raise ValueError(f"effective start date is before 0001-01-02: {value!r}")
    return parsed


def _effective_chain(versions: list[_Entry]) -> dict[str, tuple[str, str]]:
    """Return each version's start and end date, chain-adjusted by start then insert.

    The end date of every version the user did not fix becomes the day before the next
    version's start; the last one keeps the open end. Two versions on the same start day
    would otherwise overlap, so all but the latest-inserted one get an end date one day
    before that day: no date matches them.
    """
    ordered = sorted(
        versions, key=lambda entry: (entry["effective_start_date"], entry["insert_date_ms"])
    )
    ranges: dict[str, tuple[str, str]] = {}
    for index, entry in enumerate(ordered):
        start = entry["effective_start_date"]
        following = ordered[index + 1] if index + 1 < len(ordered) else None
        if following is None:
            auto_end = _OPEN_END_DATE
        elif following["effective_start_date"] == start:
            # An empty range: the end is one day before this version's own start.
            auto_end = _format_date(_parse_date(start) - timedelta(days=1))
        else:
            next_start = _parse_date(following["effective_start_date"])
            auto_end = _format_date(next_start - timedelta(days=1))
        # A fixed end stays as the user set it; only the auto end is chained.
        end = entry["effective_end_date"] if entry["effective_end_set"] else auto_end
        ranges[entry["version_id"]] = (start, end)
    return ranges


def _recalculate(versions: list[_Entry]) -> None:
    """Write the auto-computed start and end dates back onto every version.

    An auto start is never recomputed here: clearing `effective_start_set` restores the
    local date of the version's insert before this runs, which is the same automatic
    start `add` records. Only a fixed start (`effective_start_set`) keeps a user's date,
    and the end chaining always uses the start each version holds.
    """
    ranges = _effective_chain(versions)
    for entry in versions:
        start, end = ranges[entry["version_id"]]
        entry["effective_start_date"] = start
        entry["effective_end_date"] = end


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
        and _is_date_text(entry["effective_start_date"])
        and _is_date_text(entry["effective_end_date"])
        and type(entry["effective_start_set"]) is bool
        and type(entry["effective_end_set"]) is bool
    )


def _valid_legacy_version(entry: object) -> bool:
    """Check a version-1 entry, which has no effective fields yet.

    The effective dates are filled with values `_valid_version` accepts, so only the
    version-1 fields decide the result: a bad timestamp is refused here, before any
    default date is derived from it.
    """
    if not isinstance(entry, dict):
        return False
    placeholders = {
        "effective_start_date": "0001-01-01",
        "effective_end_date": _OPEN_END_DATE,
        "effective_start_set": False,
        "effective_end_set": False,
    }
    return _valid_version({**entry, **placeholders})


def _with_effective_defaults(entry: _Entry) -> _Entry:
    """Return a version-1 entry upgraded with the default effective dates."""
    upgraded = dict(entry)
    upgraded["effective_start_date"] = _format_date(_local_date(entry["insert_date_ms"]))
    upgraded["effective_end_date"] = _OPEN_END_DATE
    upgraded["effective_start_set"] = False
    upgraded["effective_end_set"] = False
    return upgraded


def _parse_index(
    document: object,
) -> tuple[dict[str, list[_Entry]], HistoryPolicy, dict[str, str]]:
    """Validate an index document, raising ValueError when its shape is wrong.

    A version-1 index is upgraded in place of validation: every version gets the default
    effective dates, chained automatically. The caller saves the upgraded document, so a
    version-1 file is migrated instead of quarantined. Only the version-1 shape produced
    by this store is accepted: all version-1 fields, no effective field.
    """
    if not isinstance(document, dict):
        raise ValueError("index is not an object")
    version = document.get("version")
    if not _is_int(version) or version not in (1, _INDEX_VERSION):
        raise ValueError("unsupported index version")
    upgrading = version == 1

    raw_names = document.get("names")
    if not isinstance(raw_names, dict):
        raise ValueError("names is not an object")
    names: dict[str, list[_Entry]] = {}
    for key, versions in raw_names.items():
        if not isinstance(key, str) or not isinstance(versions, list):
            raise ValueError("invalid name group")
        entries: list[_Entry] = []
        for entry in versions:
            if upgrading:
                if not isinstance(entry, dict) or not all(
                    field in entry for field in _VERSION_FIELDS if field not in _EFFECTIVE_FIELDS
                ):
                    raise ValueError("invalid version entry")
                if any(field in entry for field in _EFFECTIVE_FIELDS):
                    raise ValueError("invalid version entry")
                # Check what version 1 holds before deriving any default from the insert.
                if not _valid_legacy_version(entry):
                    raise ValueError("invalid version entry")
                entries.append(_with_effective_defaults(entry))
            else:
                if not _valid_version(entry):
                    raise ValueError("invalid version entry")
                entries.append(dict(entry))
        _recalculate(entries)
        # Dict comprehension keeps the first-inserted order of the file.
        names[key] = entries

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
        # Resolved once so every path and the lock key refer to the same folder.
        self._root = (Path(root) if root is not None else history_dir()).resolve()
        self._files = self._root / _FILES_DIR
        self._index = self._root / _INDEX_FILE
        self._lock = _shared_lock(self._root)
        # Set by `_save` once `os.replace` has put the index in place.
        self._index_saved = False
        # Set once a version-1 index observed by this object has been rewritten.
        self._migrated = False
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
        """Re-read the index from disk on every call; the index is small.

        Called while holding `self._lock`, so the other store objects on the same folder
        cannot write between the read and the following mutation.
        """
        self._names, self._policy, self._pinned = self._load()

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
            loaded = _parse_index(document)
        except (ValueError, TypeError):
            self._quarantine_index()
            return {}, "latest", {}
        if isinstance(document, dict) and document.get("version") == 1 and not self._migrated:
            self._migrate_index(loaded)
        return loaded

    def _migrate_index(
        self, loaded: tuple[dict[str, list[_Entry]], HistoryPolicy, dict[str, str]]
    ) -> None:
        """Rewrite a version-1 index in the current shape, once per store object.

        The upgraded state is what the caller uses either way; a failed write only means
        the next open migrates the same file again. Only the first observation of a
        version-1 file writes: `_load` runs on every `_refresh`, so retrying the write on
        each call would keep touching the index for no gain.
        """
        names, policy, pinned = loaded
        self._names, self._policy, self._pinned = names, policy, pinned
        try:
            self._save()
        except OSError:
            # The in-memory upgraded state is still usable, so nothing is re-read here:
            # `_refresh` would `_load` and migrate again, retrying the failing save in a
            # loop. The file stays at version 1 and the next open migrates it.
            return
        # The file on disk is current now; a later read finds version 2.
        self._migrated = True

    def _quarantine_index(self) -> None:
        """Move a broken index aside so it is kept, raising when it cannot be moved."""
        stamp = time.time_ns() // 1_000_000
        broken = self._root / f"{_INDEX_FILE}.broken-{stamp}"
        # Two quarantines in the same millisecond must not overwrite the earlier copy.
        suffix = 1
        while broken.exists():
            broken = self._root / f"{_INDEX_FILE}.broken-{stamp}-{suffix}"
            suffix += 1
        try:
            os.replace(self._index, broken)
        except FileNotFoundError:
            return
        except OSError as error:
            # Overwriting the only copy with an empty state would lose the history.
            raise OSError(f"cannot move the corrupt history index aside: {self._index}") from error

    def _broken_index_copies(self) -> list[Path]:
        """Index files `_quarantine_index` set aside; `delete_all` removes exactly these."""
        return [
            path
            for path in self._root.glob(f"{_INDEX_FILE}.broken-*")
            if path.is_symlink() or not path.is_dir()
        ]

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
        # Reset first: a caller that catches a failure must not read a stale success.
        self._index_saved = False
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
        # Only now is the recorded version durable alongside its original.
        self._index_saved = True

    def _verified_files_folder(self) -> None:
        """Raise OSError unless `files` is a real folder at the resolved root.

        A symlinked, junctioned, or file-swapped `files` folder would make a write,
        read, or cleanup walk act outside the history folder, so it is checked before
        any original is touched. A missing folder passes: `_prepare` creates it.
        """
        try:
            if not self._files.exists():
                return
            resolved = self._files.resolve(strict=True)
        except OSError as error:
            raise OSError(f"cannot verify the history files folder: {self._files}") from error
        if resolved != self._files or not resolved.is_dir():
            raise OSError(f"history files folder is not a real folder: {self._files}")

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

    def _resolve(
        self, name: str, insert_date_ms: int | None = None, as_of: str | None = None
    ) -> _Entry | None:
        group = self._group(name)
        if not group:
            return None
        if insert_date_ms is not None:
            for entry in group:
                if entry["insert_date_ms"] == insert_date_ms:
                    return entry
            return None
        if as_of is not None:
            day = _parse_date(as_of)
            matching = [
                entry
                for entry in group
                if _parse_date(entry["effective_start_date"])
                <= day
                <= _parse_date(entry["effective_end_date"])
            ]
            if not matching:
                return None
            # The latest start wins; a tie on the start day goes to the latest insert.
            return max(
                matching, key=lambda entry: (entry["effective_start_date"], entry["insert_date_ms"])
            )
        key = name_key(name)
        pinned_id = self._pinned.get(key)
        if pinned_id is not None:
            for entry in group:
                if entry["version_id"] == pinned_id:
                    return entry
        ordered = self._sorted_versions(group)
        return ordered[-1] if self._policy == "oldest" else ordered[0]

    # 공개 메서드 ---------------------------------------------------------

    def add(self, name: str, data: bytes, effective_start_date: str | None = None) -> VersionInfo:
        """Store a new version of `name` without touching earlier versions.

        Without `effective_start_date` the start is the local date of the insert. A given
        start date is fixed, so the automatic chaining never moves it again. A start
        before 0001-01-02 raises ValueError before anything is written.
        """
        if effective_start_date is not None:
            _parse_start_date(effective_start_date)
        key = name_key(name)
        with self._lock:
            self._refresh()
            self._verified_files_folder()
            group = self._names.setdefault(key, [])
            # Above every kept version of this name, so a deleted version's time is
            # never reused and the new version stays the newest.
            insert_date_ms = max(
                [time.time_ns() // 1_000_000] + [entry["insert_date_ms"] + 1 for entry in group]
            )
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
                "effective_start_date": (
                    effective_start_date
                    if effective_start_date is not None
                    else _format_date(_local_date(insert_date_ms))
                ),
                "effective_end_date": _OPEN_END_DATE,
                "effective_start_set": effective_start_date is not None,
                "effective_end_set": False,
            }
            try:
                # Reset first: a `True` from an earlier call must not mark this original
                # as recorded in the index if the write fails below.
                self._index_saved = False
                self._write_bytes(self._files / stored_file, data)
                group.append(entry)
                _recalculate(group)
                self._save()
            except BaseException:
                if entry in group:
                    group.remove(entry)
                _recalculate(group)
                if not group:
                    self._names.pop(key, None)
                # Before the index replacement the original is unreferenced, so it is
                # removed. After it, the index on disk records the version and the
                # original must stay. The progress flag restores the older memory state
                # either way, so a retry cannot reuse an unsaved version id.
                if not self._index_saved and self._stored_path(stored_file) is not None:
                    with suppress(OSError):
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
            return {
                "names": names,
                "policy": self._policy,
                "broken_index_copies": len(self._broken_index_copies()),
            }

    def get(
        self,
        name: str,
        insert_date_ms: int | None = None,
        as_of: str | None = None,
    ) -> tuple[VersionInfo, bytes] | None:
        """Return the chosen version's info and original bytes, or None.

        An insert time wins over `as_of`, which wins over the pin and the policy.
        """
        with self._lock:
            self._refresh()
            entry = self._resolve(name, insert_date_ms, as_of)
            if entry is None:
                return None
            # A swapped `files` folder would otherwise be read through its link.
            self._verified_files_folder()
            data = self._read_original(entry)
            if data is None:
                return None
            return cast(VersionInfo, dict(entry)), data

    def set_effective(
        self,
        version_id: str,
        *,
        start: str | Unset | None = UNSET,
        end: str | Unset | None = UNSET,
    ) -> bool:
        """Fix or clear the effective dates of one version, returning whether it exists.

        An omitted argument keeps the value. A date string fixes that value; `None` clears
        the fixed flag and restores the automatic value: the start goes back to the local
        date of the version's insert and the end back to one day before the next start.
        A fixed end before the start raises ValueError; an automatic end may be empty when
        another version starts on the same day. A start before 0001-01-02 is refused. An
        unknown version returns False.
        """
        if isinstance(start, str):
            _parse_start_date(start)
        if isinstance(end, str):
            _parse_date(end)
        with self._lock:
            self._refresh()
            for group in self._names.values():
                for entry in group:
                    if entry["version_id"] != version_id:
                        continue
                    before = [dict(other) for other in group]
                    # From the first mutation on, any error rolls the group back so a
                    # refused change never leaves half-updated dates in memory.
                    try:
                        if not isinstance(start, Unset):
                            # `None` drops the pin and restores the automatic start, so the
                            # stored date is always the value the flags say it is.
                            entry["effective_start_date"] = (
                                _format_date(_local_date(entry["insert_date_ms"]))
                                if start is None
                                else start
                            )
                            entry["effective_start_set"] = start is not None
                        if not isinstance(end, Unset):
                            entry["effective_end_date"] = end or entry["effective_end_date"]
                            entry["effective_end_set"] = end is not None
                        _recalculate(group)
                        updated = next(
                            other for other in group if other["version_id"] == version_id
                        )
                        # Only a fixed end can contradict the start. Two versions may start
                        # on the same day, and the earlier one's automatic end then falls
                        # one day before its start: that empty range is the expected outcome.
                        if updated["effective_end_set"] and _parse_date(
                            updated["effective_end_date"]
                        ) < _parse_date(updated["effective_start_date"]):
                            raise ValueError("effective end date is before the start date")
                        self._save()
                    except BaseException:
                        group[:] = before
                        raise
                    return True
            return False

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
            # Iterate a snapshot: `self._names` is replaced below, never mutated in place.
            for key, versions in list(self._names.items()):
                for entry in versions:
                    if entry["version_id"] != version_id:
                        continue
                    # Before the index is rewritten, so a swapped folder aborts cleanly.
                    self._verified_files_folder()
                    pinned_removed = self._pinned.get(key) == version_id
                    # A new mapping keeps the name order, which a re-insert would not.
                    before_names = dict(self._names)
                    before_pinned = dict(self._pinned)
                    remaining = [other for other in versions if other["version_id"] != version_id]
                    after_names = {
                        other_key: (other_versions if other_key != key else remaining)
                        for other_key, other_versions in self._names.items()
                    }
                    if not remaining:
                        after_names.pop(key, None)
                    # The remaining versions of this name close the gap the removal left.
                    _recalculate(remaining)
                    self._names = after_names
                    if pinned_removed:
                        self._pinned.pop(key, None)
                    try:
                        self._save()
                    except BaseException:
                        self._names = before_names
                        self._pinned = before_pinned
                        raise
                    # A failed removal leaves an orphan that `delete_all` cleans up.
                    self._remove_original(entry)
                    return True
            return False

    def delete_all(self) -> None:
        """Empty every stored original and version while keeping the policy.

        The emptied index is saved first; only then are files removed, and a failed
        removal leaves an orphan instead of an index entry without an original.
        Copies of a broken index set aside by `_quarantine_index` are removed too, since
        they still list the original file names.

        A symlinked or redirected `files` folder makes the whole call fail before the
        index is touched, so nothing outside the history folder is ever removed.
        """
        with self._lock:
            self._refresh()
            self._verified_files_folder()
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
            for broken in self._broken_index_copies():
                with suppress(OSError):
                    broken.unlink(missing_ok=True)

    def usage(self) -> HistoryUsage:
        """Report the storage folder, stored file count, and total size in bytes."""
        with self._lock:
            self._verified_files_folder()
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
