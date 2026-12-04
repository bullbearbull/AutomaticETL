"""세계은행 프리셋의 테스트 — 가짜 전송만 쓰고 네트워크는 쓰지 않는다."""

from __future__ import annotations

import csv
import json
import urllib.parse
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from autoetl.collect import client as collect_client
from autoetl.collect.client import ApiError, ApiLimitExceeded, RateLimiter, TooManyPagesError
from autoetl.collect.presets import worldbank as worldbank_module
from autoetl.collect.presets.worldbank import (
    BASE_URL,
    COUNTRIES_FILE,
    DATA_FILE,
    DATE_PARAM,
    FORMAT_PARAM,
    INDICATORS_FILE,
    INVALID_RESPONSE,
    JSON_FORMAT,
    LIMIT_STATUS,
    MRNEV_PARAM,
    MRV_PARAM,
    PAGE_PARAM,
    PER_PAGE,
    PER_PAGE_PARAM,
    SERVICE,
    SOURCE_PARAM,
    WorldBankClient,
    collect_worldbank,
    collect_worldbank_countries,
    collect_worldbank_indicators,
)

GDP = "NY.GDP.MKTP.CD"
GDP_NAME = "GDP (current US$)"
POPULATION = "SP.POP.TOTL"
KOREA = "KOR"
KOREA_NAME = "Korea, Rep."
UNITED_STATES = "USA"
ROW_ID = "id"
ROW_VALUE = "value"
ROW_DATE = "date"
ROW_PAGE = "page"
ROW_PAGES = "pages"
ROW_MESSAGE = "message"
ROW_TOPICS = "topics"
ISO3 = "countryiso3code"
ENCODING = "utf-8-sig"
OK = 200
INVALID_CODE = "120"
INVALID_TEXT = "The provided parameter value is not valid"
RATE_LIMITED = 429
#: 쪽 상한을 살피려고 테스트가 줄여 끼우는 쪽 수.
TWO_PAGES = 2
#: 쪽 수를 넘어서는지 보는 18자리·19자리 숫자 글자.
EIGHTEEN_NINES = "9" * 18
NINETEEN_NINES = "9" * 19
#: 사용자 상한(`max_rows`)을 살피는 값 — 2행이면 한 쪽에서 끝난다.
SHORT_ROW_CAP = 2
SERVER_ERROR = 502
_MISSING = object()


def _json(payload: object, status: int = OK) -> tuple[int, bytes]:
    return status, json.dumps(payload, ensure_ascii=False).encode("utf-8")


def _body(rows: object, pages: object = 1, page: int = 1) -> tuple[int, bytes]:
    meta = {ROW_PAGE: page, ROW_PAGES: pages, "per_page": PER_PAGE, "total": 0}
    return _json([meta, rows])


def _literal_body(number: str) -> tuple[int, bytes]:
    """실수 글자를 본문에 그대로 넣는다(`json.dumps`로는 이 지수를 만들 수 없다)."""
    meta = '{"page": 1, "pages": 1, "per_page": 1000, "total": 1}'
    row = f'{{"countryiso3code": "KOR", "date": "1990", "value": {number}}}'
    return OK, f"[{meta}, [{row}]]".encode()


def _data_row(year: str = "2021", value: Any = "1942313560965.9") -> dict[str, Any]:
    return {
        "indicator": {ROW_ID: GDP, ROW_VALUE: GDP_NAME},
        "country": {ROW_ID: "KR", ROW_VALUE: KOREA_NAME},
        ISO3: KOREA,
        ROW_DATE: year,
        ROW_VALUE: value,
        "unit": "",
        "obs_status": "",
        "decimal": 0,
    }


def _indicator_row() -> dict[str, Any]:
    return {
        ROW_ID: GDP,
        "name": GDP_NAME,
        "unit": "",
        "source": {ROW_ID: "2", ROW_VALUE: "World Development Indicators"},
        "sourceNote": "GDP at purchaser's prices",
        "sourceOrganization": "World Bank national accounts data",
        ROW_TOPICS: [
            {ROW_ID: "19", ROW_VALUE: "Climate Change"},
            {ROW_ID: "3", ROW_VALUE: "Economy & Growth"},
        ],
    }


class FakeTransport:
    """준비한 응답을 차례로 돌려주고 받은 주소를 기록한다."""

    def __init__(self, responses: Sequence[tuple[int, bytes]]) -> None:
        self._responses = list(responses)
        self.urls: list[str] = []

    def __call__(self, url: str, timeout: float) -> tuple[int, bytes]:
        self.urls.append(url)
        if not self._responses:
            raise AssertionError("준비하지 않은 추가 요청")
        return self._responses.pop(0)


def _client(transport: FakeTransport) -> WorldBankClient:
    return WorldBankClient(transport=transport, limiter=RateLimiter(0.0))


class CountingLimiter(RateLimiter):
    """`wait()`가 몇 번 불렸는지 세는 간격 제한기."""

    def __init__(self) -> None:
        super().__init__(0.0)
        self.waits = 0

    def wait(self) -> None:
        self.waits += 1
        super().wait()


def _query(url: str) -> dict[str, list[str]]:
    return urllib.parse.parse_qs(urllib.parse.urlsplit(url).query, keep_blank_values=True)


def _pages_called(transport: FakeTransport) -> list[str]:
    return [_query(url)[PAGE_PARAM][0] for url in transport.urls]


def _paths(transport: FakeTransport) -> list[str]:
    return [urllib.parse.urlsplit(url).path for url in transport.urls]


def _csv_rows(path: Path) -> list[list[str]]:
    with path.open(encoding=ENCODING, newline="") as stream:
        return list(csv.reader(stream))


def test_constants_match_the_official_guide() -> None:
    assert SERVICE == "worldbank"
    assert BASE_URL == "https://api.worldbank.org/v2"
    assert PER_PAGE == 1000
    assert JSON_FORMAT == "json"
    assert DATA_FILE == "worldbank_data.csv"
    assert INDICATORS_FILE == "worldbank_indicators.csv"
    assert COUNTRIES_FILE == "worldbank_countries.csv"


def test_the_first_request_is_a_https_get_with_format_per_page_and_page() -> None:
    transport = FakeTransport([_body([_data_row()])])
    _client(transport).data(GDP)
    url = transport.urls[0]
    assert urllib.parse.urlsplit(url).scheme == "https"
    assert url.startswith(f"{BASE_URL}/country/all/indicator/{GDP}?")
    query = _query(url)
    assert query[FORMAT_PARAM] == ["json"]
    assert query[PER_PAGE_PARAM] == [str(PER_PAGE)]
    assert query[PAGE_PARAM] == ["1"]


def test_the_country_path_is_the_one_list_column_joined_with_semicolons() -> None:
    transport = FakeTransport([_body([_data_row()])])
    _client(transport).data(GDP, [f" {KOREA} ", UNITED_STATES])
    assert _paths(transport) == [f"/v2/country/{KOREA};{UNITED_STATES}/indicator/{GDP}"]


def test_a_repeated_country_is_requested_once_in_the_order_given() -> None:
    transport = FakeTransport([_body([_data_row()])])
    _client(transport).data(GDP, [UNITED_STATES, KOREA, UNITED_STATES])
    assert _paths(transport) == [f"/v2/country/{UNITED_STATES};{KOREA}/indicator/{GDP}"]


def test_country_codes_keep_their_case_so_upper_and_lower_are_both_kept() -> None:
    transport = FakeTransport([_body([_data_row()])])
    _client(transport).data(GDP, ["kor", KOREA])
    assert _paths(transport) == [f"/v2/country/kor;{KOREA}/indicator/{GDP}"]


def test_optional_data_arguments_are_left_out_by_default() -> None:
    transport = FakeTransport([_body([_data_row()])])
    _client(transport).data(GDP)
    query = _query(transport.urls[0])
    assert DATE_PARAM not in query
    assert MRV_PARAM not in query
    assert MRNEV_PARAM not in query
    assert SOURCE_PARAM not in query


def test_optional_data_arguments_are_added_when_given() -> None:
    transport = FakeTransport([_body([_data_row()])])
    _client(transport).data(GDP, KOREA, date="2020", source=2)
    query = _query(transport.urls[0])
    assert query[DATE_PARAM] == ["2020"]
    assert query[SOURCE_PARAM] == ["2"]


def test_mrv_and_mrnev_are_added_with_their_numbers() -> None:
    transport = FakeTransport([_body([_data_row()]), _body([_data_row()])])
    client = _client(transport)
    client.data(GDP, KOREA, mrv=5)
    client.data(GDP, KOREA, mrnev=5)
    assert _query(transport.urls[0])[MRV_PARAM] == ["5"]
    assert _query(transport.urls[1])[MRNEV_PARAM] == ["5"]


def test_a_date_range_keeps_its_colon_in_the_url() -> None:
    transport = FakeTransport([_body([_data_row()])])
    _client(transport).data(GDP, KOREA, date="2000:2010")
    assert f"{DATE_PARAM}=2000:2010" in transport.urls[0]


def test_the_indicators_request_uses_the_plain_indicator_path() -> None:
    transport = FakeTransport([_body([_indicator_row()])])
    _client(transport).indicators()
    url = transport.urls[0]
    assert url.startswith(f"{BASE_URL}/indicator?")
    assert SOURCE_PARAM not in _query(url)


def test_the_indicators_request_uses_the_source_path_when_a_source_is_given() -> None:
    transport = FakeTransport([_body([_indicator_row()])])
    _client(transport).indicators(source=2)
    assert transport.urls[0].startswith(f"{BASE_URL}/source/2/indicator?")
    assert _query(transport.urls[0])[PER_PAGE_PARAM] == [str(PER_PAGE)]


def test_the_countries_request_uses_the_country_path() -> None:
    transport = FakeTransport([_body([{ROW_ID: "ABW"}])])
    _client(transport).countries()
    assert transport.urls[0].startswith(f"{BASE_URL}/country?")


def test_the_indicator_outer_whitespace_is_trimmed() -> None:
    transport = FakeTransport([_body([_data_row()])])
    _client(transport).data(f"  {GDP}  ")
    assert _paths(transport) == [f"/v2/country/all/indicator/{GDP}"]


@pytest.mark.parametrize(
    "bad_indicator",
    ["", "   ", "NY GDP", "NY/GDP", "NY?GDP", "NY#GDP", "가", "..", ".GDP", 123, None],
)
def test_an_indicator_outside_the_documented_shape_is_rejected(bad_indicator: object) -> None:
    transport = FakeTransport([])
    client = _client(transport)
    with pytest.raises(ValueError):
        client.data(bad_indicator)  # type: ignore[arg-type]
    assert transport.urls == []


@pytest.mark.parametrize(
    "bad_country",
    ["", "   ", "K", "KORE", "K/R", "K R", "A;S", "한국", 123, None, b"KOR", {"KR": 1}],
)
def test_a_country_outside_the_documented_shape_is_rejected(bad_country: object) -> None:
    transport = FakeTransport([])
    client = _client(transport)
    with pytest.raises(ValueError):
        client.data(GDP, bad_country)  # type: ignore[arg-type]
    assert transport.urls == []


def test_an_empty_country_list_is_rejected_without_a_request() -> None:
    transport = FakeTransport([])
    client = _client(transport)
    with pytest.raises(ValueError):
        client.data(GDP, [])
    assert transport.urls == []


def test_a_bad_country_among_good_ones_sends_nothing() -> None:
    transport = FakeTransport([])
    client = _client(transport)
    with pytest.raises(ValueError):
        client.data(GDP, [KOREA, "K/"])
    assert transport.urls == []


@pytest.mark.parametrize(
    "date",
    [
        "2020",
        "2000:2010",
        "2012M01:2012M08",
        "2013Q1:2013Q4",
        "YTD:2013",
        "2012M12:2013M01",
        "2020:2020",
        "2012M03:2012M03",
    ],
)
def test_a_documented_date_shape_is_accepted(date: str) -> None:
    transport = FakeTransport([_body([_data_row()])])
    _client(transport).data(GDP, KOREA, date=date)
    assert _query(transport.urls[0])[DATE_PARAM] == [date]


@pytest.mark.parametrize(
    "bad_date",
    [
        "2020-01",
        "20",
        "202",
        "202M01",
        "202Q1",
        "2000:202",
        "2012M13",
        "2012M00",
        "2013Q5",
        "2013Q0",
        "2010:2000",
        "2000:2012M01",
        "2013Q1:2014Q1:2015Q1",
        "2012M08:2012M01",
        "2013Q4:2013Q1",
        "YTD",
        "YTD:13",
        "YTD:20130",
        "ytd:2013",
        "2013:YTD",
        "\uff12\uff10\uff12\uff10",
        "",
        2020,
        True,
    ],
)
def test_a_date_outside_the_documented_shape_is_rejected(bad_date: object) -> None:
    transport = FakeTransport([])
    client = _client(transport)
    with pytest.raises(ValueError):
        client.data(GDP, KOREA, date=bad_date)  # type: ignore[arg-type]
    assert transport.urls == []


def test_mrv_and_mrnev_together_are_rejected_without_a_request() -> None:
    transport = FakeTransport([])
    client = _client(transport)
    with pytest.raises(ValueError):
        client.data(GDP, mrv=1, mrnev=1)
    assert transport.urls == []


def test_a_date_with_mrv_is_rejected_without_a_request() -> None:
    transport = FakeTransport([])
    client = _client(transport)
    with pytest.raises(ValueError):
        client.data(GDP, date="2010:2020", mrv=2)
    assert transport.urls == []


def test_a_date_with_mrnev_is_rejected_without_a_request() -> None:
    transport = FakeTransport([])
    client = _client(transport)
    with pytest.raises(ValueError):
        client.data(GDP, date="2020", mrnev=2)
    assert transport.urls == []


@pytest.mark.parametrize(ROW_VALUE, [0, -1, True, 1.0, "3", False])
def test_an_invalid_mrv_is_rejected(value: object) -> None:
    transport = FakeTransport([])
    client = _client(transport)
    with pytest.raises(ValueError):
        client.data(GDP, mrv=value)  # type: ignore[arg-type]
    assert transport.urls == []


@pytest.mark.parametrize(ROW_VALUE, [0, -1, True, 1.0, "3"])
def test_an_invalid_mrnev_is_rejected(value: object) -> None:
    transport = FakeTransport([])
    client = _client(transport)
    with pytest.raises(ValueError):
        client.data(GDP, mrnev=value)  # type: ignore[arg-type]
    assert transport.urls == []


@pytest.mark.parametrize(ROW_VALUE, [0, -1, True, 1.0, "3"])
def test_an_invalid_source_is_rejected(value: object) -> None:
    transport = FakeTransport([])
    client = _client(transport)
    with pytest.raises(ValueError):
        client.data(GDP, source=value)  # type: ignore[arg-type]
    assert transport.urls == []


@pytest.mark.parametrize(ROW_VALUE, [0, -1, True, 1.0, "3"])
def test_an_invalid_max_rows_is_rejected(value: object) -> None:
    transport = FakeTransport([])
    client = _client(transport)
    with pytest.raises(ValueError):
        client.indicators(max_rows=value)  # type: ignore[arg-type]
    assert transport.urls == []
    with pytest.raises(ValueError):
        client.countries(max_rows=value)  # type: ignore[arg-type]
    assert transport.urls == []


def test_an_invalid_source_is_rejected_on_the_indicator_list() -> None:
    transport = FakeTransport([])
    client = _client(transport)
    with pytest.raises(ValueError):
        client.indicators(source=0)
    assert transport.urls == []


def test_pagination_walks_the_page_numbers_until_pages_is_reached() -> None:
    responses = [
        _body([_data_row("2021")], pages=3, page=1),
        _body([_data_row("2020")], pages=3, page=2),
        _body([_data_row("2019")], pages=3, page=3),
    ]
    transport = FakeTransport(responses)
    rows = _client(transport).data(GDP, KOREA)
    assert _pages_called(transport) == ["1", "2", "3"]
    assert len(rows) == 3


def test_pagination_stops_on_an_empty_page() -> None:
    responses = [_body([_data_row()], pages=4, page=1), _body([], pages=4, page=2)]
    transport = FakeTransport(responses)
    rows = _client(transport).data(GDP, KOREA)
    assert _pages_called(transport) == ["1", "2"]
    assert len(rows) == 1


def test_pages_may_come_as_a_plain_digit_string() -> None:
    responses = [_body([_data_row()], pages="2", page=1), _body([], pages="2", page=2)]
    transport = FakeTransport(responses)
    _client(transport).data(GDP, KOREA)
    assert _pages_called(transport) == ["1", "2"]


def test_every_page_request_waits_on_the_limiter() -> None:
    limiter = CountingLimiter()
    responses = [
        _body([{ROW_ID: "A"}], pages=2, page=1),
        _body([{ROW_ID: "B"}], pages=2, page=2),
    ]
    transport = FakeTransport(responses)
    rows = WorldBankClient(transport=transport, limiter=limiter).indicators()
    assert [row[ROW_ID] for row in rows] == ["A", "B"]
    assert limiter.waits == 2


def test_a_null_second_cell_is_an_empty_result() -> None:
    transport = FakeTransport([_body(None, pages=0)])
    rows = _client(transport).data("XX", "XX")
    assert rows == []


def test_max_rows_stops_requesting_and_truncates_the_last_page() -> None:
    responses = [
        _body([{ROW_ID: "A"}, {ROW_ID: "B"}], pages=9, page=1),
        _body([{ROW_ID: "C"}, {ROW_ID: "D"}], pages=9, page=2),
    ]
    transport = FakeTransport(responses)
    rows = _client(transport).indicators(max_rows=3)
    assert _pages_called(transport) == ["1", "2"]
    assert [row[ROW_ID] for row in rows] == ["A", "B", "C"]


def test_max_rows_equal_to_a_page_stops_after_that_page() -> None:
    transport = FakeTransport([_body([{ROW_ID: "A"}, {ROW_ID: "B"}], pages=9)])
    rows = _client(transport).indicators(max_rows=2)
    assert _pages_called(transport) == ["1"]
    assert len(rows) == 2


def test_countries_pages_until_the_last_page() -> None:
    responses = [{ROW_ID: "ABW"}, {ROW_ID: "AFG"}]
    body_one = _json([{ROW_PAGE: 1, ROW_PAGES: 2}, [responses[0]]])
    body_two = _json([{ROW_PAGE: 2, ROW_PAGES: 2}, [responses[1]]])
    transport = FakeTransport([body_one, body_two])
    rows = _client(transport).countries()
    assert _pages_called(transport) == ["1", "2"]
    assert rows == responses


def test_data_rows_flatten_the_indicator_and_country_objects_in_order() -> None:
    transport = FakeTransport([_body([_data_row()])])
    row = _client(transport).data(GDP, KOREA)[0]
    assert list(row) == [
        "indicator_id",
        "indicator_name",
        "country_id",
        "country_name",
        ISO3,
        ROW_DATE,
        ROW_VALUE,
        "unit",
        "obs_status",
        "decimal",
    ]


def test_the_flattened_values_are_the_inner_values() -> None:
    transport = FakeTransport([_body([_data_row()])])
    row = _client(transport).data(GDP, KOREA)[0]
    assert row["indicator_name"] == GDP_NAME
    assert row["country_name"] == KOREA_NAME
    assert row[ISO3] == KOREA


def test_a_number_in_a_data_row_is_kept_as_its_fixed_point_text() -> None:
    body = (
        '[{"page": 1, "pages": 1, "per_page": 1000, "total": 1},'
        ' [{"countryiso3code": "KOR", "date": "1990", "value": 1751045752054.6299}]]'
    )
    transport = FakeTransport([(OK, body.encode("utf-8"))])
    row = _client(transport).data(GDP)[0]
    assert row[ROW_VALUE] == "1751045752054.6299"


@pytest.mark.parametrize("text", ["1e-999999", "1e999999"])
def test_a_huge_exponent_number_is_kept_as_the_text_it_came_as(text: str) -> None:
    transport = FakeTransport([_literal_body(text)])
    row = _client(transport).data(GDP)[0]
    assert row[ROW_VALUE] == text


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1e-30", "0.000000000000000000000000000001"),
        ("1e-31", "1e-31"),
        ("1e30", "1000000000000000000000000000000"),
        ("1e31", "1e31"),
    ],
)
def test_the_fixed_point_bound_is_thirty_digits_of_exponent(text: str, expected: str) -> None:
    transport = FakeTransport([_literal_body(text)])
    row = _client(transport).data(GDP)[0]
    assert row[ROW_VALUE] == expected


def test_a_long_mantissa_is_expanded_when_its_leading_digit_is_in_range() -> None:
    transport = FakeTransport([_literal_body("1.2345e-28")])
    row = _client(transport).data(GDP)[0]
    assert row[ROW_VALUE] == "0.00000000000000000000000000012345"


def test_an_exponent_decimal_cannot_hold_is_invalid_response() -> None:
    body = b'[{"pages": 1}, [{"value": 1e-99999999999999999999}]]'
    transport = FakeTransport([(OK, body)])
    client = _client(transport)
    with pytest.raises(ApiError) as caught:
        client.data(GDP)
    assert caught.value.code == INVALID_RESPONSE
    assert caught.value.message == worldbank_module._UNREADABLE_RESPONSE


def test_a_number_in_a_plain_list_becomes_fixed_point_text_inside_the_json() -> None:
    transport = FakeTransport([_body([{"codes": [1.25]}])])
    row = _client(transport).indicators()[0]
    assert json.loads(row["codes"]) == ["1.25"]


def test_a_number_in_a_nested_object_becomes_fixed_point_text_inside_the_json() -> None:
    country = {ROW_ID: "KR", ROW_VALUE: KOREA_NAME, "extra": {"a": 1.25}}
    transport = FakeTransport([_body([{"country": country}])])
    row = _client(transport).data(GDP, KOREA)[0]
    assert json.loads(row["country_extra"]) == {"a": "1.25"}


def test_a_topic_list_is_joined_with_semicolons() -> None:
    transport = FakeTransport([_body([_indicator_row()])])
    row = _client(transport).indicators()[0]
    assert row[ROW_TOPICS] == "Climate Change; Economy & Growth"
    assert row["source_id"] == "2"
    assert row["source_name"] == "World Development Indicators"


def test_a_plain_list_without_value_objects_becomes_json_text() -> None:
    transport = FakeTransport([_body([{"codes": [1, "a"]}])])
    row = _client(transport).indicators()[0]
    assert row["codes"] == '[1, "a"]'


def test_a_list_whose_value_is_not_text_becomes_json_text() -> None:
    transport = FakeTransport([_body([{ROW_TOPICS: [{ROW_ID: "3", ROW_VALUE: 5}]}])])
    row = _client(transport).indicators()[0]
    assert row[ROW_TOPICS] == '[{"id": "3", "value": 5}]'


def test_an_empty_list_becomes_a_blank_cell() -> None:
    transport = FakeTransport([_body([{ROW_TOPICS: []}])])
    row = _client(transport).indicators()[0]
    assert row[ROW_TOPICS] == ""


def test_a_nested_object_is_written_as_json_text() -> None:
    country = {ROW_ID: "KR", ROW_VALUE: KOREA_NAME, "extra": {"a": 1}, "items": [1]}
    transport = FakeTransport([_body([{"country": country}])])
    row = _client(transport).data(GDP, KOREA)[0]
    assert row["country_extra"] == '{"a": 1}'
    assert row["country_items"] == "[1]"


def test_a_null_value_stays_null_in_the_row() -> None:
    transport = FakeTransport([_body([_data_row(value=None)])])
    row = _client(transport).data(GDP, KOREA)[0]
    assert row[ROW_VALUE] is None


def test_the_default_transport_is_the_shared_urllib_transport(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorded: dict[str, Any] = {}

    def fake_transport(url: str, timeout: float) -> tuple[int, bytes]:
        recorded["url"] = url
        recorded["timeout"] = timeout
        return _body([_data_row()])

    monkeypatch.setattr(worldbank_module, "urllib_transport", fake_transport)
    WorldBankClient(limiter=RateLimiter(0.0)).data(GDP)
    assert recorded["timeout"] == 60.0
    assert str(recorded["url"]).startswith(f"{BASE_URL}/country/all/indicator/{GDP}?")


def test_a_200_message_body_raises_with_its_id_and_value() -> None:
    message = [{ROW_ID: INVALID_CODE, "key": "Invalid value", ROW_VALUE: INVALID_TEXT}]
    transport = FakeTransport([_json([{ROW_MESSAGE: message}])])
    client = _client(transport)
    with pytest.raises(ApiError) as caught:
        client.data(GDP)
    assert type(caught.value) is ApiError
    assert caught.value.code == INVALID_CODE
    assert caught.value.message == INVALID_TEXT
    assert caught.value.status == OK


def test_a_404_message_body_raises_with_its_id_and_value() -> None:
    message = [{ROW_ID: INVALID_CODE, "key": "Invalid value", ROW_VALUE: INVALID_TEXT}]
    transport = FakeTransport([_json([{ROW_MESSAGE: message}], 404)])
    client = _client(transport)
    with pytest.raises(ApiError) as caught:
        client.indicators()
    assert caught.value.code == INVALID_CODE
    assert caught.value.message == INVALID_TEXT
    assert caught.value.status == 404


def test_a_429_message_body_is_a_limit_error() -> None:
    message = [{ROW_ID: INVALID_CODE, ROW_VALUE: INVALID_TEXT}]
    transport = FakeTransport([_json([{ROW_MESSAGE: message}], RATE_LIMITED)])
    client = _client(transport)
    with pytest.raises(ApiLimitExceeded) as caught:
        client.countries()
    assert type(caught.value) is ApiLimitExceeded
    assert caught.value.code == INVALID_CODE
    assert caught.value.status == RATE_LIMITED


def test_a_message_list_that_is_empty_is_not_an_error_shape() -> None:
    payload = [{ROW_PAGE: 1, ROW_PAGES: 0, ROW_MESSAGE: []}, None]
    transport = FakeTransport([_json(payload)])
    rows = _client(transport).data(GDP)
    assert rows == []


def test_a_500_body_with_an_empty_message_list_keeps_the_status() -> None:
    payload: list[object] = [{ROW_MESSAGE: []}, None]
    transport = FakeTransport([_json(payload, 500)])
    client = _client(transport)
    with pytest.raises(ApiError) as caught:
        client.data(GDP)
    assert caught.value.code == "500"
    assert caught.value.message == worldbank_module._UNREADABLE_RESPONSE


def test_a_message_item_that_is_not_an_object_is_not_an_error_shape() -> None:
    payload: list[object] = [{ROW_MESSAGE: ["invalid value"]}, None]
    transport = FakeTransport([_json(payload, 500)])
    client = _client(transport)
    with pytest.raises(ApiError) as caught:
        client.data(GDP)
    assert caught.value.code == "500"


def test_a_message_item_without_a_text_value_is_not_an_error_shape() -> None:
    payload = [{ROW_MESSAGE: [{ROW_ID: INVALID_CODE}]}, None]
    transport = FakeTransport([_json(payload, 500)])
    client = _client(transport)
    with pytest.raises(ApiError) as caught:
        client.data(GDP)
    assert caught.value.code == "500"


def test_a_message_item_with_a_non_text_id_is_not_an_error_shape() -> None:
    payload = [{ROW_MESSAGE: [{ROW_ID: 120, ROW_VALUE: "x"}]}, None]
    transport = FakeTransport([_json(payload, 500)])
    client = _client(transport)
    with pytest.raises(ApiError) as caught:
        client.data(GDP)
    assert caught.value.code == "500"
    assert caught.value.message == worldbank_module._UNREADABLE_RESPONSE


def test_a_429_html_page_is_a_limit_error() -> None:
    transport = FakeTransport([(RATE_LIMITED, b"<html>Too Many Requests</html>")])
    client = _client(transport)
    with pytest.raises(ApiLimitExceeded) as caught:
        client.data(GDP)
    assert type(caught.value) is ApiLimitExceeded
    assert caught.value.code == str(LIMIT_STATUS)
    assert caught.value.status == RATE_LIMITED


def test_a_502_html_page_is_an_api_error_with_the_status() -> None:
    transport = FakeTransport([(SERVER_ERROR, b"<html>server error</html>")])
    client = _client(transport)
    with pytest.raises(ApiError) as caught:
        client.data(GDP)
    assert type(caught.value) is ApiError
    assert caught.value.code == str(SERVER_ERROR)
    assert caught.value.message == worldbank_module._UNREADABLE_RESPONSE
    assert caught.value.status == SERVER_ERROR


def test_a_200_html_page_is_invalid_response() -> None:
    transport = FakeTransport([(OK, b"<html>blocked by the firewall</html>")])
    client = _client(transport)
    with pytest.raises(ApiError) as caught:
        client.data(GDP)
    assert caught.value.code == INVALID_RESPONSE


def test_a_body_that_is_not_utf8_is_invalid_response() -> None:
    transport = FakeTransport([(OK, b"\xff\xfe")])
    client = _client(transport)
    with pytest.raises(ApiError) as caught:
        client.data(GDP)
    assert caught.value.code == INVALID_RESPONSE


def test_a_bad_byte_inside_the_json_shape_is_invalid_response() -> None:
    transport = FakeTransport([(OK, b'[{"pages": 1}, [{"a": "\xff"}]]')])
    client = _client(transport)
    with pytest.raises(ApiError) as caught:
        client.data(GDP)
    assert caught.value.code == INVALID_RESPONSE
    assert caught.value.message == worldbank_module._UNREADABLE_RESPONSE


def test_a_one_cell_array_is_invalid_response() -> None:
    transport = FakeTransport([_json([{ROW_PAGE: 1}])])
    client = _client(transport)
    with pytest.raises(ApiError) as caught:
        client.data(GDP)
    assert caught.value.code == INVALID_RESPONSE
    assert caught.value.message == worldbank_module._BAD_ARRAY


def test_a_three_cell_array_is_invalid_response() -> None:
    transport = FakeTransport([_json([{ROW_PAGE: 1}, [], []])])
    client = _client(transport)
    with pytest.raises(ApiError) as caught:
        client.data(GDP)
    assert caught.value.code == INVALID_RESPONSE
    assert caught.value.message == worldbank_module._BAD_ARRAY


def test_an_object_body_is_invalid_response() -> None:
    transport = FakeTransport([_json({ROW_PAGE: 1, ROW_PAGES: 1})])
    client = _client(transport)
    with pytest.raises(ApiError) as caught:
        client.data(GDP)
    assert caught.value.code == INVALID_RESPONSE


def test_a_first_cell_that_is_not_an_object_is_invalid_response() -> None:
    transport = FakeTransport([_json([[ROW_PAGE, 1], []])])
    client = _client(transport)
    with pytest.raises(ApiError) as caught:
        client.data(GDP)
    assert caught.value.code == INVALID_RESPONSE
    assert caught.value.message == worldbank_module._BAD_FIRST


def test_a_rows_cell_that_is_a_text_is_invalid_response() -> None:
    transport = FakeTransport([_json([{ROW_PAGE: 1, ROW_PAGES: 1}, "rows"])])
    client = _client(transport)
    with pytest.raises(ApiError) as caught:
        client.data(GDP)
    assert caught.value.code == INVALID_RESPONSE
    assert caught.value.message == worldbank_module._BAD_ROWS


def test_a_row_that_is_not_an_object_is_invalid_response() -> None:
    transport = FakeTransport([_body(["문자열 행"])])
    client = _client(transport)
    with pytest.raises(ApiError) as caught:
        client.data(GDP)
    assert caught.value.code == INVALID_RESPONSE
    assert caught.value.message == worldbank_module._BAD_ROW


@pytest.mark.parametrize(ROW_PAGES, [True, -1, "3.0", "\uff13", [1], 1.5, _MISSING])
def test_an_invalid_pages_value_is_invalid_response(pages: object) -> None:
    meta: dict[str, object] = {ROW_PAGE: 1, "per_page": PER_PAGE, "total": 0}
    if pages is not _MISSING:
        meta[ROW_PAGES] = pages
    transport = FakeTransport([_json([meta, []])])
    client = _client(transport)
    with pytest.raises(ApiError) as caught:
        client.data(GDP)
    assert caught.value.code == INVALID_RESPONSE
    assert caught.value.message == worldbank_module._BAD_PAGES


def test_collect_writes_the_data_file_as_bom_csv(tmp_path: Path) -> None:
    transport = FakeTransport([_body([_data_row()])])
    path = collect_worldbank(tmp_path, GDP, transport=transport, limiter=RateLimiter(0.0))
    assert path.name == DATA_FILE
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")


def test_number_text_is_kept_as_it_came(tmp_path: Path) -> None:
    body = (
        '[{"page": 1, "pages": 1, "per_page": 1000, "total": 1},'
        ' [{"countryiso3code": "KOR", "date": "1990", "value": 1751045752054.6299}]]'
    )
    transport = FakeTransport([(OK, body.encode("utf-8"))])
    path = collect_worldbank(tmp_path, GDP, transport=transport, limiter=RateLimiter(0.0))
    rows = _csv_rows(path)
    assert rows[1][rows[0].index(ROW_VALUE)] == "1751045752054.6299"


def test_a_small_negative_number_is_written_without_a_leading_quote(tmp_path: Path) -> None:
    body = (
        '[{"page": 1, "pages": 1, "per_page": 1000, "total": 1},'
        ' [{"countryiso3code": "KOR", "date": "1990", "value": -0.0000001}]]'
    )
    transport = FakeTransport([(OK, body.encode("utf-8"))])
    path = collect_worldbank(tmp_path, GDP, transport=transport, limiter=RateLimiter(0.0))
    rows = _csv_rows(path)
    assert rows[1][rows[0].index(ROW_VALUE)] == "-0.0000001"


def test_an_exponent_number_is_written_as_fixed_point_text(tmp_path: Path) -> None:
    body = (
        '[{"page": 1, "pages": 1, "per_page": 1000, "total": 1},'
        ' [{"countryiso3code": "KOR", "date": "1990", "value": 1.5e-07}]]'
    )
    transport = FakeTransport([(OK, body.encode("utf-8"))])
    path = collect_worldbank(tmp_path, GDP, transport=transport, limiter=RateLimiter(0.0))
    rows = _csv_rows(path)
    assert rows[1][rows[0].index(ROW_VALUE)] == "0.00000015"


def test_a_formula_cell_is_never_executed(tmp_path: Path) -> None:
    transport = FakeTransport([_body([_data_row(value="=1+1")])])
    path = collect_worldbank(tmp_path, GDP, transport=transport, limiter=RateLimiter(0.0))
    rows = _csv_rows(path)
    assert rows[1][rows[0].index(ROW_VALUE)] == "'=1+1"


def test_a_null_value_is_written_as_a_blank_cell(tmp_path: Path) -> None:
    transport = FakeTransport([_body([_data_row(value=None)])])
    path = collect_worldbank(tmp_path, GDP, transport=transport, limiter=RateLimiter(0.0))
    rows = _csv_rows(path)
    assert rows[1][rows[0].index(ROW_VALUE)] == ""


def test_several_indicators_are_joined_and_duplicates_removed(tmp_path: Path) -> None:
    responses = [_body([_data_row("2021")]), _body([_data_row("2020")])]
    transport = FakeTransport(responses)
    path = collect_worldbank(
        tmp_path,
        [GDP, POPULATION, f" {GDP} "],
        KOREA,
        transport=transport,
        limiter=RateLimiter(0.0),
    )
    rows = _csv_rows(path)
    assert len(rows) == 3
    assert _pages_called(transport) == ["1", "1"]
    assert _paths(transport) == [
        f"/v2/country/{KOREA}/indicator/{GDP}",
        f"/v2/country/{KOREA}/indicator/{POPULATION}",
    ]


def test_collect_rejects_a_bad_date_before_the_first_request(tmp_path: Path) -> None:
    transport = FakeTransport([])
    with pytest.raises(ValueError):
        collect_worldbank(
            tmp_path,
            [GDP, POPULATION],
            KOREA,
            date="2020-01",
            transport=transport,
            limiter=RateLimiter(0.0),
        )
    assert transport.urls == []


def test_collect_rejects_a_bad_country_before_the_first_request(tmp_path: Path) -> None:
    transport = FakeTransport([])
    with pytest.raises(ValueError):
        collect_worldbank(
            tmp_path,
            GDP,
            [KOREA, "K"],
            transport=transport,
            limiter=RateLimiter(0.0),
        )
    assert transport.urls == []


def test_collect_rejects_an_empty_indicator_list(tmp_path: Path) -> None:
    transport = FakeTransport([])
    with pytest.raises(ValueError):
        collect_worldbank(tmp_path, [], transport=transport, limiter=RateLimiter(0.0))
    assert transport.urls == []


def test_collect_rejects_a_bad_indicator_among_good_ones(tmp_path: Path) -> None:
    transport = FakeTransport([])
    with pytest.raises(ValueError):
        collect_worldbank(
            tmp_path,
            [GDP, "  "],
            transport=transport,
            limiter=RateLimiter(0.0),
        )
    assert transport.urls == []


def test_collect_worldbank_indicators_writes_its_file(tmp_path: Path) -> None:
    transport = FakeTransport([_body([_indicator_row()])])
    path = collect_worldbank_indicators(
        tmp_path, source=2, transport=transport, limiter=RateLimiter(0.0)
    )
    rows = _csv_rows(path)
    assert path.name == INDICATORS_FILE
    assert rows[0][0] == ROW_ID
    assert rows[1][0] == GDP


def test_collect_worldbank_indicators_honours_max_rows(tmp_path: Path) -> None:
    transport = FakeTransport([_body([{ROW_ID: "A"}, {ROW_ID: "B"}], pages=9)])
    path = collect_worldbank_indicators(
        tmp_path, max_rows=1, transport=transport, limiter=RateLimiter(0.0)
    )
    rows = _csv_rows(path)
    assert len(rows) == 2
    assert _pages_called(transport) == ["1"]


def test_collect_worldbank_countries_writes_its_file(tmp_path: Path) -> None:
    transport = FakeTransport([_body([{ROW_ID: "ABW", "iso2Code": "AW"}])])
    path = collect_worldbank_countries(tmp_path, transport=transport, limiter=RateLimiter(0.0))
    rows = _csv_rows(path)
    assert path.name == COUNTRIES_FILE
    assert rows[0] == [ROW_ID, "iso2Code"]
    assert rows[1] == ["ABW", "AW"]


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
        client.indicators()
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


def test_pagination_collects_two_pages_under_the_page_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(collect_client, "MAX_PAGES", TWO_PAGES)
    responses = [
        _body([{ROW_ID: "A"}], pages=TWO_PAGES, page=1),
        _body([{ROW_ID: "B"}], pages=TWO_PAGES, page=2),
    ]
    transport = FakeTransport(responses)
    rows = _client(transport).indicators()
    assert [row[ROW_ID] for row in rows] == ["A", "B"]
    assert len(transport.urls) == 2


def test_pagination_raises_when_the_page_limit_leaves_pages_over(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(collect_client, "MAX_PAGES", TWO_PAGES)
    transport = FakeTransport([_body([{ROW_ID: "A"}], pages=3, page=1)])
    client = _client(transport)
    with pytest.raises(TooManyPagesError):
        client.indicators()
    assert len(transport.urls) == 1


def test_a_user_row_cap_under_the_limit_is_not_an_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(collect_client, "MAX_PAGES", TWO_PAGES)
    responses = [
        _body([{ROW_ID: "A"}], pages=3, page=1),
        _body([{ROW_ID: "B"}], pages=3, page=2),
    ]
    transport = FakeTransport(responses)
    rows = _client(transport).indicators(max_rows=SHORT_ROW_CAP)
    assert len(rows) == SHORT_ROW_CAP
    assert len(transport.urls) == 2


def test_a_page_number_that_does_not_match_is_invalid_response() -> None:
    responses = [
        _body([{ROW_ID: "A"}], pages=3, page=1),
        _body([{ROW_ID: "B"}], pages=3, page=1),
    ]
    transport = FakeTransport(responses)
    client = _client(transport)
    with pytest.raises(ApiError) as info:
        client.indicators()
    assert info.value.code == INVALID_RESPONSE
    assert len(transport.urls) == 2


def test_a_page_number_on_an_empty_page_is_ignored() -> None:
    responses = [
        _body([{ROW_ID: "A"}], pages=3, page=1),
        _body(None, pages=3, page=0),
    ]
    transport = FakeTransport(responses)
    rows = _client(transport).indicators()
    assert [row[ROW_ID] for row in rows] == ["A"]
    assert len(transport.urls) == 2


def test_a_nineteen_digit_page_count_is_invalid_response() -> None:
    transport = FakeTransport([_body([{ROW_ID: "A"}], pages=NINETEEN_NINES)])
    client = _client(transport)
    with pytest.raises(ApiError) as info:
        client.indicators()
    assert info.value.code == INVALID_RESPONSE


def test_an_eighteen_digit_page_count_raises_too_many_pages() -> None:
    transport = FakeTransport([_body([{ROW_ID: "A"}], pages=EIGHTEEN_NINES)])
    client = _client(transport)
    with pytest.raises(TooManyPagesError):
        client.indicators()
