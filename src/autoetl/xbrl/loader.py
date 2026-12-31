"""공시 ZIP을 열어 DB에 저장한다.

공시 하나를 넣을 때마다 저장을 확정하므로, 도중에 끊겨도 다시 실행하면 나머지만 넣는다.
이미 넣은 공시는 접수번호로 알아보고 ZIP을 열지 않는다.
"""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import NamedTuple

import duckdb

from autoetl.contracts import (
    DatasetKind,
    FilingLoadOutcome,
    FilingLoadResult,
    FilingLoadStatus,
    IncrementMode,
    MaskingPolicy,
    OrphanPolicy,
    Purpose,
    SchemaOverrideSpec,
    SensitiveType,
    SensitivityLevel,
    TableLoadOutcome,
    TableSourceKind,
)
from autoetl.core.db_loader import (
    DEFAULT_MANAGEMENT_TABLES,
    _create_management_tables,
    _DbAdapter,
    _insert_column_records,
    _insert_dataset_record,
    _insert_management_batch_record,
    _is_memory_target,
    _next_monotonic_dataset_timestamp,
    _normalize_engine,
    _translate_sqlite_corruption,
    _update_batch_record,
    db_address_for_display,
)
from autoetl.core.errors import InputError
from autoetl.error_reporting import report_current_exception
from autoetl.xbrl.archive import unnamed_message
from autoetl.xbrl.filing import open_filing
from autoetl.xbrl.models import FilingCounts, FilingError, FilingKey, OpenedFiling
from autoetl.xbrl.sources import FilingFile
from autoetl.xbrl.tables import (
    COLUMN_TYPES,
    FACTS_TABLE,
    FILINGS_TABLE,
    KEY_COLUMNS,
    TABLES,
    AuditStamp,
    FilingTables,
    SavedFiling,
    schema_fingerprint,
)

#: 배치의 `selected_candidate_id`. 표 구조를 견주어 고른 것이 아니라 정해져 있다는 뜻이다.
FIXED_TABLES_ID = "XBRL_FILINGS"

_DATASET_KINDS = {
    FILINGS_TABLE: DatasetKind.MASTER_REFERENCE,
    FACTS_TABLE: DatasetKind.TRANSACTION_EVENT,
}
#: 경고에 하나씩 적는 파일의 수. 나머지는 몇 건인지만 적는다.
_LISTED_FILES = 10


class LoadOptions(NamedTuple):
    """공시를 저장할 때 고르는 것."""

    purpose: Purpose = Purpose.OLTP
    overrides: SchemaOverrideSpec = SchemaOverrideSpec()
    #: 글 속의 이메일과 전화번호를 가린다.
    mask_contacts: bool = False
    #: 이미 저장한 공시도 다시 넣는다.
    force: bool = False
    notes: str = ""


@_translate_sqlite_corruption
def load_filings(
    db_path: str | Path,
    files: Sequence[FilingFile],
    *,
    engine: str = "sqlite",
    options: LoadOptions | None = None,
) -> FilingLoadResult | None:
    """공시 ZIP을 표 둘(`xbrl_filings`, `xbrl_facts`)에 저장한다.

    열지 못한 공시가 있어도 나머지는 저장하고, 무엇이 왜 안 열렸는지 결과에 담는다.

    Returns:
        저장한 결과. 공시로 볼 수 있는 파일이 하나도 없으면 DB를 건드리지 않고 None.

    Raises:
        InputError: 이 DB에 이름만 같은 다른 표가 있거나, 공시 표의 열을 바꾸려 하거나,
            앞서 연락처를 가려 저장한 DB에 가리지 않고 저장하려 할 때.
    """
    started = time.perf_counter()
    engine = _normalize_engine(engine)
    options = options or LoadOptions()
    _refuse_column_choices(options.overrides)
    known = _known_filings(db_path, engine)
    filings = [file for file in files if file.key in known or file.is_filing()]
    if not filings:
        return None
    adapter = _DbAdapter(db_path, engine)
    try:
        run = _Run(adapter, options, known)
        for file in filings:
            if not run.load(file):
                break
        return run.finish(db_address_for_display(db_path), started)
    except BaseException:
        adapter.rollback()
        raise
    finally:
        adapter.close()


def _refuse_column_choices(overrides: SchemaOverrideSpec) -> None:
    """가리라고 한 열을 말없이 그대로 저장하지 않게 한다."""
    chosen = sorted({column.table for column in overrides.columns} & set(TABLES))
    if chosen:
        raise InputError(
            f"공시 표({', '.join(chosen)})의 열은 정해져 있어 설정 파일로 바꿀 수 없습니다. "
            "글 속의 이메일과 전화번호를 가리려면 --mask-pii를 붙여 주세요."
        )


def _known_filings(db_path: str | Path, engine: str) -> set[FilingKey]:
    """이미 저장한 공시. DB 파일이 아직 없으면 만들지 않는다."""
    if engine != "postgres" and (_is_memory_target(db_path) or not Path(db_path).exists()):
        return set()
    try:
        adapter = _DbAdapter(db_path, engine, read_only=True)
    except (sqlite3.Error, duckdb.Error):
        # 읽기 전용으로 열 수 없는 파일은 저장할 때와 같은 연결로 조회만 한다.
        adapter = _DbAdapter(db_path, engine)
    try:
        return FilingTables(adapter).known()
    finally:
        adapter.close()


@dataclass(slots=True)
class _Notices:
    """저장하면서 알게 된 것. 종류마다 (파일 이름, 몇 개)를 모은다."""

    conflicting: list[tuple[str, int]] = field(default_factory=list)
    number_as_text: list[tuple[str, int]] = field(default_factory=list)
    unreadable: list[tuple[str, int]] = field(default_factory=list)

    def add(self, name: str, counts: FilingCounts, saved: SavedFiling) -> None:
        for found, amount in (
            (self.conflicting, counts.conflicting),
            (self.number_as_text, counts.number_as_text + saved.numbers_as_text),
            (self.unreadable, counts.unreadable),
        ):
            if amount:
                found.append((name, amount))

    def texts(self) -> list[str]:
        messages = (
            (self.conflicting, "한 공시 안에 서로 다른 값이 적힌 칸이 있어 모두 저장했습니다"),
            (self.number_as_text, "숫자 칸에 담을 수 없는 숫자를 글자 칸(value_text)에 넣었습니다"),
            (self.unreadable, "값 안에 다른 항목이 들어 있어 읽지 못한 값이 있습니다"),
        )
        return [
            f"{message}: {_listed(f'{name} {amount:,}개' for name, amount in found)}"
            for found, message in messages
            if found
        ]


class _Run:
    """`load_filings` 한 번. 공시마다 트랜잭션 하나로 저장한다."""

    def __init__(self, adapter: _DbAdapter, options: LoadOptions, known: set[FilingKey]) -> None:
        self._adapter = adapter
        self._options = options
        self._known = set() if options.force else set(known)
        self._tables = FilingTables(adapter)
        self._record = _BatchRecord(adapter, options)
        self._outcomes: list[FilingLoadOutcome] = []
        self._notices = _Notices()
        self._prepared = False
        self._keep_all_or_none = options.overrides.orphan_policy is OrphanPolicy.REJECT_ALL
        self._rejected: str | None = None

    def load(self, file: FilingFile) -> bool:
        """공시 하나를 저장한다. 더 저장하지 않아야 하면 False."""
        if file.key in self._known:
            self._add_outcome(file, FilingLoadStatus.SKIPPED)
            return True
        opened = _open(file)
        if isinstance(opened, str):
            self._add_outcome(file, FilingLoadStatus.FAILED, error=opened)
            if self._keep_all_or_none:
                self._rejected = opened
            return not self._keep_all_or_none
        self._save(file, opened)
        return True

    def finish(self, target: str, started: float) -> FilingLoadResult:
        if self._rejected is not None:
            self._undo_all()
        status = self._status()
        warnings = [*self._notices.texts(), *self._failure_texts()]
        self._adapter.begin()
        self._record.finish(status, self._options.notes or self._rejected or "; ".join(warnings))
        self._adapter.commit()
        facts, filings = self._record.rows[FACTS_TABLE], self._record.rows[FILINGS_TABLE]
        return FilingLoadResult(
            batch_id=self._record.batch_id,
            loaded_at=self._record.loaded_at,
            db_engine=self._adapter.engine,
            db_target=target,
            status=status,
            purpose=self._options.purpose,
            selected_candidate_id=FIXED_TABLES_ID,
            management_tables_created=(
                list(DEFAULT_MANAGEMENT_TABLES) if self._record.enabled else []
            ),
            tables=self._record.outcomes(),
            total_rows_read=facts + filings,
            total_rows_loaded=facts + filings,
            total_rows_quarantined=0,
            elapsed_seconds=round(time.perf_counter() - started, 4),
            warnings=warnings,
            filings=self._outcomes,
        )

    def _save(self, file: FilingFile, opened: OpenedFiling) -> None:
        key = FilingKey(opened.info.source, opened.info.filing_id)
        self._adapter.begin()
        self._tables.lock()
        if not self._prepared:
            self._tables.prepare(audit=self._options.overrides.include_audit_columns)
            self._prepared = True
        if not self._options.force and self._tables.has(key):
            # 여는 동안 다른 곳에서 같은 공시를 먼저 저장했다.
            self._commit()
            self._add_outcome(file, FilingLoadStatus.SKIPPED)
            return
        if not self._options.mask_contacts and self._tables.hides_contacts():
            raise InputError(
                "이 DB에는 공시의 글 속 이메일과 전화번호를 가려 저장했습니다. 이번에도 "
                "--mask-pii를 붙여 주세요. 가리지 않고 저장하려면 다른 DB에 저장해 주세요."
            )
        saved = self._tables.save(
            opened, self._record.stamp, mask_contacts=self._options.mask_contacts
        )
        self._record.add(saved)
        self._commit()
        self._known.add(key)
        self._notices.add(file.path.name, opened.counts, saved)
        self._add_outcome(file, FilingLoadStatus.LOADED, facts=saved.facts)

    def _commit(self) -> None:
        """공시마다 저장을 확정한다. 모두 넣거나 하나도 넣지 않기로 했으면 끝까지 미룬다."""
        if not self._keep_all_or_none:
            self._adapter.commit()

    def _undo_all(self) -> None:
        self._adapter.rollback()
        self._record.reset()
        self._notices = _Notices()
        self._outcomes = [
            outcome for outcome in self._outcomes if outcome.status is not FilingLoadStatus.LOADED
        ]

    def _add_outcome(
        self,
        file: FilingFile,
        status: FilingLoadStatus,
        *,
        facts: int = 0,
        error: str | None = None,
    ) -> None:
        self._outcomes.append(
            FilingLoadOutcome(
                source=file.key.source if file.key is not None else None,
                filing_id=file.key.filing_id if file.key is not None else None,
                source_name=file.path.name,
                status=status,
                facts_loaded=facts,
                error_detail=error,
            )
        )

    def _status(self) -> str:
        found = {outcome.status for outcome in self._outcomes}
        if self._rejected is not None or found == {FilingLoadStatus.FAILED}:
            return "failed"
        if FilingLoadStatus.FAILED in found:
            return "partial"
        return "succeeded" if FilingLoadStatus.LOADED in found else "skipped_duplicate"

    def _failure_texts(self) -> list[str]:
        if self._rejected is not None:
            return [f"적재 중단(reject_all): {self._rejected}"]
        errors = [outcome.error_detail for outcome in self._outcomes if outcome.error_detail]
        rest = len(errors) - _LISTED_FILES
        if rest > 0:
            return [*errors[:_LISTED_FILES], f"이 밖에도 공시 {rest:,}건을 열지 못했습니다."]
        return errors


class _BatchRecord:
    """이번 저장을 관리 표에 적는다. 관리 표를 만들지 않기로 했으면 세기만 한다."""

    def __init__(self, adapter: _DbAdapter, options: LoadOptions) -> None:
        now = datetime.now(timezone.utc)
        compact = now.strftime("%Y%m%dT%H%M%SZ")
        self.enabled = options.overrides.include_management_tables
        self.batch_id = f"batch_{compact}_{uuid.uuid4().hex[:8]}"
        self.loaded_at = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        self.rows = dict.fromkeys(TABLES, 0)
        self._adapter = adapter
        self._options = options
        self._dataset_ids = {
            table: f"ds_{table}_{compact}_{uuid.uuid4().hex[:6]}" for table in TABLES
        }
        self._replaced = 0
        self._started = False

    @property
    def stamp(self) -> AuditStamp:
        return AuditStamp(self.batch_id, self._dataset_ids, self.loaded_at)

    def add(self, saved: SavedFiling) -> None:
        """공시 하나를 저장한 것을 적는다. 저장한 것과 같은 트랜잭션에서 부른다."""
        self.rows[FILINGS_TABLE] += 1
        self.rows[FACTS_TABLE] += saved.facts
        self._replaced += saved.replaced
        if not self.enabled:
            return
        if not self._started:
            # 도중에 끊기면 이 상태로 남는다. 그때까지 넣은 공시는 들어 있다.
            self._start("partial")
            for order, table in enumerate(TABLES):
                self._insert_dataset(order, table)
        self._update_datasets()
        self._update("partial", self._options.notes)

    def finish(self, status: str, notes: str) -> None:
        if not self.enabled:
            return
        if not self._started:
            self._start(status)
        self._update(status, notes)

    def reset(self) -> None:
        """저장을 모두 취소한 뒤에 처음으로 되돌린다."""
        self.rows = dict.fromkeys(TABLES, 0)
        self._replaced = 0
        self._started = False

    def outcomes(self) -> list[TableLoadOutcome]:
        if not self.rows[FILINGS_TABLE]:
            return []
        masked = ["value_text"] if self._options.mask_contacts else []
        return [
            TableLoadOutcome(
                dataset_id=self._dataset_ids[table],
                target_table=table,
                dataset_kind=_DATASET_KINDS[table],
                source_name=self._source_name(),
                schema_fingerprint=schema_fingerprint(table),
                increment_mode=self._increment_mode(),
                rows_read=count,
                rows_loaded=count,
                rows_quarantined=0,
                masked_columns=masked if table == FACTS_TABLE else [],
            )
            for table, count in self.rows.items()
        ]

    def _source_name(self) -> str:
        return f"공시 {self.rows[FILINGS_TABLE]:,}건"

    def _increment_mode(self) -> IncrementMode:
        return IncrementMode.UPSERT if self._replaced else IncrementMode.APPEND

    def _start(self, status: str) -> None:
        _create_management_tables(self._adapter)
        _insert_management_batch_record(
            self._adapter,
            batch_id=self.batch_id,
            loaded_at=self.loaded_at,
            purpose=self._options.purpose,
            selected_candidate_id=FIXED_TABLES_ID,
            status=status,
            table_count=len(TABLES),
            total_rows_read=0,
            total_rows_loaded=0,
            total_rows_quarantined=0,
            overrides_json=self._options.overrides.model_dump_json(),
            notes=self._options.notes,
        )
        self._started = True

    def _update(self, status: str, notes: str) -> None:
        total = sum(self.rows.values())
        _update_batch_record(
            self._adapter,
            self.batch_id,
            status=status,
            total_rows_read=total,
            total_rows_loaded=total,
            total_rows_quarantined=0,
            notes=notes,
        )

    def _insert_dataset(self, order: int, table: str) -> None:
        dataset_id = self._dataset_ids[table]
        keys = KEY_COLUMNS if table == FILINGS_TABLE else ()
        _insert_dataset_record(
            self._adapter,
            (
                dataset_id,
                self.batch_id,
                order,
                table,
                _DATASET_KINDS[table].value,
                self._source_name(),
                TableSourceKind.XBRL_ZIP.value,
                "utf-8",
                None,
                schema_fingerprint(table),
                self._increment_mode().value,
                json.dumps(keys),
                0,
                0,
                0,
                0,
                _next_monotonic_dataset_timestamp(self._adapter, table),
                0,
                "[]",
                "[]",
            ),
        )
        contacts = [SensitiveType.EMAIL.value, SensitiveType.PHONE_NUMBER.value]
        records = []
        for position, column in enumerate(TABLES[table], start=1):
            masked = self._options.mask_contacts and column.name == "value_text"
            records.append(
                (
                    dataset_id,
                    table,
                    position,
                    column.name,
                    column.name,
                    column.role,
                    COLUMN_TYPES["postgres"][column.kind].lower(),
                    int(column.name in keys),
                    0,
                    None,
                    "identity",
                    (SensitivityLevel.L2 if masked else SensitivityLevel.L0).value,
                    json.dumps(contacts if masked else []),
                    (MaskingPolicy.MASK if masked else MaskingPolicy.NONE).value,
                )
            )
        _insert_column_records(self._adapter, records)

    def _update_datasets(self) -> None:
        # 다시 넣은 공시는 앞의 값을 남겨 두지 않으므로 되돌릴 수 없다. 기록을 비워 두면
        # 되돌리기가 이 배치를 거절한다.
        snapshots = None if self._replaced else "[]"
        p = self._adapter.placeholder
        for table, count in self.rows.items():
            self._adapter.execute(
                f'UPDATE "_etl_datasets" SET "source_name" = {p}, "increment_mode" = {p}, '
                f'"rows_read" = {p}, "rows_loaded" = {p}, "rows_updated" = {p}, '
                f'"rollback_snapshots_json" = {p} WHERE "dataset_id" = {p}',
                (
                    self._source_name(),
                    self._increment_mode().value,
                    count,
                    count,
                    self._replaced if table == FILINGS_TABLE else 0,
                    snapshots,
                    self._dataset_ids[table],
                ),
            )


def _open(file: FilingFile) -> OpenedFiling | str:
    """공시를 연다. 열지 못하면 그 까닭을 돌려준다."""
    if file.key is None:
        return unnamed_message(file.path)
    try:
        return open_filing(file.path)
    except FilingError as exc:
        return str(exc)
    except Exception:
        # 공시 하나 때문에 나머지를 넣지 못하는 일이 없게 한다.
        report_current_exception("xbrl.open")
        return f"{file.path.name}을 여는 중에 내부 오류가 났습니다."


def _listed(items: Iterable[str]) -> str:
    """앞의 몇 개만 적고 나머지는 몇 건인지 적는다."""
    texts = list(items)
    shown = ", ".join(texts[:_LISTED_FILES])
    rest = len(texts) - _LISTED_FILES
    return f"{shown} 외 {rest:,}건" if rest > 0 else shown
