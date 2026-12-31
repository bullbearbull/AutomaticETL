"""접수번호, 설명 JSON, ZIP의 안전 한도를 본다."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path
from typing import Any

import pytest

from autoetl.xbrl import FilingError, FilingKey, archive, filing_key_from_name, open_filing
from tests import _xbrl_helpers as x

BODY = (
    x.context("c", "2099-12-31")
    + x.unit("usd", "iso4217:USD")
    + '<us-gaap:Assets contextRef="c" unitRef="usd">1</us-gaap:Assets>'
)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("20990320000045.zip", FilingKey("opendart", "20990320000045")),
        ("0009999999-99-000106.zip", FilingKey("sec", "0009999999-99-000106")),
        ("0009999999-99-000106-xbrl.ZIP", FilingKey("sec", "0009999999-99-000106")),
        ("20990320000045.json", None),
        ("20990320000045 (1).zip", None),
        ("2099032000004.zip", None),
        ("\uff12\uff10\uff19\uff190320000045.zip", None),  # 전각 숫자
        ("사업보고서.zip", None),
    ],
)
def test_filing_key_from_name(name: str, expected: FilingKey | None) -> None:
    assert filing_key_from_name(Path(name)) == expected


def test_a_zip_without_a_filing_number_is_refused_with_advice(tmp_path: Path) -> None:
    path = x.sec_zip(tmp_path, BODY).rename(tmp_path / "report.zip")
    with pytest.raises(FilingError, match="접수번호로 바꿔"):
        open_filing(path)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"format": 2}, "새 버전으로"),
        ({"format": 0}, "format"),
        ({"format": True}, "format"),
        ({"format": "1"}, "format"),
        ({"source": "opendart"}, "접수번호와 다릅니다"),
        ({"filing_id": "0009999999-99-000107"}, "접수번호와 다릅니다"),
        ({"company_id": "9999999"}, "company_id"),
        ({"company_id": ...}, "company_id"),
        ({"company_name": 3}, "company_name"),
        ({"amended": "true"}, "amended"),
        ({"period_end": "20991231"}, "period_end"),
        ({"period_end": "2099-02-30"}, "period_end"),
        ({"received_at": "yesterday"}, "received_at"),
        ({"received_at": "0001-01-01T00:00:00+09:00"}, "received_at"),
        ({"source_urls": "https://filings.example.com"}, "source_urls"),
        ({"source_urls": [1]}, "source_urls"),
        ({"zip_bytes": -1}, "zip_bytes"),
        ({"zip_bytes": 3}, "다릅니다"),
        ({"zip_sha256": "0" * 64}, "다릅니다"),
        ({"zip_sha256": "short"}, "zip_sha256"),
        ({"zip_sha256": ...}, "zip_sha256"),
    ],
)
def test_json_that_does_not_fit_is_refused(
    tmp_path: Path, changes: dict[str, Any], message: str
) -> None:
    path = x.sec_zip(tmp_path, BODY)
    x.write_sidecar(path, **changes)
    with pytest.raises(FilingError, match=message):
        open_filing(path)


def test_unknown_fields_and_empty_values_in_the_json_are_fine(tmp_path: Path) -> None:
    path = x.sec_zip(tmp_path, BODY)
    x.write_sidecar(
        path,
        added_later="x",
        company_name=None,
        report=" ",
        amended=None,
        period_end=None,
        filed_at=...,
        received_at="2099-03-21T17:05:00+09:00",
        source_urls=...,
    )
    info = open_filing(path).info
    assert (info.company_name, info.report, info.amended) == (None, None, None)
    assert (info.period_end, info.filed_at, info.source_urls) == (None, None, ())
    assert info.received_at is not None
    assert info.received_at.isoformat() == "2099-03-21T08:05:00+00:00"


@pytest.mark.parametrize("raw", [b"{", b"[]", b"\xff\xfe{", b"[" * 200_000])
def test_broken_json_is_refused(tmp_path: Path, raw: bytes) -> None:
    path = x.sec_zip(tmp_path, BODY)
    path.with_suffix(".json").write_bytes(raw)
    with pytest.raises(FilingError, match=r"JSON|형식"):
        open_filing(path)


def test_oversized_json_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = x.sec_zip(tmp_path, BODY)
    x.write_sidecar(path)
    monkeypatch.setattr(archive, "MAX_SIDECAR_BYTES", 10)
    with pytest.raises(FilingError, match="너무 큽니다"):
        open_filing(path)


def test_messages_do_not_repeat_what_the_json_says(tmp_path: Path) -> None:
    path = x.sec_zip(tmp_path, BODY)
    x.write_sidecar(path, company_name=["비밀 이름"])
    with pytest.raises(FilingError) as caught:
        open_filing(path)
    assert "비밀" not in str(caught.value)


def test_files_that_are_not_zip_are_refused(tmp_path: Path) -> None:
    path = tmp_path / f"{x.SEC_ID}.zip"
    path.write_bytes(b"not a zip")
    with pytest.raises(FilingError, match="ZIP"):
        open_filing(path)
    with pytest.raises(FilingError, match="읽을 수 없습니다"):
        open_filing(tmp_path / f"{x.DART_ID}.zip")


def test_damaged_and_locked_members_are_refused(tmp_path: Path) -> None:
    path = x.write_zip(tmp_path / f"{x.SEC_ID}.zip", {"a_htm.xml": "<a/>" * 100})
    raw = bytearray(path.read_bytes())
    body_at = raw.index(b"a_htm.xml") + len("a_htm.xml")
    damaged = bytearray(raw)
    damaged[body_at] ^= 0xFF
    path.write_bytes(damaged)
    with pytest.raises(FilingError, match=r"손상|XML"):
        open_filing(path)

    # 암호가 걸렸다는 표시는 지역 머리글과 중앙 목록에 모두 있다.
    raw[raw.index(b"PK\x03\x04") + 6] |= 0x1
    raw[raw.index(b"PK\x01\x02") + 8] |= 0x1
    path.write_bytes(raw)
    with pytest.raises(FilingError, match="암호"):
        open_filing(path)


def test_size_limits_count_what_was_really_unpacked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = x.sec_zip(tmp_path, BODY + " " * 2_000_000)
    assert path.stat().st_size < 10_000
    assert open_filing(path).facts

    monkeypatch.setattr(archive, "MAX_MEMBER_BYTES", 1_000_000)
    with pytest.raises(FilingError, match="한도"):
        open_filing(path)
    monkeypatch.setattr(archive, "MAX_MEMBER_BYTES", 1_000_000_000)
    monkeypatch.setattr(archive, "MAX_TOTAL_BYTES", 1_000_000)
    with pytest.raises(FilingError, match="한도"):
        open_filing(path)


def test_too_many_members_are_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = x.write_zip(tmp_path / f"{x.SEC_ID}.zip", {f"{index}.txt": "" for index in range(5)})
    monkeypatch.setattr(archive, "MAX_MEMBERS", 4)
    with pytest.raises(FilingError, match="4개를"):
        open_filing(path)


def test_opening_changes_nothing_on_disk(tmp_path: Path) -> None:
    path = x.sec_zip(tmp_path, BODY)
    sidecar = x.write_sidecar(path)
    before = {item.name: item.read_bytes() for item in tmp_path.iterdir()}
    open_filing(path)
    assert {item.name: item.read_bytes() for item in tmp_path.iterdir()} == before
    assert json.loads(sidecar.read_text(encoding="utf-8"))["format"] == 1
    assert zipfile.is_zipfile(path)
