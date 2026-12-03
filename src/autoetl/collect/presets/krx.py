"""KRX 일별 매매정보 프리셋 — 지수·주식·채권·파생·일반상품·ESG 시세 수집."""

from __future__ import annotations

import datetime
import json
import re
import urllib.parse
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Protocol

from autoetl.collect.client import (
    ApiError,
    ApiKey,
    CollectError,
    RateLimiter,
    resolve_api_key,
    urllib_transport,
    write_rows_csv,
)

SERVICE = "krx"
BASE_URL = "https://data-dbg.krx.co.kr/svc/apis"
KEY_ENV_VAR = "AUTOETL_KRX_AUTH_KEY"
KEY_HEADER = "AUTH_KEY"
DATE_PARAM = "basDd"
ROW_KEY = "OutBlock_1"

HTTP_OK = 200
MASK = "****"
#: 응답을 해석할 수 없거나 정해진 모양이 아닐 때의 오류 코드.
INVALID_RESPONSE = "invalid-response"
#: 인증키와 활용신청 승인을 확인하라는 응답 코드.
CODE_UNAUTHORIZED = "401"
UNAUTHORIZED_GUIDANCE = "인증키와 API 이용 신청 승인 여부를 확인해 주세요."
_UNREADABLE_RESPONSE = "응답을 해석하지 못했습니다."
#: 한 번에 받을 수 있는 기간(일, 양 끝 포함).
MAX_DAYS = 366
#: 날짜 인자 형식 — `re.ASCII`로 전각 숫자도 거부한다.
_DATE = re.compile(r"\d{8}", re.ASCII)
#: 헤더에 실을 수 있는 키 형식(ASCII 영문·숫자).
_KEY = re.compile(r"[\dA-Za-z]+", re.ASCII)
#: 토요일(5)·일요일(6) — 거래소가 열지 않는 날.
_WEEKEND = frozenset({5, 6})

#: 문서의 서비스 목록에 있는 API 31가지(API ID → 이름).
APIS: Mapping[str, str] = {
    "idx/krx_dd_trd": "KRX 시리즈 일별시세정보",
    "idx/kospi_dd_trd": "KOSPI 시리즈 일별시세정보",
    "idx/kosdaq_dd_trd": "KOSDAQ 시리즈 일별시세정보",
    "idx/bon_dd_trd": "채권지수 시세정보",
    "idx/drvprod_dd_trd": "파생상품지수 시세정보",
    "sto/stk_bydd_trd": "유가증권 일별매매정보",
    "sto/ksq_bydd_trd": "코스닥 일별매매정보",
    "sto/knx_bydd_trd": "코넥스 일별매매정보",
    "sto/sw_bydd_trd": "신주인수권증권 일별매매정보",
    "sto/sr_bydd_trd": "신주인수권증서 일별매매정보",
    "sto/stk_isu_base_info": "유가증권 종목기본정보",
    "sto/ksq_isu_base_info": "코스닥 종목기본정보",
    "sto/knx_isu_base_info": "코넥스 종목기본정보",
    "etp/etf_bydd_trd": "ETF 일별매매정보",
    "etp/etn_bydd_trd": "ETN 일별매매정보",
    "etp/elw_bydd_trd": "ELW 일별매매정보",
    "bon/kts_bydd_trd": "국채전문유통시장 일별매매정보",
    "bon/bnd_bydd_trd": "일반채권시장 일별매매정보",
    "bon/smb_bydd_trd": "소액채권시장 일별매매정보",
    "drv/fut_bydd_trd": "선물 일별매매정보(주식선물 외)",
    "drv/eqsfu_stk_bydd_trd": "주식선물(유가) 일별매매정보",
    "drv/eqkfu_ksq_bydd_trd": "주식선물(코스닥) 일별매매정보",
    "drv/opt_bydd_trd": "옵션 일별매매정보(주식옵션 외)",
    "drv/eqsop_bydd_trd": "주식옵션(유가) 일별매매정보",
    "drv/eqkop_bydd_trd": "주식옵션(코스닥) 일별매매정보",
    "gen/oil_bydd_trd": "석유시장 일별매매정보",
    "gen/gold_bydd_trd": "금시장 일별매매정보",
    "gen/ets_bydd_trd": "배출권 시장 일별매매정보",
    "esg/esg_etp_info": "ESG 증권상품",
    "esg/sri_bond_info": "사회책임투자채권 정보",
    "esg/esg_index_info": "ESG 지수",
}


class HeaderTransport(Protocol):
    """주소·타임아웃·헤더를 받아 (HTTP 상태 코드, 본문)을 돌려주는 함수 꼴."""

    def __call__(self, url: str, timeout: float, headers: Mapping[str, str]) -> tuple[int, bytes]:
        """요청을 보내고 상태 코드와 본문을 돌려준다."""
        ...


def header_transport(url: str, timeout: float, headers: Mapping[str, str]) -> tuple[int, bytes]:
    """공통 전송 함수에 요청 헤더를 실어 보낸다."""
    return urllib_transport(url, timeout, headers=headers)


class KrxClient:
    """KRX Data Marketplace OPEN API를 표준 라이브러리만으로 호출한다.

    인증키는 직접 준 값을 먼저 쓰고, 없으면 `AUTOETL_KRX_AUTH_KEY` 환경 변수를 읽어
    요청 헤더 `AUTH_KEY`로 보낸다(주소에는 넣지 않는다). 키를 받은 뒤 API마다 따로
    이용 신청·승인을 받아야 쓸 수 있다. `transport`와 `limiter`는 테스트가 가짜
    구현으로 바꿔 끼울 수 있다.
    """

    def __init__(
        self,
        auth_key: str | None = None,
        *,
        transport: HeaderTransport | None = None,
        limiter: RateLimiter | None = None,
        timeout: float = 30.0,
    ) -> None:
        """키를 확인하고 전송·간격 제한 도구를 준비한다."""
        self._api_key = _check_key(resolve_api_key(auth_key, KEY_ENV_VAR))
        self._transport: HeaderTransport = header_transport if transport is None else transport
        self._limiter = RateLimiter() if limiter is None else limiter
        self._timeout = timeout

    def __repr__(self) -> str:
        """키 값 대신 가린 표시만 보여 준다."""
        return f"KrxClient(auth_key={self._api_key.masked()})"

    def daily(self, api_id: str, bas_dd: str) -> list[dict[str, Any]]:
        """`api_id`의 하루치(`bas_dd`) 행을 가져온다."""
        name = _check_api_id(api_id)
        token = _date_token(_check_date(bas_dd))
        try:
            status, body = self._send(_url(name, token))
            return _rows(body, status)
        except ApiError as exc:
            raise _masked_error(exc, self._api_key.secret) from None

    def period(self, api_id: str, start: str, end: str) -> list[dict[str, Any]]:
        """`start`부터 `end`까지 토·일을 빼고 하루씩 모아 돌려준다."""
        name = _check_api_id(api_id)
        days = _period_days(_check_date(start), _check_date(end))
        rows: list[dict[str, Any]] = []
        for day in days:
            rows.extend(self.daily(name, _date_token(day)))
        return rows

    def _send(self, url: str) -> tuple[int, bytes]:
        """간격을 지켜 요청하고, 전송 오류의 글에서 키를 가린다."""
        try:
            self._limiter.wait()
            return self._transport(url, self._timeout, {KEY_HEADER: self._api_key.secret})
        except CollectError as exc:
            raise _masked_error(exc, self._api_key.secret) from None


def collect_krx(
    out_dir: Path,
    api_id: str,
    start: str,
    end: str | None = None,
    *,
    auth_key: str | None = None,
    transport: HeaderTransport | None = None,
    limiter: RateLimiter | None = None,
) -> Path:
    """`api_id`의 하루치(또는 기간) 행을 `krx_{api_id}.csv`로 저장하고 경로를 돌려준다."""
    name = _check_api_id(api_id)
    client = KrxClient(auth_key, transport=transport, limiter=limiter)
    rows = client.daily(name, start) if end is None else client.period(name, start, end)
    file_name = f"krx_{name.replace('/', '_')}.csv"
    return write_rows_csv(rows, Path(out_dir) / file_name)


def _check_key(key: ApiKey) -> ApiKey:
    """헤더에 실을 수 있는 ASCII 영문·숫자 키인지 확인한다(값은 글에 담지 않는다)."""
    if _KEY.fullmatch(key.secret) is None:
        raise ValueError(f"{KEY_ENV_VAR} 값은 ASCII 영문·숫자만 쓸 수 있습니다.")
    return key


def _check_api_id(api_id: str) -> str:
    """API 목록에 있는 ID인지 확인하고 앞뒤 공백만 다듬어 돌려준다."""
    token = api_id.strip() if isinstance(api_id, str) else ""
    if token not in APIS:
        raise ValueError(f"API 목록에 없는 API ID입니다: {api_id!r}")
    return token


def _check_date(value: str) -> datetime.date:
    """`YYYYMMDD` 문자열을 달력에 있는 날짜로 풀어 돌려준다."""
    if not isinstance(value, str):
        raise ValueError(f"날짜는 YYYYMMDD 문자열이어야 합니다: {value!r}")
    token = value.strip()
    if _DATE.fullmatch(token) is None:
        raise ValueError(f"날짜는 YYYYMMDD 형식이어야 합니다: {value!r}")
    try:
        return datetime.date(int(token[:4]), int(token[4:6]), int(token[6:]))
    except ValueError:
        raise ValueError(f"달력에 없는 날짜입니다: {value!r}") from None


def _date_token(day: datetime.date) -> str:
    """날짜를 요청 인자 형태(`YYYYMMDD`)로 바꾼다."""
    return f"{day.year:04d}{day.month:02d}{day.day:02d}"


def _period_days(start: datetime.date, end: datetime.date) -> list[datetime.date]:
    """양 끝을 포함한 기간에서 토·일을 뺀 평일 목록을 만든다."""
    if end < start:
        raise ValueError("end는 start보다 앞설 수 없습니다.")
    total = (end - start).days + 1
    if total > MAX_DAYS:
        raise ValueError(f"기간은 최대 {MAX_DAYS}일까지 받을 수 있습니다.")
    days = (start + datetime.timedelta(days=offset) for offset in range(total))
    return [day for day in days if day.weekday() not in _WEEKEND]


def _url(api_id: str, bas_dd: str) -> str:
    """날짜 인자를 붙인 요청 주소를 만든다(키는 넣지 않는다)."""
    return f"{BASE_URL}/{api_id}?{DATE_PARAM}={bas_dd}"


def _rows(body: bytes, status: int) -> list[dict[str, Any]]:
    """응답 본문에서 행 목록을 꺼낸다. 오류 모양이거나 해석할 수 없으면 `ApiError`."""
    payload = _decode_json_object(body)
    error = None if payload is None else _error_fields(payload)
    if error is not None:
        raise ApiError(SERVICE, error[0], error[1], status=status)
    if status != HTTP_OK:
        raise ApiError(SERVICE, str(status), _UNREADABLE_RESPONSE, status=status)
    if payload is None:
        raise ApiError(SERVICE, INVALID_RESPONSE, _UNREADABLE_RESPONSE, status=status)
    return _row_list(payload.get(ROW_KEY), status)


def _error_fields(payload: Mapping[str, Any]) -> tuple[str, str] | None:
    """`respCode`·`respMsg`가 모두 문자열인 오류 응답이면 코드와 글을 돌려준다."""
    code = payload.get("respCode")
    message = payload.get("respMsg")
    if not isinstance(code, str) or not isinstance(message, str):
        return None
    token = code.strip()
    text = message.strip() or _UNREADABLE_RESPONSE
    if token == CODE_UNAUTHORIZED:
        text = f"{text} {UNAUTHORIZED_GUIDANCE}"
    return token, text


def _row_list(value: object, status: int) -> list[dict[str, Any]]:
    """`OutBlock_1` 값이 행 객체의 목록인지 확인해 문자열 키 dict로 바꾼다."""
    if not isinstance(value, list):
        message = f"{ROW_KEY}이(가) 목록이 아닙니다."
        raise ApiError(SERVICE, INVALID_RESPONSE, message, status=status)
    rows: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            message = "행 목록에 객체가 아닌 값이 있습니다."
            raise ApiError(SERVICE, INVALID_RESPONSE, message, status=status)
        rows.append({str(key): item_value for key, item_value in item.items()})
    return rows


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


def _decode_json_object(body: bytes) -> dict[str, Any] | None:
    """본문이 JSON 객체면 사전으로 돌려주고, 아니면 `None`."""
    try:
        parsed: object = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(parsed, dict):
        return None
    return {str(key): value for key, value in parsed.items()}
