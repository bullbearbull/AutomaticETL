"""FRED 프리셋의 테스트 — 가짜 전송만 쓰고 네트워크는 쓰지 않는다."""

from __future__ import annotations

import csv
import json
import urllib.parse
from collections.abc import Callable, Sequence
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
from autoetl.collect.presets import fred as fred_module
from autoetl.collect.presets.fred import (
    AGGREGATION_METHODS,
    AGGREGATION_PARAM,
    BASE_URL,
    COUNT_KEY,
    END_PARAM,
    ERROR_CODE,
    ERROR_MESSAGE,
    FILE_TYPE_PARAM,
    FREQUENCIES,
    FREQUENCY_PARAM,
    INVALID_RESPONSE,
    JSON_FILE_TYPE,
    KEY_ENV_VAR,
    KEY_FORMAT_MESSAGE,
    KEY_PARAM,
    LIMIT_PARAM,
    LIMIT_STATUS,
    OBSERVATIONS_FILE,
    OBSERVATIONS_KEY,
    OBSERVATIONS_LIMIT,
    OBSERVATIONS_PATH,
    OFFSET_PARAM,
    SEARCH_FILE,
    SEARCH_LIMIT,
    SEARCH_PATH,
    SEARCH_TEXT_PARAM,
    SERIES_ID_COLUMN,
    SERIES_ID_PARAM,
    SERIESS_KEY,
    SERVICE,
    START_PARAM,
    UNITS,
    UNITS_PARAM,
    FredClient,
    collect_fred,
    collect_fred_search,
)

#: 지어낸 키 — 문서의 예시 키가 아니라 영문 소문자·숫자 32자.
TEST_KEY = "a1b2c3d4e5f6g7h8i9j0k1l2m3n4o5p6"
SERIES = "GNPCA"
OTHER_SERIES = "CPIAUCSL"
SEARCH_WORDS = "monetary service"
ROW_ID = "id"
ROW_DATE = "date"
ROW_VALUE = "value"
RATE_LIMIT_MESSAGE = "Too Many Requests"
MASK = "****"
#: 쪽 상한을 살피려고 테스트가 줄여 끼우는 쪽 수.
TWO_PAGES = 2
#: 응답이 되돌려주는 값이 틀렸는지 보려고 쓰는 지어낸 offset.
WRONG_OFFSET = 5
ENCODING = "utf-8-sig"
FIRST_DATE = "2000-01-01"
SECOND_DATE = "2001-01-01"
THIRD_DATE = "2002-01-01"
_MISSING = object()


def _json(payload: object, status: int = 200) -> tuple[int, bytes]:
    return status, json.dumps(payload, ensure_ascii=False).encode("utf-8")


def _row(date: str = "1929-01-01", value: Any = "1065.9") -> dict[str, Any]:
    return {
        "realtime_start": "2013-08-14",
        "realtime_end": "2013-08-14",
        ROW_DATE: date,
        ROW_VALUE: value,
    }


def _page_body(rows: list[Any], key: str, count: Any = _MISSING) -> dict[str, Any]:
    payload: dict[str, Any] = {key: rows}
    if count is not _MISSING:
        payload[COUNT_KEY] = count
    return payload


def _observations(rows: list[Any], count: Any = _MISSING) -> tuple[int, bytes]:
    return _json(_page_body(rows, OBSERVATIONS_KEY, count))


def _search(rows: list[Any], count: Any = _MISSING) -> tuple[int, bytes]:
    return _json(_page_body(rows, SERIESS_KEY, count))


class FakeTransport:
    """준비한 응답을 순서대로 돌려주고 받은 주소를 기록한다."""

    def __init__(self, responses: Sequence[tuple[int, bytes]]) -> None:
        self._responses = list(responses)
        self.urls: list[str] = []

    def __call__(self, url: str, timeout: float) -> tuple[int, bytes]:
        self.urls.append(url)
        if not self._responses:
            raise AssertionError("준비하지 않은 추가 요청")
        return self._responses.pop(0)


class RaisingTransport:
    """준비한 예외를 그대로 내고 받은 주소를 기록한다."""

    def __init__(self, factory: Callable[[str], Exception]) -> None:
        self._factory = factory
        self.urls: list[str] = []

    def __call__(self, url: str, timeout: float) -> tuple[int, bytes]:
        self.urls.append(url)
        raise self._factory(url)


def _client(transport: FakeTransport | RaisingTransport, key: str = TEST_KEY) -> FredClient:
    return FredClient(key, transport=transport, limiter=RateLimiter(0.0))


def _query(url: str) -> dict[str, list[str]]:
    return urllib.parse.parse_qs(urllib.parse.urlsplit(url).query, keep_blank_values=True)


def _offsets(transport: FakeTransport) -> list[str]:
    return [_query(url)[OFFSET_PARAM][0] for url in transport.urls]


def _series_called(transport: FakeTransport) -> list[str]:
    return [_query(url)[SERIES_ID_PARAM][0] for url in transport.urls]


def _collect(
    out_dir: Path,
    transport: FakeTransport,
    series_ids: str | Sequence[str] = SERIES,
) -> Path:
    return collect_fred(
        out_dir,
        series_ids,
        start=None,
        end=None,
        units=None,
        frequency=None,
        aggregation_method=None,
        auth_key=TEST_KEY,
        transport=transport,
        limiter=RateLimiter(0.0),
    )


def _csv_rows(path: Path) -> list[list[str]]:
    with path.open(encoding=ENCODING, newline="") as stream:
        return list(csv.reader(stream))


def test_constants_match_the_official_guide() -> None:
    assert SERVICE == "fred"
    assert BASE_URL == "https://api.stlouisfed.org/fred"
    assert KEY_ENV_VAR == "AUTOETL_FRED_API_KEY"
    assert KEY_PARAM == "api_key"
    assert OBSERVATIONS_PATH == "/series/observations"
    assert SEARCH_PATH == "/series/search"
    assert OBSERVATIONS_LIMIT == 100000
    assert SEARCH_LIMIT == 1000
    assert len(UNITS) == 9
    assert len(FREQUENCIES) == 16
    assert len(AGGREGATION_METHODS) == 3


def test_the_first_request_is_a_https_get_with_key_format_series_and_page() -> None:
    transport = FakeTransport([_observations([_row()], count=1)])
    _client(transport).observations(SERIES)
    url = transport.urls[0]
    assert url.startswith(f"{BASE_URL}{OBSERVATIONS_PATH}?")
    assert urllib.parse.urlsplit(url).scheme == "https"
    query = _query(url)
    assert query[KEY_PARAM] == [TEST_KEY]
    assert query[FILE_TYPE_PARAM] == [JSON_FILE_TYPE]
    assert query[SERIES_ID_PARAM] == [SERIES]
    assert query[LIMIT_PARAM] == [str(OBSERVATIONS_LIMIT)]
    assert query[OFFSET_PARAM] == ["0"]


def test_optional_observation_arguments_are_left_out_by_default() -> None:
    transport = FakeTransport([_observations([_row()], count=1)])
    _client(transport).observations(SERIES)
    query = _query(transport.urls[0])
    assert START_PARAM not in query
    assert END_PARAM not in query
    assert UNITS_PARAM not in query
    assert FREQUENCY_PARAM not in query
    assert AGGREGATION_PARAM not in query


def test_optional_observation_arguments_are_added_when_given() -> None:
    transport = FakeTransport([_observations([_row()], count=1)])
    _client(transport).observations(
        SERIES,
        start=f" {FIRST_DATE} ",
        end="2020-12-31",
        units="pc1",
        frequency="m",
        aggregation_method="eop",
    )
    query = _query(transport.urls[0])
    assert query[START_PARAM] == [FIRST_DATE]
    assert query[END_PARAM] == ["2020-12-31"]
    assert query[UNITS_PARAM] == ["pc1"]
    assert query[FREQUENCY_PARAM] == ["m"]
    assert query[AGGREGATION_PARAM] == ["eop"]


def test_series_outer_whitespace_is_trimmed() -> None:
    transport = FakeTransport([_observations([_row()], count=1)])
    _client(transport).observations(f"  {SERIES}  ")
    assert _series_called(transport) == [SERIES]


@pytest.mark.parametrize("bad_id", ["", "   ", 123, None])
def test_a_blank_series_id_is_rejected_without_a_request(bad_id: object) -> None:
    transport = FakeTransport([])
    client = _client(transport)
    with pytest.raises(ValueError):
        client.observations(bad_id)  # type: ignore[arg-type]
    assert transport.urls == []


@pytest.mark.parametrize(
    "bad_date",
    [
        "2024-2-01",
        "20240201",
        "2024/02/01",
        "2024-02-30",
        "\uff12\uff10\uff12\uff14-02-03",
        20240201,
    ],
)
def test_a_date_outside_the_documented_shape_is_rejected(bad_date: object) -> None:
    transport = FakeTransport([])
    client = _client(transport)
    with pytest.raises(ValueError):
        client.observations(SERIES, start=bad_date)  # type: ignore[arg-type]
    assert transport.urls == []


def test_an_end_before_the_start_is_rejected() -> None:
    transport = FakeTransport([])
    client = _client(transport)
    with pytest.raises(ValueError):
        client.observations(SERIES, start="2020-01-01", end="2019-12-31")
    assert transport.urls == []


@pytest.mark.parametrize("units", ["Lin", "level", "", 1, True])
def test_an_unknown_units_value_is_rejected(units: object) -> None:
    transport = FakeTransport([])
    client = _client(transport)
    with pytest.raises(ValueError):
        client.observations(SERIES, units=units)  # type: ignore[arg-type]
    assert transport.urls == []


@pytest.mark.parametrize("frequency", ["ww", "monthly", "", 1])
def test_an_unknown_frequency_value_is_rejected(frequency: object) -> None:
    transport = FakeTransport([])
    client = _client(transport)
    with pytest.raises(ValueError):
        client.observations(SERIES, frequency=frequency)  # type: ignore[arg-type]
    assert transport.urls == []


@pytest.mark.parametrize("method", ["average", "", 1])
def test_an_unknown_aggregation_method_is_rejected(method: object) -> None:
    transport = FakeTransport([])
    client = _client(transport)
    with pytest.raises(ValueError):
        client.observations(SERIES, frequency="m", aggregation_method=method)  # type: ignore[arg-type]
    assert transport.urls == []


def test_an_aggregation_method_without_a_frequency_is_rejected() -> None:
    transport = FakeTransport([])
    client = _client(transport)
    with pytest.raises(ValueError):
        client.observations(SERIES, aggregation_method="avg")
    assert transport.urls == []


def test_pagination_walks_the_offsets_until_the_count_is_reached() -> None:
    responses = [
        _observations([_row(FIRST_DATE), _row(SECOND_DATE)], count=6),
        _observations([_row(THIRD_DATE), _row("2003-01-01")], count=6),
        _observations([_row("2004-01-01"), _row("2005-01-01")], count=6),
    ]
    transport = FakeTransport(responses)
    rows = _client(transport).observations(SERIES)
    assert _offsets(transport) == ["0", "2", "4"]
    assert len(rows) == 6


def test_pagination_stops_when_a_page_has_no_rows() -> None:
    responses = [_observations([_row()], count=5), _observations([], count=5)]
    transport = FakeTransport(responses)
    rows = _client(transport).observations(SERIES)
    assert _offsets(transport) == ["0", "1"]
    assert len(rows) == 1


def test_pagination_stops_when_the_offset_reaches_the_count() -> None:
    responses = [
        _observations([_row(FIRST_DATE), _row(SECOND_DATE)], count=3),
        _observations([_row(THIRD_DATE)], count=3),
    ]
    transport = FakeTransport(responses)
    rows = _client(transport).observations(SERIES)
    assert _offsets(transport) == ["0", "2"]
    assert len(rows) == 3


def test_pagination_stops_after_one_page_when_the_count_is_missing() -> None:
    transport = FakeTransport([_observations([_row()])])
    rows = _client(transport).observations(SERIES)
    assert _offsets(transport) == ["0"]
    assert len(rows) == 1


def test_a_count_of_zero_is_accepted() -> None:
    transport = FakeTransport([_observations([], count=0)])
    rows = _client(transport).observations(SERIES)
    assert rows == []


@pytest.mark.parametrize("count", [True, -1, "84", 1.5, [1]])
def test_an_invalid_count_is_invalid_response(count: object) -> None:
    transport = FakeTransport([_observations([_row()], count=count)])
    client = _client(transport)
    with pytest.raises(ApiError) as caught:
        client.observations(SERIES)
    assert caught.value.code == INVALID_RESPONSE


def test_search_request_carries_the_trimmed_text_and_the_search_limit() -> None:
    transport = FakeTransport([_search([{ROW_ID: SERIES}], count=1)])
    _client(transport).search(f"  {SEARCH_WORDS}  ")
    url = transport.urls[0]
    assert url.startswith(f"{BASE_URL}{SEARCH_PATH}?")
    query = _query(url)
    assert query[SEARCH_TEXT_PARAM] == [SEARCH_WORDS]
    assert query[LIMIT_PARAM] == [str(SEARCH_LIMIT)]
    assert query[KEY_PARAM] == [TEST_KEY]
    assert query[FILE_TYPE_PARAM] == [JSON_FILE_TYPE]
    assert f"{SEARCH_TEXT_PARAM}=monetary+service" in url


def test_search_reads_the_seriess_key() -> None:
    result = [{ROW_ID: SERIES, "title": "Real Gross National Product"}]
    transport = FakeTransport([_search(result, count=1)])
    rows = _client(transport).search(SEARCH_WORDS)
    assert rows == result


def test_search_pagination_uses_the_same_offsets() -> None:
    responses = [
        _search([{ROW_ID: "AAA"}, {ROW_ID: "BBB"}], count=4),
        _search([{ROW_ID: "CCC"}, {ROW_ID: "DDD"}], count=4),
    ]
    transport = FakeTransport(responses)
    rows = _client(transport).search(SEARCH_WORDS)
    assert _offsets(transport) == ["0", "2"]
    assert len(rows) == 4


def test_max_rows_stops_requesting_and_truncates_the_last_page() -> None:
    responses = [
        _search([{ROW_ID: "AAA"}, {ROW_ID: "BBB"}], count=9),
        _search([{ROW_ID: "CCC"}, {ROW_ID: "DDD"}], count=9),
    ]
    transport = FakeTransport(responses)
    rows = _client(transport).search(SEARCH_WORDS, max_rows=3)
    assert _offsets(transport) == ["0", "2"]
    assert len(rows) == 3


def test_max_rows_equal_to_a_page_stops_after_that_page() -> None:
    transport = FakeTransport([_search([{ROW_ID: "AAA"}, {ROW_ID: "BBB"}], count=9)])
    rows = _client(transport).search(SEARCH_WORDS, max_rows=2)
    assert _offsets(transport) == ["0"]
    assert len(rows) == 2


@pytest.mark.parametrize("max_rows", [0, -1, True, 1.5, "3", 2.0, False])
def test_an_invalid_max_rows_is_rejected(max_rows: object) -> None:
    transport = FakeTransport([])
    client = _client(transport)
    with pytest.raises(ValueError):
        client.search(SEARCH_WORDS, max_rows=max_rows)  # type: ignore[arg-type]
    assert transport.urls == []


@pytest.mark.parametrize("text", ["", "   ", 5, None])
def test_a_blank_search_text_is_rejected_without_a_request(text: object) -> None:
    transport = FakeTransport([])
    client = _client(transport)
    with pytest.raises(ValueError):
        client.search(text)  # type: ignore[arg-type]
    assert transport.urls == []


@pytest.mark.parametrize(
    "bad_key",
    [TEST_KEY.upper(), TEST_KEY[:31], TEST_KEY + "z", "\uac00" * 32, f" {TEST_KEY[1:]}"],
)
def test_an_api_key_outside_the_documented_shape_is_rejected(bad_key: str) -> None:
    transport = FakeTransport([])
    limiter = RateLimiter(0.0)
    with pytest.raises(ValueError) as caught:
        FredClient(bad_key, transport=transport, limiter=limiter)
    assert caught.value.args[0] == KEY_FORMAT_MESSAGE
    assert bad_key.strip() not in str(caught.value)
    assert transport.urls == []


def test_a_rejected_key_is_never_written_into_the_message() -> None:
    bad_key = "B" * 32
    limiter = RateLimiter(0.0)
    with pytest.raises(ValueError) as caught:
        FredClient(bad_key, limiter=limiter)
    assert bad_key not in str(caught.value)


def test_key_comes_from_the_environment_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(KEY_ENV_VAR, TEST_KEY)
    transport = FakeTransport([_observations([_row()], count=1)])
    client = FredClient(transport=transport, limiter=RateLimiter(0.0))
    client.observations(SERIES)
    assert _query(transport.urls[0])[KEY_PARAM] == [TEST_KEY]


def test_a_missing_key_raises_before_any_request(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(KEY_ENV_VAR, raising=False)
    transport = FakeTransport([])
    limiter = RateLimiter(0.0)
    with pytest.raises(MissingApiKeyError):
        FredClient(transport=transport, limiter=limiter)
    assert transport.urls == []


def test_default_transport_is_the_shared_urllib_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    recorded: dict[str, Any] = {}

    def fake_transport(url: str, timeout: float) -> tuple[int, bytes]:
        recorded["url"] = url
        recorded["timeout"] = timeout
        return _observations([_row()], count=1)

    monkeypatch.setattr(fred_module, "urllib_transport", fake_transport)
    FredClient(TEST_KEY, limiter=RateLimiter(0.0)).observations(SERIES)
    assert recorded["timeout"] == 30.0
    assert _query(str(recorded["url"]))[KEY_PARAM] == [TEST_KEY]


def test_repr_hides_the_key() -> None:
    text = repr(_client(FakeTransport([])))
    assert TEST_KEY not in text
    assert MASK in text


def test_a_connection_error_masks_the_key_in_its_message() -> None:
    transport = RaisingTransport(lambda url: ApiConnectionError(f"연결하지 못했습니다: {url}"))
    client = _client(transport)
    with pytest.raises(ApiConnectionError) as caught:
        client.observations(SERIES)
    text = str(caught.value)
    assert TEST_KEY not in text
    assert MASK in text


def test_an_error_body_that_echoes_the_key_is_masked() -> None:
    message = f"The value for variable api_key is not registered: {TEST_KEY}"
    body = _json({ERROR_CODE: 400, ERROR_MESSAGE: message})
    client = _client(FakeTransport([body]))
    with pytest.raises(ApiError) as caught:
        client.observations(SERIES)
    assert TEST_KEY not in caught.value.message
    assert MASK in caught.value.message


def test_a_400_error_body_keeps_its_code_message_and_status() -> None:
    message = "Bad Request.  Variable api_key is not registered."
    body = _json({ERROR_CODE: 400, ERROR_MESSAGE: message}, 400)
    client = _client(FakeTransport([body]))
    with pytest.raises(ApiError) as caught:
        client.observations(SERIES)
    error = caught.value
    assert type(error) is ApiError
    assert error.code == "400"
    assert error.status == 400
    assert error.message == message


@pytest.mark.parametrize("status", [400, 404, 423, 500])
def test_every_error_body_keeps_its_http_status(status: int) -> None:
    body = _json({ERROR_CODE: status, ERROR_MESSAGE: "Not Found"}, status)
    client = _client(FakeTransport([body]))
    with pytest.raises(ApiError) as caught:
        client.observations(SERIES)
    assert caught.value.status == status


def test_an_error_body_with_http_200_is_still_an_api_error() -> None:
    message = "is not a 32 character alpha-numeric lower-case string."
    body = _json({ERROR_CODE: 400, ERROR_MESSAGE: message})
    client = _client(FakeTransport([body]))
    with pytest.raises(ApiError) as caught:
        client.observations(SERIES)
    assert caught.value.code == "400"
    assert caught.value.status == 200


@pytest.mark.parametrize(("status", "code"), [(429, 429), (200, 429), (429, 400)])
def test_a_limit_response_is_an_api_limit_exceeded(status: int, code: int) -> None:
    body = _json({ERROR_CODE: code, ERROR_MESSAGE: RATE_LIMIT_MESSAGE}, status)
    client = _client(FakeTransport([body]))
    with pytest.raises(ApiLimitExceeded) as caught:
        client.observations(SERIES)
    assert type(caught.value) is ApiLimitExceeded
    assert caught.value.code == str(code)


def test_an_error_shape_without_a_text_message_is_not_used() -> None:
    body = _json({ERROR_CODE: 500, ERROR_MESSAGE: 500}, 500)
    client = _client(FakeTransport([body]))
    with pytest.raises(ApiError) as caught:
        client.observations(SERIES)
    assert type(caught.value) is ApiError
    assert caught.value.code == "500"
    assert caught.value.message == fred_module._UNREADABLE_RESPONSE


def test_a_boolean_error_code_is_not_used_as_the_code() -> None:
    body = _json({ERROR_CODE: True, ERROR_MESSAGE: "x"}, 400)
    client = _client(FakeTransport([body]))
    with pytest.raises(ApiError) as caught:
        client.observations(SERIES)
    assert type(caught.value) is ApiError
    assert caught.value.code == "400"


def test_a_429_html_page_is_a_rate_limit_whatever_the_body_says() -> None:
    body = b"<html>Too Many Requests</html>"
    client = _client(FakeTransport([(LIMIT_STATUS, body)]))
    with pytest.raises(ApiLimitExceeded) as caught:
        client.observations(SERIES)
    assert type(caught.value) is ApiLimitExceeded
    assert caught.value.code == str(LIMIT_STATUS)
    assert caught.value.status == LIMIT_STATUS


def test_a_429_error_body_without_a_text_message_is_still_a_rate_limit() -> None:
    body = _json({ERROR_CODE: LIMIT_STATUS, ERROR_MESSAGE: 5}, LIMIT_STATUS)
    client = _client(FakeTransport([body]))
    with pytest.raises(ApiLimitExceeded) as caught:
        client.observations(SERIES)
    assert type(caught.value) is ApiLimitExceeded
    assert caught.value.status == LIMIT_STATUS


def test_a_500_html_page_becomes_an_api_error_with_the_status() -> None:
    transport = FakeTransport([(500, b"<html>server error</html>")])
    client = _client(transport)
    with pytest.raises(ApiError) as caught:
        client.observations(SERIES)
    assert type(caught.value) is ApiError
    assert caught.value.code == "500"
    assert caught.value.status == 500


def test_a_200_html_page_is_invalid_response() -> None:
    client = _client(FakeTransport([(200, b"<html>blocked by the firewall</html>")]))
    with pytest.raises(ApiError) as caught:
        client.observations(SERIES)
    assert caught.value.code == INVALID_RESPONSE


def test_a_body_that_is_not_utf8_is_invalid_response() -> None:
    client = _client(FakeTransport([(200, b"\xff\xfe")]))
    with pytest.raises(ApiError) as caught:
        client.observations(SERIES)
    assert caught.value.code == INVALID_RESPONSE


def test_a_json_array_body_is_invalid_response() -> None:
    client = _client(FakeTransport([_json([_row()])]))
    with pytest.raises(ApiError) as caught:
        client.observations(SERIES)
    assert caught.value.code == INVALID_RESPONSE


def test_an_observations_list_that_is_not_a_list_is_invalid_response() -> None:
    body = _json({OBSERVATIONS_KEY: {ROW_DATE: FIRST_DATE}})
    client = _client(FakeTransport([body]))
    with pytest.raises(ApiError) as caught:
        client.observations(SERIES)
    assert caught.value.code == INVALID_RESPONSE
    assert OBSERVATIONS_KEY in caught.value.message


def test_a_seriess_list_that_is_not_a_list_is_invalid_response() -> None:
    body = _json({SERIESS_KEY: {ROW_ID: SERIES}})
    client = _client(FakeTransport([body]))
    with pytest.raises(ApiError) as caught:
        client.search(SEARCH_WORDS)
    assert caught.value.code == INVALID_RESPONSE
    assert SERIESS_KEY in caught.value.message


def test_an_observation_row_that_is_not_an_object_is_invalid_response() -> None:
    client = _client(FakeTransport([_observations(["문자열 행"])]))
    with pytest.raises(ApiError) as caught:
        client.observations(SERIES)
    assert caught.value.code == INVALID_RESPONSE
    assert "객체가 아닌" in caught.value.message


def test_a_search_row_that_is_not_an_object_is_invalid_response() -> None:
    client = _client(FakeTransport([_search(["문자열 행"])]))
    with pytest.raises(ApiError) as caught:
        client.search(SEARCH_WORDS)
    assert caught.value.code == INVALID_RESPONSE


def test_rows_keep_their_fields_and_values_as_they_come() -> None:
    row = _row(value=".")
    transport = FakeTransport([_observations([row], count=1)])
    rows = _client(transport).observations(SERIES)
    assert rows == [row]


def test_a_dot_value_stays_a_dot_in_the_csv(tmp_path: Path) -> None:
    transport = FakeTransport([_observations([_row(value=".")], count=1)])
    path = _collect(tmp_path, transport)
    rows = _csv_rows(path)
    assert rows[1][rows[0].index(ROW_VALUE)] == "."


def test_the_series_id_column_comes_first_in_the_csv(tmp_path: Path) -> None:
    transport = FakeTransport([_observations([_row()], count=1)])
    path = _collect(tmp_path, transport)
    header = _csv_rows(path)[0]
    assert header[0] == SERIES_ID_COLUMN
    assert header[1:] == ["realtime_start", "realtime_end", ROW_DATE, ROW_VALUE]


def test_several_series_are_joined_and_duplicates_removed(tmp_path: Path) -> None:
    responses = [
        _observations([_row(FIRST_DATE, "1")], count=1),
        _observations([_row(FIRST_DATE, "2")], count=1),
    ]
    transport = FakeTransport(responses)
    path = _collect(tmp_path, transport, [SERIES, OTHER_SERIES, SERIES])
    rows = _csv_rows(path)
    assert len(rows) == 3
    assert [row[0] for row in rows[1:]] == [SERIES, OTHER_SERIES]
    assert [row[-1] for row in rows[1:]] == ["1", "2"]
    assert _series_called(transport) == [SERIES, OTHER_SERIES]


def test_a_response_series_id_column_does_not_override_the_requested_id(
    tmp_path: Path,
) -> None:
    row = {SERIES_ID_COLUMN: "OTHER", **_row()}
    transport = FakeTransport([_observations([row], count=1)])
    path = _collect(tmp_path, transport)
    rows = _csv_rows(path)
    assert rows[0].count(SERIES_ID_COLUMN) == 1
    assert rows[0][0] == SERIES_ID_COLUMN
    assert rows[1][0] == SERIES


def test_a_single_series_id_string_is_accepted(tmp_path: Path) -> None:
    transport = FakeTransport([_observations([_row()], count=1)])
    path = _collect(tmp_path, transport, SERIES)
    assert _series_called(transport) == [SERIES]
    assert path.exists()


def test_an_empty_series_list_is_rejected_without_a_request(tmp_path: Path) -> None:
    transport = FakeTransport([])
    with pytest.raises(ValueError):
        _collect(tmp_path, transport, [])
    assert transport.urls == []


def test_a_bad_series_id_among_good_ones_sends_nothing(tmp_path: Path) -> None:
    transport = FakeTransport([])
    with pytest.raises(ValueError):
        _collect(tmp_path, transport, [SERIES, "  "])
    assert transport.urls == []


def test_a_bad_date_sends_nothing(tmp_path: Path) -> None:
    transport = FakeTransport([])
    with pytest.raises(ValueError):
        collect_fred(
            tmp_path,
            SERIES,
            start="2024-02-30",
            auth_key=TEST_KEY,
            transport=transport,
            limiter=RateLimiter(0.0),
        )
    assert transport.urls == []


def test_collect_writes_the_observations_file_as_bom_csv(tmp_path: Path) -> None:
    transport = FakeTransport([_observations([_row()], count=1)])
    path = _collect(tmp_path, transport)
    assert path.name == OBSERVATIONS_FILE
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")


def test_a_formula_cell_is_never_executed(tmp_path: Path) -> None:
    transport = FakeTransport([_observations([_row(value="=1+1")], count=1)])
    path = _collect(tmp_path, transport)
    rows = _csv_rows(path)
    assert rows[1][rows[0].index(ROW_VALUE)] == "'=1+1"


def test_the_key_is_only_in_the_url_and_never_in_the_csv(tmp_path: Path) -> None:
    transport = FakeTransport([_observations([_row()], count=1)])
    path = _collect(tmp_path, transport)
    assert TEST_KEY in transport.urls[0]
    assert TEST_KEY not in path.read_text(encoding=ENCODING)


def test_collect_fred_search_writes_the_search_file(tmp_path: Path) -> None:
    transport = FakeTransport([_search([{ROW_ID: SERIES}], count=1)])
    path = collect_fred_search(
        tmp_path,
        SEARCH_WORDS,
        auth_key=TEST_KEY,
        transport=transport,
        limiter=RateLimiter(0.0),
    )
    assert path.name == SEARCH_FILE
    rows = _csv_rows(path)
    assert rows[0] == [ROW_ID]
    assert rows[1] == [SERIES]


def test_collect_fred_search_honours_max_rows(tmp_path: Path) -> None:
    transport = FakeTransport([_search([{ROW_ID: "AAA"}, {ROW_ID: "BBB"}], count=9)])
    path = collect_fred_search(
        tmp_path,
        SEARCH_WORDS,
        max_rows=1,
        auth_key=TEST_KEY,
        transport=transport,
        limiter=RateLimiter(0.0),
    )
    assert len(_csv_rows(path)) == 2
    assert _offsets(transport) == ["0"]


#: 잘린 JSON 본문 — 같은 오류가 나는지 견주는 기준.
TRUNCATED_JSON_BODY = b'{"a":'
#: 깊게 겹친 JSON — 해석기가 재귀 한도에서 멈춘다.
DEEP_JSON_BODY = b"[" * 100_000
#: 5,000자리 정수 — 파이썬 정수 자릿수 제한(기본 4,300자리)이 켜져 있어야 풀리지 않는다.
HUGE_INT_JSON_BODY = b'{"a": ' + b"1" * 5_000 + b"}"


def _json_error_for(body: bytes) -> ApiError:
    """정해진 본문을 받은 수집기가 낸 `ApiError`를 돌려준다."""
    client = _client(FakeTransport([(200, body)]))
    with pytest.raises(ApiError) as info:
        client.observations(SERIES)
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


def _offset_page(rows: list[Any], count: Any, offset: int) -> tuple[int, bytes]:
    """`offset`을 되돌려 싣는 관측값 한 쪽 응답."""
    payload: dict[str, Any] = {OBSERVATIONS_KEY: rows, COUNT_KEY: count, OFFSET_PARAM: offset}
    return _json(payload)


def test_pagination_stops_at_the_page_limit_after_two_requests(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(collect_client, "MAX_PAGES", TWO_PAGES)
    responses = [_offset_page([_row()], 9, 0), _offset_page([_row()], 9, 1)]
    transport = FakeTransport(responses)
    client = _client(transport)
    with pytest.raises(TooManyPagesError):
        client.observations(SERIES)
    assert len(transport.urls) == 2


def test_pagination_collects_two_pages_under_the_page_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(collect_client, "MAX_PAGES", TWO_PAGES)
    responses = [_offset_page([_row()], 2, 0), _offset_page([_row()], 2, 1)]
    transport = FakeTransport(responses)
    rows = _client(transport).observations(SERIES)
    assert len(rows) == 2
    assert len(transport.urls) == 2


def test_an_offset_that_does_not_match_is_invalid_response() -> None:
    responses = [_offset_page([_row()], 9, 0), _offset_page([_row()], 9, WRONG_OFFSET)]
    transport = FakeTransport(responses)
    client = _client(transport)
    with pytest.raises(ApiError) as info:
        client.observations(SERIES)
    assert info.value.code == INVALID_RESPONSE
    assert OFFSET_PARAM in str(info.value)
    assert len(transport.urls) == 2


def test_an_offset_on_an_empty_page_is_ignored() -> None:
    responses = [_offset_page([_row()], 9, 0), _offset_page([], 9, WRONG_OFFSET)]
    transport = FakeTransport(responses)
    rows = _client(transport).observations(SERIES)
    assert len(rows) == 1
    assert len(transport.urls) == 2
