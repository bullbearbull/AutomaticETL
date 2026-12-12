"""FinLife 프리셋의 테스트 — 가짜 전송만 쓰고 네트워크는 쓰지 않는다."""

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
from autoetl.collect.presets import finlife as finlife_module
from autoetl.collect.presets.finlife import (
    BASE_LIST,
    BASE_URL,
    BUSI_LOAN,
    COMMON_GROUPS,
    COMPANY_PARAM,
    ERROR_CODE,
    ERROR_MESSAGE,
    GROUP_PARAM,
    GROUPS,
    INVALID_RESPONSE,
    KEY_ENV_VAR,
    KEY_PARAM,
    LIMIT_CODE,
    NOW_PAGE_COUNT,
    OK_CODE,
    OPTION_LIST,
    PAGE_COUNT,
    PAGE_PARAM,
    RESULT,
    SERVICE,
    SERVICES,
    FinlifeClient,
    collect_finlife,
    default_groups,
)

#: 지어낸 키 — 원문·`quote`·`quote_plus` 세 형태가 모두 다르다.
TEST_KEY = "ab+cd/ef gh=ij"
COMPANY_SERVICE = "depositProductsSearch"
SAVING_SERVICE = "savingProductsSearch"
BANK_GROUP = "020000"
INVEST_GROUP = "060000"
BANK = "가나다은행"
PRODUCT = "가나다 정기예금"
KEY_ERROR_CODE = "010"
KEY_ERROR_MESSAGE = "미등록 인증키"
LIMIT_MESSAGE = "일일검색 허용횟수 초과"
MASK = "****"
ENCODING = "utf-8-sig"
#: 쪽 상한을 살피려고 테스트가 줄여 끼우는 쪽 수.
TWO_PAGES = 2
#: 쪽 수를 넘어서는지 보는 18자리·19자리 숫자 글자.
EIGHTEEN_NINES = "9" * 18
NINETEEN_NINES = "9" * 19
ANNUI = "annuitySavingProductsSearch"
PRODUCT_FIELD = "fin_prdt_nm"
_MISSING = object()


def _json(payload: object, status: int = 200) -> tuple[int, bytes]:
    return status, json.dumps(payload, ensure_ascii=False).encode("utf-8")


def _result(base: list[Any] | None = None, options: list[Any] | None = None) -> dict[str, Any]:
    return {
        ERROR_CODE: OK_CODE,
        ERROR_MESSAGE: "정상",
        BASE_LIST: [] if base is None else base,
        OPTION_LIST: [] if options is None else options,
    }


def _page(
    base: list[Any] | None = None,
    options: list[Any] | None = None,
    max_page: Any = "1",
) -> tuple[int, bytes]:
    result = _result(base, options)
    if max_page is not _MISSING:
        result[PAGE_COUNT] = max_page
    return _json({RESULT: result})


def _product(name: str = PRODUCT, **extra: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "dcls_month": "201609",
        "fin_co_no": "0010001",
        "fin_prdt_cd": "WR0001A",
        "kor_co_nm": BANK,
        PRODUCT_FIELD: name,
    }
    row.update(extra)
    return row


def _option() -> dict[str, Any]:
    return {"intr_rate_type": "S", "save_trm": "12", "intr_rate": "2.10", "spcl_rate": None}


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


def _client(transport: FakeTransport | RaisingTransport, key: str = TEST_KEY) -> FinlifeClient:
    return FinlifeClient(key, transport=transport, limiter=RateLimiter(0.0))


def _query(url: str) -> dict[str, list[str]]:
    return urllib.parse.parse_qs(urllib.parse.urlsplit(url).query, keep_blank_values=True)


def _pages(transport: FakeTransport) -> list[str]:
    return [_query(url)[PAGE_PARAM][0] for url in transport.urls]


def _groups_called(transport: FakeTransport) -> list[str]:
    return [_query(url)[GROUP_PARAM][0] for url in transport.urls]


def _collect(
    out_dir: Path,
    transport: FakeTransport,
    service: str = COMPANY_SERVICE,
    groups: str | Sequence[str] | None = None,
) -> tuple[Path, Path]:
    return collect_finlife(
        out_dir,
        service,
        groups,
        auth_key=TEST_KEY,
        transport=transport,
        limiter=RateLimiter(0.0),
    )


def test_constants_match_the_official_guide() -> None:
    assert SERVICE == "finlife"
    assert BASE_URL == "https://finlife.fss.or.kr/finlifeapi"
    assert KEY_ENV_VAR == "AUTOETL_FINLIFE_AUTH_KEY"
    assert KEY_PARAM == "auth"
    assert OK_CODE == "000"
    assert len(SERVICES) == 7
    assert len(GROUPS) == 6
    assert ANNUI not in SERVICES


def test_request_is_a_https_get_with_key_group_and_page() -> None:
    transport = FakeTransport([_page([_product()])])
    _client(transport).search(COMPANY_SERVICE, BANK_GROUP)
    url = transport.urls[0]
    assert url.startswith(f"{BASE_URL}/{COMPANY_SERVICE}.json?")
    assert urllib.parse.urlsplit(url).scheme == "https"
    query = _query(url)
    assert query[KEY_PARAM] == [TEST_KEY]
    assert query[GROUP_PARAM] == [BANK_GROUP]
    assert query[PAGE_PARAM] == ["1"]
    assert COMPANY_PARAM not in query


@pytest.mark.parametrize("documented_name", sorted(SERVICES))
def test_each_documented_service_has_its_own_json_path(documented_name: str) -> None:
    transport = FakeTransport([_page()])
    _client(transport).search(documented_name, BANK_GROUP)
    assert transport.urls[0].startswith(f"{BASE_URL}/{documented_name}.json?")
    assert urllib.parse.urlsplit(transport.urls[0]).scheme == "https"


def test_service_outer_whitespace_is_trimmed() -> None:
    transport = FakeTransport([_page()])
    _client(transport).search(f"  {COMPANY_SERVICE}  ", BANK_GROUP)
    assert transport.urls[0].startswith(f"{BASE_URL}/{COMPANY_SERVICE}.json?")


@pytest.mark.parametrize(
    "bad_name",
    [ANNUI, "../companySearch", "companySearch.json?x=1", "", "  "],
)
def test_a_service_outside_the_list_is_rejected(bad_name: str) -> None:
    transport = FakeTransport([])
    client = _client(transport)
    with pytest.raises(ValueError):
        client.search(bad_name, BANK_GROUP)
    assert transport.urls == []


def test_finance_cd_is_trimmed_and_url_encoded() -> None:
    transport = FakeTransport([_page()])
    _client(transport).search(COMPANY_SERVICE, BANK_GROUP, finance_cd=" 국민 ")
    url = transport.urls[0]
    assert _query(url)[COMPANY_PARAM] == ["국민"]
    assert "financeCd=%EA%B5%AD%EB%AF%BC" in url


@pytest.mark.parametrize("value", [None, "", "   "])
def test_an_empty_finance_cd_is_left_out_of_the_url(value: str | None) -> None:
    transport = FakeTransport([_page()])
    _client(transport).search(COMPANY_SERVICE, BANK_GROUP, finance_cd=value)
    assert COMPANY_PARAM not in _query(transport.urls[0])


@pytest.mark.parametrize("code", ["999999", "02000", "", " 0200000 "])
def test_a_group_outside_the_list_is_rejected(code: str) -> None:
    transport = FakeTransport([])
    client = _client(transport)
    with pytest.raises(ValueError):
        client.search(COMPANY_SERVICE, code)
    assert transport.urls == []


def test_group_outer_whitespace_is_trimmed() -> None:
    transport = FakeTransport([_page()])
    _client(transport).search(COMPANY_SERVICE, f" {BANK_GROUP} ")
    assert _groups_called(transport) == [BANK_GROUP]


def test_default_groups_of_a_deposit_product_are_the_five_common_groups() -> None:
    assert default_groups(COMPANY_SERVICE) == COMMON_GROUPS
    assert len(COMMON_GROUPS) == 5


def test_default_groups_of_a_business_loan_add_the_credit_union() -> None:
    assert default_groups(BUSI_LOAN) == (*COMMON_GROUPS, "032000")
    assert len(default_groups(BUSI_LOAN)) == 6


@pytest.mark.parametrize("rejected_name", [ANNUI, "", "../companySearch"])
def test_default_groups_reject_an_unknown_service(rejected_name: str) -> None:
    with pytest.raises(ValueError):
        default_groups(rejected_name)


def test_collect_calls_every_default_group_of_a_deposit_product(tmp_path: Path) -> None:
    transport = FakeTransport([_page() for _ in range(5)])
    _collect(tmp_path, transport)
    assert _groups_called(transport) == list(COMMON_GROUPS)


def test_collect_calls_the_credit_union_for_a_business_loan(tmp_path: Path) -> None:
    transport = FakeTransport([_page() for _ in range(6)])
    _collect(tmp_path, transport, service=BUSI_LOAN)
    assert _groups_called(transport) == [*COMMON_GROUPS, "032000"]


def test_a_single_group_string_is_used_once(tmp_path: Path) -> None:
    transport = FakeTransport([_page()])
    _collect(tmp_path, transport, groups=f" {INVEST_GROUP} ")
    assert _groups_called(transport) == [INVEST_GROUP]


def test_a_repeated_group_is_called_once_in_first_seen_order(tmp_path: Path) -> None:
    transport = FakeTransport([_page(), _page()])
    _collect(tmp_path, transport, groups=[INVEST_GROUP, BANK_GROUP, INVEST_GROUP])
    assert _groups_called(transport) == [INVEST_GROUP, BANK_GROUP]


def test_an_empty_group_list_is_rejected_without_a_request(tmp_path: Path) -> None:
    transport = FakeTransport([])
    with pytest.raises(ValueError):
        _collect(tmp_path, transport, groups=[])
    assert transport.urls == []


def test_a_bad_group_among_good_ones_sends_nothing(tmp_path: Path) -> None:
    transport = FakeTransport([])
    with pytest.raises(ValueError):
        _collect(tmp_path, transport, groups=[BANK_GROUP, "999999"])
    assert transport.urls == []


def test_a_bad_service_sends_nothing(tmp_path: Path) -> None:
    transport = FakeTransport([])
    with pytest.raises(ValueError):
        _collect(tmp_path, transport, service=ANNUI)
    assert transport.urls == []


@pytest.mark.parametrize("max_page", ["3", 3])
def test_pagination_follows_the_page_count_of_three(max_page: str | int) -> None:
    responses = [_page([_product()], max_page=max_page) for _ in range(3)]
    transport = FakeTransport(responses)
    rows = _client(transport).search(COMPANY_SERVICE, BANK_GROUP)
    assert _pages(transport) == ["1", "2", "3"]
    assert len(rows.base) == 3


def test_pagination_stops_when_a_page_has_no_base_rows() -> None:
    responses = [_page([_product()], max_page="3"), _page([], max_page="3")]
    transport = FakeTransport(responses)
    rows = _client(transport).search(COMPANY_SERVICE, BANK_GROUP)
    assert _pages(transport) == ["1", "2"]
    assert len(rows.base) == 1


def test_pagination_stops_after_one_page_without_a_page_count() -> None:
    transport = FakeTransport([_page([_product()], max_page=_MISSING)])
    rows = _client(transport).search(COMPANY_SERVICE, BANK_GROUP)
    assert _pages(transport) == ["1"]
    assert len(rows.base) == 1


def test_pagination_stops_after_one_page_when_the_page_count_is_null() -> None:
    transport = FakeTransport([_page([_product()], max_page=None)])
    _client(transport).search(COMPANY_SERVICE, BANK_GROUP)
    assert _pages(transport) == ["1"]


@pytest.mark.parametrize("max_page", ["\uff13", True, 1.5, "abc", -1.0])
def test_an_invalid_page_count_is_invalid_response(max_page: object) -> None:
    transport = FakeTransport([_page([_product()], max_page=max_page)])
    client = _client(transport)
    with pytest.raises(ApiError) as caught:
        client.search(COMPANY_SERVICE, BANK_GROUP)
    assert caught.value.code == INVALID_RESPONSE


@pytest.mark.parametrize(
    ("code", "message"), [(KEY_ERROR_CODE, KEY_ERROR_MESSAGE), ("100", "auth 누락")]
)
def test_a_key_error_in_the_body_is_an_api_error_with_http_200(code: str, message: str) -> None:
    body = _json({RESULT: {ERROR_CODE: code, ERROR_MESSAGE: message, "total_count": "0"}})
    client = _client(FakeTransport([body]))
    with pytest.raises(ApiError) as caught:
        client.search(COMPANY_SERVICE, BANK_GROUP)
    error = caught.value
    assert error.code == code
    assert error.status == 200
    assert message in error.message


def test_the_daily_limit_code_is_an_api_limit_exceeded() -> None:
    body = _json({RESULT: {ERROR_CODE: LIMIT_CODE, ERROR_MESSAGE: LIMIT_MESSAGE}})
    client = _client(FakeTransport([body]))
    with pytest.raises(ApiLimitExceeded) as caught:
        client.search(COMPANY_SERVICE, BANK_GROUP)
    error = caught.value
    assert type(error) is ApiLimitExceeded
    assert error.code == LIMIT_CODE
    assert error.message == LIMIT_MESSAGE


def test_a_key_error_code_stays_a_plain_api_error() -> None:
    body = _json({RESULT: {ERROR_CODE: KEY_ERROR_CODE, ERROR_MESSAGE: KEY_ERROR_MESSAGE}})
    client = _client(FakeTransport([body]))
    with pytest.raises(ApiError) as caught:
        client.search(COMPANY_SERVICE, BANK_GROUP)
    assert type(caught.value) is ApiError


def test_a_negative_page_count_is_invalid_response() -> None:
    transport = FakeTransport([_page([_product()], max_page=-1)])
    client = _client(transport)
    with pytest.raises(ApiError) as caught:
        client.search(COMPANY_SERVICE, BANK_GROUP)
    assert caught.value.code == INVALID_RESPONSE


def test_a_page_count_too_long_to_read_is_invalid_response() -> None:
    transport = FakeTransport([_page([_product()], max_page="1" * 5000)])
    client = _client(transport)
    with pytest.raises(ApiError) as caught:
        client.search(COMPANY_SERVICE, BANK_GROUP)
    assert caught.value.code == INVALID_RESPONSE


def test_the_error_shape_wins_over_a_500_status() -> None:
    body = _json({RESULT: {ERROR_CODE: KEY_ERROR_CODE, ERROR_MESSAGE: KEY_ERROR_MESSAGE}}, 500)
    client = _client(FakeTransport([body]))
    with pytest.raises(ApiError) as caught:
        client.search(COMPANY_SERVICE, BANK_GROUP)
    assert caught.value.code == KEY_ERROR_CODE
    assert caught.value.status == 500


def test_an_error_message_that_is_not_text_becomes_blank() -> None:
    body = _json({RESULT: {ERROR_CODE: "011", ERROR_MESSAGE: 42}})
    client = _client(FakeTransport([body]))
    with pytest.raises(ApiError) as caught:
        client.search(COMPANY_SERVICE, BANK_GROUP)
    assert caught.value.message == ""


def test_a_404_html_page_becomes_an_api_error_with_the_status() -> None:
    client = _client(FakeTransport([(404, b"<html>not found</html>")]))
    with pytest.raises(ApiError) as caught:
        client.search(COMPANY_SERVICE, BANK_GROUP)
    assert caught.value.code == "404"
    assert caught.value.status == 404


def test_a_200_html_page_is_invalid_response() -> None:
    client = _client(FakeTransport([(200, b"<html>blocked by the firewall</html>")]))
    with pytest.raises(ApiError) as caught:
        client.search(COMPANY_SERVICE, BANK_GROUP)
    assert caught.value.code == INVALID_RESPONSE


def test_a_json_array_body_is_invalid_response() -> None:
    client = _client(FakeTransport([_json([{RESULT: {}}])]))
    with pytest.raises(ApiError) as caught:
        client.search(COMPANY_SERVICE, BANK_GROUP)
    assert caught.value.code == INVALID_RESPONSE


def test_a_result_that_is_not_an_object_is_invalid_response() -> None:
    client = _client(FakeTransport([_json({RESULT: "정상"})]))
    with pytest.raises(ApiError) as caught:
        client.search(COMPANY_SERVICE, BANK_GROUP)
    assert caught.value.code == INVALID_RESPONSE


def test_a_payload_without_a_result_is_invalid_response() -> None:
    client = _client(FakeTransport([_json({BASE_LIST: []})]))
    with pytest.raises(ApiError) as caught:
        client.search(COMPANY_SERVICE, BANK_GROUP)
    assert caught.value.code == INVALID_RESPONSE


def test_a_missing_error_code_is_invalid_response() -> None:
    result = _result([_product()])
    del result[ERROR_CODE]
    client = _client(FakeTransport([_json({RESULT: result})]))
    with pytest.raises(ApiError) as caught:
        client.search(COMPANY_SERVICE, BANK_GROUP)
    assert caught.value.code == INVALID_RESPONSE


def test_an_error_code_that_is_not_text_is_invalid_response() -> None:
    result = {**_result(), ERROR_CODE: 0}
    client = _client(FakeTransport([_json({RESULT: result})]))
    with pytest.raises(ApiError) as caught:
        client.search(COMPANY_SERVICE, BANK_GROUP)
    assert caught.value.code == INVALID_RESPONSE


def test_a_base_list_that_is_not_a_list_is_invalid_response() -> None:
    body = _json({RESULT: {**_result(), BASE_LIST: "상품 목록"}})
    client = _client(FakeTransport([body]))
    with pytest.raises(ApiError) as caught:
        client.search(COMPANY_SERVICE, BANK_GROUP)
    assert caught.value.code == INVALID_RESPONSE
    assert BASE_LIST in caught.value.message


def test_an_option_list_that_is_not_a_list_is_invalid_response() -> None:
    body = _json({RESULT: {**_result(), OPTION_LIST: {"intr_rate": "2.10"}}})
    client = _client(FakeTransport([body]))
    with pytest.raises(ApiError) as caught:
        client.search(COMPANY_SERVICE, BANK_GROUP)
    assert caught.value.code == INVALID_RESPONSE


def test_a_row_that_is_not_an_object_is_invalid_response() -> None:
    client = _client(FakeTransport([_page(["문자열 행"])]))
    with pytest.raises(ApiError) as caught:
        client.search(COMPANY_SERVICE, BANK_GROUP)
    assert caught.value.code == INVALID_RESPONSE


def test_an_option_row_that_is_not_an_object_is_invalid_response() -> None:
    client = _client(FakeTransport([_page([_product()], ["문자열 행"])]))
    with pytest.raises(ApiError) as caught:
        client.search(COMPANY_SERVICE, BANK_GROUP)
    assert caught.value.code == INVALID_RESPONSE


def test_a_missing_option_list_gives_empty_options() -> None:
    result = _result([_product()])
    del result[OPTION_LIST]
    rows = _client(FakeTransport([_json({RESULT: result})])).search(COMPANY_SERVICE, BANK_GROUP)
    assert rows.options == []


def test_a_null_option_list_gives_empty_options() -> None:
    body = _json({RESULT: {**_result([_product()]), OPTION_LIST: None}})
    rows = _client(FakeTransport([body])).search(COMPANY_SERVICE, BANK_GROUP)
    assert rows.options == []


def test_rows_keep_the_field_names_and_values_as_they_come() -> None:
    product = _product(max_limit=None)
    transport = FakeTransport([_page([product], [_option()])])
    rows = _client(transport).search(COMPANY_SERVICE, BANK_GROUP)
    assert rows.base == [product]
    assert rows.options == [_option()]


def test_collect_writes_two_named_bom_csv_files(tmp_path: Path) -> None:
    transport = FakeTransport([_page([_product()], [_option()])])
    base_path, options_path = _collect(tmp_path, transport, groups=BANK_GROUP)
    assert base_path.name == f"finlife_{COMPANY_SERVICE}_base.csv"
    assert options_path.name == f"finlife_{COMPANY_SERVICE}_options.csv"
    assert base_path.read_bytes().startswith(b"\xef\xbb\xbf")
    with base_path.open(encoding=ENCODING, newline="") as stream:
        header = next(csv.reader(stream))
    assert header[:5] == ["dcls_month", "fin_co_no", "fin_prdt_cd", "kor_co_nm", PRODUCT_FIELD]
    assert TEST_KEY not in base_path.read_text(encoding=ENCODING)


def test_a_null_value_becomes_an_empty_cell(tmp_path: Path) -> None:
    transport = FakeTransport([_page([_product(spcl_rate=None)])])
    base_path, _ = _collect(tmp_path, transport, groups=BANK_GROUP)
    with base_path.open(encoding=ENCODING, newline="") as stream:
        rows = list(csv.reader(stream))
    assert rows[0][-1] == "spcl_rate"
    assert rows[1][-1] == ""


def test_a_formula_cell_is_never_executed(tmp_path: Path) -> None:
    transport = FakeTransport([_page([_product(fin_prdt_nm="=1+1")])])
    base_path, _ = _collect(tmp_path, transport, groups=BANK_GROUP)
    with base_path.open(encoding=ENCODING, newline="") as stream:
        rows = list(csv.reader(stream))
    assert rows[1][rows[0].index(PRODUCT_FIELD)] == "'=1+1"


def test_rows_of_several_groups_are_joined(tmp_path: Path) -> None:
    responses = [
        _page([_product(PRODUCT)], [_option()]),
        _page([_product("라마바 정기예금")], []),
    ]
    transport = FakeTransport(responses)
    base_path, options_path = _collect(tmp_path, transport, groups=[BANK_GROUP, INVEST_GROUP])
    with base_path.open(encoding=ENCODING, newline="") as stream:
        base_rows = list(csv.reader(stream))
    with options_path.open(encoding=ENCODING, newline="") as stream:
        option_rows = list(csv.reader(stream))
    assert [row[4] for row in base_rows[1:]] == [PRODUCT, "라마바 정기예금"]
    assert len(option_rows) == 2


def test_both_files_are_created_when_there_are_no_rows(tmp_path: Path) -> None:
    transport = FakeTransport([_page(), _page()])
    base_path, options_path = _collect(tmp_path, transport, groups=[BANK_GROUP, INVEST_GROUP])
    assert base_path.exists()
    assert options_path.exists()
    assert base_path.read_text(encoding=ENCODING) == ""
    assert options_path.read_text(encoding=ENCODING) == ""


def test_key_comes_from_the_environment_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(KEY_ENV_VAR, "envkey123")
    transport = FakeTransport([_page()])
    client = FinlifeClient(transport=transport, limiter=RateLimiter(0.0))
    client.search(COMPANY_SERVICE, BANK_GROUP)
    assert _query(transport.urls[0])[KEY_PARAM] == ["envkey123"]


def test_missing_key_raises_without_a_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(KEY_ENV_VAR, raising=False)
    transport = FakeTransport([])
    limiter = RateLimiter(0.0)
    with pytest.raises(MissingApiKeyError):
        FinlifeClient(transport=transport, limiter=limiter)


def test_default_transport_is_the_shared_urllib_transport(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorded: dict[str, Any] = {}

    def fake_transport(url: str, timeout: float) -> tuple[int, bytes]:
        recorded["url"] = url
        recorded["timeout"] = timeout
        return _page()

    monkeypatch.setattr(finlife_module, "urllib_transport", fake_transport)
    FinlifeClient(TEST_KEY, limiter=RateLimiter(0.0)).search(COMPANY_SERVICE, BANK_GROUP)
    assert recorded["url"] == (
        f"{BASE_URL}/{COMPANY_SERVICE}.json?{KEY_PARAM}={urllib.parse.quote_plus(TEST_KEY)}"
        f"&{GROUP_PARAM}={BANK_GROUP}&{PAGE_PARAM}=1"
    )
    assert recorded["timeout"] == 30.0


def test_repr_hides_the_key() -> None:
    text = repr(_client(FakeTransport([])))
    assert TEST_KEY not in text
    assert MASK in text


def test_connection_error_masks_every_form_of_the_key() -> None:
    forms = (
        TEST_KEY,
        urllib.parse.quote(TEST_KEY, safe=""),
        urllib.parse.quote_plus(TEST_KEY),
    )
    message = "연결하지 못했습니다: " + " / ".join(f"auth={form}" for form in forms)
    transport = RaisingTransport(lambda url: ApiConnectionError(message))
    client = _client(transport)
    with pytest.raises(ApiConnectionError) as caught:
        client.search(COMPANY_SERVICE, BANK_GROUP)
    text = str(caught.value)
    for form in forms:
        assert form not in text
    assert MASK in text


def test_api_error_message_masks_the_key_the_server_echoes() -> None:
    body = _json(
        {RESULT: {ERROR_CODE: KEY_ERROR_CODE, ERROR_MESSAGE: f"{KEY_ERROR_MESSAGE}: {TEST_KEY}"}}
    )
    client = _client(FakeTransport([body]))
    with pytest.raises(ApiError) as caught:
        client.search(COMPANY_SERVICE, BANK_GROUP)
    assert TEST_KEY not in caught.value.message
    assert MASK in caught.value.message


def test_the_key_is_in_the_url_only_and_never_in_the_csv(tmp_path: Path) -> None:
    transport = FakeTransport([_page([_product()])])
    base_path, options_path = _collect(tmp_path, transport, groups=BANK_GROUP)
    assert urllib.parse.quote_plus(TEST_KEY) in transport.urls[0]
    assert TEST_KEY not in base_path.read_text(encoding=ENCODING)
    assert TEST_KEY not in options_path.read_text(encoding=ENCODING)


def test_the_saving_service_uses_its_own_file_names(tmp_path: Path) -> None:
    transport = FakeTransport([_page()])
    base_path, options_path = _collect(
        tmp_path, transport, service=SAVING_SERVICE, groups=BANK_GROUP
    )
    assert base_path.name == f"finlife_{SAVING_SERVICE}_base.csv"
    assert options_path.name == f"finlife_{SAVING_SERVICE}_options.csv"


def test_a_finance_cd_that_is_not_text_is_rejected() -> None:
    transport = FakeTransport([])
    client = _client(transport)
    with pytest.raises(ValueError):
        client.search(COMPANY_SERVICE, BANK_GROUP, finance_cd=123)  # type: ignore[arg-type]
    assert transport.urls == []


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
        client.search("companySearch", "020000")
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


def _numbered_page(rows: list[Any], max_page: int, now_page: int) -> tuple[int, bytes]:
    """쪽 번호(`now_page_no`)를 실은 한 쪽 응답."""
    result = _result(rows)
    result[PAGE_COUNT] = max_page
    result[NOW_PAGE_COUNT] = now_page
    return _json({RESULT: result})


def test_pagination_collects_two_pages_under_the_page_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(collect_client, "MAX_PAGES", TWO_PAGES)
    responses = [
        _numbered_page([_product()], TWO_PAGES, 1),
        _numbered_page([_product()], TWO_PAGES, 2),
    ]
    transport = FakeTransport(responses)
    rows = _client(transport).search(COMPANY_SERVICE, BANK_GROUP)
    assert len(rows.base) == 2
    assert len(transport.urls) == 2


def test_pagination_raises_when_the_page_limit_leaves_pages_over(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(collect_client, "MAX_PAGES", TWO_PAGES)
    transport = FakeTransport([_numbered_page([_product()], 3, 1)])
    client = _client(transport)
    with pytest.raises(TooManyPagesError):
        client.search(COMPANY_SERVICE, BANK_GROUP)
    assert len(transport.urls) == 1


def test_a_page_number_that_does_not_match_is_invalid_response() -> None:
    responses = [_numbered_page([_product()], 2, 1), _numbered_page([_product()], 2, 1)]
    transport = FakeTransport(responses)
    client = _client(transport)
    with pytest.raises(ApiError) as caught:
        client.search(COMPANY_SERVICE, BANK_GROUP)
    assert caught.value.code == INVALID_RESPONSE
    assert NOW_PAGE_COUNT in str(caught.value)
    assert len(transport.urls) == 2


def test_a_page_number_on_an_empty_page_is_ignored() -> None:
    responses = [_numbered_page([_product()], 3, 1), _numbered_page([], 3, 9)]
    transport = FakeTransport(responses)
    rows = _client(transport).search(COMPANY_SERVICE, BANK_GROUP)
    assert len(rows.base) == 1
    assert len(transport.urls) == 2


def test_an_eighteen_digit_page_count_raises_too_many_pages() -> None:
    transport = FakeTransport([_page([_product()], max_page=EIGHTEEN_NINES)])
    client = _client(transport)
    with pytest.raises(TooManyPagesError):
        client.search(COMPANY_SERVICE, BANK_GROUP)


def test_a_nineteen_digit_page_count_is_invalid_response() -> None:
    transport = FakeTransport([_page([_product()], max_page=NINETEEN_NINES)])
    client = _client(transport)
    with pytest.raises(ApiError) as caught:
        client.search(COMPANY_SERVICE, BANK_GROUP)
    assert caught.value.code == INVALID_RESPONSE
