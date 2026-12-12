"""한국은행 ECOS 프리셋의 테스트 — 가짜 전송만 쓰고 네트워크는 쓰지 않는다."""

from __future__ import annotations

import json
import urllib.parse
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from autoetl.collect import client as collect_client
from autoetl.collect.client import (
    ApiConnectionError,
    ApiError,
    ApiLimitExceeded,
    MissingApiKeyError,
    RateLimiter,
    TooManyPagesError,
)
from autoetl.collect.presets import ecos
from autoetl.collect.presets.ecos import (
    KEY_ENV_VAR,
    MESSAGE_CODES,
    ROWS_PER_REQUEST,
    EcosClient,
    collect_ecos,
)

TEST_KEY = "test-key-1234567890"
QUOTED_KEY = "key%2Fwith%20space"
#: 쪽 상한을 살피려고 테스트가 줄여 끼우는 쪽 수.
TWO_PAGES = 2
#: 쪽 수를 넘어서는지 보는 숫자 글자 — 18자리와 19자리.
EIGHTEEN_NINES = "9" * 18
NINETEEN_NINES = "9" * 19


def _json(payload: Mapping[str, Any], status: int = 200) -> tuple[int, bytes]:
    return status, json.dumps(payload, ensure_ascii=False).encode("utf-8")


def _segments(url: str) -> list[str]:
    return urllib.parse.urlsplit(url).path.split("/")[2:]


def _row(time: str = "202401", value: str = "1.5") -> dict[str, Any]:
    return {
        "STAT_CODE": "722Y001",
        "STAT_NAME": "가나다지수",
        "ITEM_CODE1": "0101000",
        "ITEM_NAME1": "가나다 항목",
        "ITEM_CODE2": None,
        "ITEM_NAME2": None,
        "UNIT_NAME": "연%",
        "WGT": None,
        "TIME": time,
        "DATA_VALUE": value,
    }


def _search_payload(rows: Sequence[dict[str, Any]], total: int | None = 1) -> dict[str, Any]:
    section: dict[str, Any] = {"row": list(rows)}
    if total is not None:
        section["list_total_count"] = total
    return {"StatisticSearch": section}


class FakeTransport:
    """서비스별로 준비한 응답을 순서대로 돌려주고 받은 주소를 기록한다."""

    def __init__(self, responses: Mapping[str, Sequence[tuple[int, bytes]]]) -> None:
        self._responses = {name: list(items) for name, items in responses.items()}
        self.urls: list[str] = []

    def __call__(self, url: str, timeout: float) -> tuple[int, bytes]:
        self.urls.append(url)
        service = _segments(url)[0]
        queue = self._responses[service]
        if not queue:
            raise AssertionError(f"준비하지 않은 추가 요청: {service}")
        return queue.pop(0)


class RaisingTransport:
    """준비한 예외를 그대로 내고 받은 주소를 기록한다."""

    def __init__(self, factory: Callable[[str], Exception]) -> None:
        self._factory = factory
        self.urls: list[str] = []

    def __call__(self, url: str, timeout: float) -> tuple[int, bytes]:
        self.urls.append(url)
        raise self._factory(url)


def _client(transport: FakeTransport) -> EcosClient:
    return EcosClient(TEST_KEY, transport=transport, limiter=RateLimiter(0.0))


def _raising_client(factory: Callable[[str], Exception], key: str = TEST_KEY) -> EcosClient:
    return EcosClient(key, transport=RaisingTransport(factory), limiter=RateLimiter(0.0))


def _table_payload() -> dict[str, Any]:
    return {"StatisticTableList": {"list_total_count": 0, "row": []}}


def test_constants_match_the_official_guide() -> None:
    assert ROWS_PER_REQUEST == 1000
    assert MESSAGE_CODES["INFO-200"] == "해당하는 데이터가 없습니다."
    assert MESSAGE_CODES["ERROR-602"].startswith("과도한 OpenAPI호출")


def test_request_url_has_the_documented_shape() -> None:
    transport = FakeTransport({"StatisticSearch": [_json(_search_payload([_row()], 1))]})
    _client(transport).statistic_search("722Y001", "M", "202401", "202402", ("0101000",))
    segments = _segments(transport.urls[0])
    assert transport.urls[0].startswith("https://ecos.bok.or.kr/api/")
    assert segments[0] == "StatisticSearch"
    assert segments[1] == TEST_KEY
    assert segments[2:6] == ["json", "kr", "1", "1000"]
    assert segments[6:] == ["722Y001", "M", "202401", "202402", "0101000"]


def test_url_encodes_the_key_and_a_korean_stat_code() -> None:
    transport = FakeTransport({"StatisticTableList": [_json(_table_payload())]})
    client = EcosClient("key/with space", transport=transport, limiter=RateLimiter(0.0))
    client.statistic_table_list("가나 다")
    segments = _segments(transport.urls[0])
    assert segments[1] == QUOTED_KEY
    assert segments[6] == "%EA%B0%80%EB%82%98%20%EB%8B%A4"


def test_client_reads_the_key_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(KEY_ENV_VAR, TEST_KEY)
    transport = FakeTransport({"KeyStatisticList": [_json({"KeyStatisticList": {"row": []}})]})
    EcosClient(transport=transport, limiter=RateLimiter(0.0)).key_statistic_list()
    assert _segments(transport.urls[0])[1] == TEST_KEY


def test_client_without_a_key_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(KEY_ENV_VAR, raising=False)
    with pytest.raises(MissingApiKeyError) as info:
        EcosClient()
    assert KEY_ENV_VAR in str(info.value)


def test_client_keeps_the_key_out_of_repr_and_str() -> None:
    client = _client(FakeTransport({}))
    assert TEST_KEY not in repr(client)
    assert TEST_KEY not in str(client)


def test_search_collects_every_page(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ecos, "ROWS_PER_REQUEST", 10)
    pages = [
        _json(_search_payload([_row()] * 10, 25)),
        _json(_search_payload([_row()] * 10, 25)),
        _json(_search_payload([_row()] * 5, 25)),
    ]
    transport = FakeTransport({"StatisticSearch": pages})
    rows = _client(transport).statistic_search("722Y001", "M", "202401", "202412")
    assert len(rows) == 25
    assert len(transport.urls) == 3
    assert [part[4] for part in map(_segments, transport.urls)] == ["1", "11", "21"]
    assert [part[5] for part in map(_segments, transport.urls)] == ["10", "20", "30"]


def test_search_sends_one_request_without_a_total_count() -> None:
    transport = FakeTransport({"StatisticSearch": [_json(_search_payload([_row()], None))]})
    rows = _client(transport).statistic_search("722Y001", "M", "202401", "202412")
    assert len(rows) == 1
    assert len(transport.urls) == 1


def test_search_reads_a_string_total_count() -> None:
    payload = {"StatisticSearch": {"list_total_count": "1", "row": [_row()]}}
    transport = FakeTransport({"StatisticSearch": [_json(payload)]})
    rows = _client(transport).statistic_search("722Y001", "M", "202401", "202401")
    assert len(rows) == 1
    assert len(transport.urls) == 1


def test_search_ignores_a_boolean_total_count() -> None:
    payload = {"StatisticSearch": {"list_total_count": True, "row": [_row()]}}
    transport = FakeTransport({"StatisticSearch": [_json(payload)]})
    rows = _client(transport).statistic_search("722Y001", "M", "202401", "202412")
    assert len(rows) == 1
    assert len(transport.urls) == 1


def test_int_field_reads_only_ascii_digits() -> None:
    assert ecos._int_field({"list_total_count": "²"}, "list_total_count") is None
    assert ecos._int_field({"list_total_count": "2"}, "list_total_count") == 2
    assert ecos._int_field({"list_total_count": 2}, "list_total_count") == 2


def test_search_ignores_a_superscript_total_count() -> None:
    payload = {"StatisticSearch": {"list_total_count": "²", "row": [_row()]}}
    transport = FakeTransport({"StatisticSearch": [_json(payload)]})
    rows = _client(transport).statistic_search("722Y001", "M", "202401", "202401")
    assert len(rows) == 1
    assert len(transport.urls) == 1


def test_search_skips_entries_that_are_not_objects() -> None:
    payload = {"StatisticSearch": {"list_total_count": 2, "row": ["값", 1]}}
    transport = FakeTransport({"StatisticSearch": [_json(payload)]})
    rows = _client(transport).statistic_search("722Y001", "M", "202401", "202412")
    assert rows == []
    assert len(transport.urls) == 1


def test_search_rejects_a_non_list_row_without_a_total_count() -> None:
    transport = FakeTransport({"StatisticSearch": [_json({"StatisticSearch": {"row": 3}})]})
    client = _client(transport)
    with pytest.raises(ApiError) as info:
        client.statistic_search("722Y001", "M", "202401", "202401")
    assert info.value.code == "invalid-response"


@pytest.mark.parametrize("row", [2, "값"])
def test_search_rejects_a_non_list_row_when_rows_are_expected(row: Any) -> None:
    payload = {"StatisticSearch": {"list_total_count": 2, "row": row}}
    transport = FakeTransport({"StatisticSearch": [_json(payload)]})
    client = _client(transport)
    with pytest.raises(ApiError) as info:
        client.statistic_search("722Y001", "M", "202401", "202401")
    assert info.value.code == "invalid-response"


def test_search_rejects_a_missing_row_when_rows_are_expected() -> None:
    payload = {"StatisticSearch": {"list_total_count": 5}}
    transport = FakeTransport({"StatisticSearch": [_json(payload)]})
    client = _client(transport)
    with pytest.raises(ApiError) as info:
        client.statistic_search("722Y001", "M", "202401", "202401")
    assert info.value.code == "invalid-response"


def test_search_returns_empty_list_when_the_total_count_is_zero() -> None:
    payload = {"StatisticSearch": {"list_total_count": 0}}
    transport = FakeTransport({"StatisticSearch": [_json(payload)]})
    rows = _client(transport).statistic_search("722Y001", "M", "202401", "202401")
    assert rows == []
    assert len(transport.urls) == 1


def test_search_keeps_the_documented_fields_and_values() -> None:
    transport = FakeTransport({"StatisticSearch": [_json(_search_payload([_row()], 1))]})
    rows = _client(transport).statistic_search("722Y001", "M", "202401", "202401")
    assert rows[0]["DATA_VALUE"] == "1.5"
    assert rows[0]["ITEM_CODE2"] is None
    assert rows[0]["UNIT_NAME"] == "연%"


def test_search_returns_empty_list_when_no_data() -> None:
    payload = {"RESULT": {"CODE": "INFO-200", "MESSAGE": "해당하는 데이터가 없습니다."}}
    transport = FakeTransport({"StatisticSearch": [_json(payload)]})
    rows = _client(transport).statistic_search("722Y001", "M", "202401", "202401")
    assert rows == []
    assert len(transport.urls) == 1


def test_search_raises_limit_exceeded() -> None:
    payload = {"RESULT": {"CODE": "ERROR-602", "MESSAGE": "과도한 호출"}}
    transport = FakeTransport({"StatisticSearch": [_json(payload)]})
    client = _client(transport)
    with pytest.raises(ApiLimitExceeded) as info:
        client.statistic_search("722Y001", "M", "202401", "202401")
    assert info.value.code == "ERROR-602"


def test_search_raises_for_an_invalid_key() -> None:
    payload = {"RESULT": {"CODE": "INFO-100", "MESSAGE": "인증키가 유효하지 않습니다."}}
    transport = FakeTransport({"StatisticSearch": [_json(payload)]})
    client = _client(transport)
    with pytest.raises(ApiError) as info:
        client.statistic_search("722Y001", "M", "202401", "202401")
    assert info.value.code == "INFO-100"


def test_search_falls_back_to_the_guide_message() -> None:
    payload = {"RESULT": {"CODE": "ERROR-400", "MESSAGE": "  "}}
    transport = FakeTransport({"StatisticSearch": [_json(payload)]})
    client = _client(transport)
    with pytest.raises(ApiError) as info:
        client.statistic_search("722Y001", "M", "202401", "202401")
    assert info.value.message == MESSAGE_CODES["ERROR-400"]


def test_search_rejects_a_result_without_a_code() -> None:
    transport = FakeTransport({"StatisticSearch": [_json({"RESULT": {"MESSAGE": "x"}})]})
    client = _client(transport)
    with pytest.raises(ApiError) as info:
        client.statistic_search("722Y001", "M", "202401", "202401")
    assert info.value.code == "invalid-response"


def test_search_rejects_a_non_string_result_code() -> None:
    transport = FakeTransport({"StatisticSearch": [_json({"RESULT": {"CODE": 200}})]})
    client = _client(transport)
    with pytest.raises(ApiError) as info:
        client.statistic_search("722Y001", "M", "202401", "202401")
    assert info.value.code == "invalid-response"


def test_search_rejects_a_response_without_the_service_section() -> None:
    transport = FakeTransport({"StatisticSearch": [_json({"Result": {"row": []}})]})
    client = _client(transport)
    with pytest.raises(ApiError) as info:
        client.statistic_search("722Y001", "M", "202401", "202401")
    assert info.value.code == "invalid-response"


def test_search_raises_for_a_non_json_body() -> None:
    transport = FakeTransport({"StatisticSearch": [(200, b"not json")]})
    client = _client(transport)
    with pytest.raises(ApiError) as info:
        client.statistic_search("722Y001", "M", "202401", "202401")
    assert info.value.code == "invalid-response"


def test_search_rejects_a_json_array_body() -> None:
    transport = FakeTransport({"StatisticSearch": [(200, b"[1, 2]")]})
    client = _client(transport)
    with pytest.raises(ApiError) as info:
        client.statistic_search("722Y001", "M", "202401", "202401")
    assert info.value.code == "invalid-response"


def test_search_raises_for_an_unreadable_http_error() -> None:
    transport = FakeTransport({"StatisticSearch": [(500, b"<html>error</html>")]})
    client = _client(transport)
    with pytest.raises(ApiError) as info:
        client.statistic_search("722Y001", "M", "202401", "202401")
    assert info.value.status == 500


def test_search_prefers_the_body_code_on_an_http_error() -> None:
    payload = {"RESULT": {"CODE": "ERROR-500", "MESSAGE": "서버 오류입니다."}}
    transport = FakeTransport({"StatisticSearch": [_json(payload, status=500)]})
    client = _client(transport)
    with pytest.raises(ApiError) as info:
        client.statistic_search("722Y001", "M", "202401", "202401")
    assert info.value.code == "ERROR-500"
    assert info.value.status == 500


def test_search_uses_the_http_status_without_a_body_code() -> None:
    payload = {"RESULT": {"MESSAGE": "서버 오류입니다."}}
    transport = FakeTransport({"StatisticSearch": [_json(payload, status=500)]})
    client = _client(transport)
    with pytest.raises(ApiError) as info:
        client.statistic_search("722Y001", "M", "202401", "202401")
    assert info.value.code == "500"


def _echo_url_message(prefix: str, key: str) -> str:
    return f"{prefix} https://ecos.bok.or.kr/api/StatisticSearch/{key}/json/kr/1/1000"


def test_search_masks_the_key_in_the_result_message() -> None:
    payload = {
        "RESULT": {"CODE": "ERROR-100", "MESSAGE": _echo_url_message("다시 보내세요:", TEST_KEY)}
    }
    transport = FakeTransport({"StatisticSearch": [_json(payload)]})
    client = _client(transport)
    with pytest.raises(ApiError) as info:
        client.statistic_search("722Y001", "M", "202401", "202401")
    assert TEST_KEY not in str(info.value)
    assert "****" in info.value.message


def test_search_masks_the_encoded_key_in_the_result_message() -> None:
    message = _echo_url_message("다시 보내세요:", QUOTED_KEY)
    payload = {"RESULT": {"CODE": "ERROR-100", "MESSAGE": message}}
    transport = FakeTransport({"StatisticSearch": [_json(payload)]})
    client = EcosClient("key/with space", transport=transport, limiter=RateLimiter(0.0))
    with pytest.raises(ApiError) as info:
        client.statistic_search("722Y001", "M", "202401", "202401")
    assert QUOTED_KEY not in str(info.value)
    assert "****" in info.value.message


def test_search_masks_the_key_in_a_limit_message() -> None:
    payload = {
        "RESULT": {"CODE": "ERROR-602", "MESSAGE": _echo_url_message("호출 한도:", TEST_KEY)}
    }
    transport = FakeTransport({"StatisticSearch": [_json(payload)]})
    client = _client(transport)
    with pytest.raises(ApiLimitExceeded) as info:
        client.statistic_search("722Y001", "M", "202401", "202401")
    assert TEST_KEY not in str(info.value)
    assert "****" in info.value.message


@pytest.mark.parametrize(
    ("cycle", "period"),
    [
        ("A", "2020"),
        ("S", "2020S1"),
        ("Q", "2020Q1"),
        ("M", "202001"),
        ("SM", "202001S1"),
        ("D", "20200101"),
    ],
)
def test_search_accepts_every_documented_cycle(cycle: str, period: str) -> None:
    transport = FakeTransport({"StatisticSearch": [_json(_search_payload([_row()], 1))]})
    _client(transport).statistic_search("722Y001", cycle, period, period)
    assert _segments(transport.urls[0])[7] == cycle
    assert _segments(transport.urls[0])[8] == period


@pytest.mark.parametrize(
    ("cycle", "period"),
    [
        ("X", "2020"),
        ("M", "2024"),
        ("M", "202413"),
        ("Q", "2024Q5"),
        ("S", "2024S3"),
        ("SM", "202401S3"),
        ("D", "20240231"),
        ("D", "20241301"),
    ],
)
def test_search_rejects_a_bad_period(cycle: str, period: str) -> None:
    client = _client(FakeTransport({}))
    with pytest.raises(ValueError):
        client.statistic_search("722Y001", cycle, period, period)


@pytest.mark.parametrize("stat_code", ["", "   "])
def test_search_rejects_a_blank_stat_code(stat_code: str) -> None:
    client = _client(FakeTransport({}))
    with pytest.raises(ValueError):
        client.statistic_search(stat_code, "M", "202401", "202401")


def test_search_rejects_more_than_four_item_codes() -> None:
    client = _client(FakeTransport({}))
    with pytest.raises(ValueError):
        client.statistic_search("722Y001", "M", "202401", "202401", ("A", "B", "C", "D", "E"))


def test_search_rejects_a_gap_between_item_codes() -> None:
    client = _client(FakeTransport({}))
    with pytest.raises(ValueError):
        client.statistic_search("722Y001", "M", "202401", "202401", ("A", "", "C"))


def test_search_omits_empty_trailing_item_codes() -> None:
    transport = FakeTransport({"StatisticSearch": [_json(_search_payload([_row()], 1))]})
    _client(transport).statistic_search("722Y001", "M", "202401", "202401", ("0101000", "", " "))
    assert _segments(transport.urls[0])[6:] == ["722Y001", "M", "202401", "202401", "0101000"]


def test_search_sends_four_item_codes() -> None:
    transport = FakeTransport({"StatisticSearch": [_json(_search_payload([_row()], 1))]})
    _client(transport).statistic_search("722Y001", "M", "202401", "202401", ("A", "B", "C", "D"))
    assert _segments(transport.urls[0])[10:] == ["A", "B", "C", "D"]


def test_search_drops_a_trailing_blank_after_four_item_codes() -> None:
    transport = FakeTransport({"StatisticSearch": [_json(_search_payload([_row()], 1))]})
    _client(transport).statistic_search(
        "722Y001", "M", "202401", "202401", ("A", "B", "C", "D", "")
    )
    assert _segments(transport.urls[0])[10:] == ["A", "B", "C", "D"]


def test_table_list_omits_the_optional_stat_code() -> None:
    transport = FakeTransport({"StatisticTableList": [_json(_table_payload())]})
    rows = _client(transport).statistic_table_list()
    assert rows == []
    assert _segments(transport.urls[0])[6:] == []


def test_table_list_sends_the_stat_code() -> None:
    payload = {"StatisticTableList": {"list_total_count": 1, "row": [{"STAT_CODE": "102Y004"}]}}
    transport = FakeTransport({"StatisticTableList": [_json(payload)]})
    rows = _client(transport).statistic_table_list("102Y004")
    assert _segments(transport.urls[0])[6] == "102Y004"
    assert rows[0]["STAT_CODE"] == "102Y004"


def test_table_list_rejects_a_blank_stat_code() -> None:
    client = _client(FakeTransport({}))
    with pytest.raises(ValueError):
        client.statistic_table_list(" ")


def test_item_list_sends_the_stat_code() -> None:
    row = {"STAT_CODE": "102Y004", "ITEM_CODE": "ABA1", "CYCLE": "M"}
    payload = {"StatisticItemList": {"list_total_count": 1, "row": [row]}}
    transport = FakeTransport({"StatisticItemList": [_json(payload)]})
    rows = _client(transport).statistic_item_list("102Y004")
    assert _segments(transport.urls[0])[0] == "StatisticItemList"
    assert _segments(transport.urls[0])[6] == "102Y004"
    assert rows[0]["ITEM_CODE"] == "ABA1"


def test_item_list_rejects_a_blank_stat_code() -> None:
    client = _client(FakeTransport({}))
    with pytest.raises(ValueError):
        client.statistic_item_list("")


def test_key_statistic_list_requests_without_extra_arguments() -> None:
    row = {"CLASS_NAME": "통화량", "KEYSTAT_NAME": "M1", "DATA_VALUE": "1", "CYCLE": "202401"}
    payload = {"KeyStatisticList": {"list_total_count": 1, "row_count": 1, "row": [row]}}
    transport = FakeTransport({"KeyStatisticList": [_json(payload)]})
    rows = _client(transport).key_statistic_list()
    assert _segments(transport.urls[0])[6:] == []
    assert rows[0]["CLASS_NAME"] == "통화량"


def _write(tmp_path: Path, transport: FakeTransport) -> Path:
    return collect_ecos(
        tmp_path / "out",
        stat_code="722Y001",
        cycle="M",
        start="202401",
        end="202403",
        api_key=TEST_KEY,
        transport=transport,
        limiter=RateLimiter(0.0),
    )


def test_collect_ecos_writes_the_csv_file(tmp_path: Path) -> None:
    transport = FakeTransport({"StatisticSearch": [_json(_search_payload([_row()], 1))]})
    path = _write(tmp_path, transport)
    assert path.name == "ecos_statistics.csv"
    assert path.is_file()


def test_collect_ecos_writes_a_bom_and_the_rows(tmp_path: Path) -> None:
    transport = FakeTransport({"StatisticSearch": [_json(_search_payload([_row()], 1))]})
    data = _write(tmp_path, transport).read_bytes()
    assert data.startswith(b"\xef\xbb\xbf")
    assert "가나다지수" in data.decode("utf-8-sig")


def test_collect_ecos_guards_formula_cells(tmp_path: Path) -> None:
    payload = _search_payload([_row(value="=1+1")], 1)
    transport = FakeTransport({"StatisticSearch": [_json(payload)]})
    text = _write(tmp_path, transport).read_text(encoding="utf-8-sig")
    assert "'=1+1" in text


def test_collect_ecos_keeps_the_key_out_of_the_file(tmp_path: Path) -> None:
    transport = FakeTransport({"StatisticSearch": [_json(_search_payload([_row()], 1))]})
    text = _write(tmp_path, transport).read_text(encoding="utf-8-sig")
    assert TEST_KEY not in text
    assert _segments(transport.urls[0])[1] == TEST_KEY


def test_connection_error_masks_the_key() -> None:
    client = _raising_client(lambda url: ApiConnectionError(f"연결하지 못했습니다: {url}"))
    with pytest.raises(ApiConnectionError) as info:
        client.key_statistic_list()
    assert TEST_KEY not in str(info.value)
    assert TEST_KEY not in repr(info.value)
    assert info.value.__cause__ is None


def test_connection_error_masks_the_encoded_key() -> None:
    client = _raising_client(lambda url: ApiConnectionError(f"연결하지 못했습니다: {url}"), "/ k")
    with pytest.raises(ApiConnectionError) as info:
        client.key_statistic_list()
    assert "%2F%20k" not in str(info.value)
    assert "****" in str(info.value)


def test_api_error_from_the_transport_masks_the_key() -> None:
    client = _raising_client(lambda url: ApiError("ecos", "ERROR-500", f"실패: {url}"))
    with pytest.raises(ApiError) as info:
        client.key_statistic_list()
    assert TEST_KEY not in str(info.value)
    assert info.value.code == "ERROR-500"


def test_limit_error_from_the_transport_keeps_its_type() -> None:
    client = _raising_client(lambda url: ApiLimitExceeded("ecos", "ERROR-602", f"실패: {url}"))
    with pytest.raises(ApiLimitExceeded) as info:
        client.key_statistic_list()
    assert TEST_KEY not in str(info.value)


#: 잘린 JSON 본문 — 같은 오류가 나는지 견주는 기준.
TRUNCATED_JSON_BODY = b'{"a":'
#: 깊게 겹친 JSON — 해석기가 재귀 한도에서 멈춘다.
DEEP_JSON_BODY = b"[" * 100_000
#: 5,000자리 정수 — 파이썬 정수 자릿수 제한(기본 4,300자리)이 켜져 있어야 풀리지 않는다.
HUGE_INT_JSON_BODY = b'{"a": ' + b"1" * 5_000 + b"}"


def _json_error_for(body: bytes) -> ApiError:
    """정해진 본문을 받은 수집기가 낸 `ApiError`를 돌려준다."""
    client = _client(FakeTransport({"StatisticSearch": [(200, body)]}))
    with pytest.raises(ApiError) as info:
        client.statistic_search("722Y001", "M", "202401", "202401")
    return info.value


def test_a_deep_json_body_gives_the_same_error_as_a_truncated_one() -> None:
    expected = _json_error_for(TRUNCATED_JSON_BODY)
    caught = _json_error_for(DEEP_JSON_BODY)
    assert type(caught) is type(expected)
    assert caught.code == expected.code
    assert caught.message == expected.message


@pytest.mark.usefixtures("int_digit_limit")
def test_a_huge_int_json_body_gives_the_same_error_as_a_truncated_one() -> None:
    expected = _json_error_for(TRUNCATED_JSON_BODY)
    caught = _json_error_for(HUGE_INT_JSON_BODY)
    assert type(caught) is type(expected)
    assert caught.code == expected.code
    assert caught.message == expected.message


def test_search_masks_the_plus_encoded_key_in_the_result_message() -> None:
    encoded = urllib.parse.quote_plus("key/with space")
    message = _echo_url_message("다시 보내세요:", encoded)
    payload = {"RESULT": {"CODE": "ERROR-100", "MESSAGE": message}}
    transport = FakeTransport({"StatisticSearch": [_json(payload)]})
    client = EcosClient("key/with space", transport=transport, limiter=RateLimiter(0.0))
    with pytest.raises(ApiError) as info:
        client.statistic_search("722Y001", "M", "202401", "202401")
    assert encoded not in str(info.value)
    assert "****" in info.value.message


def test_search_collects_two_pages_under_the_page_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ecos, "ROWS_PER_REQUEST", 10)
    monkeypatch.setattr(collect_client, "MAX_PAGES", TWO_PAGES)
    pages = [
        _json(_search_payload([_row()] * 10, 20)),
        _json(_search_payload([_row()] * 10, 20)),
    ]
    transport = FakeTransport({"StatisticSearch": pages})
    rows = _client(transport).statistic_search("722Y001", "M", "202401", "202412")
    assert len(rows) == 20
    assert len(transport.urls) == 2


def test_search_raises_when_the_page_limit_leaves_pages_over(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ecos, "ROWS_PER_REQUEST", 10)
    monkeypatch.setattr(collect_client, "MAX_PAGES", TWO_PAGES)
    transport = FakeTransport({"StatisticSearch": [_json(_search_payload([_row()] * 10, 25))]})
    client = _client(transport)
    with pytest.raises(TooManyPagesError):
        client.statistic_search("722Y001", "M", "202401", "202412")
    assert len(transport.urls) == 1


def test_search_stops_after_a_total_count_too_long_to_read() -> None:
    payload = {"StatisticSearch": {"list_total_count": NINETEEN_NINES, "row": [_row()]}}
    transport = FakeTransport({"StatisticSearch": [_json(payload)]})
    rows = _client(transport).statistic_search("722Y001", "M", "202401", "202412")
    assert len(rows) == 1
    assert len(transport.urls) == 1


def test_search_raises_for_an_eighteen_digit_total_count() -> None:
    payload = {"StatisticSearch": {"list_total_count": EIGHTEEN_NINES, "row": [_row()]}}
    transport = FakeTransport({"StatisticSearch": [_json(payload)]})
    client = _client(transport)
    with pytest.raises(TooManyPagesError):
        client.statistic_search("722Y001", "M", "202401", "202412")
