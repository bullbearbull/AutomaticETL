"""공시 ZIP을 세 DB에 저장했을 때 값, 건너뛰기, 뷰, 되돌리기가 맞는지 본다."""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from autoetl import cli
from autoetl.contracts import (
    FilingLoadResult,
    FilingLoadStatus,
    MaskingPolicy,
    OrphanPolicy,
    SchemaOverrideSpec,
)
from autoetl.core.db_loader import inspect_db_catalog, rollback_batch
from autoetl.core.errors import InputError
from autoetl.xbrl import loader, open_filing
from autoetl.xbrl.loader import LoadOptions, load_filings
from autoetl.xbrl.sources import find_filings
from autoetl.xbrl.tables import hide_contacts
from tests import _xbrl_helpers as x
from tests._append_db import ENGINES, AppendDb, choose, open_append_db

BASE = (
    x.context("now", "2099-12-31")
    + x.context("year", "2099-01-01/2099-12-31")
    + x.unit("usd", "iso4217:USD")
)
KOREAN_BASE = x.context("now", "2099-12-31", entity=x.DART_COMPANY) + x.unit("krw", "iso4217:KRW")


@pytest.fixture(params=ENGINES)
def db(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[AppendDb]:
    with open_append_db(request.param, tmp_path) as opened:
        yield opened


@pytest.fixture
def lite(tmp_path: Path) -> Iterator[AppendDb]:
    with open_append_db("sqlite", tmp_path) as opened:
        yield opened


@pytest.fixture
def inbox(tmp_path: Path) -> Path:
    return tmp_path / "받은 공시"


def assets(value: str = "100") -> str:
    return f'<us-gaap:Assets contextRef="now" unitRef="usd" decimals="0">{value}</us-gaap:Assets>'


def text(value: str) -> str:
    return f'<us-gaap:PolicyTextBlock contextRef="year">{value}</us-gaap:PolicyTextBlock>'


def sec(folder: Path, number: int, facts: str | None = None, **sidecar: Any) -> Path:
    """접수번호가 `number`로 끝나는 미국 공시와 설명 JSON."""
    name = f"0009999999-99-{number:06d}"
    path = x.sec_zip(folder, BASE + (assets() if facts is None else facts), name=name)
    x.write_sidecar(path, **sidecar)
    return path


def load(db: AppendDb, *inputs: Path, **options: Any) -> FilingLoadResult:
    result = load_filings(
        db.target, find_filings(inputs), engine=db.engine, options=LoadOptions(**options)
    )
    assert result is not None
    return result


def statuses(result: FilingLoadResult) -> list[str]:
    return [filing.status.value for filing in result.filings]


def latest(db: AppendDb) -> list[str]:
    rows = db.rows('SELECT "filing_id" FROM "xbrl_latest_filings" ORDER BY "filing_id"')
    return [str(filing_id)[-6:] for (filing_id,) in rows]


# 값 -------------------------------------------------------------------------------


def test_same_values_in_every_database(db: AppendDb, inbox: Path) -> None:
    facts = (
        assets("352583000000")
        + '<us-gaap:Revenues contextRef="year" unitRef="usd" decimals="2">-6.10</us-gaap:Revenues>'
        + text("Policy")
    )
    sec(inbox / "sec" / x.SEC_COMPANY, 106, facts)
    korean = x.dart_zip(
        inbox / "opendart" / x.DART_COMPANY,
        KOREAN_BASE + '<ifrs-full:Assets contextRef="now" unitRef="krw" decimals="0">7'
        "</ifrs-full:Assets>",
    )
    x.write_sidecar(korean, amended=True, company_name=None)

    result = load(db, inbox)

    assert (result.status, statuses(result)) == ("succeeded", ["loaded", "loaded"])
    assert [(t.target_table, t.rows_loaded) for t in result.tables] == [
        ("xbrl_filings", 2),
        ("xbrl_facts", 4),
    ]
    rows = db.rows(
        'SELECT "source", "account_id", "period_start", "period_end", "unit", "value_number", '
        '"value_text", "decimals" FROM "xbrl_facts" ORDER BY "source", "account_id"'
    )
    as_date: Any = date.isoformat if db.engine != "sqlite" else str
    assert [
        (*row[:2], *(day and as_date(day) for day in row[2:4]), row[4], *row[6:]) for row in rows
    ] == [
        ("opendart", "ifrs-full_Assets", None, "2099-12-31", "KRW", None, "0"),
        ("sec", "us-gaap_Assets", None, "2099-12-31", "USD", None, "0"),
        ("sec", "us-gaap_PolicyTextBlock", "2099-01-01", "2099-12-31", None, "Policy", None),
        ("sec", "us-gaap_Revenues", "2099-01-01", "2099-12-31", "USD", None, "2"),
    ]
    numbers = [row[5] for row in rows]
    assert not any(isinstance(number, float) for number in numbers)
    assert [None if number is None else Decimal(number) for number in numbers] == [
        Decimal(7),
        Decimal(352583000000),
        None,
        Decimal("-6.10"),
    ]


def test_filing_table_keeps_every_item_of_the_sidecar(db: AppendDb, inbox: Path) -> None:
    path = sec(inbox, 106, amended=True)
    load(db, inbox)

    ((*row, zip_bytes, digest, taxonomy),) = db.rows(
        'SELECT "format", "source", "filing_id", "company_id", "company_name", "report", '
        '"amended", "period_end", "filed_at", "received_at", "source_urls", "zip_bytes", '
        '"zip_sha256", "taxonomy" FROM "xbrl_filings"'
    )
    sidecar = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
    assert [str(cell) if isinstance(cell, date) else cell for cell in row] == [
        1,
        "sec",
        x.SEC_ID,
        x.SEC_COMPANY,
        "Acme Example Corp.",
        "10-K",
        True,
        "2099-12-31",
        "2099-03-20",
        "2099-03-21T08:05:00Z",
        '["https://filings.example.com/a"]',
    ]
    assert (zip_bytes, digest) == (sidecar["zip_bytes"], sidecar["zip_sha256"])
    assert taxonomy == "us-gaap/2023"


def test_differing_values_are_kept_and_reported(db: AppendDb, inbox: Path) -> None:
    path = sec(inbox, 1, assets("100") + assets("250"))

    result = load(db, inbox)

    rows = db.rows('SELECT "value_number" FROM "xbrl_facts" ORDER BY "value_number"')
    assert [int(value) for (value,) in rows] == [100, 250]
    assert len(result.warnings) == 1
    assert "서로 다른 값" in result.warnings[0]
    assert path.name in result.warnings[0]


def test_zip_as_downloaded_from_the_sec_is_read_from_its_document(
    db: AppendDb, inbox: Path
) -> None:
    number = 'contextRef="now" unitRef="usd" decimals="-3" scale="3"'
    body = (
        f'<ix:nonFraction name="us-gaap:Assets" {number}>1.5</ix:nonFraction>'
        f'<ix:nonFraction name="us-gaap:Debt" {number} format="ixt:unknown">2</ix:nonFraction>'
    )
    path = inbox / f"{x.SEC_ID}-xbrl.zip"
    x.write_zip(path, {"acme-20991231.htm": x.inline(body, BASE), "ex21.htm": "<html><br>"})

    result = load(db, inbox)

    rows = db.rows('SELECT "filing_id", "account_id", "value_number" FROM "xbrl_facts"')
    assert [(key, name, int(value)) for key, name, value in rows] == [
        (x.SEC_ID, "us-gaap_Assets", 1500)
    ]
    assert len(result.warnings) == 1
    assert "넣지 못한 값" in result.warnings[0]


def test_number_too_long_for_duckdb_goes_to_the_text_column(db: AppendDb, inbox: Path) -> None:
    long_number = "0." + "1" * 15
    sec(inbox, 1, assets(long_number))

    result = load(db, inbox)

    ((number, words),) = db.rows('SELECT "value_number", "value_text" FROM "xbrl_facts"')
    if db.engine == "duckdb":
        assert (number, words) == (None, long_number)
        assert "글자 칸" in result.warnings[0]
    else:
        assert (Decimal(number), words) == (Decimal(long_number), None)
        assert result.warnings == []


def test_sqlite_keeps_integers_beyond_64_bits_exactly(lite: AppendDb, inbox: Path) -> None:
    sec(inbox, 1, assets("9223372036854775807") + assets("9223372036854775808"))
    load(lite, inbox)
    rows = lite.rows('SELECT "value_number", typeof("value_number") FROM "xbrl_facts" ORDER BY 2')
    assert rows == [(2**63 - 1, "integer"), (str(2**63), "text")]


# 다시 저장하기 -------------------------------------------------------------------------


def test_second_run_opens_no_zip(
    db: AppendDb, inbox: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sec(inbox, 1)
    x.dart_zip(inbox, KOREAN_BASE)
    load(db, inbox)

    def refuse(*_: object, **__: object) -> None:
        raise AssertionError("이미 저장한 ZIP을 열었다")

    monkeypatch.setattr("zipfile.ZipFile.__init__", refuse)
    again = find_filings([inbox])
    result = load_filings(db.target, again, engine=db.engine)

    assert result is not None
    assert (result.status, statuses(result)) == ("skipped_duplicate", ["skipped", "skipped"])
    assert (result.tables, result.total_rows_loaded) == ([], 0)
    assert db.count("xbrl_filings") == 2


def test_interrupted_run_keeps_what_it_saved_and_continues(
    db: AppendDb, inbox: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for number in (1, 2, 3):
        sec(inbox, number)
    real_open = open_filing

    def stop_at_third(path: Path) -> Any:
        if path.stem.endswith("3"):
            raise KeyboardInterrupt
        return real_open(path)

    monkeypatch.setattr(loader, "open_filing", stop_at_third)
    with pytest.raises(KeyboardInterrupt):
        load(db, inbox)
    assert db.count("xbrl_filings") == 2
    assert db.rows('SELECT "status", "total_rows_loaded" FROM "_etl_load_batches"') == [
        ("partial", 4)
    ]

    monkeypatch.setattr(loader, "open_filing", real_open)
    result = load(db, inbox)
    assert statuses(result) == ["skipped", "skipped", "loaded"]
    assert (result.status, db.count("xbrl_filings"), db.count("xbrl_facts")) == ("succeeded", 3, 3)


def test_forced_run_replaces_the_values(db: AppendDb, inbox: Path) -> None:
    sec(inbox, 1)
    first = load(db, inbox)
    sec(inbox, 1, assets("5"))

    forced = load(db, inbox, force=True)

    assert statuses(forced) == ["loaded"]
    assert db.count("xbrl_filings") == 1
    assert [int(value) for (value,) in db.rows('SELECT "value_number" FROM "xbrl_facts"')] == [5]
    # 앞의 값을 남겨 두지 않으므로 이 배치는 되돌릴 수 없다고 알린다.
    with pytest.raises(InputError):
        rollback_batch(db.target, forced.batch_id, engine=db.engine)
    assert db.count("xbrl_facts") == 1
    assert first.batch_id != forced.batch_id


def test_same_filing_in_two_folders_is_saved_once(lite: AppendDb, inbox: Path) -> None:
    plain = x.sec_zip(inbox / "a", BASE + assets(), name="0009999999-99-000001")
    shutil.copytree(plain.parent, inbox / "b")
    x.write_sidecar(inbox / "b" / plain.name)

    result = load(lite, inbox)

    assert statuses(result) == ["loaded", "skipped"]
    # 설명 JSON이 있는 쪽을 먼저 쓴다.
    assert lite.rows('SELECT "company_name" FROM "xbrl_filings"') == [("Acme Example Corp.",)]


# 열지 못하는 공시 ------------------------------------------------------------------------


def test_one_broken_zip_does_not_stop_the_rest(db: AppendDb, inbox: Path) -> None:
    sec(inbox, 1)
    broken = sec(inbox, 2)
    broken.write_bytes(b"not a zip")
    x.write_sidecar(broken)
    sec(inbox, 3)

    result = load(db, inbox)

    assert (result.status, statuses(result)) == ("partial", ["loaded", "failed", "loaded"])
    assert db.count("xbrl_filings") == 2
    detail = result.filings[1].error_detail
    assert detail is not None
    assert broken.name in detail
    assert result.warnings == [detail]
    ((notes,),) = db.rows('SELECT "notes" FROM "_etl_load_batches"')
    assert broken.name in notes


def test_unexpected_error_in_one_filing_does_not_stop_the_rest(
    lite: AppendDb, inbox: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sec(inbox, 1)
    sec(inbox, 2)
    real_open = open_filing

    def fail_first(path: Path) -> Any:
        if path.stem.endswith("1"):
            raise ValueError("비밀 값 12345")
        return real_open(path)

    monkeypatch.setattr(loader, "open_filing", fail_first)
    result = load(lite, inbox)

    assert statuses(result) == ["failed", "loaded"]
    assert "12345" not in result.model_dump_json()


def test_reject_all_saves_nothing_when_one_fails(db: AppendDb, inbox: Path) -> None:
    sec(inbox, 1)
    sec(inbox, 2).write_bytes(b"not a zip")
    sec(inbox, 3)

    result = load(db, inbox, overrides=SchemaOverrideSpec(orphan_policy=OrphanPolicy.REJECT_ALL))

    assert (result.status, statuses(result), result.tables) == ("failed", ["failed"], [])
    assert db.rows('SELECT "status", "total_rows_loaded" FROM "_etl_load_batches"') == [
        ("failed", 0)
    ]
    # 앞서 넣은 것도 취소했으므로 고친 뒤 처음부터 다시 저장된다.
    sec(inbox, 2)
    assert statuses(load(db, inbox)) == ["loaded"] * 3


def test_many_failures_are_shortened_in_the_notices(lite: AppendDb, inbox: Path) -> None:
    for number in range(13):
        sec(inbox, number).write_bytes(b"")
    result = load(lite, inbox)
    assert (result.status, len(result.filings), len(result.warnings)) == ("failed", 13, 11)
    assert "3건" in result.warnings[-1]


# 볼 공시를 고르는 뷰 ----------------------------------------------------------------------


def test_view_picks_the_newest_filing_with_numbers(db: AppendDb, inbox: Path) -> None:
    sec(inbox, 1, filed_at="2099-03-01")
    sec(inbox, 2, assets("90"), filed_at="2099-05-01", amended=True)
    # 표지만 고친 정정공시에는 재무 숫자가 없다.
    sec(inbox, 3, text("Cover only"), filed_at="2099-07-01", amended=True)
    # 다른 기간은 따로 고른다.
    sec(inbox, 4, filed_at="2098-03-01", period_end="2098-12-31")
    load(db, inbox)
    assert latest(db) == ["000002", "000004"]


def test_view_counts_numbers_that_are_kept_as_text(db: AppendDb, inbox: Path) -> None:
    sec(inbox, 1, filed_at="2099-03-01")
    # DuckDB는 이 숫자를 숫자 칸에 담지 못해 글자 칸에 넣는다.
    sec(inbox, 2, assets("0." + "1" * 15), filed_at="2099-05-01", amended=True)
    load(db, inbox)
    assert latest(db) == ["000002"]


def test_view_does_not_bring_back_values_that_an_amendment_removed(
    db: AppendDb, inbox: Path
) -> None:
    revenue = '<us-gaap:Revenues contextRef="year" unitRef="usd" decimals="0">9</us-gaap:Revenues>'
    sec(inbox, 1, assets() + revenue, filed_at="2099-03-01")
    sec(inbox, 2, assets(), filed_at="2099-05-01", amended=True)
    load(db, inbox)
    rows = db.rows(
        'SELECT v."account_id" FROM "xbrl_facts" AS v JOIN "xbrl_latest_filings" AS f '
        'ON v."source" = f."source" AND v."filing_id" = f."filing_id"'
    )
    assert rows == [("us-gaap_Assets",)]


def test_view_compares_hand_placed_korean_filings(lite: AppendDb, inbox: Path) -> None:
    body = KOREAN_BASE + x.dart_document_info()
    for number, value in ((1, "100"), (2, "90")):
        fact = f'<ifrs-full:Assets contextRef="now" unitRef="krw" decimals="0">{value}'
        x.dart_zip(inbox, f"{body}{fact}</ifrs-full:Assets>", name=f"2099032000000{number}")
    load(lite, inbox)
    assert latest(lite) == ["000002"]


def test_view_on_the_same_day_prefers_the_amendment(db: AppendDb, inbox: Path) -> None:
    sec(inbox, 1, amended=True)
    sec(inbox, 2)
    load(db, inbox)
    assert latest(db) == ["000001"]


def test_view_keeps_every_filing_it_cannot_compare(db: AppendDb, inbox: Path) -> None:
    sec(inbox, 1, report=None)
    sec(inbox, 2, report=None)
    load(db, inbox)
    assert latest(db) == ["000001", "000002"]


# 되돌리기와 옵션 --------------------------------------------------------------------------


def test_rollback_removes_only_that_batch(db: AppendDb, inbox: Path) -> None:
    sec(inbox, 1)
    first = load(db, inbox)
    sec(inbox, 2)
    second = load(db, inbox)

    rollback_batch(db.target, second.batch_id, engine=db.engine)
    assert latest(db) == ["000001"]
    assert db.count("xbrl_facts") == 1

    # 되돌린 공시는 다시 저장할 수 있다.
    assert statuses(load(db, inbox)) == ["skipped", "loaded"]
    rollback_batch(db.target, first.batch_id, engine=db.engine)
    assert latest(db) == ["000002"]


def test_catalog_lists_one_dataset_per_table(db: AppendDb, inbox: Path) -> None:
    for number in (1, 2, 3):
        sec(inbox, number)
    load(db, inbox)
    catalog = inspect_db_catalog(db.target, engine=db.engine)
    assert sorted(
        (row["target_table"], row["source_name"], row["source_format"], row["rows_loaded"])
        for row in catalog["datasets"]
    ) == [
        ("xbrl_facts", "공시 3건", "xbrl_zip", 3),
        ("xbrl_filings", "공시 3건", "xbrl_zip", 3),
    ]


def test_reject_all_saves_every_filing_when_all_open(db: AppendDb, inbox: Path) -> None:
    for number in (1, 2, 3):
        sec(inbox, number)
    result = load(db, inbox, overrides=SchemaOverrideSpec(orphan_policy=OrphanPolicy.REJECT_ALL))
    assert (result.status, statuses(result)) == ("succeeded", ["loaded"] * 3)
    assert (db.count("xbrl_filings"), db.count("xbrl_facts")) == (3, 3)


def test_tables_without_management_or_audit_columns(db: AppendDb, inbox: Path) -> None:
    sec(inbox, 1)
    plain = SchemaOverrideSpec(include_audit_columns=False, include_management_tables=False)
    result = load(db, inbox, overrides=plain)
    assert result.management_tables_created == []
    assert db.columns("_etl_load_batches") == []
    assert "_etl_batch_id" not in db.columns("xbrl_facts")
    # 이미 있는 표를 따른다.
    sec(inbox, 2)
    assert statuses(load(db, inbox)) == ["skipped", "loaded"]


def test_another_table_with_the_same_name_is_not_touched(db: AppendDb, inbox: Path) -> None:
    db.run('CREATE TABLE "xbrl_facts" ("a" INTEGER)')
    sec(inbox, 1)
    with pytest.raises(InputError, match="xbrl_facts"):
        load(db, inbox)
    assert db.columns("xbrl_filings") == []
    assert db.columns("xbrl_facts") == ["a"]


def test_contacts_in_text_are_hidden_when_asked(db: AppendDb, inbox: Path) -> None:
    sec(inbox, 1, text("Ask writer@example.com or 02-000-0000.") + assets("2000000000"))
    result = load(db, inbox, mask_contacts=True)
    rows = db.rows('SELECT "value_text" FROM "xbrl_facts" WHERE "value_text" IS NOT NULL')
    assert rows == [("Ask wr***@example.com or 02-***-0000.",)]
    assert [table.masked_columns for table in result.tables] == [[], ["value_text"]]
    assert db.rows(
        'SELECT "masking_policy", "pii_types" FROM "_etl_column_registry" '
        "WHERE \"target_column\" = 'value_text'"
    ) == [("mask", '["email", "phone_number"]')]


def test_hidden_contacts_are_not_shown_by_a_later_load(db: AppendDb, inbox: Path) -> None:
    sec(inbox, 1, text("Ask writer@example.com."))
    load(db, inbox, mask_contacts=True)

    with pytest.raises(InputError, match="mask-pii"):
        load(db, inbox, force=True)
    # 새로 넣을 공시가 없으면 가리라고 하지 않아도 그대로 지나간다.
    assert statuses(load(db, inbox)) == ["skipped"]
    sec(inbox, 2, text("Ask editor@example.com."))
    with pytest.raises(InputError, match="mask-pii"):
        load(db, inbox)

    words = 'SELECT "value_text" FROM "xbrl_facts" ORDER BY "filing_id"'
    assert db.rows(words) == [("Ask wr***@example.com.",)]
    load(db, inbox, mask_contacts=True)
    assert db.rows(words) == [("Ask wr***@example.com.",), ("Ask ed***@example.com.",)]


def test_contacts_can_be_hidden_from_a_later_load_on(lite: AppendDb, inbox: Path) -> None:
    sec(inbox, 1, text("Ask writer@example.com."))
    load(lite, inbox)
    load(lite, inbox, mask_contacts=True, force=True)
    assert lite.rows('SELECT "value_text" FROM "xbrl_facts"') == [("Ask wr***@example.com.",)]


@pytest.mark.parametrize(
    ("phone", "hidden"),
    [
        ("010-0000-1234", "010-****-1234"),
        ("+82 10-0000-1234", "****-1234"),
        ("(02) 000-1234", "****-1234"),
        ("555.000.1234", "555.***.1234"),
    ],
)
def test_phone_numbers_in_text_are_hidden(phone: str, hidden: str) -> None:
    assert hide_contacts(f"전화 {phone}, 끝") == f"전화 {hidden}, 끝"
    assert hide_contacts(f"전화{phone}으로") == f"전화{hidden}으로"


@pytest.mark.parametrize(
    "words",
    [
        "1,234,567",
        "2099-12-31",
        "100 200 3000",
        "2099 1234.5678",
        "95014-2083",
        "352583000000",
        "10-K/A",
    ],
)
def test_financial_numbers_are_not_taken_for_phone_numbers(words: str) -> None:
    assert hide_contacts(words) == words


def test_column_choices_for_the_filing_tables_are_refused(lite: AppendDb, inbox: Path) -> None:
    sec(inbox, 1)
    mask = choose("xbrl_facts", "value_text", masking=MaskingPolicy.MASK)
    with pytest.raises(InputError, match="mask-pii"):
        load(lite, inbox, overrides=mask)
    assert not Path(lite.target).exists()


# 저장할 ZIP 찾기 --------------------------------------------------------------------------


def test_unrelated_zips_in_a_folder_are_left_alone(lite: AppendDb, inbox: Path) -> None:
    x.write_zip(inbox / "20310401091500.zip", {"backup.csv": "a,b\n1,2\n"})
    x.write_zip(inbox / "photos.zip", {"a.png": b"x"})
    x.write_zip(inbox / ".hidden.zip", {"a.xbrl": "x"})
    files = find_filings([inbox])
    assert [file.path.name for file in files] == ["20310401091500.zip"]
    assert load_filings(lite.target, files) is None
    assert not Path(lite.target).exists()


def test_filing_zip_without_a_receipt_number_is_reported(lite: AppendDb, inbox: Path) -> None:
    x.sec_zip(inbox, BASE + assets(), name="acme-annual-report")
    result = load(lite, inbox)
    (filing,) = result.filings
    assert (filing.status, filing.source, filing.filing_id) == (FilingLoadStatus.FAILED, None, None)
    assert "접수번호" in str(filing.error_detail)


def test_chosen_zip_must_be_named_by_its_receipt_number(inbox: Path) -> None:
    path = x.write_zip(inbox / "photos.zip", {"a.png": b"x"})
    with pytest.raises(InputError, match=r"photos\.zip"):
        find_filings([path])


def test_folder_can_be_searched_without_its_subfolders(inbox: Path) -> None:
    sec(inbox, 1)
    sec(inbox / "deeper", 2)
    assert len(find_filings([inbox])) == 2
    assert len(find_filings([inbox], recursive=False)) == 1


# 명령 ---------------------------------------------------------------------------------


def run_load(db: AppendDb, *arguments: str | Path) -> int:
    return cli.main(["load", *map(str, arguments), "--db", db.target, "--engine", db.engine])


def test_command_loads_a_folder_of_filings(
    db: AppendDb, inbox: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    sec(inbox, 1)
    sec(inbox, 2).write_bytes(b"not a zip")
    assert run_load(db, inbox) == 0
    shown = capsys.readouterr().out
    assert "새로 저장 1건 | 이미 있어 건너뜀 0건 | 열지 못함 1건" in shown
    assert "0009999999-99-000002.zip" in shown


def test_command_fails_when_no_filing_could_be_opened(
    lite: AppendDb, inbox: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    sec(inbox, 1).write_bytes(b"not a zip")
    assert run_load(lite, inbox, "--json") == 1
    assert json.loads(capsys.readouterr().out)["filings"][0]["status"] == "failed"


def test_command_loads_tables_and_filings_together(
    db: AppendDb, inbox: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    sec(inbox, 1)
    (inbox / "주문.csv").write_text("주문번호,금액\n1,100\n2,200\n", encoding="utf-8")
    assert run_load(db, inbox, "--json") == 0
    result = json.loads(capsys.readouterr().out)
    assert [table["target_table"] for table in result["tables"]] == ["주문"]
    assert [filing["status"] for filing in result["filing_batch"]["filings"]] == ["loaded"]
    assert result["batch_id"] != result["filing_batch"]["batch_id"]
    assert (db.count("주문"), db.count("xbrl_filings")) == (2, 1)


def test_filings_are_loaded_even_if_the_tables_are_not(
    lite: AppendDb, inbox: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    sec(inbox, 1)
    (inbox / "빈 표.csv").write_text("", encoding="utf-8")
    assert run_load(lite, inbox) == 1
    captured = capsys.readouterr()
    assert "DB 적재를 진행할 수 없다" in captured.err
    assert "새로 저장 1건" in captured.out
    assert lite.count("xbrl_filings") == 1


def test_tables_are_loaded_even_if_the_filings_are_not(
    lite: AppendDb, inbox: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lite.run('CREATE TABLE "xbrl_facts" ("a" INTEGER)')
    sec(inbox, 1)
    (inbox / "주문.csv").write_text("주문번호,금액\n1,100\n", encoding="utf-8")
    assert run_load(lite, inbox) == 1
    assert "xbrl_facts" in capsys.readouterr().err
    assert lite.count("주문") == 1


def test_folder_without_filings_works_as_before(
    lite: AppendDb, inbox: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    x.write_zip(inbox / "20310401091500.zip", {"backup.csv": "a,b\n1,2\n"})
    assert run_load(lite, inbox) == 1
    assert "CSV·TSV·XLSX 파일을 찾지 못했다" in capsys.readouterr().err

    (inbox / "주문.csv").write_text("주문번호,금액\n1,100\n", encoding="utf-8")
    assert run_load(lite, inbox, "--json") == 0
    result = json.loads(capsys.readouterr().out)
    assert not {"filings", "filing_batch"} & set(result)
