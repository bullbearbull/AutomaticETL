"""한국은행 ECOS 프리셋 — 통계 조회·통계표·세부항목·100대 지표 수집."""

from __future__ import annotations

import datetime
import json
import re
import urllib.parse
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from autoetl.collect.client import (
    ApiError,
    ApiLimitExceeded,
    CollectError,
    RateLimiter,
    Transport,
    resolve_api_key,
    urllib_transport,
    write_rows_csv,
)

SERVICE = "ecos"
BASE_URL = "https://ecos.bok.or.kr/api"
KEY_ENV_VAR = "AUTOETL_ECOS_API_KEY"
#: 한 번에 받는 건수. 문서에 상한이 없어 보수적으로 잡는다.
ROWS_PER_REQUEST = 1000

STATISTIC_SEARCH = "StatisticSearch"
STATISTIC_TABLE_LIST = "StatisticTableList"
STATISTIC_ITEM_LIST = "StatisticItemList"
KEY_STATISTIC_LIST = "KeyStatisticList"

HTTP_OK = 200
CODE_NO_DATA = "INFO-200"
CODE_LIMIT_EXCEEDED = "ERROR-602"
#: 통계항목코드는 1~4까지 붙일 수 있다.
MAX_ITEM_CODES = 4
MASK = "****"
#: 통계표코드를 받는 인자의 이름표. 값이 비면 `ValueError`의 글에 쓴다.
_STAT_CODE_LABEL = "통계표코드"

#: 주기 코드(문서: 년 A, 반년 S, 분기 Q, 월 M, 반월 SM, 일 D).
CYCLES = ("A", "S", "Q", "M", "SM", "D")

#: 개발명세서의 메시지 표. 실제 응답은 `정보-200`·`에러-602` 대신 INFO/ERROR 표기를 쓴다.
MESSAGE_CODES: dict[str, str] = {
    "INFO-100": "인증키가 유효하지 않습니다. 인증키를 확인하십시오!",
    "INFO-200": "해당하는 데이터가 없습니다.",
    "ERROR-100": "필수 값이 누락되어 있습니다. 필수 값을 확인하십시오!",
    "ERROR-101": "주기와 다른 형식의 날짜 형식입니다.",
    "ERROR-200": "파일타입 값이 누락 혹은 유효하지 않습니다. 요청 변수를 참고 하십시오!",
    "ERROR-300": "조회건수 값이 누락되어 있습니다. 조회시작건수/조회종료건수 값을 확인하십시오!",
    "ERROR-301": "조회건수 값의 타입이 유효하지 않습니다. 정수를 입력하세요.",
    "ERROR-400": "검색범위가 적정범위를 초과하여 60초 TIMEOUT이 발생하였습니다.",
    "ERROR-500": "서버 오류입니다. 해당 서비스를 찾을 수 없습니다.",
    "ERROR-600": "DB Connection 오류입니다.",
    "ERROR-601": "SQL 오류입니다.",
    "ERROR-602": "과도한 OpenAPI호출로 이용이 제한되었습니다. 잠시후 이용해주시기 바랍니다.",
}

#: 주기별 검색시작·종료일자 형식(문서: 2020, 2020S1, 2020Q1, 202001, 202001S1, 20200101).
_PERIOD_PATTERNS = {
    "A": r"(\d{4})",
    "S": r"(\d{4})S([12])",
    "Q": r"(\d{4})Q([1-4])",
    "M": r"(\d{4})(\d{2})",
    "SM": r"(\d{4})(\d{2})S([12])",
    "D": r"(\d{4})(\d{2})(\d{2})",
}


class EcosClient:
    """한국은행 ECOS OpenAPI를 표준 라이브러리만으로 호출한다.

    키는 직접 준 값을 먼저 쓰고, 없으면 `AUTOETL_ECOS_API_KEY` 환경 변수를 읽는다.
    키가 주소 경로 조각으로 들어가므로 전송 오류의 글에서 키 값을 가린다.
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
        """키를 정하고 전송·간격 제한 도구를 준비한다."""
        self._api_key = resolve_api_key(api_key, KEY_ENV_VAR)
        self._transport: Transport = urllib_transport if transport is None else transport
        self._limiter = RateLimiter() if limiter is None else limiter
        self._timeout = timeout

    def __repr__(self) -> str:
        """키 값 대신 가린 표시만 보여 준다."""
        return f"EcosClient(api_key={self._api_key.masked()})"

    def statistic_search(
        self,
        stat_code: str,
        cycle: str,
        start: str,
        end: str,
        item_codes: Sequence[str] = (),
    ) -> list[dict[str, Any]]:
        """한 통계표의 시계열을 기간 전체에 걸쳐 모은다.

        출력 필드 이름과 값은 응답 그대로 두고, 데이터가 없으면(INFO-200) 빈 목록이다.
        """
        code = _require_code(stat_code, _STAT_CODE_LABEL)
        period = _check_cycle(cycle)
        begin = _check_period(period, start, "검색시작일자")
        finish = _check_period(period, end, "검색종료일자")
        args = [code, period, begin, finish, *_item_codes(item_codes)]
        return self._collect(STATISTIC_SEARCH, args)

    def statistic_table_list(self, stat_code: str | None = None) -> list[dict[str, Any]]:
        """서비스 통계(통계표) 목록을 읽는다. `stat_code`를 주면 그 한 건만 읽는다."""
        if stat_code is None:
            return self._collect(STATISTIC_TABLE_LIST, [])
        return self._collect(STATISTIC_TABLE_LIST, [_require_code(stat_code, _STAT_CODE_LABEL)])

    def statistic_item_list(self, stat_code: str) -> list[dict[str, Any]]:
        """한 통계표의 세부항목 목록을 읽는다."""
        return self._collect(STATISTIC_ITEM_LIST, [_require_code(stat_code, _STAT_CODE_LABEL)])

    def key_statistic_list(self) -> list[dict[str, Any]]:
        """100대 통계지표의 최신 값을 읽는다."""
        return self._collect(KEY_STATISTIC_LIST, [])

    def _collect(self, service: str, args: Sequence[str]) -> list[dict[str, Any]]:
        """`ROWS_PER_REQUEST`씩 나눠 `list_total_count`까지 모든 행을 모은다."""
        rows: list[dict[str, Any]] = []
        start = 1
        while True:
            end = start + ROWS_PER_REQUEST - 1
            chunk, total = self._fetch(service, start, end, args)
            rows.extend(chunk)
            if total is None or end >= total or not chunk:
                return rows
            start = end + 1

    def _fetch(
        self, service: str, start: int, end: int, args: Sequence[str]
    ) -> tuple[list[dict[str, Any]], int | None]:
        """한 구간을 받아 (행 목록, 전체 건수)를 돌려준다.

        응답에서 만든 오류의 글에도 요청 주소가 되돌아올 수 있으므로 키를 가린다.
        """
        status, body = self._send(self._url(service, start, end, args))
        try:
            return _rows_from_body(service, body, status)
        except ApiError as exc:
            raise _masked_error(exc, self._api_key.secret) from None

    def _send(self, url: str) -> tuple[int, bytes]:
        """간격을 지켜 전송하고, 오류의 글에서 키 값을 가려 같은 종류로 다시 낸다."""
        try:
            self._limiter.wait()
            return self._transport(url, self._timeout)
        except CollectError as exc:
            raise _masked_error(exc, self._api_key.secret) from None

    def _url(self, service: str, start: int, end: int, args: Sequence[str]) -> str:
        """서비스·키·건수·인자를 각각 한 번씩 인코딩해 경로로 잇는다."""
        pieces = [service, self._api_key.secret, "json", "kr", str(start), str(end), *args]
        return f"{BASE_URL}/" + "/".join(_quote(piece) for piece in pieces)


def collect_ecos(
    out_dir: Path,
    *,
    stat_code: str,
    cycle: str,
    start: str,
    end: str,
    item_codes: Sequence[str] = (),
    api_key: str | None = None,
    transport: Transport | None = None,
    limiter: RateLimiter | None = None,
) -> Path:
    """통계 조회 결과를 `ecos_statistics.csv`로 저장하고 그 경로를 돌려준다."""
    client = EcosClient(api_key, transport=transport, limiter=limiter)
    rows = client.statistic_search(stat_code, cycle, start, end, item_codes)
    return write_rows_csv(rows, Path(out_dir) / "ecos_statistics.csv")


def _rows_from_body(
    service: str, body: bytes, status: int
) -> tuple[list[dict[str, Any]], int | None]:
    """응답 본문을 (행 목록, 전체 건수)로 푼다. `RESULT`면 오류로 바꾼다."""
    payload = _decode_json_object(body)
    if status != HTTP_OK:
        raise _error_from_body(payload, status)
    if payload is None:
        raise ApiError(SERVICE, "invalid-response", "응답이 JSON 객체가 아닙니다.", status=status)
    result = payload.get("RESULT")
    if isinstance(result, dict):
        return _result_rows(result, status)
    section = payload.get(service)
    if not isinstance(section, dict):
        raise ApiError(SERVICE, "invalid-response", "응답에 서비스 결과가 없습니다.", status=status)
    total = _int_field(section, "list_total_count")
    row = section.get("row")
    if total != 0 and not isinstance(row, list):
        raise ApiError(
            SERVICE, "invalid-response", "행이 있어야 하는데 row가 목록이 아닙니다.", status=status
        )
    return _rows(row), total


def _result_rows(result: dict[str, Any], status: int) -> tuple[list[dict[str, Any]], None]:
    """오류 응답의 `RESULT`를 살핀다. 데이터 없음은 빈 결과, 나머지는 오류."""
    code = _text(result.get("CODE"))
    if not code:
        raise ApiError(SERVICE, "invalid-response", "응답에 결과 코드가 없습니다.", status=status)
    if code == CODE_NO_DATA:
        return [], None
    raise _code_error(code, _text(result.get("MESSAGE")), status)


def _code_error(code: str, message: str, status: int) -> ApiError:
    """응답의 결과 코드로 오류를 만든다. 호출 제한(ERROR-602)은 `ApiLimitExceeded`."""
    text = message or MESSAGE_CODES.get(code, "")
    if code == CODE_LIMIT_EXCEEDED:
        return ApiLimitExceeded(SERVICE, code, text, status=status)
    return ApiError(SERVICE, code, text, status=status)


def _error_from_body(payload: dict[str, Any] | None, status: int) -> ApiError:
    """HTTP 오류에서 본문의 결과 코드를 먼저 쓰고, 없으면 HTTP 상태로 오류를 만든다."""
    result = None if payload is None else payload.get("RESULT")
    if isinstance(result, dict):
        code = _text(result.get("CODE"))
        if code:
            return _code_error(code, _text(result.get("MESSAGE")), status)
    return ApiError(SERVICE, str(status), "응답을 해석하지 못했습니다.", status=status)


def _masked_error(exc: CollectError, secret: str) -> CollectError:
    """오류의 글에서 키 값을 가린 같은 종류의 새 오류를 만든다."""
    if isinstance(exc, ApiError):
        return type(exc)(exc.service, exc.code, _mask(exc.message, secret), status=exc.status)
    return type(exc)(_mask(str(exc), secret))


def _mask(text: str, secret: str) -> str:
    """글에 든 키 값(원문과 인코딩된 형태)을 `****`로 바꾼다."""
    masked = text.replace(secret, MASK)
    encoded = _quote(secret)
    if encoded != secret:
        masked = masked.replace(encoded, MASK)
    return masked


def _quote(value: str) -> str:
    """경로 조각 하나를 한 번만 인코딩한다."""
    return urllib.parse.quote(value, safe="")


def _require_code(value: str, label: str) -> str:
    """통계표코드처럼 비면 안 되는 값을 다듬어 돌려준다."""
    token = value.strip()
    if not token:
        raise ValueError(f"{label}가 비어 있습니다.")
    return token


def _check_cycle(cycle: str) -> str:
    """주기 코드가 문서의 여섯 가지 중 하나인지 확인한다."""
    token = cycle.strip()
    if token not in CYCLES:
        raise ValueError(f"주기는 {', '.join(CYCLES)} 중 하나여야 합니다.")
    return token


def _check_period(cycle: str, value: str, label: str) -> str:
    """주기에 맞는 날짜 형식인지, 달·분기·반기·날짜가 범위 안인지 확인한다."""
    token = value.strip()
    match = re.fullmatch(_PERIOD_PATTERNS[cycle], token)
    if match is None:
        raise ValueError(f"{label}는 {cycle} 주기의 형식이어야 합니다: {token!r}")
    if cycle in ("M", "SM") and not 1 <= int(match.group(2)) <= 12:
        raise ValueError(f"{label}의 월은 01~12 사이여야 합니다.")
    if cycle == "D":
        _check_day(match, label)
    return token


def _check_day(match: re.Match[str], label: str) -> None:
    """일 주기의 날짜가 달력에 있는지 확인한다."""
    year, month, day = (int(part) for part in match.groups())
    try:
        datetime.date(year, month, day)
    except ValueError:
        raise ValueError(f"{label}가 달력에 없는 날짜입니다.") from None


def _item_codes(codes: Sequence[str]) -> list[str]:
    """항목코드를 다듬어 뒤쪽 빈 값을 떼고, 1~4개인지 확인한다."""
    tokens = [code.strip() for code in codes]
    while tokens and not tokens[-1]:
        tokens.pop()
    if len(tokens) > MAX_ITEM_CODES:
        raise ValueError(f"통계항목코드는 최대 {MAX_ITEM_CODES}개까지 줄 수 있습니다.")
    if any(not token for token in tokens):
        raise ValueError("통계항목코드 중간에 빈 값을 둘 수 없습니다.")
    return tokens


def _text(value: Any) -> str:
    """JSON 값을 다듬은 문자열로 바꾼다. 문자열이 아니면 빈 문자열."""
    if isinstance(value, str):
        return value.strip()
    return ""


def _int_field(payload: dict[str, Any], name: str) -> int | None:
    """JSON 값에서 정수를 꺼낸다. 참·거짓과 ASCII 숫자가 아닌 값은 `None`."""
    value = payload.get(name)
    token = value.strip() if isinstance(value, str) else None
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return int(token) if token and token.isascii() and token.isdigit() else None


def _rows(value: Any) -> list[dict[str, Any]]:
    """응답의 `row`를 행 목록으로 꺼낸다. 목록이 아니면 빈 목록."""
    if not isinstance(value, list):
        return []
    return [{str(key): item for key, item in row.items()} for row in value if isinstance(row, dict)]


def _decode_json_object(body: bytes) -> dict[str, Any] | None:
    """본문이 JSON 객체면 사전으로 돌려주고, 아니면 `None`."""
    try:
        parsed: object = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(parsed, dict):
        return None
    return {str(key): value for key, value in parsed.items()}
