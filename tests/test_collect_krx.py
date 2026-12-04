"""KRX 프리셋의 테스트 — 가짜 전송만 쓰고 네트워크는 쓰지 않는다."""

from __future__ import annotations

import csv
import json
import urllib.parse
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from autoetl.collect.client import (
    ApiConnectionError,
    ApiError,
    MissingApiKeyError,
    RateLimiter,
)
from autoetl.collect.presets import krx as krx_module
from autoetl.collect.presets.krx import (
    APIS,
    BASE_URL,
    CODE_UNAUTHORIZED,
    DATE_PARAM,
    KEY_ENV_VAR,
    KEY_HEADER,
    MAX_DAYS,
    ROW_KEY,
    SERVICE,
    UNAUTHORIZED_GUIDANCE,
    HeaderTransport,
    KrxClient,
    collect_krx,
)

TEST_KEY = "a1b2c3d4e5f60718293a4b5c6d7e8f90"
STOCK = "sto/stk_bydd_trd"
MASK = "****"
#: 전각 숫자 — ASCII 검사가 없으면 `int()`가 받아들여 버리는 값.
FULL_WIDTH_DATE = "\uff12\uff10\uff12\uff14\uff10\uff11\uff10\uff12"


def _json(payload: object, status: int = 200) -> tuple[int, bytes]:
    return status, json.dumps(payload, ensure_ascii=False).encode("utf-8")


def _stock_row(name: str = "가나다전자") -> dict[str, Any]:
    return {
        "BAS_DD": "20240102",
        "ISU_CD": "00000001",
        "ISU_NM": name,
        "TDD_CLSPRC": "4715",
        "CMPPREVDD_PRC": "10",
    }


class FakeTransport:
    """준비한 응답을 순서대로 돌려주고 받은 주소·헤더를 기록한다."""

    def __init__(self, responses: Sequence[tuple[int, bytes]]) -> None:
        self._responses = list(responses)
        self.urls: list[str] = []
        self.headers: list[dict[str, str]] = []

    def __call__(self, url: str, timeout: float, headers: Mapping[str, str]) -> tuple[int, bytes]:
        self.urls.append(url)
        self.headers.append(dict(headers))
        if not self._responses:
            raise AssertionError("준비하지 않은 추가 요청")
        return self._responses.pop(0)


class RaisingTransport:
    """준비한 예외를 그대로 내고 받은 주소를 기록한다."""

    def __init__(self, factory: Callable[[str], Exception]) -> None:
        self._factory = factory
        self.urls: list[str] = []

    def __call__(self, url: str, timeout: float, headers: Mapping[str, str]) -> tuple[int, bytes]:
        self.urls.append(url)
        raise self._factory(url)


def _client(transport: HeaderTransport, key: str = TEST_KEY) -> KrxClient:
    return KrxClient(key, transport=transport, limiter=RateLimiter(0.0))


def _query(url: str) -> dict[str, list[str]]:
    return urllib.parse.parse_qs(urllib.parse.urlsplit(url).query, keep_blank_values=True)


def _days(transport: FakeTransport) -> list[str]:
    return [_query(url)[DATE_PARAM][0] for url in transport.urls]


def test_constants_match_the_official_guide() -> None:
    assert SERVICE == "krx"
    assert BASE_URL == "https://data-dbg.krx.co.kr/svc/apis"
    assert KEY_ENV_VAR == "AUTOETL_KRX_AUTH_KEY"
    assert KEY_HEADER == "AUTH_KEY"
    assert DATE_PARAM == "basDd"
    assert ROW_KEY == "OutBlock_1"
    assert MAX_DAYS == 366
    assert len(APIS) == 31


def test_request_sends_the_key_in_the_header_and_not_in_the_url() -> None:
    transport = FakeTransport([_json({ROW_KEY: [_stock_row()]})])
    _client(transport).daily(STOCK, "20240102")
    url = transport.urls[0]
    assert url.startswith(f"{BASE_URL}/{STOCK}?")
    assert _query(url)[DATE_PARAM] == ["20240102"]
    assert TEST_KEY not in url
    assert transport.headers[0] == {KEY_HEADER: TEST_KEY}


@pytest.mark.parametrize("api_id", sorted(APIS))
def test_each_documented_api_is_accepted_and_called_over_https(api_id: str) -> None:
    transport = FakeTransport([_json({ROW_KEY: []})])
    _client(transport).daily(api_id, "20240102")
    url = transport.urls[0]
    assert url == f"{BASE_URL}/{api_id}?{DATE_PARAM}=20240102"
    assert urllib.parse.urlsplit(url).scheme == "https"


def test_api_id_outer_whitespace_is_trimmed() -> None:
    transport = FakeTransport([_json({ROW_KEY: []})])
    _client(transport).daily(f"  {STOCK}  ", "20240102")
    assert transport.urls[0] == f"{BASE_URL}/{STOCK}?{DATE_PARAM}=20240102"


@pytest.mark.parametrize(
    "api_id",
    ["sto/nope", "../sto/stk_bydd_trd", "sto/stk_bydd_trd?x=1", "sto", "", "STO/stk_bydd_trd"],
)
def test_unknown_api_id_is_rejected(api_id: str) -> None:
    transport = FakeTransport([])
    client = _client(transport)
    with pytest.raises(ValueError):
        client.daily(api_id, "20240102")
    assert transport.urls == []


def test_default_transport_sends_the_header_through_the_shared_transport(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorded: dict[str, Any] = {}

    def fake_transport(url: str, timeout: float, **kwargs: Any) -> tuple[int, bytes]:
        recorded["url"] = url
        recorded["timeout"] = timeout
        recorded["headers"] = kwargs.get("headers")
        return _json({ROW_KEY: []})

    monkeypatch.setattr(krx_module, "urllib_transport", fake_transport)
    client = KrxClient(TEST_KEY, limiter=RateLimiter(0.0))
    client.daily(STOCK, "20240102")
    assert recorded["url"] == f"{BASE_URL}/{STOCK}?{DATE_PARAM}=20240102"
    assert recorded["timeout"] == 30.0
    assert recorded["headers"] == {KEY_HEADER: TEST_KEY}


def test_key_comes_from_the_environment_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(KEY_ENV_VAR, "envkey123")
    transport = FakeTransport([_json({ROW_KEY: []})])
    client = KrxClient(transport=transport, limiter=RateLimiter(0.0))
    client.daily(STOCK, "20240102")
    assert transport.headers[0] == {KEY_HEADER: "envkey123"}


def test_missing_key_raises_without_a_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(KEY_ENV_VAR, raising=False)
    transport = FakeTransport([])
    limiter = RateLimiter(0.0)
    with pytest.raises(MissingApiKeyError):
        KrxClient(transport=transport, limiter=limiter)


def test_key_outer_whitespace_is_trimmed() -> None:
    transport = FakeTransport([_json({ROW_KEY: []})])
    _client(transport, f"  {TEST_KEY}  ").daily(STOCK, "20240102")
    assert transport.headers[0] == {KEY_HEADER: TEST_KEY}


@pytest.mark.parametrize("key", ["key with space", "key\nwith-newline", "비밀키1234", "key-123"])
def test_key_with_a_non_ascii_alnum_character_is_rejected(key: str) -> None:
    transport = FakeTransport([])
    limiter = RateLimiter(0.0)
    with pytest.raises(ValueError) as info:
        KrxClient(key, transport=transport, limiter=limiter)
    assert key.strip() not in str(info.value)
    assert KEY_ENV_VAR not in str(info.value)
    assert transport.urls == []


@pytest.mark.parametrize(
    "value",
    [
        "2024-01-02",
        "20240230",
        "20240132",
        "2024010",
        "202401021",
        "abcdefgh",
        FULL_WIDTH_DATE,
        "",
        "  ",
    ],
)
def test_bad_date_strings_are_rejected(value: str) -> None:
    transport = FakeTransport([])
    client = _client(transport)
    with pytest.raises(ValueError):
        client.daily(STOCK, value)
    assert transport.urls == []


@pytest.mark.parametrize("value", [20240102, None, 20240102.0, True])
def test_non_string_dates_are_rejected(value: Any) -> None:
    transport = FakeTransport([])
    client = _client(transport)
    with pytest.raises(ValueError):
        client.daily(STOCK, value)
    assert transport.urls == []


def test_date_outer_whitespace_is_trimmed() -> None:
    transport = FakeTransport([_json({ROW_KEY: []})])
    _client(transport).daily(STOCK, " 20240102 ")
    assert _days(transport) == ["20240102"]


def test_period_skips_the_weekend_and_keeps_both_ends() -> None:
    # 2024-01-05(금) ~ 2024-01-08(월) — 사이에 토·일이 있다.
    transport = FakeTransport([_json({ROW_KEY: [_stock_row()]}) for _ in range(2)])
    rows = _client(transport).period(STOCK, "20240105", "20240108")
    assert _days(transport) == ["20240105", "20240108"]
    assert len(rows) == 2


def test_period_joins_every_trading_day_in_order() -> None:
    transport = FakeTransport([_json({ROW_KEY: [_stock_row()]}) for _ in range(3)])
    rows = _client(transport).period(STOCK, "20240102", "20240104")
    assert _days(transport) == ["20240102", "20240103", "20240104"]
    assert len(rows) == 3


def test_period_joins_rows_and_skips_an_empty_day() -> None:
    responses = [
        _json({ROW_KEY: [_stock_row()]}),
        _json({ROW_KEY: []}),
        _json({ROW_KEY: [_stock_row("라마바상사")]}),
    ]
    transport = FakeTransport(responses)
    rows = _client(transport).period(STOCK, "20240102", "20240104")
    assert [row["ISU_NM"] for row in rows] == ["가나다전자", "라마바상사"]


def test_period_over_a_weekend_only_makes_no_request() -> None:
    # 2024-01-06(토) ~ 2024-01-07(일)뿐이라 부를 날이 없다.
    transport = FakeTransport([])
    rows = _client(transport).period(STOCK, "20240106", "20240107")
    assert rows == []
    assert transport.urls == []


def test_period_rejects_a_reversed_range() -> None:
    transport = FakeTransport([])
    client = _client(transport)
    with pytest.raises(ValueError):
        client.period(STOCK, "20240105", "20240104")
    assert transport.urls == []


def test_period_rejects_more_than_366_days() -> None:
    # 2023-01-01 ~ 2024-01-02 = 367일(양 끝 포함).
    transport = FakeTransport([])
    client = _client(transport)
    with pytest.raises(ValueError):
        client.period(STOCK, "20230101", "20240102")
    assert transport.urls == []


def test_period_accepts_exactly_366_days() -> None:
    # 2024-01-01 ~ 2024-12-31 = 366일(윤년)이고, 토·일을 뺀 262일을 부른다.
    responses = [_json({ROW_KEY: [_stock_row()]}) for _ in range(MAX_DAYS)]
    transport = FakeTransport(responses)
    rows = _client(transport).period(STOCK, "20240101", "20241231")
    assert _days(transport)[-1] == "20241231"
    assert len(transport.urls) == 262
    assert len(rows) == 262


def test_empty_outblock_gives_an_empty_list() -> None:
    transport = FakeTransport([_json({ROW_KEY: []})])
    assert _client(transport).daily(STOCK, "20240102") == []


def test_rows_keep_the_field_names_and_values_as_they_come() -> None:
    transport = FakeTransport([_json({ROW_KEY: [_stock_row()]})])
    assert _client(transport).daily(STOCK, "20240102") == [_stock_row()]


def test_unauthorized_key_error_follows_the_documented_shape() -> None:
    body = _json({"respMsg": "Unauthorized Key", "respCode": CODE_UNAUTHORIZED}, 401)
    client = _client(FakeTransport([body]))
    with pytest.raises(ApiError) as caught:
        client.daily(STOCK, "20240102")
    error = caught.value
    assert error.service == SERVICE
    assert error.code == CODE_UNAUTHORIZED
    assert error.status == 401
    assert "Unauthorized Key" in error.message
    assert UNAUTHORIZED_GUIDANCE in error.message


def test_missing_api_error_follows_the_documented_shape() -> None:
    message = "[svc/apis/sto/nope] API referenced by the path does not exist."
    body = _json({"respMsg": message, "respCode": "404"}, 404)
    client = _client(FakeTransport([body]))
    with pytest.raises(ApiError) as caught:
        client.daily(STOCK, "20240102")
    error = caught.value
    assert error.code == "404"
    assert error.status == 404
    assert message in error.message
    assert UNAUTHORIZED_GUIDANCE not in error.message


def test_error_shape_is_read_even_on_a_200_response() -> None:
    body = _json({"respMsg": "Unauthorized Key", "respCode": CODE_UNAUTHORIZED})
    client = _client(FakeTransport([body]))
    with pytest.raises(ApiError) as caught:
        client.daily(STOCK, "20240102")
    assert caught.value.code == CODE_UNAUTHORIZED
    assert caught.value.status == 200


def test_http_500_html_becomes_an_api_error_with_the_status() -> None:
    client = _client(FakeTransport([(500, b"<html>server error</html>")]))
    with pytest.raises(ApiError) as caught:
        client.daily(STOCK, "20240102")
    assert caught.value.code == "500"
    assert caught.value.status == 500


def test_non_json_body_is_invalid_response() -> None:
    client = _client(FakeTransport([(200, b"not-json")]))
    with pytest.raises(ApiError) as caught:
        client.daily(STOCK, "20240102")
    assert caught.value.code == "invalid-response"


def test_json_array_body_is_invalid_response() -> None:
    client = _client(FakeTransport([(200, b'[{"BAS_DD": "20240102"}]')]))
    with pytest.raises(ApiError) as caught:
        client.daily(STOCK, "20240102")
    assert caught.value.code == "invalid-response"


def test_outblock_that_is_not_a_list_is_invalid_response() -> None:
    client = _client(FakeTransport([_json({ROW_KEY: "문자열 행 목록"})]))
    with pytest.raises(ApiError) as caught:
        client.daily(STOCK, "20240102")
    assert caught.value.code == "invalid-response"
    assert ROW_KEY in caught.value.message


def test_row_that_is_not_an_object_is_invalid_response() -> None:
    client = _client(FakeTransport([_json({ROW_KEY: ["문자열 행"]})]))
    with pytest.raises(ApiError) as caught:
        client.daily(STOCK, "20240102")
    assert caught.value.code == "invalid-response"


def test_payload_without_the_row_key_is_invalid_response() -> None:
    client = _client(FakeTransport([_json({"OtherBlock": []})]))
    with pytest.raises(ApiError) as caught:
        client.daily(STOCK, "20240102")
    assert caught.value.code == "invalid-response"


def test_collect_krx_writes_one_day_to_a_named_bom_csv(tmp_path: Path) -> None:
    row = {"ISU_NM": "=SUM(A1)", "TDD_CLSPRC": "4715"}
    transport = FakeTransport([_json({ROW_KEY: [row]})])
    path = collect_krx(
        tmp_path,
        STOCK,
        "20240102",
        auth_key=TEST_KEY,
        transport=transport,
        limiter=RateLimiter(0.0),
    )
    assert path.name == "krx_sto_stk_bydd_trd.csv"
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")
    text = path.read_text(encoding="utf-8-sig")
    assert "'=SUM(A1)" in text
    assert TEST_KEY not in text
    assert _days(transport) == ["20240102"]


def test_collect_krx_with_an_end_collects_every_trading_day(tmp_path: Path) -> None:
    transport = FakeTransport([_json({ROW_KEY: [_stock_row()]}) for _ in range(2)])
    path = collect_krx(
        tmp_path,
        STOCK,
        "20240105",
        "20240108",
        auth_key=TEST_KEY,
        transport=transport,
        limiter=RateLimiter(0.0),
    )
    assert _days(transport) == ["20240105", "20240108"]
    assert TEST_KEY not in path.read_text(encoding="utf-8-sig")
    with path.open(encoding="utf-8-sig", newline="") as stream:
        written = list(csv.reader(stream))
    assert written[0][:3] == ["BAS_DD", "ISU_CD", "ISU_NM"]
    assert len(written) == 3


def test_collect_krx_names_the_file_after_the_api_id(tmp_path: Path) -> None:
    transport = FakeTransport([_json({ROW_KEY: [_stock_row()]})])
    path = collect_krx(
        tmp_path / "nested",
        "idx/krx_dd_trd",
        "20240102",
        auth_key=TEST_KEY,
        transport=transport,
        limiter=RateLimiter(0.0),
    )
    assert path.name == "krx_idx_krx_dd_trd.csv"
    assert path.parent == tmp_path / "nested"


def test_repr_hides_the_key() -> None:
    text = repr(_client(FakeTransport([])))
    assert TEST_KEY not in text
    assert MASK in text


def test_connection_error_masks_the_key() -> None:
    message = f"연결하지 못했습니다: payload={TEST_KEY}"
    transport = RaisingTransport(lambda url: ApiConnectionError(message))
    client = KrxClient(TEST_KEY, transport=transport, limiter=RateLimiter(0.0))
    with pytest.raises(ApiConnectionError) as caught:
        client.daily(STOCK, "20240102")
    text = str(caught.value)
    assert TEST_KEY not in text
    assert MASK in text


def test_api_error_message_masks_the_key_the_server_echoes() -> None:
    body = _json({"respMsg": f"Unauthorized Key: {TEST_KEY}", "respCode": CODE_UNAUTHORIZED}, 401)
    client = _client(FakeTransport([body]))
    with pytest.raises(ApiError) as caught:
        client.daily(STOCK, "20240102")
    assert TEST_KEY not in caught.value.message
    assert MASK in caught.value.message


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
        client.daily(STOCK, "20240102")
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
