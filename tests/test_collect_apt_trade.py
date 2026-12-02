"""아파트 매매 실거래가 프리셋의 테스트 — 가짜 전송만 쓰고 네트워크는 쓰지 않는다."""

from __future__ import annotations

import csv
import urllib.parse
from collections.abc import Sequence
from pathlib import Path

import pytest

from autoetl.collect.client import RateLimiter
from autoetl.collect.presets.apt_trade import (
    CSV_NAME,
    SERVICE_PATH,
    apt_trades,
    collect_apt_trades,
)

TEST_KEY = "test-key-1234567890"


def _trade_page(total: int) -> bytes:
    xml = (
        "<response><header><resultCode>000</resultCode><resultMsg>OK</resultMsg></header>"
        "<body><items>"
        "<item><aptNm>가나다아파트</aptNm><dealAmount>82,500</dealAmount>"
        "<dealYear>2024</dealYear><dealMonth>11</dealMonth><floor>7</floor></item>"
        "<item><aptNm>라마바아파트</aptNm><dealAmount>  61,000 </dealAmount>"
        "<dealYear>2024</dealYear><dealMonth>11</dealMonth><floor>3</floor></item>"
        f"</items><numOfRows>10</numOfRows><pageNo>1</pageNo><totalCount>{total}</totalCount>"
        "</body></response>"
    )
    return xml.encode("utf-8")


class QueueTransport:
    """준비한 응답을 순서대로 돌려주고 받은 주소를 기록한다."""

    def __init__(self, responses: Sequence[tuple[int, bytes]]) -> None:
        self.responses = list(responses)
        self.urls: list[str] = []

    def __call__(self, url: str, timeout: float) -> tuple[int, bytes]:
        self.urls.append(url)
        return self.responses.pop(0)


def _query(url: str) -> dict[str, list[str]]:
    return urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)


def _transport(total: int = 2) -> QueueTransport:
    return QueueTransport([(200, _trade_page(total))])


def test_apt_trades_sends_the_documented_parameters() -> None:
    transport = _transport()
    apt_trades("11110", "202411", api_key=TEST_KEY, transport=transport, limiter=RateLimiter(0.0))
    query = _query(transport.urls[0])
    assert query["LAWD_CD"] == ["11110"]
    assert query["DEAL_YMD"] == ["202411"]


def test_apt_trades_calls_the_documented_path() -> None:
    transport = _transport()
    apt_trades("11110", "202411", api_key=TEST_KEY, transport=transport, limiter=RateLimiter(0.0))
    assert urllib.parse.urlsplit(transport.urls[0]).path == SERVICE_PATH


def test_apt_trades_does_not_send_a_data_type() -> None:
    transport = _transport()
    apt_trades("11110", "202411", api_key=TEST_KEY, transport=transport, limiter=RateLimiter(0.0))
    assert "dataType" not in _query(transport.urls[0])


def test_apt_trades_keeps_the_api_field_names() -> None:
    rows = apt_trades(
        "11110", "202411", api_key=TEST_KEY, transport=_transport(), limiter=RateLimiter(0.0)
    )
    assert rows[0]["aptNm"] == "가나다아파트"
    assert rows[0]["dealYear"] == "2024"


def test_apt_trades_keeps_the_amount_text() -> None:
    rows = apt_trades(
        "11110", "202411", api_key=TEST_KEY, transport=_transport(), limiter=RateLimiter(0.0)
    )
    assert rows[0]["dealAmount"] == "82,500"
    assert rows[1]["dealAmount"] == "61,000"


@pytest.mark.parametrize("lawd_cd", ["1111", "111100", "1111a"])
def test_apt_trades_rejects_a_bad_lawd_cd(lawd_cd: str) -> None:
    transport = _transport()
    with pytest.raises(ValueError):
        apt_trades(lawd_cd, "202411", api_key=TEST_KEY, transport=transport)


@pytest.mark.parametrize("deal_ymd", ["20241", "2024411", "202413", "202400", "2024-1"])
def test_apt_trades_rejects_a_bad_deal_ymd(deal_ymd: str) -> None:
    transport = _transport()
    with pytest.raises(ValueError):
        apt_trades("11110", deal_ymd, api_key=TEST_KEY, transport=transport)


def test_collect_apt_trades_writes_one_file_for_every_month(tmp_path: Path) -> None:
    transport = QueueTransport([(200, _trade_page(2)), (200, _trade_page(2))])
    path = collect_apt_trades(
        tmp_path / "out",
        lawd_cd="11110",
        deal_ymds=["202410", "202411"],
        api_key=TEST_KEY,
        transport=transport,
        limiter=RateLimiter(0.0),
    )
    assert path.name == CSV_NAME
    assert len(transport.urls) == 2


def test_collect_apt_trades_writes_the_rows_it_collected(tmp_path: Path) -> None:
    transport = QueueTransport([(200, _trade_page(2)), (200, _trade_page(2))])
    path = collect_apt_trades(
        tmp_path / "out",
        lawd_cd="11110",
        deal_ymds=["202410", "202411"],
        api_key=TEST_KEY,
        transport=transport,
        limiter=RateLimiter(0.0),
    )
    with path.open(encoding="utf-8-sig", newline="") as stream:
        written = list(csv.reader(stream))
    assert len(written) == 5
    assert written[0][0] == "aptNm"


def test_collect_apt_trades_starts_with_a_bom(tmp_path: Path) -> None:
    path = collect_apt_trades(
        tmp_path / "out",
        lawd_cd="11110",
        deal_ymds="202411",
        api_key=TEST_KEY,
        transport=_transport(),
        limiter=RateLimiter(0.0),
    )
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")


def test_collect_apt_trades_accepts_a_padded_single_month(tmp_path: Path) -> None:
    transport = _transport()
    collect_apt_trades(
        tmp_path / "out",
        lawd_cd=" 11110 ",
        deal_ymds=" 202411 ",
        api_key=TEST_KEY,
        transport=transport,
        limiter=RateLimiter(0.0),
    )
    assert _query(transport.urls[0])["DEAL_YMD"] == ["202411"]


def test_collect_apt_trades_keeps_the_key_out_of_the_file(tmp_path: Path) -> None:
    path = collect_apt_trades(
        tmp_path / "out",
        lawd_cd="11110",
        deal_ymds="202411",
        api_key=TEST_KEY,
        transport=_transport(),
        limiter=RateLimiter(0.0),
    )
    assert TEST_KEY not in path.read_text(encoding="utf-8-sig")


def test_collect_apt_trades_blocks_a_formula_cell(tmp_path: Path) -> None:
    xml = (
        "<response><header><resultCode>000</resultCode></header><body><items>"
        "<item><aptNm>=1+1</aptNm></item>"
        "</items><totalCount>1</totalCount></body></response>"
    )
    path = collect_apt_trades(
        tmp_path / "out",
        lawd_cd="11110",
        deal_ymds="202411",
        api_key=TEST_KEY,
        transport=QueueTransport([(200, xml.encode("utf-8"))]),
        limiter=RateLimiter(0.0),
    )
    with path.open(encoding="utf-8-sig", newline="") as stream:
        written = list(csv.reader(stream))
    assert written[1][0] == "'=1+1"
