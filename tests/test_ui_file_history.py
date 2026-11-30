"""파일 이력 저장소(`autoetl.ui.file_history`)의 보관·선택·정리 동작을 확인한다."""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import threading
import time
import unicodedata
from pathlib import Path
from typing import Any

import pytest

from autoetl.ui.file_history import FileHistoryStore, history_dir, name_key


@pytest.fixture(autouse=True)
def _isolated_history(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Never let a test read or write the real user configuration folder."""
    monkeypatch.setenv("AUTOETL_HISTORY_DIR", str(tmp_path / "history"))
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    for name in ("XDG_CONFIG_HOME", "APPDATA"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def fixed_clock(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Return the millisecond clock handed to the store; tests may advance it."""
    current = [1_700_000_000_000]

    def time_ns() -> int:
        return current[0] * 1_000_000

    monkeypatch.setattr(time, "time_ns", time_ns)
    return current


def _stored_files(root: Path) -> list[Path]:
    files = root / "files"
    if not files.is_dir():
        return []
    return sorted(path for path in files.iterdir() if path.is_file())


def test_two_adds_keep_both_originals(tmp_path: Path, fixed_clock: list[int]) -> None:
    root = tmp_path / "history"
    store = FileHistoryStore(root)

    first = store.add("report.csv", b"a,b\n1,2\n")
    fixed_clock[0] += 1_000
    second = store.add("report.csv", b"a,b\n3,4\n")

    assert first["version_id"] != second["version_id"]
    assert first["insert_date_ms"] < second["insert_date_ms"]
    stored = _stored_files(root)
    assert len(stored) == 2
    assert {path.name for path in stored} == {
        f"{first['version_id']}.csv",
        f"{second['version_id']}.csv",
    }
    assert store.get("report.csv", first["insert_date_ms"]) == (first, b"a,b\n1,2\n")
    assert store.get("report.csv", second["insert_date_ms"]) == (second, b"a,b\n3,4\n")


def test_add_records_hash_size_and_extension(tmp_path: Path) -> None:
    store = FileHistoryStore(tmp_path / "history")

    info = store.add("DATA.CSV", b"abcdef")

    assert info["name"] == "DATA.CSV"
    assert info["size"] == 6
    assert info["sha256"] == "bef57ec7f53a6d40beb640a780a639c83bc29ac8a9816f1fc6c5c6dcd93c4721"
    assert info["stored_file"] == f"{info['version_id']}.csv"

    plain = store.add("README", b"x")
    assert plain["stored_file"] == plain["version_id"]


def test_get_default_latest_policy_oldest_and_pinned(
    tmp_path: Path, fixed_clock: list[int]
) -> None:
    store = FileHistoryStore(tmp_path / "history")
    oldest = store.add("a.txt", b"old")
    fixed_clock[0] += 1_000
    newest = store.add("a.txt", b"new")

    assert store.get("a.txt") == (newest, b"new")

    store.set_policy("oldest")
    assert store.get("a.txt") == (oldest, b"old")

    store.set_pinned("a.txt", newest["version_id"])
    assert store.get("a.txt") == (newest, b"new")

    store.set_pinned("a.txt", oldest["version_id"])
    store.set_policy("latest")
    assert store.get("a.txt") == (oldest, b"old")

    store.set_pinned("a.txt", None)
    assert store.get("a.txt") == (newest, b"new")


def test_get_unknown_name_or_time_returns_none(tmp_path: Path) -> None:
    store = FileHistoryStore(tmp_path / "history")
    info = store.add("a.txt", b"old")

    assert store.get("missing.txt") is None
    assert store.get("a.txt", info["insert_date_ms"] + 1) is None


def test_same_millisecond_collision_bumps_by_one_ms(tmp_path: Path, fixed_clock: list[int]) -> None:
    store = FileHistoryStore(tmp_path / "history")

    first = store.add("a.txt", b"one")
    second = store.add("a.txt", b"two")
    third = store.add("a.txt", b"three")
    other = store.add("b.txt", b"other")

    assert first["insert_date_ms"] == fixed_clock[0]
    assert second["insert_date_ms"] == fixed_clock[0] + 1
    assert third["insert_date_ms"] == fixed_clock[0] + 2
    # Uniqueness is required only within one name.
    assert other["insert_date_ms"] == fixed_clock[0]


def test_delete_then_add_in_same_millisecond_keeps_new_version_newest(
    tmp_path: Path, fixed_clock: list[int]
) -> None:
    store = FileHistoryStore(tmp_path / "history")
    first = store.add("a.txt", b"A")
    second = store.add("a.txt", b"B")
    # The clock never moves: A and B share the millisecond under the old bumping rule too.
    assert first["insert_date_ms"] == fixed_clock[0]
    assert second["insert_date_ms"] == fixed_clock[0] + 1

    assert store.delete(first["version_id"]) is True
    third = store.add("a.txt", b"C")

    # C is newer than B, so the deleted A's time is not reused.
    assert third["insert_date_ms"] > second["insert_date_ms"]
    assert store.get("a.txt") == (third, b"C")
    assert [index["insert_date_ms"] for index in store.list()["names"][0]["versions"]] == [
        third["insert_date_ms"],
        second["insert_date_ms"],
    ]
    assert FileHistoryStore(tmp_path / "history").get("a.txt") == (third, b"C")


def test_nfc_and_whitespace_names_share_one_key(tmp_path: Path) -> None:
    decomposed = unicodedata.normalize("NFD", "보고서.txt")
    store = FileHistoryStore(tmp_path / "history")

    store.add(decomposed, b"one")
    store.add("  \t보고서.txt \n", b"two")

    listed = store.list()
    assert name_key(decomposed) == name_key("  보고서.txt ")
    assert len(listed["names"]) == 1
    group = listed["names"][0]
    assert group["name_key"] == "보고서.txt"
    assert len(group["versions"]) == 2
    assert store.get(decomposed) is not None


def test_list_orders_names_by_first_insert_and_versions_newest_first(
    tmp_path: Path, fixed_clock: list[int]
) -> None:
    store = FileHistoryStore(tmp_path / "history")
    first = store.add("a.txt", b"1")
    fixed_clock[0] += 1_000
    store.add("b.txt", b"2")
    fixed_clock[0] += 1_000
    second = store.add("a.txt", b"3")

    listed = store.list()

    assert [group["name"] for group in listed["names"]] == ["a.txt", "b.txt"]
    versions = listed["names"][0]["versions"]
    assert [entry["version_id"] for entry in versions] == [
        second["version_id"],
        first["version_id"],
    ]
    assert listed["names"][0]["pinned"] is None
    assert listed["policy"] == "latest"


def test_delete_unpins_and_removes_last_name(tmp_path: Path, fixed_clock: list[int]) -> None:
    root = tmp_path / "history"
    store = FileHistoryStore(root)
    first = store.add("a.txt", b"one")
    fixed_clock[0] += 1_000
    second = store.add("a.txt", b"two")
    store.set_pinned("a.txt", second["version_id"])

    assert store.delete(second["version_id"]) is True
    assert store.list()["names"][0]["pinned"] is None
    assert store.get("a.txt") == (first, b"one")
    assert not (root / "files" / second["stored_file"]).exists()
    assert (root / "files" / first["stored_file"]).exists()

    assert store.delete(first["version_id"]) is True
    assert store.list()["names"] == []
    assert not (root / "files" / first["stored_file"]).exists()
    assert _stored_files(root) == []

    assert store.delete(first["version_id"]) is False


def test_set_pinned_rejects_other_names_and_unknown_versions(tmp_path: Path) -> None:
    store = FileHistoryStore(tmp_path / "history")
    store.add("a.txt", b"one")
    foreign = store.add("b.txt", b"two")

    with pytest.raises(ValueError):
        store.set_pinned("a.txt", foreign["version_id"])
    with pytest.raises(ValueError):
        store.set_pinned("a.txt", "does-not-exist")


def test_set_policy_rejects_unknown_policy(tmp_path: Path) -> None:
    store = FileHistoryStore(tmp_path / "history")

    for invalid in ("newest", "", "LATEST"):
        with pytest.raises(ValueError):
            store.set_policy(invalid)

    store.set_policy("oldest")
    assert store.list()["policy"] == "oldest"


def test_delete_all_keeps_policy(tmp_path: Path) -> None:
    root = tmp_path / "history"
    store = FileHistoryStore(root)
    store.add("a.txt", b"one")
    store.add("b.txt", b"two")
    store.set_policy("oldest")

    store.delete_all()

    listing = store.list()
    assert listing["names"] == []
    assert listing["policy"] == "oldest"
    assert store.get("a.txt") is None
    assert _stored_files(root) == []
    document = json.loads((root / "index.json").read_text(encoding="utf-8"))
    assert document["names"] == {}
    assert document["settings"]["policy"] == "oldest"


def test_delete_all_refuses_a_symlinked_files_folder(tmp_path: Path) -> None:
    root = tmp_path / "history"
    store = FileHistoryStore(root)
    info = store.add("a.txt", b"one")
    index_before = (root / "index.json").read_bytes()
    outside = tmp_path / "outside"
    outside.mkdir()
    victim = outside / "keep.txt"
    victim.write_bytes(b"must survive")

    # `files` is replaced by a link; the same store object is reused.
    (root / "files").rename(root / "files-kept")
    assert not os.path.lexists(root / "files")

    try:
        os.symlink(outside, root / "files", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("this environment cannot create symlinks")

    with pytest.raises(OSError):
        store.delete_all()
    with pytest.raises(OSError):
        store.usage()

    # Nothing was deleted and the index still lists the version.
    assert victim.read_bytes() == b"must survive"
    assert (root / "index.json").read_bytes() == index_before
    assert store.list()["names"] != []
    assert (root / "files-kept" / info["stored_file"]).exists()


def test_delete_all_refuses_a_regular_file_at_files(tmp_path: Path) -> None:
    root = tmp_path / "history"
    store = FileHistoryStore(root)
    store.add("a.txt", b"one")
    index_before = (root / "index.json").read_bytes()
    kept = {path.name: path.read_bytes() for path in (root / "files").iterdir()}

    # `files` becomes a regular file in place of the folder.
    shutil.rmtree(root / "files")
    (root / "files").write_bytes(b"not a folder")

    with pytest.raises(OSError):
        store.delete_all()

    # The index is untouched, so restoring the folder shows the same versions.
    assert (root / "index.json").read_bytes() == index_before
    (root / "files").unlink()
    (root / "files").mkdir()
    for stored_name, data in kept.items():
        (root / "files" / stored_name).write_bytes(data)
    reopened = FileHistoryStore(root)
    assert [group["name"] for group in reopened.list()["names"]] == ["a.txt"]
    versions = reopened.list()["names"][0]["versions"]
    assert [entry["stored_file"] for entry in versions] == list(kept)
    assert reopened.get("a.txt") == (versions[0], b"one")


def test_linked_files_folder_is_refused_by_get_delete_and_add(tmp_path: Path) -> None:
    root = tmp_path / "history"
    store = FileHistoryStore(root)
    info = store.add("a.txt", b"inside")
    outside = tmp_path / "outside"
    outside.mkdir()
    victim = outside / "keep.txt"
    victim.write_bytes(b"must survive")

    (root / "files").rename(root / "files-kept")
    assert not os.path.lexists(root / "files")
    try:
        os.symlink(outside, root / "files", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("this environment cannot create symlinks")

    # `get` never reads through the link.
    with pytest.raises(OSError):
        store.get("a.txt")
    # `delete` aborts before rewriting the index, so the version stays.
    with pytest.raises(OSError):
        store.delete(info["version_id"])
    # `add` refuses before writing its original into the linked folder.
    with pytest.raises(OSError):
        store.add("b.txt", b"new")

    assert victim.read_bytes() == b"must survive"
    assert sorted(path.name for path in outside.iterdir()) == ["keep.txt"]
    assert store.list()["names"][0]["versions"][0]["version_id"] == info["version_id"]
    assert (root / "files-kept" / info["stored_file"]).read_bytes() == b"inside"


def test_failed_original_write_leaves_no_orphan_after_a_successful_add(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "history"
    store = FileHistoryStore(root)
    kept = store.add("a.txt", b"one")
    original_write = store._write_bytes
    refusals = [False]

    def refuse_next(path: Path, data: bytes) -> None:
        # The original is written first; staging the index still succeeds.
        if not refusals[0]:
            refusals[0] = True
            raise OSError("disk full")
        original_write(path, data)

    monkeypatch.setattr(store, "_write_bytes", refuse_next)

    with pytest.raises(OSError):
        store.add("a.txt", b"two")

    # The failed version is not recorded, so its original must not be left behind.
    stored = _stored_files(root)
    assert [path.name for path in stored] == [kept["stored_file"]]
    assert [group["name"] for group in store.list()["names"]] == ["a.txt"]
    assert store.get("a.txt") == (kept, b"one")
    reopened = FileHistoryStore(root)
    assert [path.name for path in _stored_files(root)] == [kept["stored_file"]]
    assert reopened.get("a.txt") == (kept, b"one")


def test_reopening_same_root_keeps_history(tmp_path: Path, fixed_clock: list[int]) -> None:
    root = tmp_path / "history"
    store = FileHistoryStore(root)
    first = store.add("a.txt", b"one")
    fixed_clock[0] += 1_000
    second = store.add("a.txt", b"two")
    store.set_pinned("a.txt", first["version_id"])
    store.set_policy("oldest")

    reopened = FileHistoryStore(root)

    assert reopened.list() == store.list()
    assert reopened.list()["names"][0]["pinned"] == first["version_id"]
    assert reopened.list()["policy"] == "oldest"
    assert reopened.get("a.txt", second["insert_date_ms"]) == (second, b"two")
    assert reopened.get("a.txt") == (first, b"one")


def test_missing_index_starts_empty(tmp_path: Path) -> None:
    store = FileHistoryStore(tmp_path / "history")

    listing = store.list()
    assert listing["names"] == []
    assert listing["policy"] == "latest"
    assert store.get("a.txt") is None


@pytest.mark.parametrize(
    "payload",
    [
        b"{not json",
        b"[]",
        b'{"version": 2, "names": {}, "settings": {}}',
        b'{"version": 1, "names": [], "settings": {}}',
        b'{"version": 1, "names": {"k": [{"version_id": 1}]}, "settings": {}}',
        b'{"version": 1, "names": {}, "settings": {"policy": "middle"}}',
    ],
)
def test_corrupt_index_starts_empty_and_is_preserved(tmp_path: Path, payload: bytes) -> None:
    root = tmp_path / "history"
    root.mkdir()
    (root / "index.json").write_bytes(payload)

    store = FileHistoryStore(root)

    listing = store.list()
    assert listing["names"] == []
    assert listing["policy"] == "latest"
    assert not (root / "index.json").exists()
    broken = list(root.glob("index.json.broken-*"))
    assert len(broken) == 1
    assert broken[0].read_bytes() == payload
    int(broken[0].name.rsplit("-", 1)[1])


def test_corrupt_index_is_not_overwritten_when_quarantine_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "history"
    store = FileHistoryStore(root)
    payload = b"{not json"
    (root / "index.json").write_bytes(payload)
    index = root / "index.json"
    os_replace = os.replace

    def failing_replace(src: str | Path, dst: str | Path) -> None:
        # Only the move into the quarantine name fails; temp-file swaps still work.
        if Path(dst).name.startswith("index.json.broken-"):
            raise OSError("locked")
        os_replace(src, dst)

    monkeypatch.setattr(os, "replace", failing_replace)

    # A failure on the next re-read must not fall back to an empty state.
    with pytest.raises(OSError):
        store.add("a.txt", b"one")

    # The only index is left in place instead of being replaced with an empty state.
    assert index.read_bytes() == payload
    assert list(root.glob("index.json.broken-*")) == []


def test_two_quarantines_in_the_same_millisecond_keep_both_copies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "history"
    root.mkdir()
    monkeypatch.setattr(time, "time_ns", lambda: 1_700_000_000_000_000_000)
    first_payload = b"{first"
    second_payload = b"{second"
    (root / "index.json").write_bytes(first_payload)

    store = FileHistoryStore(root)
    assert store.list()["names"] == []
    (root / "index.json").write_bytes(second_payload)
    assert store.list()["names"] == []

    broken = sorted(root.glob("index.json.broken-*"))
    assert len(broken) == 2
    assert {path.read_bytes() for path in broken} == {first_payload, second_payload}
    assert [path.name for path in broken] == [
        "index.json.broken-1700000000000",
        "index.json.broken-1700000000000-1",
    ]


def test_tampered_stored_file_is_not_read(tmp_path: Path) -> None:
    root = tmp_path / "history"
    store = FileHistoryStore(root)
    info = store.add("a.txt", b"inside")
    (root / "x.bin").write_bytes(b"outside")

    document = json.loads((root / "index.json").read_text(encoding="utf-8"))
    document["names"][name_key("a.txt")][0]["stored_file"] = "../x.bin"
    (root / "index.json").write_text(json.dumps(document), encoding="utf-8")

    reopened = FileHistoryStore(root)

    # The entry is still listed, but its original is never read from outside `files/`.
    assert reopened.get("a.txt") is None
    assert (root / "x.bin").read_bytes() == b"outside"

    # An absolute path and a nested path are refused as well.
    for tampered in ("/etc/passwd", "sub/a.txt"):
        document["names"][name_key("a.txt")][0]["stored_file"] = tampered
        (root / "index.json").write_text(json.dumps(document), encoding="utf-8")
        assert FileHistoryStore(root).get("a.txt") is None

    # The untouched version still resolves through its own file.
    document["names"][name_key("a.txt")][0]["stored_file"] = info["stored_file"]
    (root / "index.json").write_text(json.dumps(document), encoding="utf-8")
    assert FileHistoryStore(root).get("a.txt") == (info, b"inside")


def test_history_dir_env_override(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    custom = tmp_path / "custom" / "dir"
    monkeypatch.setenv("AUTOETL_HISTORY_DIR", f"  {custom}  ".strip())

    assert history_dir() == custom
    store = FileHistoryStore()
    assert store.usage()["path"] == str(custom)
    store.add("a.txt", b"one")
    assert (custom / "files").is_dir()
    assert (custom / "index.json").is_file()


def test_history_dir_defaults_to_platform_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("AUTOETL_HISTORY_DIR", raising=False)
    home = tmp_path / "home"

    monkeypatch.setattr(sys, "platform", "darwin")
    assert history_dir() == home / "Library" / "Application Support" / "autoetl" / "history"

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    assert history_dir() == tmp_path / "appdata" / "autoetl" / "history"
    monkeypatch.delenv("APPDATA")
    assert history_dir() == home / "AppData" / "Roaming" / "autoetl" / "history"

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    assert history_dir() == tmp_path / "xdg" / "autoetl" / "history"
    monkeypatch.delenv("XDG_CONFIG_HOME")
    assert history_dir() == home / ".config" / "autoetl" / "history"


def test_usage_counts_stored_files(tmp_path: Path) -> None:
    store = FileHistoryStore(tmp_path / "history")

    assert store.usage() == {
        "path": str(tmp_path / "history"),
        "file_count": 0,
        "total_bytes": 0,
    }

    store.add("a.txt", b"12345")
    store.add("a.txt", b"123")
    store.add("b.bin", b"12")

    usage = store.usage()
    assert usage["path"] == str(tmp_path / "history")
    assert usage["file_count"] == 3
    assert usage["total_bytes"] == 10


def test_files_folder_is_private_on_posix(tmp_path: Path) -> None:
    if sys.platform == "win32":
        pytest.skip("POSIX folder permissions only")

    root = tmp_path / "history"
    FileHistoryStore(root)

    assert (root.stat().st_mode & 0o777) == 0o700
    assert ((root / "files").stat().st_mode & 0o777) == 0o700


def test_original_file_is_named_by_version_id_only(tmp_path: Path) -> None:
    root = tmp_path / "history"
    store = FileHistoryStore(root)

    info = store.add("../../evil name.PDF", b"x")

    assert info["stored_file"] == f"{info['version_id']}.pdf"
    assert [path.name for path in _stored_files(root)] == [f"{info['version_id']}.pdf"]
    assert not (tmp_path / "evil name.PDF").exists()


_SAFE_STORED_NAME = re.compile(r"[0-9a-f]{32}(\.[a-z0-9]{1,16})?")


@pytest.mark.parametrize(
    ("name", "suffix"),
    [
        ("x.txt \n", ".txt"),
        ("x.txt\t\r\n ", ".txt"),
        ("archive.tar.gz", ".gz"),
        ("엑셀.엑셀", ""),
        ("a b.a b", ""),
        ("long." + "a" * 17, ""),
        ("x." + "a" * 16, "." + "a" * 16),
    ],
)
def test_stored_file_extension_is_safe_for_every_platform(
    tmp_path: Path, name: str, suffix: str
) -> None:
    root = tmp_path / "history"
    store = FileHistoryStore(root)

    info = store.add(name, b"data")

    assert info["stored_file"] == f"{info['version_id']}{suffix}"
    assert _SAFE_STORED_NAME.fullmatch(info["stored_file"]) is not None
    assert [path.name for path in _stored_files(root)] == [info["stored_file"]]
    assert store.get(name) == (info, b"data")


def test_delete_keeps_entry_when_original_unlink_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fixed_clock: list[int]
) -> None:
    root = tmp_path / "history"
    store = FileHistoryStore(root)
    first = store.add("a.txt", b"one")
    fixed_clock[0] += 1_000
    second = store.add("a.txt", b"two")

    def failing_unlink(self: Path, missing_ok: bool = False) -> None:
        if self.parent.name == "files":
            raise OSError("locked")
        original_unlink(self, missing_ok=missing_ok)

    original_unlink = Path.unlink
    monkeypatch.setattr(Path, "unlink", failing_unlink)

    assert store.delete(second["version_id"]) is True
    remaining = store.list()["names"][0]["versions"]
    assert [entry["version_id"] for entry in remaining] == [
        first["version_id"],
    ]
    # The original stays behind as an orphan, but the version is gone for good.
    assert (root / "files" / second["stored_file"]).exists()
    reopened = FileHistoryStore(root)
    assert reopened.list() == store.list()
    assert [entry["version_id"] for entry in reopened.list()["names"][0]["versions"]] == [
        first["version_id"]
    ]


def test_delete_restores_memory_when_save_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fixed_clock: list[int]
) -> None:
    root = tmp_path / "history"
    store = FileHistoryStore(root)
    store.add("a.txt", b"one")
    fixed_clock[0] += 1_000
    second = store.add("a.txt", b"two")
    store.set_pinned("a.txt", second["version_id"])
    before = store.list()

    def failing_save() -> None:
        raise OSError("disk full")

    monkeypatch.setattr(store, "_save", failing_save)

    with pytest.raises(OSError):
        store.delete(second["version_id"])

    assert store.list() == before
    assert store.list()["names"][0]["pinned"] == second["version_id"]
    assert (root / "files" / second["stored_file"]).exists()
    monkeypatch.undo()

    reopened = FileHistoryStore(root)
    assert reopened.list() == before
    assert reopened.get("a.txt") == (second, b"two")


def test_delete_rollback_keeps_name_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fixed_clock: list[int]
) -> None:
    root = tmp_path / "history"
    store = FileHistoryStore(root)
    store.add("a.txt", b"a-one")
    fixed_clock[0] += 1_000
    store.add("b.txt", b"b-one")
    fixed_clock[0] += 1_000
    target = store.add("a.txt", b"a-two")
    before = store.list()
    assert [group["name"] for group in before["names"]] == ["a.txt", "b.txt"]
    # The store's own order and versions, read without going through `list()`.
    snapshot_order = list(store._names)
    snapshot_versions = {
        key: [entry["version_id"] for entry in versions] for key, versions in store._names.items()
    }
    assert [group["name_key"] for group in before["names"]] == snapshot_order

    def failing_save() -> None:
        raise OSError("disk full")

    monkeypatch.setattr(store, "_save", failing_save)
    with pytest.raises(OSError):
        store.delete(target["version_id"])

    # Checked before any `list()`, which would re-read the index from disk and hide
    # an in-memory rollback that dropped the removed version from the group.
    assert list(store._names) == snapshot_order
    assert {
        key: [entry["version_id"] for entry in versions] for key, versions in store._names.items()
    } == snapshot_versions
    monkeypatch.undo()

    assert store.list() == before
    assert [group["name"] for group in store.list()["names"]] == ["a.txt", "b.txt"]
    assert [group["name"] for group in FileHistoryStore(root).list()["names"]] == [
        "a.txt",
        "b.txt",
    ]

    # Deleting the only version of a name and restoring it keeps the order too.
    assert store.delete(target["version_id"]) is True
    monkeypatch.setattr(store, "_save", failing_save)
    with pytest.raises(OSError):
        store.delete(store.list()["names"][0]["versions"][0]["version_id"])
    monkeypatch.undo()
    assert [group["name"] for group in store.list()["names"]] == ["a.txt", "b.txt"]


def test_add_removes_original_when_save_fails_before_the_index_replacement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "history"
    store = FileHistoryStore(root)

    def failing_save() -> None:
        raise OSError("disk full")

    monkeypatch.setattr(store, "_save", failing_save)

    with pytest.raises(OSError):
        store.add("a.txt", b"one")

    # Nothing recorded the version, so its original is not kept on disk.
    assert _stored_files(root) == []
    assert store.list()["names"] == []


def test_add_keeps_saved_original_when_save_fails_after_the_index_replacement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "history"
    store = FileHistoryStore(root)
    original_save = FileHistoryStore._save
    saved: list[bool] = []

    def swap_index_then_fail(self: FileHistoryStore) -> None:
        original_save(self)
        saved.append(self._index_saved)
        # The index replacement already happened; report the failure afterwards.
        raise OSError("late failure")

    monkeypatch.setattr(FileHistoryStore, "_save", swap_index_then_fail)

    with pytest.raises(OSError):
        store.add("a.txt", b"one")
    monkeypatch.undo()

    # The save had reached the index replacement before failing.
    assert saved == [True]

    # The index on disk already lists the version, so its original must stay.
    stored = _stored_files(root)
    assert len(stored) == 1
    reopened = FileHistoryStore(root)
    assert len(reopened.list()["names"]) == 1
    info = reopened.list()["names"][0]["versions"][0]
    assert (root / "files" / info["stored_file"]) == stored[0]
    assert reopened.get("a.txt") == (info, b"one")


def test_delete_all_keeps_memory_when_save_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "history"
    store = FileHistoryStore(root)
    store.add("a.txt", b"one")
    store.add("b.txt", b"two")
    before = store.list()

    def failing_save() -> None:
        raise OSError("disk full")

    monkeypatch.setattr(store, "_save", failing_save)

    with pytest.raises(OSError):
        store.delete_all()

    assert store.list() == before
    assert len(_stored_files(root)) == 2

    # An untouched copy of the store shows the index on disk still holds every version.
    assert FileHistoryStore(root).list() == before


def test_delete_all_ignores_original_deletion_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "history"
    store = FileHistoryStore(root)
    info = store.add("a.txt", b"one")

    def failing_unlink(self: Path, missing_ok: bool = False) -> None:
        if self.parent.name == "files":
            raise OSError("locked")
        original_unlink(self, missing_ok=missing_ok)

    original_unlink = Path.unlink
    monkeypatch.setattr(Path, "unlink", failing_unlink)

    store.delete_all()

    # The index is emptied even though the file removal failed.
    assert store.list()["names"] == []
    assert FileHistoryStore(root).list()["names"] == []
    assert _stored_files(root) == [root / "files" / info["stored_file"]]


def test_index_is_valid_json_with_documented_shape(tmp_path: Path) -> None:
    root = tmp_path / "history"
    store = FileHistoryStore(root)
    info = store.add("a.txt", b"one")

    document = json.loads((root / "index.json").read_text(encoding="utf-8"))

    assert document == {
        "version": 1,
        "names": {name_key("a.txt"): [info]},
        "settings": {"policy": "latest", "pinned": {}},
    }


def test_set_pinned_restores_memory_when_pin_save_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fixed_clock: list[int]
) -> None:
    root = tmp_path / "history"
    store = FileHistoryStore(root)
    first = store.add("a.txt", b"one")
    fixed_clock[0] += 1_000
    second = store.add("a.txt", b"two")
    before = store.list()

    def failing_save() -> None:
        raise OSError("disk full")

    monkeypatch.setattr(store, "_save", failing_save)
    with pytest.raises(OSError):
        store.set_pinned("a.txt", second["version_id"])

    assert store.list() == before
    assert store.list()["names"][0]["pinned"] is None
    monkeypatch.undo()

    reopened = FileHistoryStore(root)
    assert reopened.list()["names"][0]["pinned"] is None
    assert reopened.get("a.txt") == (second, b"two")

    # The retry actually persists instead of only changing memory.
    store.set_pinned("a.txt", first["version_id"])
    assert store.list()["names"][0]["pinned"] == first["version_id"]
    retried = FileHistoryStore(root)
    assert retried.list()["names"][0]["pinned"] == first["version_id"]
    assert retried.get("a.txt") == (first, b"one")


def test_set_pinned_restores_memory_when_unpin_save_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fixed_clock: list[int]
) -> None:
    root = tmp_path / "history"
    store = FileHistoryStore(root)
    first = store.add("a.txt", b"one")
    fixed_clock[0] += 1_000
    second = store.add("a.txt", b"two")
    store.set_pinned("a.txt", first["version_id"])
    before = store.list()

    def failing_save() -> None:
        raise OSError("disk full")

    monkeypatch.setattr(store, "_save", failing_save)
    with pytest.raises(OSError):
        store.set_pinned("a.txt", None)

    assert store.list() == before
    assert store.list()["names"][0]["pinned"] == first["version_id"]
    monkeypatch.undo()

    reopened = FileHistoryStore(root)
    assert reopened.list() == before
    assert reopened.get("a.txt") == (first, b"one")

    # A retry after the failure must reach the disk, not silently report success.
    store.set_pinned("a.txt", None)
    assert store.list()["names"][0]["pinned"] is None
    after = FileHistoryStore(root)
    assert after.list()["names"][0]["pinned"] is None
    assert after.get("a.txt") == (second, b"two")


def test_set_policy_restores_memory_when_save_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "history"
    store = FileHistoryStore(root)
    store.add("a.txt", b"one")

    def failing_save() -> None:
        raise OSError("disk full")

    monkeypatch.setattr(store, "_save", failing_save)
    with pytest.raises(OSError):
        store.set_policy("oldest")

    assert store.list()["policy"] == "latest"
    monkeypatch.undo()

    assert FileHistoryStore(root).list()["policy"] == "latest"

    store.set_policy("oldest")
    assert store.list()["policy"] == "oldest"
    assert FileHistoryStore(root).list()["policy"] == "oldest"


def test_nul_stored_file_is_quarantined_and_is_not_read_or_deleted(tmp_path: Path) -> None:
    root = tmp_path / "history"
    store = FileHistoryStore(root)
    store.add("a.txt", b"inside")

    document = json.loads((root / "index.json").read_text(encoding="utf-8"))
    entry = document["names"][name_key("a.txt")][0]
    entry["stored_file"] = "bad\u0000.csv"
    (root / "index.json").write_text(json.dumps(document), encoding="utf-8")
    payload = (root / "index.json").read_bytes()

    reopened = FileHistoryStore(root)

    # The entry is rejected as a format error, so the index is kept aside.
    assert reopened.list()["names"] == []
    assert reopened.get("a.txt") is None
    broken = list(root.glob("index.json.broken-*"))
    assert len(broken) == 1
    assert broken[0].read_bytes() == payload

    # Deleting an unknown version completes without raising.
    assert reopened.delete(entry["version_id"]) is False


def test_nul_stored_file_reaches_neither_get_nor_delete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "history"
    store = FileHistoryStore(root)
    info: dict[str, object] = {
        "version_id": "0" * 32,
        "name": "a.txt",
        "insert_date_ms": 1_700_000_000_000,
        "size": 6,
        "sha256": "0" * 64,
        "stored_file": "0" * 32 + ".txt",
    }
    stored_file = str(info["stored_file"])
    (root / "files" / stored_file).write_bytes(b"inside")

    # The entry is injected into memory on every read so `get` and `delete` see it;
    # the index on disk always holds it and is never rewritten.
    document = {
        "version": 1,
        "names": {name_key("a.txt"): [dict(info, stored_file="bad\u0000.csv")]},
        "settings": {"policy": "latest", "pinned": {}},
    }
    (root / "index.json").write_text(json.dumps(document), encoding="utf-8")
    injected: dict[str, list[Any]] = json.loads(json.dumps(document["names"]))
    # The injected copy is not the store's own state: a successful save would record
    # the NUL entry in the index on disk, so the replacement is kept and checked.
    monkeypatch.setattr(store, "_load", lambda: (injected, "latest", {}))

    def failing_save() -> None:
        raise OSError("disk full")

    monkeypatch.setattr(store, "_save", failing_save)

    assert store.get("a.txt") is None
    # `_load` hands `delete` the very injected object, so a delete that guessed at the
    # entry's stored file would unlink the original behind it.
    with pytest.raises(OSError):
        store.delete("0" * 32)
    # The rolled-back attempt kept the entry, so a retry goes through it again.
    with pytest.raises(OSError):
        store.delete("0" * 32)
    assert store._names == injected
    assert [entry["stored_file"] for entry in store._names[name_key("a.txt")]] == ["bad\u0000.csv"]
    assert (root / "files" / stored_file).read_bytes() == b"inside"
    monkeypatch.undo()

    # The index on disk is rejected as a whole, so its NUL entry is never resolved,
    # listed, or unlinked.
    assert store.delete(str(info["version_id"])) is False
    assert [group["name"] for group in store.list()["names"]] == []
    assert (root / "files" / stored_file).read_bytes() == b"inside"


def test_two_store_objects_share_one_folder(tmp_path: Path, fixed_clock: list[int]) -> None:
    root = tmp_path / "history"
    first_store = FileHistoryStore(root)
    second_store = FileHistoryStore(root)

    first = first_store.add("a.txt", b"one")
    fixed_clock[0] += 1_000
    second = second_store.add("b.txt", b"two")
    fixed_clock[0] += 1_000
    third = second_store.add("a.txt", b"three")

    for store in (first_store, second_store):
        names = {group["name"]: group for group in store.list()["names"]}
        assert set(names) == {"a.txt", "b.txt"}
        assert [entry["version_id"] for entry in names["a.txt"]["versions"]] == [
            third["version_id"],
            first["version_id"],
        ]

    second_store.set_pinned("a.txt", first["version_id"])
    for store in (first_store, second_store):
        names = {group["name"]: group for group in store.list()["names"]}
        assert names["a.txt"]["pinned"] == first["version_id"]
        assert store.get("a.txt") == (first, b"one")

    assert first_store.delete(second["version_id"]) is True
    for store in (first_store, second_store):
        assert [group["name"] for group in store.list()["names"]] == ["a.txt"]
        assert store.get("b.txt") is None

    assert FileHistoryStore(root).list() == first_store.list() == second_store.list()


def test_other_store_policy_change_is_seen_with_the_same_index_size(
    tmp_path: Path, fixed_clock: list[int]
) -> None:
    root = tmp_path / "history"
    first_store = FileHistoryStore(root)
    oldest = first_store.add("a.txt", b"old")
    fixed_clock[0] += 1_000
    newest = first_store.add("a.txt", b"new")
    assert first_store.get("a.txt") == (newest, b"new")
    assert first_store.list()["policy"] == "latest"

    # "latest" and "oldest" are the same length, so only the content of the index
    # changes. The nanosecond mtime is restored too, so a stale cached copy would be
    # indistinguishable from a fresh read by size and mtime alone.
    before = (root / "index.json").stat()
    second_store = FileHistoryStore(root)
    second_store.set_policy("oldest")
    after = (root / "index.json").stat()
    assert before.st_size == after.st_size
    os.utime(root / "index.json", ns=(before.st_atime_ns, before.st_mtime_ns))
    restored = (root / "index.json").stat()
    assert restored.st_size == before.st_size
    assert restored.st_mtime_ns == before.st_mtime_ns

    assert first_store.list()["policy"] == "oldest"
    assert first_store.get("a.txt") == (oldest, b"old")


def test_concurrent_adds_through_two_store_objects_keep_every_entry(tmp_path: Path) -> None:
    root = tmp_path / "history"
    first_store = FileHistoryStore(root)
    second_store = FileHistoryStore(root)
    per_store = 15

    def worker(store: FileHistoryStore, prefix: str) -> None:
        for index in range(per_store):
            store.add(f"{prefix}-{index}.txt", b"data")

    threads = [
        threading.Thread(target=worker, args=(first_store, "first")),
        threading.Thread(target=worker, args=(second_store, "second")),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    expected = per_store * 2
    for store in (first_store, second_store, FileHistoryStore(root)):
        listed = store.list()["names"]
        assert len(listed) == expected
        assert sum(len(group["versions"]) for group in listed) == expected
    assert len(_stored_files(root)) == expected
