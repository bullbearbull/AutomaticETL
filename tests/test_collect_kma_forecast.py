"""기상청 단기예보 프리셋의 테스트 — 가짜 전송만 쓰고 네트워크는 쓰지 않는다."""

from __future__ import annotations

import csv
import json
import urllib.parse
from pathlib import Path

import pytest

from autoetl.collect.presets.kma_forecast import (
    BASE_TIMES,
    CSV_NAME,
    SERVICE_PATH,
    collect_village_forecast,
    village_forecast,
)

TEST_KEY = "test-key-1234567890"


def _forecast_page() -> bytes:
    payload = {
        "response": {
            "header": {"resultCode": "00", "resultMsg": "OK"},
            "body": {
                "items": {
                    "item": [
                        {
                            "category": "TMP",
                            "fcstDate": "20261203",
                            "fcstTime": "0600",
                            "fcstValue": "21",
                            "nx": 55,
                            "ny": 127,
                        },
                        {
                            "category": "POP",
                            "fcstDate": "20261203",
                            "fcstTime": "0600",
                            "fcstValue": "10",
                            "nx": 55,
                            "ny": 127,
                        },
                    ]
                },
                "numOfRows": 100,
                "pageNo": 1,
                "totalCount": 2,
            },
        }
    }
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


class RecordingTransport:
    """정해진 응답 하나를 돌려주고 받은 주소를 기록한다."""

    def __init__(self, body: bytes) -> None:
        self.body = body
        self.urls: list[str] = []

    def __call__(self, url: str, timeout: float) -> tuple[int, bytes]:
        self.urls.append(url)
        return 200, self.body


def _query(url: str) -> dict[str, list[str]]:
    return urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)


def _fetch() -> RecordingTransport:
    """문서의 인자로 한 번 호출하고 받은 주소를 돌려준다."""
    transport = RecordingTransport(_forecast_page())
    village_forecast("20261203", "0500", 55, 127, api_key=TEST_KEY, transport=transport)
    return transport


def test_village_forecast_sends_the_documented_parameters() -> None:
    transport = _fetch()
    query = _query(transport.urls[0])
    assert query["base_date"] == ["20261203"]
    assert query["base_time"] == ["0500"]
    assert query["nx"] == ["55"]
    assert query["ny"] == ["127"]
    assert query["dataType"] == ["JSON"]


def test_village_forecast_calls_the_documented_path() -> None:
    transport = _fetch()
    assert urllib.parse.urlsplit(transport.urls[0]).path == SERVICE_PATH


def test_village_forecast_reads_the_rows() -> None:
    transport = RecordingTransport(_forecast_page())
    rows = village_forecast("20261203", "0500", 55, 127, api_key=TEST_KEY, transport=transport)
    assert len(rows) == 2
    assert rows[0]["category"] == "TMP"
    assert rows[1]["fcstValue"] == "10"


@pytest.mark.parametrize("base_time", BASE_TIMES)
def test_village_forecast_accepts_every_base_time(base_time: str) -> None:
    transport = RecordingTransport(_forecast_page())
    village_forecast("20261203", base_time, 55, 127, api_key=TEST_KEY, transport=transport)
    assert _query(transport.urls[0])["base_time"] == [base_time]


@pytest.mark.parametrize("base_time", ["0000", "0300", "2400", "050"])
def test_village_forecast_rejects_a_base_time_outside_the_table(base_time: str) -> None:
    transport = RecordingTransport(_forecast_page())
    with pytest.raises(ValueError):
        village_forecast("20261203", base_time, 55, 127, api_key=TEST_KEY, transport=transport)


@pytest.mark.parametrize("base_date", ["2026-12-03", "2026123", "202612031"])
def test_village_forecast_rejects_a_bad_base_date(base_date: str) -> None:
    transport = RecordingTransport(_forecast_page())
    with pytest.raises(ValueError):
        village_forecast(base_date, "0500", 55, 127, api_key=TEST_KEY, transport=transport)


@pytest.mark.parametrize("grid", ["5a", "5.5", ""])
def test_village_forecast_rejects_a_non_numeric_grid(grid: str) -> None:
    transport = RecordingTransport(_forecast_page())
    with pytest.raises(ValueError):
        village_forecast("20261203", "0500", grid, 127, api_key=TEST_KEY, transport=transport)


def test_village_forecast_rejects_a_bool_grid() -> None:
    transport = RecordingTransport(_forecast_page())
    with pytest.raises(ValueError):
        village_forecast("20261203", "0500", True, 127, api_key=TEST_KEY, transport=transport)


def test_village_forecast_rejects_a_negative_nx() -> None:
    transport = RecordingTransport(_forecast_page())
    with pytest.raises(ValueError):
        village_forecast("20261203", "0500", -1, 127, api_key=TEST_KEY, transport=transport)


def test_village_forecast_rejects_a_negative_ny() -> None:
    transport = RecordingTransport(_forecast_page())
    with pytest.raises(ValueError):
        village_forecast("20261203", "0500", 55, -1, api_key=TEST_KEY, transport=transport)


def test_village_forecast_accepts_a_numeric_string_grid() -> None:
    transport = RecordingTransport(_forecast_page())
    village_forecast("20261203", "0500", " 55 ", "127", api_key=TEST_KEY, transport=transport)
    assert _query(transport.urls[0])["nx"] == ["55"]


def test_collect_village_forecast_writes_the_csv(tmp_path: Path) -> None:
    path = collect_village_forecast(
        tmp_path / "out",
        base_date="20261203",
        base_time="0500",
        nx=55,
        ny=127,
        api_key=TEST_KEY,
        transport=RecordingTransport(_forecast_page()),
    )
    assert path.name == CSV_NAME
    with path.open(encoding="utf-8-sig", newline="") as stream:
        written = list(csv.reader(stream))
    assert len(written) == 3


def test_collect_village_forecast_starts_with_a_bom(tmp_path: Path) -> None:
    path = collect_village_forecast(
        tmp_path / "out",
        base_date="20261203",
        base_time="0500",
        nx=55,
        ny=127,
        api_key=TEST_KEY,
        transport=RecordingTransport(_forecast_page()),
    )
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")


def test_collect_village_forecast_keeps_the_key_out_of_the_file(tmp_path: Path) -> None:
    path = collect_village_forecast(
        tmp_path / "out",
        base_date="20261203",
        base_time="0500",
        nx=55,
        ny=127,
        api_key=TEST_KEY,
        transport=RecordingTransport(_forecast_page()),
    )
    assert TEST_KEY not in path.read_text(encoding="utf-8-sig")
