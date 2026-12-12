"""공공데이터포털 공통 클라이언트의 테스트 — 가짜 전송만 쓰고 네트워크는 쓰지 않는다."""

from __future__ import annotations

import json
import urllib.parse
from collections.abc import Sequence
from typing import Any

import pytest

from autoetl.collect import client as collect_client
from autoetl.collect.client import (
    INVALID_RESPONSE,
    ApiError,
    ApiLimitExceeded,
    MissingApiKeyError,
    RateLimiter,
    TooManyPagesError,
)
from autoetl.collect.presets.data_go_kr import (
    KEY_ENV_VAR,
    RESULT_CODES,
    DataGoKrClient,
    _int_field,
    normalize_api_key,
)

TEST_KEY = "test-key-1234567890+/="
PATH = "/1234567/SampleService/getSample"
#: 쪽 상한을 살피려고 테스트가 줄여 끼우는 쪽 수.
TWO_PAGES = 2
#: 쪽 수를 넘어서는지 보는 숫자 글자 — 18자리와 19자리.
EIGHTEEN_NINES = "9" * 18
NINETEEN_NINES = "9" * 19

GATEWAY_XML = (
    "<OpenAPI_ServiceResponse><cmmMsgHeader>"
    "<errMsg>SERVICE ERROR</errMsg>"
    "<returnAuthMsg>등록되지 않은 서비스 키</returnAuthMsg>"
    "<returnReasonCode>30</returnReasonCode>"
    "</cmmMsgHeader></OpenAPI_ServiceResponse>"
)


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


def _client(transport: FakeTransport, api_key: str = TEST_KEY) -> DataGoKrClient:
    return DataGoKrClient(api_key, transport=transport, limiter=RateLimiter(0.0))


def _query(url: str) -> dict[str, list[str]]:
    return urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)


def _xml_page(rows: list[str], total: int | str, code: str = "00", page_no: int = 1) -> bytes:
    items = "".join(f"<item>{row}</item>" for row in rows)
    xml = (
        "<response><header>"
        f"<resultCode>{code}</resultCode><resultMsg>OK</resultMsg>"
        "</header><body>"
        f"<items>{items}</items><numOfRows>10</numOfRows><pageNo>{page_no}</pageNo>"
        f"<totalCount>{total}</totalCount>"
        "</body></response>"
    )
    return xml.encode("utf-8")


def _json_page(items: object, total: int | str, code: str = "00", page_no: int = 1) -> bytes:
    payload: dict[str, Any] = {
        "response": {
            "header": {"resultCode": code, "resultMsg": "OK"},
            "body": {"items": items, "numOfRows": 10, "pageNo": page_no, "totalCount": total},
        }
    }
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


def test_result_codes_cover_the_official_table() -> None:
    assert set(RESULT_CODES) >= {"00", "03", "22", "23", "29", "30", "31"}


def test_result_codes_describe_no_data() -> None:
    assert RESULT_CODES["03"] == "데이터 없음"


def test_normalize_api_key_decodes_an_encoded_value() -> None:
    encoded = urllib.parse.quote(TEST_KEY, safe="")
    assert normalize_api_key(encoded) == TEST_KEY


def test_normalize_api_key_leaves_a_plain_value_alone() -> None:
    assert normalize_api_key(f"  {TEST_KEY}  ") == TEST_KEY


def test_client_reads_the_key_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(KEY_ENV_VAR, TEST_KEY)
    transport = FakeTransport([(200, _json_page([], 0))])
    DataGoKrClient(transport=transport, limiter=RateLimiter(0.0)).get_items(PATH, {})
    assert _query(transport.urls[0])["serviceKey"] == [TEST_KEY]


def test_client_without_a_key_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(KEY_ENV_VAR, raising=False)
    with pytest.raises(MissingApiKeyError) as info:
        DataGoKrClient()
    assert KEY_ENV_VAR in str(info.value)


def test_client_keeps_the_key_out_of_repr_and_str() -> None:
    client = _client(FakeTransport([]))
    assert TEST_KEY not in repr(client)
    assert TEST_KEY not in str(client)


def test_request_url_carries_the_decoded_key_once() -> None:
    transport = FakeTransport([(200, _json_page([], 0))])
    _client(transport).get_items(PATH, {"LAWD_CD": "11110"})
    query = _query(transport.urls[0])
    assert query["serviceKey"] == [TEST_KEY]
    assert query["LAWD_CD"] == ["11110"]


def test_request_url_uses_the_portal_base() -> None:
    transport = FakeTransport([(200, _json_page([], 0))])
    _client(transport).get_items(PATH, {})
    assert urllib.parse.urlsplit(transport.urls[0]).netloc == "apis.data.go.kr"


def test_encoded_and_decoded_keys_build_the_same_url() -> None:
    encoded = urllib.parse.quote(TEST_KEY, safe="")
    plain = FakeTransport([(200, _json_page([], 0))])
    quoted = FakeTransport([(200, _json_page([], 0))])
    _client(plain).get_items(PATH, {})
    _client(quoted, encoded).get_items(PATH, {})
    assert plain.urls == quoted.urls


def test_get_items_sends_paging_and_optional_type() -> None:
    transport = FakeTransport([(200, _json_page([], 0))])
    _client(transport).get_items(PATH, {}, data_type="JSON", num_of_rows=7)
    query = _query(transport.urls[0])
    assert query["pageNo"] == ["1"]
    assert query["numOfRows"] == ["7"]
    assert query["dataType"] == ["JSON"]


def test_get_items_omits_the_data_type_when_not_given() -> None:
    transport = FakeTransport([(200, _json_page([], 0))])
    _client(transport).get_items(PATH, {})
    assert "dataType" not in _query(transport.urls[0])


def test_get_items_reads_xml_items() -> None:
    body = _xml_page(["<name>가나다</name><value>1</value>"], total=1)
    rows = _client(FakeTransport([(200, body)])).get_items(PATH, {})
    assert rows == [{"name": "가나다", "value": "1"}]


def test_get_items_strips_whitespace_around_xml_text() -> None:
    body = _xml_page(["<name>  가나다  </name>"], total=1)
    rows = _client(FakeTransport([(200, body)])).get_items(PATH, {})
    assert rows[0]["name"] == "가나다"


def test_get_items_accepts_the_three_digit_ok_code() -> None:
    body = _xml_page([], total=0, code="000")
    assert _client(FakeTransport([(200, body)])).get_items(PATH, {}) == []


def test_get_items_returns_empty_without_an_items_node() -> None:
    body = b"<response><header><resultCode>00</resultCode></header><body/></response>"
    assert _client(FakeTransport([(200, body)])).get_items(PATH, {}) == []


def test_get_items_ignores_a_non_numeric_total_count() -> None:
    body = (
        b"<response><header><resultCode>00</resultCode></header>"
        b"<body><totalCount>many</totalCount></body></response>"
    )
    transport = FakeTransport([(200, body)])
    rows = _client(transport).get_items(PATH, {})
    assert rows == []
    assert len(transport.urls) == 1


def test_get_items_reads_a_single_json_item_object() -> None:
    body = _json_page({"item": {"name": "가나다"}}, total=1)
    rows = _client(FakeTransport([(200, body)])).get_items(PATH, {})
    assert rows == [{"name": "가나다"}]


def test_get_items_reads_an_empty_items_string() -> None:
    body = _json_page("", total=0)
    assert _client(FakeTransport([(200, body)])).get_items(PATH, {}) == []


def test_get_items_reads_json_items_given_as_a_list() -> None:
    body = _json_page([{"name": "가나다"}, "값"], total=2)
    rows = _client(FakeTransport([(200, body)])).get_items(PATH, {})
    assert rows == [{"name": "가나다"}]


def test_get_items_collects_every_page() -> None:
    pages = [
        (200, _json_page([{"name": f"가{n}"} for n in range(10)], total=25, page_no=1)),
        (200, _json_page([{"name": f"나{n}"} for n in range(10)], total=25, page_no=2)),
        (200, _json_page([{"name": f"다{n}"} for n in range(5)], total=25, page_no=3)),
    ]
    transport = FakeTransport(pages)
    rows = _client(transport).get_items(PATH, {}, num_of_rows=10)
    assert len(rows) == 25
    assert len(transport.urls) == 3
    assert _query(transport.urls[2])["pageNo"] == ["3"]


def test_get_items_stops_on_an_empty_page_before_the_total_count() -> None:
    pages = [
        (200, _json_page([{"name": "가"}], total=25)),
        (200, _json_page([], total=25)),
    ]
    transport = FakeTransport(pages)
    rows = _client(transport).get_items(PATH, {}, num_of_rows=10)
    assert len(rows) == 1
    assert len(transport.urls) == 2


def test_get_items_stops_at_max_pages() -> None:
    pages = [
        (200, _json_page([{"name": "가"}], total=100, page_no=1)),
        (200, _json_page([{"name": "가"}], total=100, page_no=2)),
    ]
    transport = FakeTransport(pages)
    _client(transport).get_items(PATH, {}, num_of_rows=1, max_pages=2)
    assert len(transport.urls) == 2


def test_get_items_stops_after_one_page_without_a_total_count() -> None:
    payload = {
        "response": {"header": {"resultCode": "00"}, "body": {"items": {"item": {"a": "1"}}}}
    }
    transport = FakeTransport([(200, json.dumps(payload).encode("utf-8"))])
    _client(transport).get_items(PATH, {})
    assert len(transport.urls) == 1


def test_get_items_returns_empty_for_no_data() -> None:
    body = _xml_page([], total=0, code="03")
    assert _client(FakeTransport([(200, body)])).get_items(PATH, {}) == []


@pytest.mark.parametrize("code", ["22", "23"])
def test_get_items_raises_limit_exceeded(code: str) -> None:
    body = _json_page([], total=0, code=code)
    client = _client(FakeTransport([(200, body)]))
    with pytest.raises(ApiLimitExceeded) as info:
        client.get_items(PATH, {})
    assert info.value.code == code


def test_get_items_raises_for_a_gateway_error() -> None:
    transport = FakeTransport([(200, GATEWAY_XML.encode("utf-8"))])
    client = _client(transport)
    with pytest.raises(ApiError) as info:
        client.get_items(PATH, {}, data_type="JSON")
    assert info.value.code == "30"
    assert info.value.message == "등록되지 않은 서비스 키"


def test_get_items_reads_a_gateway_error_in_json() -> None:
    payload = {
        "OpenAPI_ServiceResponse": {
            "cmmMsgHeader": {"returnReasonCode": "30", "errMsg": "SERVICE ERROR"}
        }
    }
    transport = FakeTransport([(200, json.dumps(payload).encode("utf-8"))])
    client = _client(transport)
    with pytest.raises(ApiError) as info:
        client.get_items(PATH, {})
    assert info.value.message == "SERVICE ERROR"


def test_get_items_falls_back_to_the_guide_text() -> None:
    body = (
        b"<OpenAPI_ServiceResponse><cmmMsgHeader>"
        b"<returnReasonCode>30</returnReasonCode>"
        b"</cmmMsgHeader></OpenAPI_ServiceResponse>"
    )
    client = _client(FakeTransport([(200, body)]))
    with pytest.raises(ApiError) as info:
        client.get_items(PATH, {})
    assert info.value.message == RESULT_CODES["30"]


def test_get_items_falls_back_to_the_http_status() -> None:
    transport = FakeTransport([(500, b"<html>server error</html>")])
    client = _client(transport)
    with pytest.raises(ApiError) as info:
        client.get_items(PATH, {})
    assert info.value.code == "500"
    assert info.value.status == 500


def test_get_items_reads_the_code_from_an_http_error_body() -> None:
    transport = FakeTransport([(500, GATEWAY_XML.encode("utf-8"))])
    client = _client(transport)
    with pytest.raises(ApiError) as info:
        client.get_items(PATH, {})
    assert info.value.code == "30"
    assert info.value.status == 500


def test_get_items_rejects_a_response_without_a_code() -> None:
    body = b"<response><header><resultMsg>OK</resultMsg></header></response>"
    client = _client(FakeTransport([(200, body)]))
    with pytest.raises(ApiError) as info:
        client.get_items(PATH, {})
    assert info.value.code == "invalid-response"


def test_get_items_rejects_xml_without_a_header() -> None:
    body = b"<response><body><items/></body></response>"
    client = _client(FakeTransport([(200, body)]))
    with pytest.raises(ApiError) as info:
        client.get_items(PATH, {})
    assert info.value.code == "invalid-response"


def test_get_items_rejects_an_unreadable_body() -> None:
    client = _client(FakeTransport([(200, b"not json or xml")]))
    with pytest.raises(ApiError) as info:
        client.get_items(PATH, {})
    assert info.value.code == "invalid-response"


def test_get_items_rejects_broken_json() -> None:
    client = _client(FakeTransport([(200, b"{not json")]))
    with pytest.raises(ApiError) as info:
        client.get_items(PATH, {})
    assert info.value.code == "invalid-response"


def test_get_items_rejects_json_without_a_response_key() -> None:
    client = _client(FakeTransport([(200, b'{"other": 1}')]))
    with pytest.raises(ApiError) as info:
        client.get_items(PATH, {})
    assert info.value.code == "invalid-response"


def test_get_items_returns_empty_for_unknown_items_shape() -> None:
    body = _json_page({"other": 1}, total=0)
    assert _client(FakeTransport([(200, body)])).get_items(PATH, {}) == []


def test_get_items_reads_a_string_total_count() -> None:
    pages = [
        (200, _json_page([{"name": f"가{n}"} for n in range(10)], total="25", page_no=1)),
        (200, _json_page([{"name": f"나{n}"} for n in range(10)], total="25", page_no=2)),
        (200, _json_page([{"name": f"다{n}"} for n in range(5)], total="25", page_no=3)),
    ]
    transport = FakeTransport(pages)
    rows = _client(transport).get_items(PATH, {}, num_of_rows=10)
    assert len(rows) == 25
    assert len(transport.urls) == 3


def test_int_field_ignores_a_boolean_total_count() -> None:
    assert _int_field({"totalCount": True}, "totalCount") is None


def test_int_field_reads_only_ascii_digits() -> None:
    assert _int_field({"totalCount": "²"}, "totalCount") is None
    assert _int_field({"totalCount": "2"}, "totalCount") == 2
    assert _int_field({"totalCount": 2}, "totalCount") == 2


def test_get_items_ignores_a_superscript_total_count() -> None:
    body = _xml_page([], total="²")
    transport = FakeTransport([(200, body)])
    assert _client(transport).get_items(PATH, {}) == []
    assert len(transport.urls) == 1


def test_get_items_rejects_an_ok_code_on_an_http_error() -> None:
    body = _json_page([], total=0)
    client = _client(FakeTransport([(502, body)]))
    with pytest.raises(ApiError) as info:
        client.get_items(PATH, {})
    assert info.value.status == 502


def test_get_items_rejects_a_no_data_code_on_an_http_error() -> None:
    body = _xml_page([], total=0, code="03")
    client = _client(FakeTransport([(502, body)]))
    with pytest.raises(ApiError) as info:
        client.get_items(PATH, {})
    assert info.value.code == "03"
    assert info.value.status == 502


def test_get_items_reports_an_html_error_page_by_its_status() -> None:
    body = b"<!DOCTYPE html><html><body>Bad Gateway</body></html>"
    client = _client(FakeTransport([(502, body)]))
    with pytest.raises(ApiError) as info:
        client.get_items(PATH, {})
    assert info.value.code == "502"
    assert info.value.status == 502


def test_get_items_rejects_a_json_value_that_is_not_an_object() -> None:
    client = _client(FakeTransport([(200, b"[1, 2]")]))
    with pytest.raises(ApiError) as info:
        client.get_items(PATH, {})
    assert info.value.code == "invalid-response"


def test_get_items_rejects_a_doctype() -> None:
    xml = "<?xml version='1.0'?><!DOCTYPE response><response/>"
    body = xml.encode("utf-16")
    client = _client(FakeTransport([(200, body)]))
    with pytest.raises(ApiError) as info:
        client.get_items(PATH, {})
    assert info.value.code == "invalid-xml"


def test_get_items_rejects_a_bad_num_of_rows() -> None:
    client = _client(FakeTransport([]))
    with pytest.raises(ValueError):
        client.get_items(PATH, {}, num_of_rows=0)


def test_get_items_rejects_a_bad_max_pages() -> None:
    client = _client(FakeTransport([]))
    with pytest.raises(ValueError):
        client.get_items(PATH, {}, max_pages=0)


def test_errors_keep_the_key_out() -> None:
    transport = FakeTransport([(200, GATEWAY_XML.encode("utf-8"))])
    client = _client(transport)
    with pytest.raises(ApiError) as info:
        client.get_items(PATH, {})
    assert TEST_KEY not in str(info.value)
    assert TEST_KEY not in repr(info.value)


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
        client.get_items(PATH, {})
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


def test_get_items_collects_two_pages_under_the_page_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(collect_client, "MAX_PAGES", TWO_PAGES)
    pages = [
        (200, _json_page([{"name": f"가{n}"} for n in range(10)], total=20, page_no=1)),
        (200, _json_page([{"name": f"나{n}"} for n in range(10)], total=20, page_no=2)),
    ]
    transport = FakeTransport(pages)
    rows = _client(transport).get_items(PATH, {}, num_of_rows=10)
    assert len(rows) == 20
    assert len(transport.urls) == 2


def test_get_items_raises_when_the_page_limit_leaves_pages_over(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(collect_client, "MAX_PAGES", TWO_PAGES)
    transport = FakeTransport([(200, _json_page([{"name": "가"}] * 10, total=30, page_no=1))])
    client = _client(transport)
    with pytest.raises(TooManyPagesError):
        client.get_items(PATH, {}, num_of_rows=10)
    assert len(transport.urls) == 1


def test_get_items_stops_at_max_pages_under_the_page_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(collect_client, "MAX_PAGES", TWO_PAGES)
    pages = [
        (200, _json_page([{"name": "가"}] * 10, total=30, page_no=1)),
        (200, _json_page([{"name": "나"}] * 10, total=30, page_no=2)),
    ]
    transport = FakeTransport(pages)
    rows = _client(transport).get_items(PATH, {}, num_of_rows=10, max_pages=TWO_PAGES)
    assert len(rows) == 20
    assert len(transport.urls) == 2


def test_get_items_rejects_a_page_number_that_does_not_match() -> None:
    pages = [
        (200, _json_page([{"name": "가"}], total=30, page_no=1)),
        (200, _json_page([{"name": "나"}], total=30, page_no=1)),
    ]
    transport = FakeTransport(pages)
    client = _client(transport)
    with pytest.raises(ApiError) as info:
        client.get_items(PATH, {}, num_of_rows=1)
    assert info.value.code == "invalid-response"
    assert "pageNo" in str(info.value)
    assert len(transport.urls) == 2


def test_get_items_ignores_a_page_number_on_an_empty_page() -> None:
    pages = [
        (200, _json_page([{"name": "가"}], total=30, page_no=1)),
        (200, _json_page([], total=30, page_no=7)),
    ]
    transport = FakeTransport(pages)
    rows = _client(transport).get_items(PATH, {}, num_of_rows=1)
    assert len(rows) == 1
    assert len(transport.urls) == 2


def test_get_items_reads_the_page_number_from_xml() -> None:
    pages = [
        (200, _xml_page(["<name>가</name>"], total=2, page_no=1)),
        (200, _xml_page(["<name>나</name>"], total=2, page_no=2)),
    ]
    transport = FakeTransport(pages)
    rows = _client(transport).get_items(PATH, {}, num_of_rows=1)
    assert [row["name"] for row in rows] == ["가", "나"]
    assert len(transport.urls) == 2


def test_get_items_rejects_an_xml_page_number_that_does_not_match() -> None:
    pages = [
        (200, _xml_page(["<name>가</name>"], total=2, page_no=1)),
        (200, _xml_page(["<name>나</name>"], total=2, page_no=1)),
    ]
    transport = FakeTransport(pages)
    client = _client(transport)
    with pytest.raises(ApiError) as info:
        client.get_items(PATH, {}, num_of_rows=1)
    assert info.value.code == INVALID_RESPONSE
    assert len(transport.urls) == 2


def test_get_items_stops_after_a_total_count_too_long_to_read() -> None:
    body = _json_page([{"name": "가"}], total=NINETEEN_NINES, page_no=1)
    transport = FakeTransport([(200, body)])
    rows = _client(transport).get_items(PATH, {})
    assert len(rows) == 1
    assert len(transport.urls) == 1


def test_get_items_raises_for_an_eighteen_digit_total_count() -> None:
    body = _json_page([{"name": "가"}], total=EIGHTEEN_NINES, page_no=1)
    client = _client(FakeTransport([(200, body)]))
    with pytest.raises(TooManyPagesError):
        client.get_items(PATH, {})
