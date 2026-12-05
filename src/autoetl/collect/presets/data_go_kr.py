"""공공데이터포털 프리셋 공통 — 인증키 정규화, 결과 코드 해석, 쪽 넘김 수집."""

from __future__ import annotations

import urllib.parse
import xml.etree.ElementTree as ElementTree
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from autoetl.collect.client import (
    ApiError,
    ApiKey,
    ApiLimitExceeded,
    DtdDeclarationError,
    RateLimiter,
    Transport,
    ascii_int,
    check_page_echo,
    check_page_limit,
    decode_json,
    pages_for,
    read_int,
    reject_dtd_declarations,
    resolve_api_key,
    urllib_transport,
)

SERVICE = "data.go.kr"
BASE_URL = "https://apis.data.go.kr"
KEY_ENV_VAR = "AUTOETL_DATA_GO_KR_API_KEY"
KEY_PARAM = "serviceKey"

HTTP_OK = 200
#: 포털 공통 결과 코드의 정상 값.
RESULT_OK = "00"
#: 기관 API(실거래가 등)가 정상으로 보내는 세 자리 값.
RESULT_OK_LONG = "000"
RESULT_NO_DATA = "03"
#: 일일·초당 호출 한도 초과 코드.
LIMIT_EXCEEDED_CODES = frozenset({"22", "23"})
DEFAULT_NUM_OF_ROWS = 100
#: 응답 본문을 해석할 수 없을 때 ApiError에 싣는 메시지.
_UNREADABLE_RESPONSE = "응답을 해석하지 못했습니다."

#: 포털 오픈API 에러코드 표(에러코드 → 설명). 20은 인증키 누락과 접근 거부 두 뜻이 있다.
RESULT_CODES: dict[str, str] = {
    "00": "정상",
    "01": "애플리케이션 에러",
    "02": "데이터베이스 에러",
    "03": "데이터 없음",
    "04": "HTTP 에러",
    "05": "서비스 연결 실패",
    "10": "잘못된 요청 파라미터",
    "11": "필수 요청 파라미터 누락",
    "12": "해당 오픈API 서비스가 없거나 폐기됨",
    "20": "서비스 접근 거부 또는 인증키 누락",
    "21": "일시적으로 사용할 수 없는 서비스 키",
    "22": "서비스 요청 제한 횟수 초과",
    "23": "초당 서비스 요청 제한 횟수 초과",
    "29": "차단된 IP에서 호출",
    "30": "등록되지 않은 서비스 키",
    "31": "기한 만료된 서비스 키",
    "32": "등록되지 않은 IP",
    "33": "서명되지 않은 호출",
    "99": "기타 에러",
}


def normalize_api_key(value: str) -> str:
    """Encoding(`%` 포함)·Decoding 두 형태의 키를 원래 키 하나로 맞춘다."""
    token = value.strip()
    if "%" in token:
        return urllib.parse.unquote(token)
    return token


@dataclass(frozen=True)
class _Page:
    """응답 한 쪽에서 읽은 결과와 전체 건수, 그리고 응답이 되돌려준 쪽 번호."""

    items: list[dict[str, Any]]
    total_count: int | None
    page_no: int | None = None


@dataclass(frozen=True)
class _Envelope:
    """정상 응답과 게이트웨이 오류 응답을 같은 모양으로 담는다."""

    code: str
    message: str
    items: list[dict[str, Any]]
    total_count: int | None
    page_no: int | None = None


class DataGoKrClient:
    """공공데이터포털 오픈API를 표준 라이브러리만으로 호출한다.

    키는 직접 준 값을 먼저 쓰고, 없으면 `AUTOETL_DATA_GO_KR_API_KEY` 환경 변수를 읽는다.
    포털이 보여 주는 Encoding·Decoding 두 형태를 모두 받아 한 번만 인코딩해 보낸다.
    `transport`와 `limiter`는 테스트가 가짜 구현으로 바꿔 끼울 수 있다.
    """

    def __init__(
        self,
        api_key: str | None = None,
        *,
        transport: Transport | None = None,
        limiter: RateLimiter | None = None,
        timeout: float = 30.0,
    ) -> None:
        """키를 정규화하고 전송·간격 제한 도구를 준비한다."""
        resolved = resolve_api_key(api_key, KEY_ENV_VAR)
        self._api_key = ApiKey(normalize_api_key(resolved.secret))
        self._transport: Transport = urllib_transport if transport is None else transport
        self._limiter = RateLimiter() if limiter is None else limiter
        self._timeout = timeout

    def __repr__(self) -> str:
        """키 값 대신 가린 표시만 보여 준다."""
        return f"DataGoKrClient(api_key={self._api_key.masked()})"

    def get_items(
        self,
        path: str,
        params: Mapping[str, str],
        *,
        data_type: str | None = None,
        num_of_rows: int = DEFAULT_NUM_OF_ROWS,
        max_pages: int | None = None,
    ) -> list[dict[str, Any]]:
        """`pageNo`를 1부터 넘기며 `totalCount`만큼 결과를 모은다.

        `max_pages`를 주면 그 수만큼만 받고, 데이터 없음(03)은 빈 목록으로 본다.
        `totalCount`가 남았더라도 정상 응답의 빈 쪽이 오면 거기서 멈춘다.
        받을 쪽이 상한을 넘으면 `TooManyPagesError`를 내고, 행이 있는 쪽의 쪽 번호가
        요청한 값과 다르면 `ApiError`를 낸다.
        """
        if num_of_rows < 1:
            raise ValueError("num_of_rows는 1 이상이어야 합니다.")
        if max_pages is not None and max_pages < 1:
            raise ValueError("max_pages는 1 이상이어야 합니다.")
        rows: list[dict[str, Any]] = []
        page_no = 1
        while True:
            page = self._fetch_page(
                path,
                params,
                data_type=data_type,
                num_of_rows=num_of_rows,
                page_no=page_no,
            )
            check_page_echo(SERVICE, "pageNo", page_no, page.page_no, has_rows=bool(page.items))
            rows.extend(page.items)
            if not page.items:
                break
            if max_pages is not None and page_no >= max_pages:
                break
            if page.total_count is None or page_no * num_of_rows >= page.total_count:
                break
            next_page = page_no + 1
            last_page = pages_for(page.total_count, num_of_rows)
            if max_pages is not None:
                last_page = min(last_page, max_pages)
            check_page_limit(SERVICE, next_page, last_page)
            page_no = next_page
        return rows

    def _fetch_page(
        self,
        path: str,
        params: Mapping[str, str],
        *,
        data_type: str | None,
        num_of_rows: int,
        page_no: int,
    ) -> _Page:
        """한 쪽을 요청하고 결과 코드를 검사해 결과와 전체 건수를 돌려준다."""
        query = dict(params)
        query["pageNo"] = str(page_no)
        query["numOfRows"] = str(num_of_rows)
        if data_type is not None:
            query["dataType"] = data_type
        query[KEY_PARAM] = self._api_key.secret
        url = f"{BASE_URL}{path}?{urllib.parse.urlencode(query)}"
        self._limiter.wait()
        status, body = self._transport(url, self._timeout)
        return _parse_page(body, status)


def _parse_page(body: bytes, status: int) -> _Page:
    """응답 본문을 해석해 결과와 전체 건수를 돌려주거나, 코드에 맞는 오류를 낸다."""
    envelope = _decode_envelope(body, status)
    if envelope is None:
        code = "invalid-response" if status == HTTP_OK else str(status)
        raise ApiError(SERVICE, code, _UNREADABLE_RESPONSE, status=status)
    if not envelope.code:
        if status != HTTP_OK:
            raise ApiError(SERVICE, str(status), _UNREADABLE_RESPONSE, status=status)
        raise ApiError(SERVICE, "invalid-response", "응답에 결과 코드가 없습니다.", status=status)
    if envelope.code in (RESULT_OK, RESULT_OK_LONG):
        if status != HTTP_OK:
            raise ApiError(SERVICE, envelope.code, envelope.message, status=status)
        return _Page(
            items=envelope.items, total_count=envelope.total_count, page_no=envelope.page_no
        )
    if envelope.code == RESULT_NO_DATA:
        if status != HTTP_OK:
            raise ApiError(SERVICE, envelope.code, envelope.message, status=status)
        return _Page(items=[], total_count=0)
    raise _result_error(envelope.code, envelope.message, status)


def _result_error(code: str, message: str, status: int) -> ApiError:
    """결과 코드로 오류를 만든다. 22·23은 `ApiLimitExceeded`."""
    text = message or RESULT_CODES.get(code, "")
    if code in LIMIT_EXCEEDED_CODES:
        return ApiLimitExceeded(SERVICE, code, text, status=status)
    return ApiError(SERVICE, code, text, status=status)


def _decode_envelope(body: bytes, status: int) -> _Envelope | None:
    """본문이 `{`·`[`로 시작하면 JSON, 아니면 XML로 해석한다. 모르는 모양이면 `None`."""
    if body.lstrip()[:1] in (b"{", b"["):
        return _json_envelope(body)
    return _xml_envelope(body, status)


def _json_envelope(body: bytes) -> _Envelope | None:
    """JSON 정상 응답과 게이트웨이 오류 응답을 해석한다."""
    parsed = decode_json(body)
    if not isinstance(parsed, dict):
        return None
    gateway = _mapping(parsed.get("OpenAPI_ServiceResponse"))
    if gateway:
        return _gateway_envelope(_mapping(gateway.get("cmmMsgHeader")))
    response = _mapping(parsed.get("response"))
    if not response:
        return None
    header = _mapping(response.get("header"))
    body_map = _mapping(response.get("body"))
    return _Envelope(
        code=_text(header.get("resultCode")),
        message=_text(header.get("resultMsg")),
        items=_json_items(body_map),
        total_count=_int_field(body_map, "totalCount"),
        page_no=read_int(body_map.get("pageNo")),
    )


def _xml_envelope(body: bytes, status: int) -> _Envelope | None:
    """XML 정상 응답과 게이트웨이 오류 응답을 해석한다(DTD·엔티티 선언은 거부).

    HTTP 오류인데 본문이 DTD 선언이 있는 HTML 오류 페이지면, XML 거부가 아니라
    HTTP 상태 코드로 `ApiError`를 낸다.
    """
    try:
        reject_dtd_declarations(body)
    except DtdDeclarationError:
        if status != HTTP_OK:
            raise ApiError(SERVICE, str(status), _UNREADABLE_RESPONSE, status=status) from None
        raise ApiError(
            SERVICE, "invalid-xml", "DTD·엔티티 선언이 있는 XML은 받지 않습니다."
        ) from None
    try:
        root = ElementTree.fromstring(body)
    except ElementTree.ParseError:
        return None
    gateway_header = root.find("cmmMsgHeader")
    if root.tag == "OpenAPI_ServiceResponse" or gateway_header is not None:
        return _gateway_envelope_text(gateway_header)
    header = root.find("header")
    body_node = root.find("body")
    return _Envelope(
        code=_element_text(header, "resultCode"),
        message=_element_text(header, "resultMsg"),
        items=_xml_items(body_node),
        total_count=_element_int(body_node, "totalCount"),
        page_no=_element_int(body_node, "pageNo"),
    )


def _gateway_envelope(header: Mapping[str, Any]) -> _Envelope:
    """게이트웨이 오류 JSON(`cmmMsgHeader`)에서 코드와 메시지를 꺼낸다."""
    message = _text(header.get("returnAuthMsg")) or _text(header.get("errMsg"))
    return _Envelope(
        code=_text(header.get("returnReasonCode")), message=message, items=[], total_count=None
    )


def _gateway_envelope_text(header: ElementTree.Element | None) -> _Envelope:
    """게이트웨이 오류 XML(`cmmMsgHeader`)에서 코드와 메시지를 꺼낸다."""
    message = _element_text(header, "returnAuthMsg") or _element_text(header, "errMsg")
    return _Envelope(
        code=_element_text(header, "returnReasonCode"),
        message=message,
        items=[],
        total_count=None,
    )


def _json_items(body: Mapping[str, Any]) -> list[dict[str, Any]]:
    """`body.items.item`을 행 목록으로 꺼낸다. 한 건·빈 문자열·목록을 모두 받는다."""
    container = body.get("items")
    if isinstance(container, list):
        return _dict_rows(container)
    if not isinstance(container, dict):
        return []
    item = container.get("item")
    if isinstance(item, list):
        return _dict_rows(item)
    if isinstance(item, dict):
        return [_dict_row(item)]
    return []


def _xml_items(body: ElementTree.Element | None) -> list[dict[str, Any]]:
    """`body > items > item`의 자식 태그를 키로, 다듬은 글자를 값으로 꺼낸다."""
    if body is None:
        return []
    items = body.find("items")
    if items is None:
        return []
    return [
        {child.tag: (child.text or "").strip() for child in node} for node in items.findall("item")
    ]


def _dict_rows(values: list[Any]) -> list[dict[str, Any]]:
    """목록에서 사전인 항목만 행으로 바꾼다."""
    return [_dict_row(value) for value in values if isinstance(value, dict)]


def _dict_row(value: Mapping[Any, Any]) -> dict[str, Any]:
    """사전 하나의 키를 문자열로 바꾼다."""
    return {str(key): item for key, item in value.items()}


def _mapping(value: object) -> dict[str, Any]:
    """JSON 값이 사전이면 문자열 키 사전으로 바꾸고, 아니면 빈 사전을 준다."""
    if not isinstance(value, dict):
        return {}
    return _dict_row(value)


def _text(value: object) -> str:
    """JSON 값을 다듬은 문자열로 바꾼다. 문자열이 아니면 빈 문자열."""
    if isinstance(value, str):
        return value.strip()
    return ""


def _int_field(payload: Mapping[str, Any], name: str) -> int | None:
    """JSON 값에서 정수를 꺼낸다. 정수나 짧은 ASCII 숫자 문자열이 아니면 `None`."""
    return read_int(payload.get(name))


def _element_text(node: ElementTree.Element | None, name: str) -> str:
    """XML 요소의 자식 글자를 다듬어 준다. 요소나 자식이 없으면 빈 문자열."""
    if node is None:
        return ""
    return (node.findtext(name) or "").strip()


def _element_int(node: ElementTree.Element | None, name: str) -> int | None:
    """XML 요소의 자식 글자를 정수로 꺼낸다. 짧은 ASCII 숫자가 아니면 `None`."""
    return ascii_int(_element_text(node, name))
