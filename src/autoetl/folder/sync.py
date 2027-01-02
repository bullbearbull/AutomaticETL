"""자료 폴더를 살펴 새 파일과 바뀐 파일만 넣는다.

- 파일은 읽기만 한다. 옮기거나, 이름을 바꾸거나, 고치지 않는다.
- 크기와 고친 시각이 잠시 그대로인 파일만 읽는다. 읽을 때는 사본을 떠서 쓴다.
- 파일 하나가 실패해도 다른 파일은 넣고, 그 파일의 앞선 내용은 그대로 둔다.
"""

from __future__ import annotations

import contextlib
import errno
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import time
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath
from typing import Literal

from autoetl.core.errors import InputError
from autoetl.error_reporting import report_current_exception
from autoetl.folder.data_store import DataStore, MaskingKeyChangedError, Staged, stage_file
from autoetl.folder.documents import put_document, remove_documents, text_sheets
from autoetl.folder.labels import (
    added_masking,
    hide_column,
    label_by_rules,
    set_column_name,
    set_date,
    set_masking,
    set_table_name,
    set_type,
)
from autoetl.folder.lock import writer_lock
from autoetl.folder.masking import by_key, stronger, strongest
from autoetl.folder.places import Workspace
from autoetl.folder.questions import (
    QuestionKind,
    joined_name,
    open_questions,
    question_id,
    taken_names,
)
from autoetl.folder.scan import FolderView, SeenFile, scan_folder
from autoetl.folder.state import (
    PLAIN,
    FileEntry,
    FileStatus,
    FolderState,
    JoinedTable,
    TableEntry,
    column_key,
    shown,
)
from autoetl.folder.table_names import FileTableNaming

# 넣는 방법이 바뀌어 모든 파일을 다시 읽어야 하면 하나 올린다.
_METHOD_VERSION = 1
_SETTLE_SECONDS = 2.0
_ANSWER_WAIT_SECONDS = 30.0
_MAX_ATTEMPTS = 3
_COPY_CHUNK = 1024 * 1024
_WORK_PREFIX = "work-"
_BUSY = "다른 창이나 프로그램이 이 폴더를 정리하고 있습니다. 잠시 뒤 다시 해 주세요."
_BUSY_DB = "다른 프로그램이 DB를 쓰고 있어 잠시 뒤 다시 넣습니다."
_CANNOT_WRITE = (
    "DB에 쓸 수 없습니다. DB를 열어 둔 프로그램을 닫거나 DB 파일의 권한을 확인해 주세요."
)
_UNNAMED = "이름을 글자로 읽을 수 없는 파일이나 폴더 {}개는 넣지 않았습니다."
_FULL_DISK = "디스크에 빈자리가 없습니다."
_CANNOT_OPEN = "파일을 열 수 없습니다. 다른 프로그램에서 열려 있거나 권한이 없습니다."
_LOADED = frozenset({"done", "asking"})
_SETTLED = _LOADED | {"failed"}


class StillChangingError(Exception):
    """읽는 사이에 파일이 바뀌었다. 아직 복사하는 중일 수 있다."""


@dataclass
class SyncResult:
    """폴더를 한 번 살핀 결과."""

    busy: bool = False
    folder_missing: bool = False
    notice: str = ""
    changed: list[str] = field(default_factory=list)
    waiting: list[str] = field(default_factory=list)
    # 폴더를 훑는 데만 든 시간. 파일을 읽은 시간은 넣지 않는다.
    scan_seconds: float = 0.0


def _never() -> bool:
    return False


def _unnoticed(_path: str, _number: int, _total: int) -> None:
    """읽는 파일을 알릴 곳이 없을 때."""


def _picked(files: Mapping[str, FileEntry], names: Collection[str]) -> list[FileEntry]:
    """이름으로 고른 파일. 이름이 꼭 같은 파일이 없을 때만 한글을 합친 이름으로도 찾는다.

    맥에서 만든 이름은 사람이 적은 이름과 글자가 달라도 같아 보인다. 둘 다 있으면 꼭 같은
    것만 고른다.
    """
    wanted = set(names)
    alike = {shown(name) for name in wanted - files.keys()}
    return [entry for path, entry in files.items() if path in wanted or shown(path) in alike]


def _copy_settled(source: Path, target: Path, seen: SeenFile) -> str:
    """읽을 사본을 뜨고 내용의 해시를 돌려준다. 그사이 파일이 바뀌면 멈춘다."""
    digest = hashlib.sha256()
    copied = 0
    with source.open("rb") as reader, target.open("xb") as writer:
        while chunk := reader.read(_COPY_CHUNK):
            digest.update(chunk)
            copied += len(chunk)
            writer.write(chunk)
    after = os.stat(source, follow_symlinks=False)
    if (after.st_size, after.st_mtime_ns) != (seen.size, seen.mtime_ns) or copied != seen.size:
        raise StillChangingError
    return digest.hexdigest()


def _suffix(path: str) -> str:
    return PurePosixPath(path).suffix.lower()


def _is_locked(exc: Exception) -> bool:
    """다른 프로그램이 DB를 쓰고 있어서 난 오류인가."""
    said = str(exc)
    return isinstance(exc, sqlite3.OperationalError) and ("locked" in said or "busy" in said)


def follow_answers(state: FolderState, store: DataStore) -> None:
    """표를 이을지의 답대로 DB를 맞춘다. 이미 맞으면 아무것도 하지 않는다.

    답을 먼저 적고 부르므로, DB를 고치기 전이나 고친 뒤에 꺼져도 다시 부르면 끝까지 한다.
    폴더에서 지운 파일은 다시 읽을 수 없어, 다시 읽는 것으로는 답대로 맞출 수 없다.
    """
    answers = state.answers("join")
    for key, joined in state.joins().items():
        tables = [table for table in state.tables() if table.header_key == key]
        if answers.get(key) == "apart":
            members = [table for table in tables if table.joined]
            store.split_tables(members, joined)
            # 대표 키와 열의 형식을 파일마다 다시 정한다.
            state.redo(table.path for table in members)
            state.mark_joined(members, "")
            state.forget_join(key)
        elif loose := [table for table in tables if not table.joined]:
            entries, joined = store.join_tables(loose, joined)
            # 가리는 열이 늘어난 파일은 다시 읽어 처음부터 가린 것과 같게 한다.
            pairs = zip(loose, entries, strict=True)
            state.redo(table.path for table, entry in pairs if table.masking != entry.masking)
            state.save_join(joined)
            state.save_masking(entries)
            state.mark_joined(entries, joined.name)


def _is_made_by_newer(made_with: str) -> bool:
    """더 새 버전이 넣은 파일인가.

    오래 켜 둔 에이전트가 옛 버전을 쓰고 있을 수 있다. 서로 제 방법으로 다시 넣기를 되풀이하지
    않게 옛 버전이 물러선다.
    """
    version = made_with.partition(":")[0]
    return version.isdecimal() and int(version) > _METHOD_VERSION


class _Pass:
    """잠금을 얻은 뒤 폴더를 한 번 살피는 일."""

    def __init__(
        self,
        workspace: Workspace,
        state: FolderState,
        view: FolderView,
        *,
        mask_personal: bool,
        settled: Collection[str],
        stopping: Callable[[], bool],
        reading: Callable[[str, int, int], None],
    ) -> None:
        self._workspace = workspace
        self._state = state
        self._view = view
        self._mask = mask_personal
        self._settled = settled
        self._stopping = stopping
        self._reading = reading
        self._store = DataStore(workspace.data_db)
        # 규칙이 가리는 것에 더해, 이름표로 가리기로 한 열.
        self._added = added_masking(state) if mask_personal else {}
        self.result = SyncResult()

    def _made_with(self, entry: FileEntry) -> str:
        """지금 넣는 방법. 앞서 넣은 방법과 다르면 파일이 그대로여도 다시 넣는다."""
        if entry.kind != "table":
            return str(_METHOD_VERSION)
        how = f"{_METHOD_VERSION}:{'mask' if self._mask else PLAIN}"
        headers = (
            {table.header_key for table in self._state.tables(entry.path)} if self._added else ()
        )
        added = {key: self._added[key] for key in headers if key in self._added}
        if not added:
            return how
        said = json.dumps(added, ensure_ascii=False, sort_keys=True)
        return f"{how}:{hashlib.sha256(said.encode()).hexdigest()[:8]}"

    def run(self) -> SyncResult:
        if self._view.unnamed:
            self.result.notice = _UNNAMED.format(self._view.unnamed)
        self._start_over_if_removed()
        tables_wait = self._key_changed() or not self._finish_answers()
        with_tables = {table.path for table in self._state.tables()}
        known = self._state.files()
        due = [
            (known.get(seen.path), seen)
            for seen in self._view.files.values()
            if not (tables_wait and (seen.kind == "table" or seen.path in with_tables))
            and self._is_due(known.get(seen.path), seen)
        ]
        for number, (entry, seen) in enumerate(due, start=1):
            if self._stopping():
                return self.result
            self._reading(shown(seen.path), number, len(due))
            self._take(entry, seen)
        # 이름을 바꾼 파일은 새 이름을 먼저 읽어야 알아볼 수 있다.
        if not tables_wait and known.keys() >= set(self.result.waiting):
            self._note_gone()
        return self.result

    def _is_due(self, entry: FileEntry | None, seen: SeenFile) -> bool:
        """새 파일이거나 바뀐 파일인지 본다. 아직 바뀌고 있으면 다음으로 미룬다."""
        if entry is not None and not self._needs_reading(entry, seen):
            if entry.gone:
                self._state.save_file(entry.having(gone=False, kept=False))
            return False
        if seen.path not in self._settled:
            self.result.waiting.append(seen.path)
            return False
        return True

    def _key_changed(self) -> bool:
        """가리기 비밀 키가 바뀌었거나 볼 수 없으면 표는 넣지 않고 알리기만 한다."""
        if not self._mask:
            return False
        try:
            self._store.check_masking_key()
        except InputError as exc:
            self.result.notice = str(exc)
            return True
        return False

    def _finish_answers(self) -> bool:
        """답을 받은 뒤 DB를 고치다가 멈춘 일이 있으면 마저 한다. 못 하면 까닭을 알린다."""
        try:
            follow_answers(self._state, self._store)
            self._hide_stored()
        except InputError as exc:
            self.result.notice = str(exc)
            return False
        except sqlite3.Error as exc:
            self.result.notice = _BUSY_DB if _is_locked(exc) else _CANNOT_WRITE
            return False
        return True

    def _hide_stored(self) -> None:
        """이름표로 가리기로 한 열을 이미 넣은 값부터 가린다.

        폴더에 있는 파일은 이어서 다시 읽는다. 지우거나 읽지 못하게 된 파일의 표는 다시 읽어서는
        가릴 수 없다.
        """
        joins = self._state.joins()
        for table in self._state.tables():
            wanted = self._added.get(table.header_key, {})
            if stronger(by_key(table.masking), wanted):
                joined = joins.get(table.header_key) if table.joined else None
                self._state.save_masking([self._store.hide_stored(table, joined, wanted)])

    def _start_over_if_removed(self) -> None:
        """사용자가 DB나 색인을 지웠으면 폴더의 파일로 다시 만든다."""
        if not self._workspace.data_db.exists() and self._state.tables():
            self._state.forget_tables()
        if not self._workspace.documents_db.exists() and any(
            entry.doc_id for entry in self._state.files().values()
        ):
            self._state.forget_documents()

    def _needs_reading(self, entry: FileEntry, seen: SeenFile) -> bool:
        if (entry.size, entry.mtime_ns) != (seen.size, seen.mtime_ns):
            return True
        if entry.status in {"reading", "retry"}:
            return True
        now = self._made_with(entry.having(kind=seen.kind))
        if entry.made_with != now and not _is_made_by_newer(entry.made_with):
            return True
        if entry.status != "duplicate":
            return False
        first = self._state.file(entry.duplicate_of)
        return first is None or first.path not in self._view.files or first.sha256 != entry.sha256

    def _take(self, entry: FileEntry | None, seen: SeenFile) -> None:
        known = entry or FileEntry(path=seen.path, kind=seen.kind)
        base = known.having(
            kind=seen.kind,
            size=seen.size,
            mtime_ns=seen.mtime_ns,
            gone=False,
            kept=False,
        )
        if seen.kind == "unsupported":
            self._try(base, None, lambda: self._pass_over(base, seen.reason))
            return
        # 지우지 못한 사본이 있어도 멈추지 않는다. 다음에 살필 때 지운다.
        with tempfile.TemporaryDirectory(
            prefix=_WORK_PREFIX, dir=self._workspace.store, ignore_cleanup_errors=True
        ) as work:
            snapshot = Path(work) / shown(PurePosixPath(seen.path).name)
            try:
                digest = _copy_settled(self._workspace.folder / seen.path, snapshot, seen)
            except (StillChangingError, FileNotFoundError):
                self.result.waiting.append(seen.path)
                return
            except OSError as exc:
                reason = _FULL_DISK if exc.errno == errno.ENOSPC else _CANNOT_OPEN
                self._state.save_file(base.having(status="retry", reason=reason))
                return
            made_so = base.made_with == self._made_with(base)
            if digest == base.sha256 and made_so and base.status in _SETTLED:
                self._state.save_file(base)
                return
            self._try(base, snapshot, lambda: self._sort_out(base, digest, snapshot))

    def _try(self, entry: FileEntry, snapshot: Path | None, work: Callable[[], None]) -> None:
        """파일 하나의 일을 한다. 실패하면 까닭을 적고 다음 파일로 넘어가게 한다."""
        self._state.save_file(entry.having(status="reading"))
        try:
            work()
        except Exception as exc:
            # 하는 동안 고쳐 적은 것이 있으면 그것을 남긴다.
            self._set_aside(self._state.file(entry.path) or entry, exc, snapshot)

    def _save(self, entry: FileEntry) -> None:
        self._state.save_file(entry.having(made_with=self._made_with(entry), attempts=0))
        self.result.changed.append(entry.path)

    def _pass_over(self, entry: FileEntry, reason: str) -> None:
        """읽을 수 없는 형식이 된 파일. 앞서 넣은 것을 뺀다."""
        self._remove_made(entry)
        blank = entry.having(sha256="", notes=(), forms=(), doc_id="")
        self._save(blank.having(status="unsupported", reason=reason))

    def _sort_out(self, entry: FileEntry, digest: str, snapshot: Path) -> None:
        """다른 파일의 사본인지, 옮긴 파일인지 보고, 둘 다 아니면 읽는다."""
        twin = self._twin(entry.path, digest)
        if twin is not None and twin.path in self._view.files:
            entry = entry.having(sha256=digest)
            self._state.save_file(entry.having(status="reading"))
            self._remove_made(entry)
            blank = entry.having(notes=(), forms=(), doc_id="")
            self._save(blank.having(status="duplicate", reason="", duplicate_of=twin.path))
            return
        attempts = entry.attempts + 1 if digest == entry.sha256 else 1
        if twin is not None and not (entry.doc_id or self._state.tables(entry.path)):
            # 이름을 바꾸거나 옮긴 파일이다. 표 이름을 그대로 쓴다.
            self._state.move_file(twin.path, entry.path)
            entry = entry.having(doc_id=twin.doc_id)
        self._read(entry.having(sha256=digest, duplicate_of="", attempts=attempts), snapshot)

    def _twin(self, path: str, digest: str) -> FileEntry | None:
        """형식과 내용이 같은 다른 파일. 폴더에 있는 것을 먼저 고른다."""
        alike = [
            other
            for other in self._state.same_content(digest)
            if other.path != path
            and other.status != "duplicate"
            and _suffix(other.path) == _suffix(path)
        ]
        # 넣지 못한 파일에는 이 내용이 아니라 그 앞의 내용이 들어 있을 수 있다.
        here = [
            other for other in alike if other.path in self._view.files and other.status in _LOADED
        ]
        gone = [
            other
            for other in alike
            if other.path not in self._view.files and not self._view.may_hold(other.path)
        ]
        return next(iter([*here, *gone]), None)

    def _read(self, entry: FileEntry, snapshot: Path) -> None:
        # 읽다가 프로그램까지 멈추게 하는 파일이 켤 때마다 다시 멈추게 하지 않도록 센다.
        self._state.save_file(entry.having(status="reading"))
        if entry.attempts > _MAX_ATTEMPTS:
            reason = "읽는 동안 프로그램이 여러 번 멈췄습니다. 파일을 고쳐 다시 넣어 주세요."
            self._save(entry.having(status="failed", reason=reason))
            return
        read = self._read_tables if entry.kind == "table" else self._read_document
        done = read(entry, snapshot)
        status: FileStatus = "asking" if self._must_ask(done) else "done"
        self._save(done.having(status=status, reason=""))

    def _set_aside(self, entry: FileEntry, exc: Exception, snapshot: Path | None) -> None:
        """읽지 못한 까닭을 적는다. 곧 풀릴 까닭이면 다음에 다시 읽게 한다."""
        later = ""
        if isinstance(exc, MaskingKeyChangedError):
            later = self.result.notice = str(exc)
        elif _is_locked(exc):
            later = _BUSY_DB
        if later:
            self._state.save_file(entry.having(status="retry", reason=later, attempts=0))
            return
        if isinstance(exc, InputError):
            # 읽으려고 뜬 사본의 자리가 아니라 폴더에 있는 이름을 보여 준다.
            reason = str(exc)
            if snapshot is not None:
                reason = reason.replace(str(snapshot), snapshot.name)
        elif isinstance(exc, UnicodeDecodeError):
            reason = "글자 인코딩을 알 수 없습니다. UTF-8로 저장해 넣어 주세요."
        else:
            # 파일의 내용이 새지 않게 오류의 종류만 알린다.
            report_current_exception("folder.read")
            reason = f"읽는 중에 문제가 생겼습니다({type(exc).__name__})."
        self._save(entry.having(status="failed", reason=reason))

    def _read_document(self, entry: FileEntry, snapshot: Path) -> FileEntry:
        original = self._workspace.folder / entry.path
        doc_id, notes = put_document(
            self._workspace.documents_db, original, snapshot, old_doc_id=entry.doc_id
        )
        return entry.having(doc_id=doc_id, notes=tuple(notes))

    def _must_ask(self, entry: FileEntry) -> bool:
        return bool(entry.forms) and entry.path not in self._state.answers("form")

    # 표

    def _read_tables(self, entry: FileEntry, snapshot: Path) -> FileEntry:
        choice = self._state.answers("form").get(entry.path, "")
        old = self._state.tables(entry.path)
        staged, forms = self._stage(entry.path, snapshot, old, take_forms=choice == "table")
        doc_id = ""
        if choice == "document":
            doc_id = self._read_document(entry, snapshot).doc_id
            # 표를 빼다가 멈춰도 색인에 넣은 문서를 잊지 않는다.
            self._state.save_file(entry.having(doc_id=doc_id, status="reading"))
        if staged is not None or choice:
            self._replace_tables(entry.path, staged, old)
        if choice != "document":
            remove_documents(self._workspace.documents_db, [entry.doc_id])
        return entry.having(forms=tuple(forms), doc_id=doc_id, notes=())

    def _stage(
        self, path: str, snapshot: Path, old: Collection[TableEntry], *, take_forms: bool
    ) -> tuple[Staged | None, list[str]]:
        """임시 DB에 저장한다. 이은 표나 이름표에서 가리는 열은 이 파일에서도 가린다."""
        known = {table.part: table.name for table in old}
        taken = taken_names(self._state) - set(known.values())
        naming = FileTableNaming(path, known=known, taken=taken, take_forms=take_forms)
        first = snapshot.parent / "first.sqlite"
        try:
            staged = stage_file(snapshot, first, path, naming, mask_personal=self._mask)
        except InputError:
            is_workbook = snapshot.suffix.lower() == ".xlsx"
            forms = naming.forms or (text_sheets(snapshot) if is_workbook else [])
            if not forms or take_forms:
                raise
            return None, forms
        forms = naming.forms
        if forced := self._columns_to_mask(staged):
            known = {part: name for name, part in naming.parts.items()}
            naming = FileTableNaming(path, known=known, taken=taken, take_forms=take_forms)
            second = snapshot.parent / "second.sqlite"
            staged = stage_file(
                snapshot, second, path, naming, mask_personal=self._mask, forced=forced
            )
        return staged, forms

    def _columns_to_mask(self, staged: Staged) -> dict[str, dict[str, str]]:
        joins = self._state.joins()
        forced: dict[str, dict[str, str]] = {}
        for table in staged.tables:
            if not self._mask:
                continue
            joined = joins.get(table.header_key)
            masking = strongest(
                [joined.masking if joined else {}, self._added.get(table.header_key, {})]
            )
            wanted = {name: masking.get(column_key(name), "") for name in table.columns}
            if more := stronger(table.masking, wanted):
                forced[table.name] = more
        return forced

    def _replace_tables(
        self, path: str, staged: Staged | None, old: Collection[TableEntry]
    ) -> None:
        members = [table for table in self._state.tables() if table.joined and table.path != path]
        stored = self._store.replace_file(
            staged,
            old=list(old),
            joins=self._joins_with(staged.tables if staged else (), members),
            members=members,
        )
        self._state.save_tables(path, stored.tables)
        for joined in stored.joins.values():
            self._state.save_join(joined)
        # 이미 넣은 값은 가렸다. 폴더에 있는 파일은 다시 읽어 처음부터 가린 것과 같게 한다.
        self._state.save_masking(stored.hidden)
        self._state.redo({table.path for table in stored.hidden})

    def _joins_with(
        self, added: Iterable[TableEntry], members: Iterable[TableEntry]
    ) -> dict[str, JoinedTable]:
        """이 표들까지 이었을 때 이은 표마다 가릴 열. 한 파일에서라도 가린 열은 모두 가린다."""
        joins = self._state.joins()
        if not self._mask:
            return {key: joined.having(masking={}) for key, joined in joins.items()}
        for table in [*members, *added]:
            if joined := joins.get(table.header_key):
                masking = strongest([joined.masking, by_key(table.masking)])
                joins[table.header_key] = joined.having(masking=masking)
        return joins

    def _remove_made(self, entry: FileEntry) -> None:
        """이 파일에서 만든 표와 색인을 뺀다."""
        if old := self._state.tables(entry.path):
            self._replace_tables(entry.path, None, old)
        remove_documents(self._workspace.documents_db, [entry.doc_id])

    # 없어진 파일

    def _note_gone(self) -> None:
        with_tables = {table.path for table in self._state.tables()}
        for entry in self._state.files().values():
            if entry.path in self._view.files or self._view.may_hold(entry.path) or entry.gone:
                continue
            if entry.doc_id or entry.path in with_tables:
                self._state.save_file(entry.having(gone=True))
            else:
                self._state.forget_file(entry.path)
            self.result.changed.append(entry.path)


class FolderSync:
    """자료 폴더 하나를 살피고, 사용자의 답대로 정리한다."""

    def __init__(
        self,
        workspace: Workspace,
        *,
        mask_personal: bool = True,
        settle_seconds: float = _SETTLE_SECONDS,
    ) -> None:
        self.workspace = workspace
        self._mask = mask_personal
        self._settle_seconds = settle_seconds
        self._first_seen: dict[str, tuple[int, int, float]] = {}

    @property
    def masks_personal(self) -> bool:
        """개인정보로 보이는 열을 가려 넣는가."""
        return self._mask

    def _settled(self, view: FolderView) -> set[str]:
        """크기와 고친 시각이 잠시 그대로인 파일."""
        now = time.monotonic()
        noted: dict[str, tuple[int, int, float]] = {}
        for seen in view.files.values():
            before = self._first_seen.get(seen.path)
            if before is None or before[:2] != (seen.size, seen.mtime_ns):
                before = (seen.size, seen.mtime_ns, now)
            noted[seen.path] = before
        self._first_seen = noted
        return {path for path, found in noted.items() if now - found[2] >= self._settle_seconds}

    def _clean_leftovers(self) -> None:
        """앞서 갑자기 꺼지면서 남은 사본을 지운다."""
        for left in self.workspace.store.glob(f"{_WORK_PREFIX}*"):
            shutil.rmtree(left, ignore_errors=True)

    def run_once(
        self,
        stopping: Callable[[], bool] = _never,
        reading: Callable[[str, int, int], None] = _unnoticed,
    ) -> SyncResult:
        """폴더를 한 번 살핀다. 다른 프로그램이 정리하고 있으면 아무것도 하지 않는다.

        ``stopping``이 참이면 읽던 파일까지만 하고 멈춘다. ``reading``에는 파일을 읽기 전마다
        경로와 이번에 읽을 파일 가운데 몇 번째인지를 알린다.
        """
        with writer_lock(self.workspace.lock_file) as locked:
            if not locked:
                return SyncResult(busy=True)
            self._clean_leftovers()
            began = time.monotonic()
            try:
                view = scan_folder(self.workspace.folder)
            except OSError:
                return SyncResult(folder_missing=True)
            took = time.monotonic() - began
            with FolderState(self.workspace.state_db) as state:
                result = _Pass(
                    self.workspace,
                    state,
                    view,
                    mask_personal=self._mask,
                    settled=self._settled(view),
                    stopping=stopping,
                    reading=reading,
                ).run()
                self._label(state)
            result.scan_seconds = took
            return result

    def _label(self, state: FolderState) -> None:
        """규칙으로 문서의 종류와 날짜를 정한다. 색인을 읽을 수 없으면 다음에 한다."""
        with contextlib.suppress(sqlite3.Error):
            label_by_rules(state, self.workspace.documents_db)

    def run_until_settled(self, *, max_rounds: int = 6) -> SyncResult:
        """넣을 파일이 남지 않을 때까지 살핀다. 계속 바뀌는 파일은 남기고 끝낸다."""
        total = SyncResult()
        for _ in range(max_rounds):
            found = self.run_once()
            changed = [*total.changed, *found.changed]
            total = replace(found, changed=list(dict.fromkeys(changed)))
            if found.busy or found.folder_missing or not (found.waiting or found.changed):
                break
            if found.waiting:
                time.sleep(self._settle_seconds)
        return total

    @contextlib.contextmanager
    def _changing(self) -> Iterator[FolderState]:
        """사용자가 시킨 일을 하는 동안 폴더를 잠그고 기록을 연다."""
        with (
            writer_lock(self.workspace.lock_file, wait_seconds=_ANSWER_WAIT_SECONDS) as locked,
            FolderState(self.workspace.state_db) as state,
        ):
            if not locked:
                raise InputError(_BUSY)
            yield state

    def answer(
        self, asked: str, choice: str, *, name: str = "", items: Collection[str] = ()
    ) -> None:
        """물은 것에 답한다. 이미 답한 `join`도 다시 고를 수 있다."""
        with self._changing() as state:
            try:
                self._settle(state, asked, choice, name, items)
            except sqlite3.Error as exc:
                raise InputError(_CANNOT_WRITE) from exc

    def answer_labels(self, answers: Mapping[str, str]) -> int:
        """문서의 종류와 날짜를 묻는 것 여럿에 한 번에 답하고, 몇 개에 답했는지 돌려준다.

        그사이 이미 답한 것은 건너뛴다.
        """
        with self._changing() as state:
            asked = [
                one
                for one in open_questions(state)
                if one.id in answers and one.kind in {"type", "date"}
            ]
            for question in asked:
                self._answer_label(state, question.kind, question.subject, answers[question.id])
        return len(asked)

    def accept(self) -> int:
        """AI가 권한 문서의 종류와 날짜를 모두 그대로 쓴다. 몇 개인지 돌려준다."""
        with FolderState(self.workspace.state_db) as state:
            offered = {
                one.id: one.suggested for one in open_questions(state) if one.suggested_by == "ai"
            }
        return self.answer_labels(offered)

    def correct_document(self, path: str, *, kind: str = "", date: str = "") -> None:
        """문서의 종류나 날짜를 사용자가 정한 것으로 바꾼다. 준 것만 바꾼다."""
        with self._changing() as state:
            picked = _picked(state.files(), [path])
            if not picked:
                raise InputError(f"그런 파일이 없습니다: {path}")
            for entry in picked:
                if kind:
                    set_type(state, entry.path, kind)
                if date:
                    set_date(state, entry.path, date)

    def correct_table(
        self, table: str, *, column: str = "", name: str = "", hide: bool | None = None
    ) -> None:
        """표나 열의 이름표를 바꾸거나, 규칙이 가리지 않은 열을 가릴지 정한다."""
        if hide and not self._mask:
            raise InputError(
                "개인정보를 가리지 않고 넣는 폴더입니다. 먼저 `autoetl folder set --mask-pii`로 "
                "가리기를 켜 주세요."
            )
        with self._changing() as state:
            if name and column:
                set_column_name(state, table, column, name)
            elif name:
                set_table_name(state, table, name)
            if hide is not None:
                hide_column(state, table, column, hide=hide)

    def _settle(
        self, state: FolderState, asked: str, choice: str, name: str, items: Collection[str]
    ) -> None:
        if asked == "gone":
            self._answer_gone(state, choice, items)
        elif (key := self._subject(state, asked, "join")) is not None:
            self._answer_join(state, key, choice, name)
        elif (path := self._subject(state, asked, "form")) is not None:
            self._answer_form(state, path, choice)
        else:
            for question in open_questions(state):
                if question.id == asked:
                    self._answer_label(state, question.kind, question.subject, choice)
                    return
            raise InputError(f"그런 물음이 없습니다: {asked}")

    @staticmethod
    def _subject(state: FolderState, asked: str, kind: Literal["join", "form"]) -> str | None:
        """이미 답한 것도 다시 고를 수 있게 함께 찾는다."""
        subjects = {q.id: q.subject for q in open_questions(state) if q.kind == kind}
        subjects.update({question_id(kind, key): key for key in state.answers(kind)})
        return subjects.get(asked)

    @staticmethod
    def _answer_label(state: FolderState, kind: QuestionKind, subject: str, choice: str) -> None:
        if kind == "type":
            set_type(state, subject, choice)
        elif kind == "date":
            set_date(state, subject, choice)
        elif choice not in {"hide", "show"}:
            raise InputError("hide(가리기)나 show(그대로 두기)로 답해 주세요.")
        else:
            header, _, column = subject.partition("/")
            set_masking(state, header, column, hide=choice == "hide")

    def _answer_join(self, state: FolderState, key: str, choice: str, name: str) -> None:
        if choice not in {"together", "apart"}:
            raise InputError("together(한 표로 잇기)나 apart(따로 두기)로 답해 주세요.")
        store = DataStore(self.workspace.data_db)
        # 앞서 답한 일이 멈춰 있으면 그것부터 마친다. 기록과 DB가 어긋난 채로 고치면 행을 잃는다.
        follow_answers(state, store)
        tables = [table for table in state.tables() if table.header_key == key]
        joined = state.joins().get(key)
        if choice == "together" and joined is not None and name not in {"", joined.name}:
            raise InputError(
                "이미 이은 표입니다. 이름을 바꾸려면 따로 두기(apart)를 고른 뒤 다시 이어 주세요."
            )
        if choice == "together" and joined is None:
            if not tables:
                raise InputError("이을 표가 없습니다.")
            if self._mask:
                store.check_masking_key()
            masking = strongest(by_key(table.masking) for table in tables) if self._mask else {}
            called = joined_name(tables, taken_names(state), name)
            joined = JoinedTable(key, called, source_column="", masking=masking)
        state.answer_join(key, choice, joined)
        follow_answers(state, store)

    @staticmethod
    def _answer_form(state: FolderState, path: str, choice: str) -> None:
        if choice not in {"table", "document", "leave"}:
            raise InputError(
                "table(표로 넣기), document(문서로 검색하기), leave(넣지 않기)로 답해 주세요."
            )
        state.save_answer("form", path, choice)
        state.redo([path])

    def _answer_gone(self, state: FolderState, choice: str, items: Collection[str]) -> None:
        if choice not in {"remove", "keep"}:
            raise InputError("remove(빼기)나 keep(그대로 두기)으로 답해 주세요.")
        store = DataStore(self.workspace.data_db)
        follow_answers(state, store)
        files = state.files()
        # 고르지 않으면 묻고 있는 것 모두다. 앞서 그대로 두기로 한 것은 골라야만 뺀다.
        picked = _picked(files, items) if items else [e for e in files.values() if not e.kept]
        for entry in picked:
            if not entry.gone:
                continue
            if choice == "keep":
                state.save_file(entry.having(kept=True))
                continue
            if tables := state.tables(entry.path):
                store.replace_file(None, old=tables, joins={})
            remove_documents(self.workspace.documents_db, [entry.doc_id])
            state.forget_file(entry.path)

    def retry(self, paths: Collection[str] = ()) -> int:
        """넣지 못한 파일을 다음에 다시 읽게 한다. 고르지 않으면 모두다."""
        with self._changing() as state:
            files = state.files()
            picked = _picked(files, paths) if paths else files.values()
            again = [entry.path for entry in picked if entry.status == "failed"]
            state.redo(again)
        return len(again)

    def rebuild(self) -> None:
        """DB와 색인을 지우고 처음부터 다시 만들게 한다. 원본과 사용자의 답은 그대로 둔다."""
        with self._changing() as state:
            state.start_over()
            try:
                for made in (self.workspace.data_db, self.workspace.documents_db):
                    for suffix in ("", "-wal", "-shm", "-journal"):
                        made.with_name(made.name + suffix).unlink(missing_ok=True)
            except OSError as exc:
                raise InputError(
                    "DB를 지우지 못했습니다. DB를 열어 둔 프로그램을 닫고 다시 해 주세요."
                ) from exc


__all__ = ["FolderSync", "SyncResult"]
