"""KOSIS 국가통계 프리셋 — 통계자료·통계목록·통합검색 수집."""

from __future__ import annotations

import datetime
import json
import re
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

SERVICE = "kosis"
BASE_URL = "https://kosis.kr/openapi"
KEY_ENV_VAR = "AUTOETL_KOSIS_API_KEY"
KEY_PARAM = "apiKey"
#: 세 서비스의 주소. 통계자료만 통계표를 골라 부르는 `/Param` 경로를 쓴다.
STATISTICS_DATA_PATH = "/Param/statisticsParameterData.do"
STATISTICS_LIST_PATH = "/statisticsList.do"
STATISTICS_SEARCH_PATH = "/statisticsSearch.do"
#: 모든 요청에 붙는 고정 인자(개발가이드: method=getList, format=json, jsonVD=Y).
METHOD = "getList"
FORMAT_JSON = "json"
JSON_VD = "Y"

HTTP_OK = 200
#: 오류 응답(JSON 객체)의 코드·메시지 필드. 개발가이드의 `<error><err>·<errMsg>`와 같다.
ERROR_CODE_FIELD = "err"
ERROR_MESSAGE_FIELD = "errMsg"
CODE_NO_DATA = "30"
CODE_TOO_MANY_ROWS = "31"
TOO_MANY_ROWS_GUIDANCE = "기간이나 분류를 좁혀 주세요."
LIMIT_EXCEEDED_CODES = frozenset({"40", "41"})
INVALID_RESPONSE = "invalid-response"
#: 개발가이드의 오류코드 표(FAQ 표에는 12가 더 있다).
ERROR_CODES: dict[str, str] = {
    "10": "인증키가 누락되었습니다. 인증키를 확인하세요.",
    "11": "유효하지 않은 인증키입니다. 인증키를 확인하세요.",
    "12": "인증키 사용 기간이 만료되었습니다. 인증키를 갱신하세요.",
    "20": "필수 요청 변수가 누락되었습니다. 기관코드·통계표ID를 확인하세요.",
    "21": "요청 변수 값이 잘못되었습니다. 요청 변수를 확인하세요.",
    "30": "조회 결과가 없습니다. 조회 조건을 확인하세요.",
    "31": f"조회 결과가 4만 건을 넘었습니다. {TOO_MANY_ROWS_GUIDANCE}",
    "40": "호출 가능 건수(분당 200건)를 넘었습니다. 잠시 뒤 다시 시도하세요.",
    "41": "호출 가능한 데이터 수를 넘었습니다. 데이터 건수를 줄여 주세요.",
    "42": "이용이 제한된 IP 또는 인증키입니다. 관리자에게 문의하세요.",
    "50": "서버 오류입니다. 잠시 뒤 다시 시도하세요.",
}

#: 수록주기 코드. 개발가이드는 반기를 입력 `H`(출력 `S`)와 `S` 두 표기로 적는다.
PERIODS = ("D", "M", "Q", "H", "S", "Y", "F", "IR")
#: 코드 여러 개를 잇는 구분자. `urlencode`가 공백을 `+`로 바꿔 주므로 주소에는
#: 개발가이드의 표기(`objL1=11+21`) 그대로 실린다.
CODE_SEPARATOR = " "
#: 분류1 다음에 붙일 수 있는 분류 코드 수(objL2~objL8).
MAX_OBJECT_LEVELS = 7
MASK = "****"
_UNREADABLE_RESPONSE = "응답을 해석하지 못했습니다."
_MIXED_PERIOD_MESSAGE = "기간(start·end)과 최근 시점 개수(latest)는 함께 쓸 수 없습니다."

#: 숫자는 `\d`로 적되 `re.ASCII`로만 맞춰, 전각 숫자(`\uff12` 같은)는 거부한다.
#: 연·월 두 값으로 된 시점(월·분기·반기 공통).
_YEAR_MONTH = r"(\d{4})(\d{2})"
#: 주기별 시점 형식. 반기 `H`·`S`는 모두 YYYYHH(HH: 01, 02)이다.
_PERIOD_PATTERNS = {
    "D": r"(\d{4})(\d{2})(\d{2})",
    "M": _YEAR_MONTH,
    "Q": _YEAR_MONTH,
    "H": _YEAR_MONTH,
    "S": _YEAR_MONTH,
    "Y": r"(\d{4})",
    "F": r"(\d{4})",
}
#: 부정기(IR)의 시점은 YYYY·YYYYMM·YYYYMMDD 셋 중 하나다.
_IRREGULAR_PATTERN = r"(\d{4})(\d{2})?(\d{2})?"


def normalize_api_key(value: str) -> str:
    """Encoding(`%` 포함)·Decoding 두 형태의 키를 원래 키 하나로 맞춘다."""
    token = value.strip()
    if "%" in token:
        return urllib.parse.unquote(token)
    return token


@dataclass(frozen=True)
class KosisQuery:
    """통계자료 조회 조건 — 기관·통계표·항목·분류와 기간을 한데 묶는다."""

    org_id: str
    tbl_id: str
    itm_id: str | Sequence[str]
    obj_l1: str | Sequence[str]
    prd_se: str
    obj_ls: str | Sequence[str] = ()
    start: str | None = None
    end: str | None = None
    latest: int | None = None
    interval: int | None = None


class KosisClient:
    """KOSIS 공유서비스를 표준 라이브러리만으로 호출한다.

    키는 직접 준 값을 먼저 쓰고, 없으면 `AUTOETL_KOSIS_API_KEY` 환경 변수를 읽는다.
    키는 쿼리 `apiKey`로 보내며 Encoding·Decoding 두 형태를 모두 받아 한 번만
    인코딩한다. `transport`와 `limiter`는 테스트가 가짜 구현으로 바꿔 끼울 수 있다.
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
        return f"KosisClient(api_key={self._api_key.masked()})"

    def statistics_data(
        self,
        org_id: str,
        tbl_id: str,
        *,
        itm_id: str | Sequence[str],
        obj_l1: str | Sequence[str],
        obj_ls: str | Sequence[str] = (),
        prd_se: str,
        start: str | None = None,
        end: str | None = None,
        latest: int | None = None,
        interval: int | None = None,
    ) -> list[dict[str, Any]]:
        """한 통계표의 수치자료를 읽는다.

        `itm_id`·`obj_l1`은 코드 하나 또는 코드 목록이며 목록은 공백으로 이어 보내
        주소에서 `+`(개발가이드: `objL1=11+21`)로 실린다. `obj_ls`는 분류2~분류8
        (최대 7개)이고, 기간은 `start`·`end` 둘 다 또는 `latest`(최근 수록시점 개수)
        하나만 준다. 출력 필드 이름과 값은 응답 그대로다.
        """
        period = _check_prd_se(prd_se)
        params = {
            "orgId": _require_code(org_id, "기관코드"),
            "tblId": _require_code(tbl_id, "통계표ID"),
            "itmId": _join_codes(itm_id, "항목ID"),
            "prdSe": period,
            "objL1": _join_codes(obj_l1, "분류1"),
        }
        for level, code in enumerate(_object_codes(obj_ls), start=2):
            params[f"objL{level}"] = code
        params.update(_time_params(period, start, end, latest, interval))
        return self._fetch(STATISTICS_DATA_PATH, params)

    def statistics_list(self, vw_cd: str, parent_list_id: str) -> list[dict[str, Any]]:
        """통계목록의 한 단계를 읽는다(문서 표는 `parentId`, 예제는 `parentListId`)."""
        params = {
            "vwCd": _require_code(vw_cd, "서비스뷰 코드"),
            "parentListId": parent_list_id.strip(),
        }
        return self._fetch(STATISTICS_LIST_PATH, params)

    def search(
        self, keyword: str, *, start_count: int = 1, result_count: int = 20
    ) -> list[dict[str, Any]]:
        """통합검색 결과를 읽는다. `start_count`는 결과 묶음 번호(1부터)다."""
        params = {
            "searchNm": _require_code(keyword, "검색어"),
            "startCount": str(_positive(start_count, "페이지 번호")),
            "resultCount": str(_positive(result_count, "데이터 출력 개수")),
        }
        return self._fetch(STATISTICS_SEARCH_PATH, params)

    def _fetch(self, path: str, params: Mapping[str, str]) -> list[dict[str, Any]]:
        """간격을 지켜 한 번 호출하고, 오류의 글에서 키 값을 가린다."""
        try:
            status, body = self._send(self._url(path, params))
            return _rows_from_body(body, status)
        except ApiError as exc:
            raise _masked_error(exc, self._api_key.secret) from None

    def _send(self, url: str) -> tuple[int, bytes]:
        """전송 도구의 오류를 키 값을 가린 같은 종류의 오류로 바꾼다."""
        try:
            self._limiter.wait()
            return self._transport(url, self._timeout)
        except CollectError as exc:
            raise _masked_error(exc, self._api_key.secret) from None

    def _url(self, path: str, params: Mapping[str, str]) -> str:
        """고정 인자와 키를 붙인 주소를 한 번만 인코딩해 만든다."""
        query = {
            KEY_PARAM: self._api_key.secret,
            "method": METHOD,
            "format": FORMAT_JSON,
            "jsonVD": JSON_VD,
            **params,
        }
        return f"{BASE_URL}{path}?{urllib.parse.urlencode(query)}"


def collect_kosis(
    out_dir: Path,
    query: KosisQuery,
    *,
    api_key: str | None = None,
    transport: Transport | None = None,
    limiter: RateLimiter | None = None,
) -> Path:
    """통계자료 조회 결과를 `kosis_statistics.csv`로 저장하고 그 경로를 돌려준다."""
    client = KosisClient(api_key, transport=transport, limiter=limiter)
    rows = client.statistics_data(
        query.org_id,
        query.tbl_id,
        itm_id=query.itm_id,
        obj_l1=query.obj_l1,
        obj_ls=query.obj_ls,
        prd_se=query.prd_se,
        start=query.start,
        end=query.end,
        latest=query.latest,
        interval=query.interval,
    )
    return write_rows_csv(rows, Path(out_dir) / "kosis_statistics.csv")


def _rows_from_body(body: bytes, status: int) -> list[dict[str, Any]]:
    """응답 본문을 행 목록으로 푼다. 정상은 배열, 오류는 `err`이 든 객체다."""
    payload = _decode_json(body)
    if status != HTTP_OK:
        raise _error_from_body(payload, status)
    if isinstance(payload, list):
        return _object_rows(payload, status)
    if isinstance(payload, dict):
        return _rows_from_error(payload, status)
    raise ApiError(SERVICE, INVALID_RESPONSE, _UNREADABLE_RESPONSE, status=status)


def _object_rows(values: list[Any], status: int) -> list[dict[str, Any]]:
    """배열의 모든 항목이 객체인지 확인하고 행 목록으로 바꾼다."""
    rows: list[dict[str, Any]] = []
    for value in values:
        if not isinstance(value, dict):
            raise ApiError(
                SERVICE, INVALID_RESPONSE, "응답 배열에 객체가 아닌 값이 있습니다.", status=status
            )
        rows.append({str(key): item for key, item in value.items()})
    return rows


def _rows_from_error(payload: dict[str, Any], status: int) -> list[dict[str, Any]]:
    """오류 객체의 코드를 본다. 데이터 없음(30)만 빈 목록이고 나머지는 오류다."""
    code = _text(payload.get(ERROR_CODE_FIELD))
    if not code:
        raise ApiError(SERVICE, INVALID_RESPONSE, "응답에 오류 코드가 없습니다.", status=status)
    if code == CODE_NO_DATA:
        return []
    raise _code_error(code, _text(payload.get(ERROR_MESSAGE_FIELD)), status)


def _error_from_body(payload: object, status: int) -> ApiError:
    """HTTP 오류에서는 본문의 오류 코드를 먼저 쓰고, 없으면 HTTP 상태를 쓴다."""
    if isinstance(payload, dict):
        code = _text(payload.get(ERROR_CODE_FIELD))
        if code:
            return _code_error(code, _text(payload.get(ERROR_MESSAGE_FIELD)), status)
    return ApiError(SERVICE, str(status), _UNREADABLE_RESPONSE, status=status)


def _code_error(code: str, message: str, status: int) -> ApiError:
    """오류 코드로 오류를 만든다. 40·41(호출 한도)은 `ApiLimitExceeded`.

    코드 31(4만 건 초과)은 서버가 메시지를 보내도 좁히라는 안내를 덧붙인다.
    """
    text = message or ERROR_CODES.get(code, "")
    if code == CODE_TOO_MANY_ROWS and message:
        text = f"{message} {TOO_MANY_ROWS_GUIDANCE}"
    if code in LIMIT_EXCEEDED_CODES:
        return ApiLimitExceeded(SERVICE, code, text, status=status)
    return ApiError(SERVICE, code, text, status=status)


def _masked_error(exc: CollectError, secret: str) -> CollectError:
    """오류의 글에서 키 값을 가린 같은 종류의 새 오류를 만든다."""
    if isinstance(exc, ApiError):
        return type(exc)(exc.service, exc.code, _mask(exc.message, secret), status=exc.status)
    return type(exc)(_mask(str(exc), secret))


def _mask(text: str, secret: str) -> str:
    """글에 든 키 값(원문과 인코딩된 형태)을 `****`로 바꾼다."""
    masked = text
    forms = {secret, urllib.parse.quote(secret, safe=""), urllib.parse.quote_plus(secret)}
    for form in forms:
        masked = masked.replace(form, MASK)
    return masked


def _require_code(value: str, label: str) -> str:
    """기관코드처럼 비면 안 되는 값을 다듬어 돌려준다."""
    token = value.strip()
    if not token:
        raise ValueError(f"{label}가 비어 있습니다.")
    return token


def _join_codes(value: str | Sequence[str], label: str) -> str:
    """코드 하나나 목록을 구분자로 이어 붙인다. 뒤쪽 빈 값은 떼고 중간 빈 값은 거부한다."""
    tokens = [value] if isinstance(value, str) else list(value)
    cleaned = [token.strip() for token in tokens]
    while cleaned and not cleaned[-1]:
        cleaned.pop()
    if not cleaned:
        raise ValueError(f"{label}가 비어 있습니다.")
    if any(not token for token in cleaned):
        raise ValueError(f"{label} 중간에 빈 값을 둘 수 없습니다.")
    return CODE_SEPARATOR.join(cleaned)


def _object_codes(codes: str | Sequence[str]) -> list[str]:
    """분류2~분류8 코드를 다듬어 뒤쪽 빈 값을 떼고 7개 이하인지 확인한다.

    코드 하나를 글자로 주면 글자마다 쪼개지 않고 코드 하나로 본다.
    """
    tokens = [codes.strip()] if isinstance(codes, str) else [code.strip() for code in codes]
    while tokens and not tokens[-1]:
        tokens.pop()
    if len(tokens) > MAX_OBJECT_LEVELS:
        raise ValueError(f"분류는 분류1 다음으로 최대 {MAX_OBJECT_LEVELS}개까지 줄 수 있습니다.")
    if any(not token for token in tokens):
        raise ValueError("분류 중간에 빈 값을 둘 수 없습니다.")
    return tokens


def _check_prd_se(prd_se: str) -> str:
    """수록주기 코드가 개발가이드의 여덟 가지 중 하나인지 확인한다."""
    token = prd_se.strip()
    if token not in PERIODS:
        raise ValueError(f"주기는 {', '.join(PERIODS)} 중 하나여야 합니다.")
    return token


def _time_params(
    period: str,
    start: str | None,
    end: str | None,
    latest: int | None,
    interval: int | None,
) -> dict[str, str]:
    """시점 조건(기간·최근 시점 개수·간격)을 요청 인자로 만든다."""
    params: dict[str, str]
    if latest is not None:
        if start is not None or end is not None:
            raise ValueError(_MIXED_PERIOD_MESSAGE)
        params = {"newEstPrdCnt": str(_positive(latest, "최근수록시점 개수"))}
    elif start is None and end is None:
        params = {}
    else:
        params = _range_params(period, start, end)
    if interval is not None:
        params["prdInterval"] = str(_positive(interval, "수록시점 간격"))
    return params


def _range_params(period: str, start: str | None, end: str | None) -> dict[str, str]:
    """시작·종료 시점을 주기 형식에 맞춰 확인하고 인자로 만든다."""
    if start is None or end is None:
        raise ValueError("기간은 start와 end를 함께 주어야 합니다.")
    return {
        "startPrdDe": _check_period(period, start, "시작수록시점"),
        "endPrdDe": _check_period(period, end, "종료수록시점"),
    }


def _check_period(period: str, value: str, label: str) -> str:
    """주기에 맞는 시점 형식인지, 달·분기·반기·날짜가 범위 안인지 확인한다."""
    token = value.strip()
    if period == "IR":
        return _check_irregular(token, label)
    match = re.fullmatch(_PERIOD_PATTERNS[period], token, flags=re.ASCII)
    if match is None:
        raise ValueError(f"{label}는 {period} 주기의 시점 형식이 아닙니다: {token!r}")
    _check_period_range(period, match, label)
    return token


def _check_irregular(token: str, label: str) -> str:
    """부정기(IR) 시점이 YYYY·YYYYMM·YYYYMMDD 중 하나인지 확인한다."""
    match = re.fullmatch(_IRREGULAR_PATTERN, token, flags=re.ASCII)
    if match is None:
        raise ValueError(f"{label}는 IR 주기의 YYYY·YYYYMM·YYYYMMDD 형식이 아닙니다: {token!r}")
    if match.group(2) is None:
        return token
    if not 1 <= int(match.group(2)) <= 12:
        raise ValueError(f"{label}의 월은 01~12 사이여야 합니다.")
    if match.group(3) is not None:
        _check_day(match, label)
    return token


def _check_period_range(period: str, match: re.Match[str], label: str) -> None:
    """주기별 두 번째 값(월·분기·반기)과 일 주기의 날짜를 확인한다."""
    if period == "M" and not 1 <= int(match.group(2)) <= 12:
        raise ValueError(f"{label}의 월은 01~12 사이여야 합니다.")
    if period == "Q" and not 1 <= int(match.group(2)) <= 4:
        raise ValueError(f"{label}의 분기는 01~04 사이여야 합니다.")
    if period in ("H", "S") and not 1 <= int(match.group(2)) <= 2:
        raise ValueError(f"{label}의 반기는 01~02 사이여야 합니다.")
    if period == "D":
        _check_day(match, label)


def _check_day(match: re.Match[str], label: str) -> None:
    """시점이 달력에 있는 날짜인지 확인한다."""
    year, month, day = (int(part) for part in match.groups())
    try:
        datetime.date(year, month, day)
    except ValueError:
        raise ValueError(f"{label}가 달력에 없는 날짜입니다.") from None


def _positive(value: int, label: str) -> int:
    """1 이상의 정수인지 확인한다(참·거짓과 다른 형은 거부)."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{label}는 1 이상의 정수여야 합니다.")
    return value


def _text(value: object) -> str:
    """JSON 값을 다듬은 문자열로 바꾼다. 문자열이 아니면 빈 문자열."""
    if isinstance(value, str):
        return value.strip()
    return ""


def _decode_json(body: bytes) -> object:
    """본문을 JSON으로 풀고, 아니면 `None`을 돌려준다."""
    try:
        return json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
