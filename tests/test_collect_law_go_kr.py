"""국가법령정보 프리셋의 테스트 — 가짜 전송만 쓰고 네트워크는 쓰지 않는다."""

from __future__ import annotations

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
    MissingApiKeyError,
    RateLimiter,
    TooManyPagesError,
)
from autoetl.collect.presets.law_go_kr import (
    BASE_URL,
    DEFAULT_DISPLAY,
    KEY_ENV_VAR,
    MAX_DISPLAY,
    ROW_KEYS,
    SERVICE,
    TARGETS,
    LawClient,
    collect_law,
)

TEST_OC = "law-oc-1234567890"
SPACE_OC = "law oc/with+symbols"
QUOTED_OC = urllib.parse.quote(SPACE_OC, safe="")
PLUS_OC = urllib.parse.quote_plus(SPACE_OC)

#: 전각 숫자 — ASCII 숫자 검사가 없으면 `int()`가 받아들여 버리는 값.
FULL_WIDTH_250 = "\uff12\uff15\uff10"
FULL_WIDTH_TWO = "\uff12"

TOTAL = "totalCnt"
PAGE = "page"
MASK = "****"
#: 쪽 상한을 살피려고 테스트가 줄여 끼우는 쪽 수.
TWO_PAGES = 2
#: 쪽 수를 넘어서는지 보는 18자리·19자리 숫자 글자.
EIGHTEEN_NINES = "9" * 18
NINETEEN_NINES = "9" * 19
_MISSING = object()
_ROOT_KEYS = {
    "law": "LawSearch",
    "prec": "PrecSearch",
    "admrul": "AdmrulSearch",
    "ordin": "OrdinSearch",
    "expc": "ExpcSearch",
}
_ROW_FIELDS = {
    "law": "법령명한글",
    "prec": "사건명",
    "admrul": "행정규칙명",
    "ordin": "자치법규명",
    "expc": "안건명",
}


def _json(payload: object, status: int = 200) -> tuple[int, bytes]:
    return status, json.dumps(payload, ensure_ascii=False).encode("utf-8")


def _query(url: str) -> dict[str, list[str]]:
    return urllib.parse.parse_qs(urllib.parse.urlsplit(url).query, keep_blank_values=True)


def _law_row(name: str = "가나다법") -> dict[str, Any]:
    return {
        "법령일련번호": 1234,
        "법령명한글": name,
        "법령ID": "001234",
        "공포일자": 20240105,
        "시행일자": 20240701,
    }


def _law_rows(count: int, start: int = 1) -> list[dict[str, Any]]:
    return [_law_row(f"가나다법{index}") for index in range(start, start + count)]


def _payload(
    target: str,
    rows: object = _MISSING,
    *,
    total: object = 10,
    page: object = 1,
    root: str | None = None,
    row_key: str | None = None,
) -> dict[str, Any]:
    section: dict[str, Any] = {"target": target, TOTAL: total, PAGE: page}
    if rows is not _MISSING:
        section[row_key if row_key is not None else ROW_KEYS[target]] = rows
    return {root if root is not None else _ROOT_KEYS[target]: section}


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


def _client(transport: FakeTransport, oc: str = TEST_OC) -> LawClient:
    return LawClient(oc, transport=transport, limiter=RateLimiter(0.0))


def _pages(*urls: str) -> list[str]:
    return [_query(url)[PAGE][0] for url in urls]


def test_constants_match_the_official_guide() -> None:
    assert SERVICE == "law"
    assert BASE_URL == "https://www.law.go.kr/DRF"
    assert KEY_ENV_VAR == "AUTOETL_LAW_OC"
    assert TARGETS == ("law", "prec", "admrul", "ordin", "expc")
    assert MAX_DISPLAY == 100
    assert DEFAULT_DISPLAY == 100


def test_request_url_has_the_documented_shape() -> None:
    transport = FakeTransport([_json(_payload("law", [_law_row()], total=1))])
    _client(transport).search("law", query="자동차", search_scope=2, sort="ddes")
    url = transport.urls[0]
    assert url.startswith("https://www.law.go.kr/DRF/lawSearch.do?")
    query = _query(url)
    assert query["OC"] == [TEST_OC]
    assert query["target"] == ["law"]
    assert query["type"] == ["JSON"]
    assert query["display"] == ["100"]
    assert query["query"] == ["자동차"]
    assert query["search"] == ["2"]
    assert query["sort"] == ["ddes"]
    assert query[PAGE] == ["1"]


def test_oc_comes_from_the_environment_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(KEY_ENV_VAR, "env-oc-98765")
    transport = FakeTransport([_json(_payload("law", [], total=0))])
    client = LawClient(transport=transport, limiter=RateLimiter(0.0))
    client.search("law")
    assert _query(transport.urls[0])["OC"] == ["env-oc-98765"]


def test_missing_oc_raises_without_a_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(KEY_ENV_VAR, raising=False)
    transport = FakeTransport([])
    limiter = RateLimiter(0.0)
    with pytest.raises(MissingApiKeyError):
        LawClient(transport=transport, limiter=limiter)


def test_oc_outer_whitespace_is_trimmed() -> None:
    transport = FakeTransport([_json(_payload("law", [], total=0))])
    _client(transport, f"  {TEST_OC}  ").search("law")
    assert _query(transport.urls[0])["OC"] == [TEST_OC]


def test_pagination_walks_every_page_up_to_total() -> None:
    transport = FakeTransport(
        [
            _json(_payload("law", _law_rows(100), total=250)),
            _json(_payload("law", _law_rows(100, 101), total=250, page=2)),
            _json(_payload("law", _law_rows(50, 201), total=250, page=3)),
        ]
    )
    rows = _client(transport).search("law")
    assert len(rows) == 250
    assert rows[-1]["법령명한글"] == "가나다법250"
    assert _pages(*transport.urls) == ["1", "2", "3"]


def test_total_count_as_digits_string_keeps_paging() -> None:
    transport = FakeTransport(
        [
            _json(_payload("law", _law_rows(100), total="150")),
            _json(_payload("law", _law_rows(50, 101), total="150", page=2)),
        ]
    )
    rows = _client(transport).search("law")
    assert len(rows) == 150
    assert _pages(*transport.urls) == ["1", "2"]


def test_total_count_as_integer_keeps_paging() -> None:
    transport = FakeTransport(
        [
            _json(_payload("law", _law_rows(3), total=4)),
            _json(_payload("law", _law_rows(1, 4), total=4, page=2)),
        ]
    )
    rows = _client(transport).search("law", display=3)
    assert len(rows) == 4
    assert _pages(*transport.urls) == ["1", "2"]


def test_empty_page_stops_paging_early() -> None:
    transport = FakeTransport(
        [
            _json(_payload("law", _law_rows(100), total=250)),
            _json(_payload("law", [], total=250, page=2)),
        ]
    )
    rows = _client(transport).search("law")
    assert len(rows) == 100
    assert len(transport.urls) == 2


def test_max_rows_stops_paging_and_trims_the_last_page() -> None:
    transport = FakeTransport(
        [
            _json(_payload("law", _law_rows(100), total=250)),
            _json(_payload("law", _law_rows(100, 101), total=250, page=2)),
        ]
    )
    rows = _client(transport).search("law", max_rows=120)
    assert len(rows) == 120
    assert rows[-1]["법령명한글"] == "가나다법120"
    assert len(transport.urls) == 2


def test_max_rows_below_display_fetches_one_page_only() -> None:
    transport = FakeTransport([_json(_payload("law", _law_rows(100), total=250))])
    rows = _client(transport).search("law", max_rows=40)
    assert len(rows) == 40
    assert len(transport.urls) == 1


def test_display_size_drives_the_page_arithmetic() -> None:
    transport = FakeTransport(
        [
            _json(_payload("law", _law_rows(37), total=40)),
            _json(_payload("law", _law_rows(3, 38), total=40, page=2)),
        ]
    )
    rows = _client(transport).search("law", display=37)
    assert len(rows) == 40
    assert _pages(*transport.urls) == ["1", "2"]


def test_single_row_object_is_wrapped_in_a_list() -> None:
    transport = FakeTransport([_json(_payload("prec", {"사건명": "가나다 사건"}, total=1))])
    rows = _client(transport).search("prec")
    assert rows == [{"사건명": "가나다 사건"}]


def test_missing_row_key_gives_an_empty_list() -> None:
    transport = FakeTransport([_json(_payload("law", total=0))])
    assert _client(transport).search("law") == []


def test_missing_row_key_with_a_positive_total_is_invalid_response() -> None:
    transport = FakeTransport([_json(_payload("law", total=5))])
    client = _client(transport)
    with pytest.raises(ApiError) as caught:
        client.search("law")
    assert caught.value.code == "invalid-response"
    assert "law" in caught.value.message


def test_full_width_total_count_is_rejected() -> None:
    transport = FakeTransport([_json(_payload("law", _law_rows(1), total=FULL_WIDTH_250))])
    client = _client(transport)
    with pytest.raises(ApiError) as caught:
        client.search("law")
    assert caught.value.code == "invalid-response"


def test_float_total_count_is_rejected() -> None:
    transport = FakeTransport([_json(_payload("law", _law_rows(1), total=250.0))])
    client = _client(transport)
    with pytest.raises(ApiError) as caught:
        client.search("law")
    assert caught.value.code == "invalid-response"


def test_full_width_page_number_is_rejected() -> None:
    transport = FakeTransport([_json(_payload("law", _law_rows(1), total=1, page=FULL_WIDTH_TWO))])
    client = _client(transport)
    with pytest.raises(ApiError) as caught:
        client.search("law")
    assert caught.value.code == "invalid-response"


def test_boolean_total_count_is_rejected() -> None:
    transport = FakeTransport([_json(_payload("law", _law_rows(1), total=True))])
    client = _client(transport)
    with pytest.raises(ApiError) as caught:
        client.search("law")
    assert caught.value.code == "invalid-response"


def test_missing_total_count_stops_after_the_first_page() -> None:
    row_key = {_ROW_FIELDS["law"]: "가나다법"}
    section: dict[str, Any] = {"target": "law", PAGE: 1, "law": [row_key]}
    transport = FakeTransport([_json({"LawSearch": section})])
    rows = _client(transport).search("law")
    assert rows == [row_key]
    assert len(transport.urls) == 1


def test_row_key_that_is_not_a_list_is_rejected() -> None:
    transport = FakeTransport([_json(_payload("law", "문자열 행 목록", total=1))])
    client = _client(transport)
    with pytest.raises(ApiError) as caught:
        client.search("law")
    assert caught.value.code == "invalid-response"


def test_query_must_be_a_string() -> None:
    query: Any = 123
    transport = FakeTransport([_json(_payload("law", [], total=0))])
    client = _client(transport)
    with pytest.raises(ValueError):
        client.search("law", query=query)


def test_blank_query_is_not_sent() -> None:
    transport = FakeTransport([_json(_payload("law", [], total=0))])
    _client(transport).search("law", query="   ")
    assert "query" not in _query(transport.urls[0])


def test_access_denied_envelope_becomes_access_denied_error() -> None:
    body = _json(
        {
            "result": "사용자 정보 검증에 실패하였습니다.",
            "msg": "OPEN API 호출 시 서버장비의 IP주소 및 도메인주소를 등록해 주세요.",
        }
    )
    client = _client(FakeTransport([body]))
    with pytest.raises(ApiError) as caught:
        client.search("law")
    assert caught.value.code == "access-denied"
    assert caught.value.service == SERVICE
    assert "사용자 정보 검증에 실패하였습니다." in caught.value.message
    assert "IP주소 및 도메인주소를 등록해 주세요." in caught.value.message


def test_http_error_uses_the_status_code() -> None:
    transport = FakeTransport([(500, b"<html>server error</html>")])
    client = _client(transport)
    with pytest.raises(ApiError) as caught:
        client.search("law")
    assert caught.value.code == "500"
    assert caught.value.status == 500


def test_non_json_body_is_invalid_response() -> None:
    transport = FakeTransport([(200, b"not-json")])
    client = _client(transport)
    with pytest.raises(ApiError) as caught:
        client.search("law")
    assert caught.value.code == "invalid-response"


def test_json_array_body_is_invalid_response() -> None:
    transport = FakeTransport([(200, b'[{"a": 1}]')])
    client = _client(transport)
    with pytest.raises(ApiError) as caught:
        client.search("law")
    assert caught.value.code == "invalid-response"


def test_row_that_is_not_an_object_is_invalid_response() -> None:
    transport = FakeTransport([_json(_payload("law", ["문자열 행"], total=1))])
    client = _client(transport)
    with pytest.raises(ApiError) as caught:
        client.search("law")
    assert caught.value.code == "invalid-response"


def test_payload_without_a_search_section_is_invalid_response() -> None:
    transport = FakeTransport([_json({"다른키": {"값": 1}})])
    client = _client(transport)
    with pytest.raises(ApiError) as caught:
        client.search("law")
    assert caught.value.code == "invalid-response"


def test_root_key_name_is_not_hardcoded() -> None:
    payload = _payload("law", [_law_row()], total=1, root="완전히다른루트")
    transport = FakeTransport([_json(payload)])
    rows = _client(transport).search("law")
    assert rows == [_law_row()]


@pytest.mark.parametrize("target", TARGETS)
def test_each_target_sends_its_name_and_reads_its_row_key(target: str) -> None:
    row = {_ROW_FIELDS[target]: "가나다"}
    transport = FakeTransport([_json(_payload(target, [row], total=1))])
    rows = _client(transport).search(target)
    assert _query(transport.urls[0])["target"] == [target]
    assert rows == [row]


def test_ordinance_rows_are_read_from_the_law_key() -> None:
    assert ROW_KEYS["ordin"] == "law"
    row = {_ROW_FIELDS["ordin"]: "가나다 조례"}
    transport = FakeTransport([_json(_payload("ordin", [row], total=1))])
    assert _client(transport).search("ordin") == [row]


def test_ordinance_rows_under_the_ordin_key_are_invalid_response() -> None:
    row = {_ROW_FIELDS["ordin"]: "가나다 조례"}
    payload = _payload("ordin", [row], total=5, row_key="ordin")
    transport = FakeTransport([_json(payload)])
    client = _client(transport)
    with pytest.raises(ApiError) as caught:
        client.search("ordin")
    assert caught.value.code == "invalid-response"


def test_row_fields_and_values_are_kept_as_the_response_gives_them() -> None:
    row = {
        "판례일련번호": 98765,
        "사건명": "가나다 사건",
        "사건번호": "2024다12345",
        "선고일자": 20240510,
        "판결유형": None,
    }
    transport = FakeTransport([_json(_payload("prec", [row], total=1))])
    assert _client(transport).search("prec") == [row]


def test_filters_are_sent_as_extra_parameters() -> None:
    transport = FakeTransport([_json(_payload("ordin", [], total=0))])
    filters = {"efYd": "20200101~20201231", "org": "6110000"}
    _client(transport).search("ordin", filters=filters)
    query = _query(transport.urls[0])
    assert query["efYd"] == ["20200101~20201231"]
    assert query["org"] == ["6110000"]


def test_empty_filter_values_are_not_sent() -> None:
    transport = FakeTransport([_json(_payload("law", [], total=0))])
    _client(transport).search("law", filters={"knd": "   ", "org": " 6110000 "})
    query = _query(transport.urls[0])
    assert "knd" not in query
    assert query["org"] == ["6110000"]


MANAGED_PARAMS = ("OC", "target", "type", "page", "display", "query", "search", "sort")


@pytest.mark.parametrize("name", MANAGED_PARAMS)
def test_filters_cannot_overwrite_the_managed_parameters(name: str) -> None:
    transport = FakeTransport([_json(_payload("law", [], total=0))])
    client = _client(transport)
    with pytest.raises(ValueError):
        client.search("law", filters={name: "값"})


def test_filters_reject_a_non_ascii_key() -> None:
    transport = FakeTransport([_json(_payload("law", [], total=0))])
    client = _client(transport)
    with pytest.raises(ValueError):
        client.search("law", filters={"법령": "가나다"})


def test_filters_reject_a_symbol_in_the_key() -> None:
    transport = FakeTransport([_json(_payload("law", [], total=0))])
    client = _client(transport)
    with pytest.raises(ValueError):
        client.search("law", filters={"ef-Yd": "20200101"})


def test_filters_reject_a_non_string_value() -> None:
    filters: dict[str, Any] = {"org": 6110000}
    transport = FakeTransport([_json(_payload("law", [], total=0))])
    client = _client(transport)
    with pytest.raises(ValueError):
        client.search("law", filters=filters)


def test_unknown_target_is_rejected() -> None:
    transport = FakeTransport([_json(_payload("law", [], total=0))])
    client = _client(transport)
    with pytest.raises(ValueError):
        client.search("statute")


def test_display_below_one_is_rejected() -> None:
    transport = FakeTransport([_json(_payload("law", [], total=0))])
    client = _client(transport)
    with pytest.raises(ValueError):
        client.search("law", display=0)


def test_display_above_the_documented_maximum_is_rejected() -> None:
    transport = FakeTransport([_json(_payload("law", [], total=0))])
    client = _client(transport)
    with pytest.raises(ValueError):
        client.search("law", display=101)


def test_display_boolean_is_rejected() -> None:
    transport = FakeTransport([_json(_payload("law", [], total=0))])
    client = _client(transport)
    with pytest.raises(ValueError):
        client.search("law", display=True)


def test_max_rows_below_one_is_rejected() -> None:
    transport = FakeTransport([_json(_payload("law", [], total=0))])
    client = _client(transport)
    with pytest.raises(ValueError):
        client.search("law", max_rows=0)


def test_max_rows_boolean_is_rejected() -> None:
    transport = FakeTransport([_json(_payload("law", [], total=0))])
    client = _client(transport)
    with pytest.raises(ValueError):
        client.search("law", max_rows=True)


def test_search_scope_outside_one_and_two_is_rejected() -> None:
    transport = FakeTransport([_json(_payload("law", [], total=0))])
    client = _client(transport)
    with pytest.raises(ValueError):
        client.search("law", search_scope=3)


def test_search_scope_boolean_is_rejected() -> None:
    transport = FakeTransport([_json(_payload("law", [], total=0))])
    client = _client(transport)
    with pytest.raises(ValueError):
        client.search("law", search_scope=True)


def test_search_scope_float_is_rejected() -> None:
    transport = FakeTransport([_json(_payload("law", [], total=0))])
    client = _client(transport)
    scope: Any = 1.0
    with pytest.raises(ValueError):
        client.search("law", search_scope=scope)


def test_collect_law_writes_a_bom_csv_with_formula_guard(tmp_path: Path) -> None:
    row = {"사건명": "=SUM(A1)", "사건번호": "2024다12345"}
    transport = FakeTransport([_json(_payload("prec", [row], total=1))])
    path = collect_law(
        tmp_path,
        "prec",
        oc=TEST_OC,
        transport=transport,
        limiter=RateLimiter(0.0),
    )
    assert path.name == "law_prec.csv"
    text = path.read_text(encoding="utf-8-sig")
    assert "'=SUM(A1)" in text
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")


def test_collect_law_creates_the_output_directory(tmp_path: Path) -> None:
    transport = FakeTransport([_json(_payload("law", _law_rows(2), total=2))])
    path = collect_law(
        tmp_path / "nested",
        "law",
        oc=TEST_OC,
        transport=transport,
        limiter=RateLimiter(0.0),
    )
    assert path.exists()
    assert path.parent == tmp_path / "nested"


def test_collect_csv_never_contains_the_oc(tmp_path: Path) -> None:
    transport = FakeTransport([_json(_payload("law", _law_rows(1), total=1))])
    path = collect_law(
        tmp_path,
        "law",
        oc=TEST_OC,
        transport=transport,
        limiter=RateLimiter(0.0),
    )
    assert TEST_OC not in path.read_text(encoding="utf-8-sig")


def test_repr_hides_the_oc() -> None:
    text = repr(_client(FakeTransport([])))
    assert TEST_OC not in text
    assert MASK in text


def test_connection_error_masks_both_encoded_oc_forms() -> None:
    transport = RaisingTransport(lambda url: ApiConnectionError(f"연결하지 못했습니다: {url}"))
    client = LawClient(SPACE_OC, transport=transport, limiter=RateLimiter(0.0))
    with pytest.raises(ApiConnectionError) as caught:
        client.search("law")
    text = str(caught.value)
    assert SPACE_OC not in text
    assert QUOTED_OC not in text
    assert PLUS_OC not in text
    assert MASK in text


def test_access_denied_message_masks_the_oc() -> None:
    body = _json(
        {
            "result": "사용자 정보 검증에 실패하였습니다.",
            "msg": f"등록되지 않은 OC입니다: {SPACE_OC} ({QUOTED_OC})",
        }
    )
    client = LawClient(SPACE_OC, transport=FakeTransport([body]), limiter=RateLimiter(0.0))
    with pytest.raises(ApiError) as caught:
        client.search("law")
    assert caught.value.code == "access-denied"
    assert SPACE_OC not in caught.value.message
    assert QUOTED_OC not in caught.value.message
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
        client.search("law", query="민법")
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
        _json(_payload("law", _law_rows(100), total=200, page=1)),
        _json(_payload("law", _law_rows(100, 101), total=200, page=2)),
    ]
    transport = FakeTransport(responses)
    rows = _client(transport).search("law")
    assert len(rows) == 200
    assert len(transport.urls) == 2


def test_pagination_raises_when_the_page_limit_leaves_pages_over(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(collect_client, "MAX_PAGES", TWO_PAGES)
    transport = FakeTransport([_json(_payload("law", _law_rows(100), total=250, page=1))])
    client = _client(transport)
    with pytest.raises(TooManyPagesError):
        client.search("law")
    assert len(transport.urls) == 1


def test_a_user_page_cap_under_the_limit_is_not_an_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(collect_client, "MAX_PAGES", TWO_PAGES)
    responses = [
        _json(_payload("law", _law_rows(100), total=250, page=1)),
        _json(_payload("law", _law_rows(50, 101), total=250, page=2)),
    ]
    transport = FakeTransport(responses)
    rows = _client(transport).search("law", max_rows=150)
    assert len(rows) == 150
    assert len(transport.urls) == 2


def test_a_page_number_that_does_not_match_is_invalid_response() -> None:
    responses = [
        _json(_payload("law", _law_rows(100), total=250, page=1)),
        _json(_payload("law", _law_rows(100, 101), total=250, page=1)),
    ]
    transport = FakeTransport(responses)
    client = _client(transport)
    with pytest.raises(ApiError) as info:
        client.search("law")
    assert info.value.code == "invalid-response"
    assert PAGE in str(info.value)
    assert len(transport.urls) == 2


def test_a_page_number_on_an_empty_page_is_ignored() -> None:
    responses = [
        _json(_payload("law", _law_rows(100), total=250, page=1)),
        _json(_payload("law", [], total=250, page=9)),
    ]
    transport = FakeTransport(responses)
    rows = _client(transport).search("law")
    assert len(rows) == 100
    assert len(transport.urls) == 2


def test_an_eighteen_digit_total_count_raises_too_many_pages() -> None:
    transport = FakeTransport([_json(_payload("law", _law_rows(100), total=EIGHTEEN_NINES))])
    client = _client(transport)
    with pytest.raises(TooManyPagesError):
        client.search("law")


def test_a_nineteen_digit_total_count_is_invalid_response() -> None:
    transport = FakeTransport([_json(_payload("law", _law_rows(100), total=NINETEEN_NINES))])
    client = _client(transport)
    with pytest.raises(ApiError) as info:
        client.search("law")
    assert info.value.code == "invalid-response"
