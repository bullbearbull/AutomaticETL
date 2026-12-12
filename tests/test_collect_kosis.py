"""KOSIS 프리셋의 테스트 — 가짜 전송만 쓰고 네트워크는 쓰지 않는다."""

from __future__ import annotations

import json
import urllib.parse
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest

from autoetl.collect.client import (
    ApiConnectionError,
    ApiError,
    ApiLimitExceeded,
    MissingApiKeyError,
    RateLimiter,
)
from autoetl.collect.presets import kosis
from autoetl.collect.presets.kosis import (
    BASE_URL,
    CODE_SEPARATOR,
    ERROR_CODES,
    KEY_ENV_VAR,
    SERVICE,
    KosisClient,
    KosisQuery,
    collect_kosis,
)

TEST_KEY = "test-key-1234567890"
SYMBOL_KEY = "ab+cd/ef=gh"
ENCODED_KEY = urllib.parse.quote(SYMBOL_KEY, safe="")
API_KEY_FIELD = "apiKey"
ITM_ID_FIELD = "itmId"
TBL_FIELD = "TBL_ID"
TBL_ID = "DT_1IN1502"
VIEW_CD = "MT_ZTITLE"
CSV_ENCODING = "utf-8-sig"
VALUE = "1,234.5"
PERIOD_COLUMN = "period"
VALUE_COLUMN = "value"
START_FIELD = "startPrdDe"
END_FIELD = "endPrdDe"
LATEST_FIELD = "newEstPrdCnt"
INTERVAL_FIELD = "prdInterval"
OBJ_L1_FIELD = "objL1"


def _json(payload: object, status: int = 200) -> tuple[int, bytes]:
    return status, json.dumps(payload, ensure_ascii=False).encode("utf-8")


def _query(url: str) -> dict[str, list[str]]:
    return urllib.parse.parse_qs(urllib.parse.urlsplit(url).query, keep_blank_values=True)


def _row(period: str = "2023", value: str = VALUE) -> dict[str, Any]:
    return {
        "ORG_ID": "101",
        TBL_FIELD: TBL_ID,
        "ITM_ID": "T10",
        "PRD_SE": "Y",
        "PRD_DE": period,
        "DT": value,
        "UNIT_NM": "명",
    }


def _error(code: object, message: str = "") -> dict[str, Any]:
    return {"err": code, "errMsg": message}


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


def _client(transport: FakeTransport, key: str = TEST_KEY) -> KosisClient:
    return KosisClient(key, transport=transport, limiter=RateLimiter(0.0))


def _raising_client(factory: Callable[[str], Exception], key: str = TEST_KEY) -> KosisClient:
    return KosisClient(key, transport=RaisingTransport(factory), limiter=RateLimiter(0.0))


def _data(client: KosisClient, **overrides: Any) -> list[dict[str, Any]]:
    options: dict[str, Any] = {
        "org_id": "101",
        "tbl_id": TBL_ID,
        "itm_id": "T10",
        "obj_l1": "ALL",
        "prd_se": "Y",
        "start": "2020",
        "end": "2023",
    }
    options.update(overrides)
    return client.statistics_data(**options)


def test_constants_match_the_official_guide() -> None:
    assert SERVICE == "kosis"
    assert BASE_URL == "https://kosis.kr/openapi"
    assert KEY_ENV_VAR == "AUTOETL_KOSIS_API_KEY"
    assert kosis.STATISTICS_DATA_PATH == "/Param/statisticsParameterData.do"
    assert kosis.STATISTICS_LIST_PATH == "/statisticsList.do"
    assert kosis.STATISTICS_SEARCH_PATH == "/statisticsSearch.do"
    assert CODE_SEPARATOR == " "


def test_error_codes_cover_the_faq_table() -> None:
    assert set(ERROR_CODES) >= {"10", "11", "12", "20", "21", "30", "31", "40", "41", "42", "50"}


def test_error_message_for_too_many_rows_gives_guidance() -> None:
    assert "좁혀" in ERROR_CODES["31"]


def test_request_carries_the_fixed_parameters() -> None:
    transport = FakeTransport([_json([_row()])])
    _data(_client(transport))
    query = _query(transport.urls[0])
    assert query[API_KEY_FIELD] == [TEST_KEY]
    assert query["method"] == ["getList"]
    assert query["format"] == ["json"]
    assert query["jsonVD"] == ["Y"]


def test_request_uses_the_documented_data_address() -> None:
    transport = FakeTransport([_json([])])
    _data(_client(transport))
    parts = urllib.parse.urlsplit(transport.urls[0])
    assert parts.scheme == "https"
    assert parts.netloc == "kosis.kr"
    assert parts.path == f"/openapi{kosis.STATISTICS_DATA_PATH}"


def test_encoded_and_decoded_keys_build_the_same_url() -> None:
    plain = FakeTransport([_json([])])
    quoted = FakeTransport([_json([])])
    _data(_client(plain, SYMBOL_KEY))
    _data(_client(quoted, ENCODED_KEY))
    assert plain.urls == quoted.urls
    assert _query(plain.urls[0])[API_KEY_FIELD] == [SYMBOL_KEY]


def test_client_reads_the_key_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(KEY_ENV_VAR, TEST_KEY)
    transport = FakeTransport([_json([])])
    client = KosisClient(transport=transport, limiter=RateLimiter(0.0))
    _data(client)
    assert _query(transport.urls[0])[API_KEY_FIELD] == [TEST_KEY]


def test_client_without_a_key_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(KEY_ENV_VAR, raising=False)
    with pytest.raises(MissingApiKeyError) as info:
        KosisClient()
    assert KEY_ENV_VAR in str(info.value)


def test_client_keeps_the_key_out_of_repr_and_str() -> None:
    client = _client(FakeTransport([]))
    assert TEST_KEY not in repr(client)
    assert TEST_KEY not in str(client)


def test_item_codes_are_joined_with_the_plus_separator() -> None:
    transport = FakeTransport([_json([])])
    _data(_client(transport), itm_id=["T10", "T20"], obj_l1=["11", "21"])
    url = transport.urls[0]
    query = _query(url)
    assert "itmId=T10+T20" in url
    assert "objL1=11+21" in url
    assert "%2B" not in url
    assert query[ITM_ID_FIELD] == ["T10 T20"]
    assert query[OBJ_L1_FIELD] == ["11 21"]


def test_single_codes_pass_through_unchanged() -> None:
    transport = FakeTransport([_json([])])
    _data(_client(transport))
    query = _query(transport.urls[0])
    assert query[ITM_ID_FIELD] == ["T10"]
    assert query[OBJ_L1_FIELD] == ["ALL"]
    assert query["prdSe"] == ["Y"]


def test_trailing_blank_codes_are_dropped() -> None:
    transport = FakeTransport([_json([])])
    _data(_client(transport), itm_id=["T10", "", " "], obj_l1=["ALL", ""])
    query = _query(transport.urls[0])
    assert query[ITM_ID_FIELD] == ["T10"]
    assert query[OBJ_L1_FIELD] == ["ALL"]


def test_gap_between_item_codes_raises() -> None:
    client = _client(FakeTransport([]))
    with pytest.raises(ValueError):
        _data(client, itm_id=["T10", "", "T20"])


@pytest.mark.parametrize("name", ["org_id", "tbl_id", "itm_id", "obj_l1"])
def test_blank_required_code_raises(name: str) -> None:
    client = _client(FakeTransport([]))
    with pytest.raises(ValueError):
        _data(client, **{name: "  "})


def test_object_codes_are_numbered_from_two() -> None:
    transport = FakeTransport([_json([])])
    _data(_client(transport), obj_ls=["A", "B"])
    query = _query(transport.urls[0])
    assert query["objL2"] == ["A"]
    assert query["objL3"] == ["B"]
    assert "objL4" not in query


def test_a_single_object_code_string_is_not_split_into_characters() -> None:
    transport = FakeTransport([_json([])])
    _data(_client(transport), obj_ls="A01")
    query = _query(transport.urls[0])
    assert query["objL2"] == ["A01"]
    assert "objL3" not in query


def test_trailing_blank_object_codes_are_not_sent() -> None:
    transport = FakeTransport([_json([])])
    _data(_client(transport), obj_ls=["A", "", " "])
    query = _query(transport.urls[0])
    assert query["objL2"] == ["A"]
    assert "objL3" not in query


def test_seven_object_codes_fill_the_last_level() -> None:
    transport = FakeTransport([_json([])])
    codes = ["A", "B", "C", "D", "E", "F", "G"]
    _data(_client(transport), obj_ls=codes)
    query = _query(transport.urls[0])
    assert query["objL8"] == ["G"]


def test_eight_object_codes_raise() -> None:
    client = _client(FakeTransport([]))
    with pytest.raises(ValueError):
        _data(client, obj_ls=["A", "B", "C", "D", "E", "F", "G", "H"])


def test_gap_between_object_codes_raises() -> None:
    client = _client(FakeTransport([]))
    with pytest.raises(ValueError):
        _data(client, obj_ls=["A", "", "C"])


def test_start_and_end_are_sent_together() -> None:
    transport = FakeTransport([_json([])])
    _data(_client(transport))
    query = _query(transport.urls[0])
    assert query[START_FIELD] == ["2020"]
    assert query[END_FIELD] == ["2023"]
    assert LATEST_FIELD not in query


def test_latest_is_sent_as_the_recent_count() -> None:
    transport = FakeTransport([_json([])])
    _data(_client(transport), start=None, end=None, latest=3)
    query = _query(transport.urls[0])
    assert query[LATEST_FIELD] == ["3"]
    assert START_FIELD not in query
    assert END_FIELD not in query


def test_no_period_condition_sends_no_time_parameters() -> None:
    transport = FakeTransport([_json([])])
    _data(_client(transport), start=None, end=None)
    query = _query(transport.urls[0])
    assert START_FIELD not in query
    assert END_FIELD not in query
    assert LATEST_FIELD not in query


def test_start_with_latest_raises() -> None:
    client = _client(FakeTransport([]))
    with pytest.raises(ValueError):
        _data(client, latest=3)


def test_end_without_start_raises() -> None:
    client = _client(FakeTransport([]))
    with pytest.raises(ValueError):
        _data(client, end=None)


def test_start_without_end_raises() -> None:
    client = _client(FakeTransport([]))
    with pytest.raises(ValueError):
        _data(client, start=None, end="2023")


@pytest.mark.parametrize("latest", [0, -1, True])
def test_latest_must_be_a_positive_integer(latest: int) -> None:
    client = _client(FakeTransport([]))
    with pytest.raises(ValueError):
        _data(client, start=None, end=None, latest=latest)


def test_interval_is_sent_with_a_range() -> None:
    transport = FakeTransport([_json([])])
    _data(_client(transport), interval=2)
    assert _query(transport.urls[0])[INTERVAL_FIELD] == ["2"]


def test_interval_is_sent_with_latest() -> None:
    transport = FakeTransport([_json([])])
    _data(_client(transport), start=None, end=None, latest=3, interval=2)
    query = _query(transport.urls[0])
    assert query[LATEST_FIELD] == ["3"]
    assert query[INTERVAL_FIELD] == ["2"]


@pytest.mark.parametrize("interval", [0, -3, True])
def test_interval_must_be_a_positive_integer(interval: int) -> None:
    client = _client(FakeTransport([]))
    with pytest.raises(ValueError):
        _data(client, interval=interval)


@pytest.mark.parametrize(
    (PERIOD_COLUMN, VALUE_COLUMN),
    [
        ("D", "20240229"),
        ("M", "202412"),
        ("Q", "202404"),
        ("H", "202402"),
        ("S", "202401"),
        ("Y", "2024"),
        ("F", "2024"),
        ("IR", "2014"),
        ("IR", "201401"),
        ("IR", "20140131"),
    ],
)
def test_period_formats_follow_the_guide(period: str, value: str) -> None:
    transport = FakeTransport([_json([])])
    _data(_client(transport), prd_se=period, start=value, end=value)
    query = _query(transport.urls[0])
    assert query["prdSe"] == [period]
    assert query[START_FIELD] == [value]


@pytest.mark.parametrize(
    (PERIOD_COLUMN, VALUE_COLUMN),
    [
        ("X", "2024"),
        ("M", "2024"),
        ("M", "202413"),
        ("Q", "202405"),
        ("Q", "202400"),
        ("H", "202403"),
        ("S", "202400"),
        ("D", "20240231"),
        ("D", "20241301"),
        ("Y", "24"),
        ("F", "202"),
        ("IR", "201413"),
        ("IR", "20140230"),
        ("IR", "2014-01"),
    ],
)
def test_bad_period_values_raise(period: str, value: str) -> None:
    client = _client(FakeTransport([]))
    with pytest.raises(ValueError):
        _data(client, prd_se=period, start=value, end=value)


def test_full_width_digits_in_a_period_are_rejected() -> None:
    client = _client(FakeTransport([]))
    with pytest.raises(ValueError):
        _data(client, start="\uff12\uff10\uff12\uff10", end="\uff12\uff10\uff12\uff10")


def test_normal_array_is_returned_unchanged() -> None:
    rows = [_row(), {"ORG_ID": "101", "DT": None}]
    transport = FakeTransport([_json(rows)])
    result = _data(_client(transport))
    assert result[0]["DT"] == VALUE
    assert result[1]["DT"] is None
    assert len(transport.urls) == 1


def test_empty_array_returns_an_empty_list() -> None:
    transport = FakeTransport([_json([])])
    assert _data(_client(transport)) == []


def test_no_data_code_returns_an_empty_list() -> None:
    transport = FakeTransport([_json(_error("30", "조회 결과가 없습니다."))])
    assert _data(_client(transport)) == []
    assert len(transport.urls) == 1


@pytest.mark.parametrize("code", ["40", "41"])
def test_limit_codes_raise_limit_exceeded(code: str) -> None:
    transport = FakeTransport([_json(_error(code, "호출 한도"))])
    client = _client(transport)
    with pytest.raises(ApiLimitExceeded) as info:
        _data(client)
    assert info.value.code == code


def test_invalid_key_code_raises() -> None:
    transport = FakeTransport([_json(_error("11", "인증키 기간만료"))])
    client = _client(transport)
    with pytest.raises(ApiError) as info:
        _data(client)
    assert info.value.code == "11"


def test_too_many_rows_code_raises_with_guidance() -> None:
    transport = FakeTransport([_json(_error("31"))])
    client = _client(transport)
    with pytest.raises(ApiError) as info:
        _data(client)
    assert "좁혀" in info.value.message


def test_too_many_rows_keeps_the_guidance_with_a_body_message() -> None:
    transport = FakeTransport([_json(_error("31", "조회 결과가 너무 많습니다."))])
    client = _client(transport)
    with pytest.raises(ApiError) as info:
        _data(client)
    assert info.value.message.startswith("조회 결과가 너무 많습니다.")
    assert kosis.TOO_MANY_ROWS_GUIDANCE in info.value.message


def test_error_message_from_the_body_is_used() -> None:
    transport = FakeTransport([_json(_error("20", "필수 값이 없습니다."))])
    client = _client(transport)
    with pytest.raises(ApiError) as info:
        _data(client)
    assert info.value.message == "필수 값이 없습니다."


def test_http_error_prefers_the_body_code() -> None:
    transport = FakeTransport([_json(_error("11", "인증키 오류"), status=500)])
    client = _client(transport)
    with pytest.raises(ApiError) as info:
        _data(client)
    assert info.value.code == "11"
    assert info.value.status == 500


def test_http_error_without_a_body_code_uses_the_status() -> None:
    transport = FakeTransport([_json({"message": "오류"}, status=500)])
    client = _client(transport)
    with pytest.raises(ApiError) as info:
        _data(client)
    assert info.value.code == "500"
    assert info.value.status == 500


def test_http_error_with_an_html_body_uses_the_status() -> None:
    transport = FakeTransport([(502, b"<html>Bad Gateway</html>")])
    client = _client(transport)
    with pytest.raises(ApiError) as info:
        _data(client)
    assert info.value.code == "502"


def test_non_json_body_raises() -> None:
    client = _client(FakeTransport([(200, b"not json")]))
    with pytest.raises(ApiError) as info:
        _data(client)
    assert info.value.code == kosis.INVALID_RESPONSE


def test_json_string_body_raises() -> None:
    client = _client(FakeTransport([(200, b'"text"')]))
    with pytest.raises(ApiError) as info:
        _data(client)
    assert info.value.code == kosis.INVALID_RESPONSE


def test_json_null_body_raises() -> None:
    client = _client(FakeTransport([(200, b"null")]))
    with pytest.raises(ApiError) as info:
        _data(client)
    assert info.value.code == kosis.INVALID_RESPONSE


def test_array_with_a_non_object_raises() -> None:
    client = _client(FakeTransport([_json([_row(), 1])]))
    with pytest.raises(ApiError) as info:
        _data(client)
    assert info.value.code == kosis.INVALID_RESPONSE


def test_error_object_without_a_code_raises() -> None:
    client = _client(FakeTransport([_json({"errMsg": "메시지만"})]))
    with pytest.raises(ApiError) as info:
        _data(client)
    assert info.value.code == kosis.INVALID_RESPONSE


def test_error_object_with_a_non_string_code_raises() -> None:
    client = _client(FakeTransport([_json(_error(30))]))
    with pytest.raises(ApiError) as info:
        _data(client)
    assert info.value.code == kosis.INVALID_RESPONSE


def test_statistics_list_sends_the_view_and_parent() -> None:
    transport = FakeTransport([_json([{"VW_CD": VIEW_CD, "LIST_ID": "A"}])])
    rows = _client(transport).statistics_list(VIEW_CD, "A")
    query = _query(transport.urls[0])
    assert query["vwCd"] == [VIEW_CD]
    assert query["parentListId"] == ["A"]
    assert transport.urls[0].startswith(f"{BASE_URL}{kosis.STATISTICS_LIST_PATH}?")
    assert rows[0]["LIST_ID"] == "A"


def test_statistics_list_keeps_an_empty_parent() -> None:
    transport = FakeTransport([_json([])])
    _client(transport).statistics_list(VIEW_CD, "")
    assert _query(transport.urls[0])["parentListId"] == [""]


def test_statistics_list_rejects_a_blank_view() -> None:
    client = _client(FakeTransport([]))
    with pytest.raises(ValueError):
        client.statistics_list(" ", "A")


def test_search_sends_the_documented_counts() -> None:
    transport = FakeTransport([_json([{"TBL_NM": "인구총조사"}])])
    rows = _client(transport).search("인구")
    query = _query(transport.urls[0])
    assert query["searchNm"] == ["인구"]
    assert query["startCount"] == ["1"]
    assert query["resultCount"] == ["20"]
    assert transport.urls[0].startswith(f"{BASE_URL}{kosis.STATISTICS_SEARCH_PATH}?")
    assert rows[0]["TBL_NM"] == "인구총조사"


def test_search_sends_custom_counts() -> None:
    transport = FakeTransport([_json([])])
    _client(transport).search("인구", start_count=3, result_count=5)
    query = _query(transport.urls[0])
    assert query["startCount"] == ["3"]
    assert query["resultCount"] == ["5"]


def test_search_rejects_a_blank_keyword() -> None:
    client = _client(FakeTransport([]))
    with pytest.raises(ValueError):
        client.search("   ")


@pytest.mark.parametrize(("name", "value"), [("start_count", 0), ("result_count", 0)])
def test_search_rejects_a_zero_count(name: str, value: int) -> None:
    client = _client(FakeTransport([]))
    with pytest.raises(ValueError):
        client.search("인구", **{name: value})


def _write(tmp_path: Path, transport: FakeTransport) -> Path:
    query = KosisQuery(
        org_id="101",
        tbl_id=TBL_ID,
        itm_id="T10",
        obj_l1="ALL",
        prd_se="Y",
        start="2020",
        end="2023",
    )
    return collect_kosis(
        tmp_path / "out",
        query,
        api_key=TEST_KEY,
        transport=transport,
        limiter=RateLimiter(0.0),
    )


def test_collect_kosis_writes_the_csv_file(tmp_path: Path) -> None:
    transport = FakeTransport([_json([_row()])])
    path = _write(tmp_path, transport)
    assert path.name == "kosis_statistics.csv"
    assert path.is_file()


def test_collect_kosis_writes_a_bom_and_the_rows(tmp_path: Path) -> None:
    transport = FakeTransport([_json([_row()])])
    data = _write(tmp_path, transport).read_bytes()
    assert data.startswith(b"\xef\xbb\xbf")
    assert VALUE in data.decode(CSV_ENCODING)


def test_collect_kosis_guards_formula_cells(tmp_path: Path) -> None:
    transport = FakeTransport([_json([_row(value="=1+1")])])
    text = _write(tmp_path, transport).read_text(encoding=CSV_ENCODING)
    assert "'=1+1" in text


def test_collect_kosis_keeps_the_key_out_of_the_file(tmp_path: Path) -> None:
    transport = FakeTransport([_json([_row()])])
    text = _write(tmp_path, transport).read_text(encoding=CSV_ENCODING)
    assert TEST_KEY not in text
    assert _query(transport.urls[0])[API_KEY_FIELD] == [TEST_KEY]


def _echo(prefix: str, key: str) -> str:
    return f"{prefix} https://kosis.kr/openapi/statisticsSearch.do?apiKey={key}&searchNm=인구"


def test_error_message_masks_the_key() -> None:
    transport = FakeTransport([_json(_error("11", _echo("다시 보내세요:", TEST_KEY)))])
    client = _client(transport)
    with pytest.raises(ApiError) as info:
        _data(client)
    assert TEST_KEY not in str(info.value)
    assert kosis.MASK in info.value.message


def test_error_message_masks_the_encoded_key() -> None:
    transport = FakeTransport([_json(_error("11", _echo("다시 보내세요:", ENCODED_KEY)))])
    client = _client(transport, SYMBOL_KEY)
    with pytest.raises(ApiError) as info:
        _data(client)
    assert ENCODED_KEY not in str(info.value)
    assert kosis.MASK in info.value.message


def test_limit_error_message_masks_the_key() -> None:
    transport = FakeTransport([_json(_error("40", _echo("호출 한도:", TEST_KEY)))])
    client = _client(transport)
    with pytest.raises(ApiLimitExceeded) as info:
        _data(client)
    assert TEST_KEY not in str(info.value)
    assert kosis.MASK in info.value.message


def test_connection_error_masks_the_key() -> None:
    client = _raising_client(lambda url: ApiConnectionError(f"연결하지 못했습니다: {url}"))
    with pytest.raises(ApiConnectionError) as info:
        _data(client)
    assert TEST_KEY not in str(info.value)
    assert TEST_KEY not in repr(info.value)
    assert info.value.__cause__ is None


def test_connection_error_masks_the_encoded_key() -> None:
    client = _raising_client(
        lambda url: ApiConnectionError(f"연결하지 못했습니다: {url}"), SYMBOL_KEY
    )
    with pytest.raises(ApiConnectionError) as info:
        _data(client)
    assert ENCODED_KEY not in str(info.value)
    assert kosis.MASK in str(info.value)


def _api_failure(url: str) -> Exception:
    return ApiError(SERVICE, "50", f"실패: {url}")


def _limit_failure(url: str) -> Exception:
    return ApiLimitExceeded(SERVICE, "41", f"실패: {url}")


def test_api_error_from_the_transport_masks_the_key() -> None:
    client = _raising_client(_api_failure)
    with pytest.raises(ApiError) as info:
        _data(client)
    assert TEST_KEY not in str(info.value)
    assert info.value.code == "50"


def test_limit_error_from_the_transport_keeps_its_type() -> None:
    client = _raising_client(_limit_failure)
    with pytest.raises(ApiLimitExceeded) as info:
        _data(client)
    assert TEST_KEY not in str(info.value)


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
        client.statistics_list(VIEW_CD, "A")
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


def test_an_error_code_that_carries_the_key_is_masked() -> None:
    transport = FakeTransport([_json(_error(f"E-{SYMBOL_KEY}", "키가 만료되었습니다."))])
    client = _client(transport, SYMBOL_KEY)
    with pytest.raises(ApiError) as info:
        client.statistics_list(VIEW_CD, "A")
    assert SYMBOL_KEY not in info.value.code
    assert kosis.MASK in info.value.code
