"""FinLife 프리셋 — 금융상품 통합비교공시의 7가지 목록 수집."""

from __future__ import annotations

import json
import urllib.parse
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from autoetl.collect.client import (
    ApiError,
    ApiKey,
    ApiLimitExceeded,
    CollectError,
    RateLimiter,
    Transport,
    resolve_api_key,
    urllib_transport,
    write_rows_csv,
)

SERVICE = "finlife"
BASE_URL = "https://finlife.fss.or.kr/finlifeapi"
KEY_ENV_VAR = "AUTOETL_FINLIFE_AUTH_KEY"
KEY_PARAM = "auth"
OK_CODE = "000"
#: 하루 검색 허용 횟수를 넘겼다는 응답 코드.
LIMIT_CODE = "020"
#: 요청 인자 이름 — 권역 코드·쪽 번호·금융회사 코드 또는 이름.
GROUP_PARAM = "topFinGrpNo"
PAGE_PARAM = "pageNo"
COMPANY_PARAM = "financeCd"
#: 응답 안에서 쓰는 키 이름.
RESULT = "result"
BASE_LIST = "baseList"
OPTION_LIST = "optionList"
PAGE_COUNT = "max_page_no"
ERROR_CODE = "err_cd"
ERROR_MESSAGE = "err_msg"

HTTP_OK = 200
MASK = "****"
#: 응답을 해석할 수 없거나 정해진 모양이 아닐 때의 오류 코드.
INVALID_RESPONSE = "invalid-response"
_UNREADABLE_RESPONSE = "응답을 해석하지 못했습니다."
_BAD_PAGE_COUNT = f"{PAGE_COUNT} 값이 올바르지 않습니다."

#: 문서의 서비스 목록 7가지(서비스 이름 → 한국어 이름). 연금저축은 통합연금포탈로 옮겨 없다.
SERVICES: Mapping[str, str] = {
    "companySearch": "금융회사",
    "depositProductsSearch": "정기예금",
    "savingProductsSearch": "적금",
    "mortgageLoanProductsSearch": "주택담보대출",
    "rentHouseLoanProductsSearch": "전세자금대출",
    "creditLoanProductsSearch": "개인신용대출",
    "busiLoanProductsSearch": "개인사업자대출",
}

#: 문서의 권역 코드 6가지(권역 코드 → 이름).
GROUPS: Mapping[str, str] = {
    "020000": "은행",
    "030200": "여신전문",
    "030300": "저축은행",
    "050000": "보험",
    "060000": "금융투자",
    "032000": "신용협동조합",
}

#: 신용협동조합 권역은 문서상 개인사업자대출에만 나온다.
BUSI_LOAN = "busiLoanProductsSearch"
#: 신용협동조합을 뺀 다섯 권역 — 개인사업자대출 밖의 기본값.
COMMON_GROUPS: tuple[str, ...] = ("020000", "030200", "030300", "050000", "060000")
#: 개인사업자대출의 기본값 — 여섯 권역 모두.
BUSI_GROUPS: tuple[str, ...] = (*COMMON_GROUPS, "032000")


@dataclass(frozen=True)
class FinlifeRows:
    """한 권역에서 받은 상품 행과 선택 사항 행."""

    base: list[dict[str, Any]]
    options: list[dict[str, Any]]


@dataclass(frozen=True)
class _Page:
    """응답 한 쪽에서 읽은 행과 전체 쪽 수(`None`이면 모름)."""

    base: list[dict[str, Any]]
    options: list[dict[str, Any]]
    max_page_no: int | None


class FinlifeClient:
    """FinLife 오픈 API를 표준 라이브러리만으로 호출한다.

    키는 finlife.fss.or.kr의 "인증키 신청"에서 받는다. 직접 준 키를 먼저 쓰고, 없으면
    `AUTOETL_FINLIFE_AUTH_KEY` 환경 변수를 읽는다. `transport`와 `limiter`는 테스트가
    가짜 구현으로 바꿔 끼울 수 있다.
    """

    def __init__(
        self,
        auth_key: str | None = None,
        *,
        transport: Transport | None = None,
        limiter: RateLimiter | None = None,
        timeout: float = 30.0,
    ) -> None:
        """키를 확인하고 전송·간격 제한 도구를 준비한다."""
        self._api_key = resolve_api_key(auth_key, KEY_ENV_VAR)
        self._transport: Transport = urllib_transport if transport is None else transport
        self._limiter = RateLimiter() if limiter is None else limiter
        self._timeout = timeout

    def __repr__(self) -> str:
        """키 값 대신 가린 표시만 보여 준다."""
        return f"FinlifeClient(auth_key={self._api_key.masked()})"

    def search(self, service: str, group: str, *, finance_cd: str | None = None) -> FinlifeRows:
        """`service` 목록을 `group` 권역에서 쪽 1부터 끝 쪽까지 모아 돌려준다."""
        name = _check_service(service)
        code = _check_group(group)
        company = _clean_finance_cd(finance_cd)
        base: list[dict[str, Any]] = []
        options: list[dict[str, Any]] = []
        page_no = 1
        while True:
            page = self._fetch(name, code, company, page_no)
            base.extend(page.base)
            options.extend(page.options)
            if not page.base or page.max_page_no is None or page_no >= page.max_page_no:
                return FinlifeRows(base=base, options=options)
            page_no += 1

    def _fetch(self, service: str, group: str, company: str | None, page_no: int) -> _Page:
        """한 쪽을 요청하고, 오류의 글에서 키 값을 가린다."""
        url = _url(self._api_key, service, group, company, page_no)
        try:
            self._limiter.wait()
            status, body = self._transport(url, self._timeout)
        except CollectError as exc:
            raise _masked_error(exc, self._api_key.secret) from None
        try:
            return _page_from_body(body, status)
        except ApiError as exc:
            raise _masked_error(exc, self._api_key.secret) from None


def collect_finlife(
    out_dir: Path,
    service: str,
    groups: str | Sequence[str] | None = None,
    *,
    finance_cd: str | None = None,
    auth_key: str | None = None,
    transport: Transport | None = None,
    limiter: RateLimiter | None = None,
) -> tuple[Path, Path]:
    """서비스 목록을 권역마다 모아 `finlife_{service}_base|options.csv`로 저장한다."""
    name = _check_service(service)
    codes = _group_codes(groups, name)
    company = _clean_finance_cd(finance_cd)
    client = FinlifeClient(auth_key, transport=transport, limiter=limiter)
    base_rows: list[dict[str, Any]] = []
    option_rows: list[dict[str, Any]] = []
    for code in codes:
        rows = client.search(name, code, finance_cd=company)
        base_rows.extend(rows.base)
        option_rows.extend(rows.options)
    base_path = write_rows_csv(base_rows, Path(out_dir) / f"finlife_{name}_base.csv")
    options_path = write_rows_csv(option_rows, Path(out_dir) / f"finlife_{name}_options.csv")
    return base_path, options_path


def default_groups(service: str) -> tuple[str, ...]:
    """서비스의 기본 권역 코드를 돌려준다(개인사업자대출만 신용협동조합까지 6개)."""
    name = _check_service(service)
    if name == BUSI_LOAN:
        return BUSI_GROUPS
    return COMMON_GROUPS


def _group_codes(groups: str | Sequence[str] | None, service: str) -> tuple[str, ...]:
    """저장 함수의 `groups` 인자를 검사한 권역 코드 목록으로 바꾼다."""
    if groups is None:
        return default_groups(service)
    items = [groups] if isinstance(groups, str) else list(groups)
    codes = _unique([_check_group(item) for item in items])
    if not codes:
        raise ValueError("권역 코드 목록이 비어 있습니다.")
    return tuple(codes)


def _unique(codes: list[str]) -> list[str]:
    """같은 코드가 두 번 나오면 처음 것만 남긴다."""
    seen: set[str] = set()
    unique: list[str] = []
    for code in codes:
        if code not in seen:
            seen.add(code)
            unique.append(code)
    return unique


def _check_service(service: str) -> str:
    """서비스 이름이 목록에 있는지 확인하고 앞뒤 공백만 다듬어 돌려준다."""
    token = service.strip() if isinstance(service, str) else ""
    if token not in SERVICES:
        raise ValueError(f"서비스 목록에 없는 이름입니다: {service!r}")
    return token


def _check_group(group: str) -> str:
    """권역 코드가 목록에 있는지 확인하고 앞뒤 공백만 다듬어 돌려준다."""
    token = group.strip() if isinstance(group, str) else ""
    if token not in GROUPS:
        raise ValueError(f"권역 코드 목록에 없는 코드입니다: {group!r}")
    return token


def _clean_finance_cd(value: str | None) -> str | None:
    """금융회사 코드 또는 이름의 앞뒤 공백을 다듬고, 비면 `None`으로 만든다."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("finance_cd는 문자열이어야 합니다.")
    return value.strip() or None


def _url(api_key: ApiKey, service: str, group: str, company: str | None, page_no: int) -> str:
    """키와 권역·쪽 번호를 붙인 요청 주소를 만든다."""
    params = {KEY_PARAM: api_key.secret, GROUP_PARAM: group, PAGE_PARAM: str(page_no)}
    if company is not None:
        params[COMPANY_PARAM] = company
    return f"{BASE_URL}/{service}.json?{urllib.parse.urlencode(params)}"


def _page_from_body(body: bytes, status: int) -> _Page:
    """응답 본문을 한 쪽으로 푼다. 오류 모양이거나 해석할 수 없으면 `ApiError`."""
    payload = _decode_json_object(body)
    result = None if payload is None else _result_object(payload)
    code = None if result is None else result.get(ERROR_CODE)
    if result is not None and isinstance(code, str) and code != OK_CODE:
        message = _text_or_blank(result.get(ERROR_MESSAGE))
        error_type = ApiLimitExceeded if code == LIMIT_CODE else ApiError
        raise error_type(SERVICE, code, message, status=status)
    if status != HTTP_OK:
        raise ApiError(SERVICE, str(status), _UNREADABLE_RESPONSE, status=status)
    if result is None or not isinstance(code, str):
        raise ApiError(SERVICE, INVALID_RESPONSE, _UNREADABLE_RESPONSE, status=status)
    return _page(result, status)


def _page(result: Mapping[str, Any], status: int) -> _Page:
    """`result` 객체에서 행 목록과 전체 쪽 수를 꺼낸다."""
    return _Page(
        base=_row_list(result.get(BASE_LIST), BASE_LIST, status),
        options=_row_list(result.get(OPTION_LIST), OPTION_LIST, status),
        max_page_no=_page_count(result.get(PAGE_COUNT), status),
    )


def _row_list(value: object, name: str, status: int) -> list[dict[str, Any]]:
    """행 목록을 꺼낸다. 없거나 `null`이면 빈 목록이고, 모양이 틀리면 `ApiError`."""
    if value is None:
        return []
    if not isinstance(value, list):
        raise _invalid(f"{name}이(가) 목록이 아닙니다.", status)
    rows: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            raise _invalid("행 목록에 객체가 아닌 값이 있습니다.", status)
        rows.append({str(key): item_value for key, item_value in item.items()})
    return rows


def _page_count(value: object, status: int) -> int | None:
    """전체 쪽 수를 읽는다. 없거나 `null`이면 `None`(모름), 모양이 틀리면 `ApiError`."""
    if value is None:
        return None
    if isinstance(value, bool):
        raise _invalid(_BAD_PAGE_COUNT, status)
    if isinstance(value, int):
        if value < 0:
            raise _invalid(_BAD_PAGE_COUNT, status)
        return value
    if isinstance(value, str) and value.isascii() and value.isdigit():
        try:
            return int(value)
        except ValueError:
            raise _invalid(_BAD_PAGE_COUNT, status) from None
    raise _invalid(_BAD_PAGE_COUNT, status)


def _invalid(message: str, status: int) -> ApiError:
    """정해진 모양이 아닌 응답에 대한 오류를 만든다."""
    return ApiError(SERVICE, INVALID_RESPONSE, message, status=status)


def _text_or_blank(value: object) -> str:
    """문자열이면 그대로, 아니면 빈 글을 돌려준다."""
    return value if isinstance(value, str) else ""


def _masked_error(exc: CollectError, secret: str) -> CollectError:
    """오류의 글에서 키 값을 가린 같은 종류의 새 오류를 만든다."""
    if isinstance(exc, ApiError):
        return type(exc)(exc.service, exc.code, _mask(exc.message, secret), status=exc.status)
    return type(exc)(_mask(str(exc), secret))


def _mask(text: str, secret: str) -> str:
    """글에 든 키 값(원문과 `quote`·`quote_plus` 형태)을 `****`로 바꾼다."""
    forms = {secret, urllib.parse.quote(secret, safe=""), urllib.parse.quote_plus(secret)}
    masked = text
    for form in forms:
        masked = masked.replace(form, MASK)
    return masked


def _result_object(payload: Mapping[str, Any]) -> dict[str, Any] | None:
    """`result` 값이 객체면 사전으로 돌려주고, 아니면 `None`."""
    value = payload.get(RESULT)
    if not isinstance(value, dict):
        return None
    return {str(key): item for key, item in value.items()}


def _decode_json_object(body: bytes) -> dict[str, Any] | None:
    """본문이 JSON 객체면 사전으로 돌려주고, 아니면 `None`."""
    try:
        parsed: object = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(parsed, dict):
        return None
    return {str(key): value for key, value in parsed.items()}
