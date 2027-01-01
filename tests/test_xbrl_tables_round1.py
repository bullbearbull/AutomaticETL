"""공시 표에 다시 저장할 때와 뷰, 연락처 가림에서 찾은 버그를 본다."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from autoetl.core.db_loader import _DbAdapter
from autoetl.xbrl.models import FilingFact, FilingInfo, OpenedFiling
from autoetl.xbrl.tables import AuditStamp, FilingTables, hide_contacts

STAMP = AuditStamp(
    "batch-1",
    {"xbrl_filings": "dataset-1", "xbrl_facts": "dataset-2"},
    "2099-01-01T00:00:00Z",
)


def filing(filing_id: str, **info: object) -> OpenedFiling:
    """숫자 값 하나가 든 공시를 만든다."""
    fact = FilingFact(
        account_id="us-gaap_Assets",
        account_name="자산",
        account_origin="standard",
        period_start=None,
        period_end=date(2099, 12, 31),
        consolidation=None,
        dimensions=None,
        unit="USD",
        value_number=Decimal(100),
        value_text=None,
        lang=None,
        decimals="0",
    )
    return OpenedFiling(
        FilingInfo(
            source="sec",
            filing_id=filing_id,
            company_id="0000000001",
            report="10-K",
            period_end=date(2099, 12, 31),
            zip_bytes=10,
            zip_sha256="a" * 64,
            **info,  # type: ignore[arg-type]
        ),
        (fact,),
    )


def test_existing_table_with_only_some_audit_columns(tmp_path: Path) -> None:
    """이력 열이 일부만 있는 기존 표에도 공시를 넣을 수 있어야 한다."""
    adapter = _DbAdapter(str(tmp_path / "공시.db"), "sqlite")
    try:
        adapter.begin()
        FilingTables(adapter).prepare(audit=True)
        adapter.execute('ALTER TABLE "xbrl_filings" DROP COLUMN "_etl_loaded_at"')
        adapter.execute('ALTER TABLE "xbrl_facts" DROP COLUMN "_etl_dataset_id"')
        adapter.execute('ALTER TABLE "xbrl_facts" DROP COLUMN "_etl_loaded_at"')
        adapter.commit()

        adapter.begin()
        tables = FilingTables(adapter)
        tables.prepare(audit=True)
        tables.save(filing("000001"), STAMP, mask_contacts=False)
        adapter.commit()

        assert adapter.fetchall(
            'SELECT "filing_id", "_etl_batch_id", "_etl_dataset_id" FROM "xbrl_filings"'
        ) == [("000001", "batch-1", "dataset-1")]
        assert adapter.fetchall('SELECT "filing_id", "_etl_batch_id" FROM "xbrl_facts"') == [
            ("000001", "batch-1")
        ]
    finally:
        adapter.close()


def test_view_prefers_undated_amendment_over_dated_original(tmp_path: Path) -> None:
    """낸 날을 모르는 정정공시가 날짜 있는 원본보다 뒤에 낸 것으로 보여야 한다."""
    adapter = _DbAdapter(str(tmp_path / "공시.db"), "sqlite")
    try:
        adapter.begin()
        tables = FilingTables(adapter)
        tables.prepare(audit=False)
        tables.save(
            filing("000001", filed_at=date(2099, 3, 1), amended=False),
            STAMP,
            mask_contacts=False,
        )
        tables.save(filing("000002", amended=True), STAMP, mask_contacts=False)
        adapter.commit()

        assert adapter.fetchall('SELECT "filing_id" FROM "xbrl_latest_filings"') == [("000002",)]

        # 옛 정의의 뷰가 남아 있어도 다시 준비하면 지금 정의로 바뀐다.
        adapter.begin()
        adapter.execute('DROP VIEW "xbrl_latest_filings"')
        adapter.execute(
            'CREATE VIEW "xbrl_latest_filings" AS '
            'SELECT "filing_id" FROM "xbrl_filings" WHERE "filing_id" = \'000001\''
        )
        FilingTables(adapter).prepare(audit=False)
        adapter.commit()
        assert adapter.fetchall('SELECT "filing_id" FROM "xbrl_latest_filings"') == [("000002",)]
    finally:
        adapter.close()


def test_representative_phone_number_is_hidden() -> None:
    """대표번호 모양의 전화번호도 글 속에서 가려야 한다."""
    assert hide_contacts("문의 1644-0000, 끝") == "문의 ****-0000, 끝"
    # 소수처럼 점으로 이은 숫자는 전화번호로 보지 않는다.
    assert hide_contacts("값 1644.0000") == "값 1644.0000"


def test_postgres_leaves_a_view_owned_by_someone_else() -> None:
    class Adapter:
        engine = "postgres"
        placeholder = "%s"

        def __init__(self) -> None:
            self.executed: list[str] = []

        def table_exists(self, name: str) -> bool:
            return True

        def fetchone(self, sql: str, params: tuple[str, ...]) -> None:
            return None

        def execute(self, sql: str) -> None:
            self.executed.append(sql)

    adapter = Adapter()
    tables = FilingTables.__new__(FilingTables)
    tables._adapter = adapter  # type: ignore[assignment]
    tables._create_view()

    assert adapter.executed == []


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
def test_a_table_that_took_the_view_name_is_left_alone(tmp_path: Path, engine: str) -> None:
    adapter = _DbAdapter(str(tmp_path / "공시.db"), engine)
    try:
        adapter.begin()
        adapter.execute('CREATE TABLE "xbrl_latest_filings" ("메모" TEXT)')
        adapter.execute("INSERT INTO \"xbrl_latest_filings\" VALUES ('남길 값')")
        tables = FilingTables(adapter)
        tables.prepare(audit=False)
        tables.prepare(audit=False)
        adapter.commit()
        assert adapter.fetchall('SELECT "메모" FROM "xbrl_latest_filings"') == [("남길 값",)]
    finally:
        adapter.close()
