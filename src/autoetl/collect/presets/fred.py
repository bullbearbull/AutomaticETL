"""FRED 경제 지표 프리셋 — 시계열 관측값과 시계열 검색 결과를 CSV로 모은다."""

from __future__ import annotations

import datetime
import json
import re
import urllib.parse
from collections.abc import Callable, Iterable, Mapping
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

SERVICE = "fred"
BASE_URL = "https://api.stlouisfed.org/fred"
KEY_ENV_VAR = "AUTOETL_FRED_API_KEY"
KEY_PARAM = "api_key"

OBSERVATIONS_PATH = "/series/observations"
SEARCH_PATH = "/series/search"
FILE_TYPE_PARAM = "file_type"
JSON_FILE_TYPE = "json"
SERIES_ID_PARAM = "series_id"
SEARCH_TEXT_PARAM = "search_text"
LIMIT_PARAM = "limit"
OFFSET_PARAM = "offset"
START_PARAM = "observation_start"
END_PARAM = "observation_end"
UNITS_PARAM = "units"
FREQUENCY_PARAM = "frequency"
AGGREGATION_PARAM = "aggregation_method"

OBSERVATIONS_KEY = "observations"
SERIESS_KEY = "seriess"
COUNT_KEY = "count"
ERROR_CODE = "error_code"
ERROR_MESSAGE = "error_message"

#: 문서상 `series/observations`의 한 쪽 상한.
OBSERVATIONS_LIMIT = 100000
#: 문서상 `series/search`의 한 쪽 상한.
SEARCH_LIMIT = 1000
HTTP_OK = 200
LIMIT_STATUS = 429
MASK = "****"
#: 응답을 해석할 수 없거나 정해진 모양이 아닐 때의 오류 코드.
INVALID_RESPONSE = "invalid-response"
#: 저장 CSV에 시계열을 구분해 넣는 칸 이름.
SERIES_ID_COLUMN = "series_id"
OBSERVATIONS_FILE = "fred_observations.csv"
SEARCH_FILE = "fred_search.csv"
_UNREADABLE_RESPONSE = "응답을 해석하지 못했습니다."
KEY_FORMAT_MESSAGE = "인증키는 영문 소문자·숫자 32자입니다."
START_LABEL = "start"
END_LABEL = "end"
UNITS_LABEL = "units"
FREQUENCY_LABEL = "frequency"
AGGREGATION_LABEL = "aggregation_method"
MAX_ROWS_MESSAGE = "max_rows는 1 이상의 정수여야 합니다."

#: 문서의 `units` 값 9가지.
UNITS = frozenset({"lin", "chg", "ch1", "pch", "pc1", "pca", "cch", "cca", "log"})
#: 문서의 `frequency` 값 16가지.
FREQUENCIES = frozenset(
    {
        "d",
        "w",
        "bw",
        "m",
        "q",
        "sa",
        "a",
        "wef",
        "weth",
        "wew",
        "wetu",
        "wem",
        "wesu",
        "wesa",
        "bwew",
        "bwem",
    }
)
#: 문서의 `aggregation_method` 값 3가지.
AGGREGATION_METHODS = frozenset({"avg", "sum", "eop"})
#: FRED 키 형식 — 영문 소문자·숫자 32자(`re.ASCII`로 전각 영숫자도 거부한다).
_KEY = re.compile(r"[a-z0-9]{32}", re.ASCII)


@dataclass(frozen=True)
class _ObservationQuery:
    """관측값 요청에 붙일, 검사를 마친 선택 인자."""

    start: str | None = None
    end: str | None = None
    units: str | None = None
    frequency: str | None = None
    aggregation_method: str | None = None


@dataclass(frozen=True)
class _Page:
    """응답 한 쪽에서 읽은 행과 전체 행 수(`None`이면 모름)."""

    rows: list[dict[str, Any]]
    count: int | None


class FredClient:
    """FRED API를 표준 라이브러리만으로 호출한다.

    키는 FRED 누리집 계정의 "API Keys"에서 받는다
    (https://fred.stlouisfed.org/docs/api/api_key.html). 직접 준 키를 먼저 쓰고, 없으면
    `AUTOETL_FRED_API_KEY` 환경 변수를 읽는다. 문서의 한도는 1분 120회라서 기본 간격은
    1초다. `transport`와 `limiter`는 테스트가 가짜 구현으로 바꿔 끼울 수 있다.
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
        self._api_key = _check_key(resolve_api_key(auth_key, KEY_ENV_VAR))
        self._transport: Transport = urllib_transport if transport is None else transport
        self._limiter = RateLimiter() if limiter is None else limiter
        self._timeout = timeout

    def __repr__(self) -> str:
        """키 값 대신 가린 표시만 보여 준다."""
        return f"FredClient(auth_key={self._api_key.masked()})"

    def observations(
        self,
        series_id: str,
        *,
        start: str | None = None,
        end: str | None = None,
        units: str | None = None,
        frequency: str | None = None,
        aggregation_method: str | None = None,
    ) -> list[dict[str, Any]]:
        """`series_id`의 관측값을 쪽을 넘겨 가며 모두 모아 돌려준다."""
        name = _check_series_id(series_id)
        query = _observation_query(start, end, units, frequency, aggregation_method)

        def fetch(offset: int) -> _Page:
            return self._fetch(
                _observations_url(self._api_key, name, query, offset), OBSERVATIONS_KEY
            )

        return _pages(fetch, None)

    def search(self, text: str, *, max_rows: int | None = None) -> list[dict[str, Any]]:
        """`text`로 찾은 시계열을 모아 돌려준다(최대 `max_rows`행)."""
        words = _check_text(text)
        limit = _check_max_rows(max_rows)

        def fetch(offset: int) -> _Page:
            return self._fetch(_search_url(self._api_key, words, offset), SERIESS_KEY)

        return _pages(fetch, limit)

    def _fetch(self, url: str, row_key: str) -> _Page:
        """한 쪽을 요청하고, 오류의 글에서 키 값을 가린다."""
        try:
            self._limiter.wait()
            status, body = self._transport(url, self._timeout)
            return _page_from_body(body, status, row_key)
        except CollectError as exc:
            raise _masked_error(exc, self._api_key.secret) from None


def collect_fred(
    out_dir: Path,
    series_ids: str | Iterable[str],
    *,
    start: str | None = None,
    end: str | None = None,
    units: str | None = None,
    frequency: str | None = None,
    aggregation_method: str | None = None,
    auth_key: str | None = None,
    transport: Transport | None = None,
    limiter: RateLimiter | None = None,
) -> Path:
    """시계열들의 관측값을 모아 `fred_observations.csv`로 저장하고 경로를 돌려준다."""
    names = _series_id_list(series_ids)
    query = _observation_query(start, end, units, frequency, aggregation_method)
    client = FredClient(auth_key, transport=transport, limiter=limiter)
    rows: list[dict[str, Any]] = []
    for name in names:
        observations = client.observations(
            name,
            start=query.start,
            end=query.end,
            units=query.units,
            frequency=query.frequency,
            aggregation_method=query.aggregation_method,
        )
        rows.extend(_row_with_series_id(name, row) for row in observations)
    return write_rows_csv(rows, Path(out_dir) / OBSERVATIONS_FILE)


def _row_with_series_id(name: str, row: dict[str, Any]) -> dict[str, Any]:
    """행에 이미 `series_id` 칸이 있어도 요청한 ID가 그 칸의 값이 되게 한다(자리는 그대로)."""
    merged = {SERIES_ID_COLUMN: name, **row}
    merged[SERIES_ID_COLUMN] = name
    return merged


def collect_fred_search(
    out_dir: Path,
    text: str,
    *,
    max_rows: int | None = None,
    auth_key: str | None = None,
    transport: Transport | None = None,
    limiter: RateLimiter | None = None,
) -> Path:
    """`text`로 찾은 시계열을 `fred_search.csv`로 저장하고 경로를 돌려준다."""
    client = FredClient(auth_key, transport=transport, limiter=limiter)
    rows = client.search(text, max_rows=max_rows)
    return write_rows_csv(rows, Path(out_dir) / SEARCH_FILE)


def _check_key(key: ApiKey) -> ApiKey:
    """키가 영문 소문자·숫자 32자인지 확인한다(값은 글에 담지 않는다)."""
    if _KEY.fullmatch(key.secret) is None:
        raise ValueError(KEY_FORMAT_MESSAGE)
    return key


def _check_series_id(series_id: object) -> str:
    """시계열 ID가 비어 있지 않은 문자열인지 확인하고 앞뒤 공백만 다듬어 돌려준다."""
    token = series_id.strip() if isinstance(series_id, str) else ""
    if not token:
        raise ValueError(f"시계열 ID가 비어 있습니다: {series_id!r}")
    return token


def _check_text(text: object) -> str:
    """검색어가 비어 있지 않은 문자열인지 확인하고 앞뒤 공백만 다듬어 돌려준다."""
    token = text.strip() if isinstance(text, str) else ""
    if not token:
        raise ValueError(f"검색어가 비어 있습니다: {text!r}")
    return token


def _check_date(value: object, label: str) -> str:
    """`YYYY-MM-DD` 문자열이 달력에 있는 날짜인지 확인하고 다듬어 돌려준다."""
    token = value.strip() if isinstance(value, str) else ""
    if not _is_date_token(token):
        raise ValueError(f"{label}는 YYYY-MM-DD 형식이어야 합니다: {value!r}")
    try:
        datetime.date(int(token[:4]), int(token[5:7]), int(token[8:]))
    except ValueError:
        raise ValueError(f"달력에 없는 날짜입니다: {value!r}") from None
    return token


def _is_date_token(token: str) -> bool:
    """`YYYY-MM-DD` 모양이고 숫자가 모두 ASCII 숫자인지 본다."""
    if len(token) != 10 or token[4] != "-" or token[7] != "-":
        return False
    parts = (token[:4], token[5:7], token[8:])
    return all(part.isascii() and part.isdigit() for part in parts)


def _check_choice(value: object, allowed: frozenset[str], label: str) -> str:
    """값이 문서의 목록에 있는지 확인하고 다듬어 돌려준다."""
    token = value.strip() if isinstance(value, str) else ""
    if token not in allowed:
        raise ValueError(f"{label} 값이 올바르지 않습니다: {value!r}")
    return token


def _optional_choice(value: object, allowed: frozenset[str], label: str) -> str | None:
    """값이 `None`이면 `None`, 아니면 목록에 있는 값인지 확인해 돌려준다."""
    if value is None:
        return None
    return _check_choice(value, allowed, label)


def _observation_query(
    start: object,
    end: object,
    units: object,
    frequency: object,
    aggregation_method: object,
) -> _ObservationQuery:
    """관측값 요청의 선택 인자를 한꺼번에 검사해 한 묶음으로 만든다."""
    first = None if start is None else _check_date(start, START_LABEL)
    last = None if end is None else _check_date(end, END_LABEL)
    if first is not None and last is not None and last < first:
        raise ValueError("end는 start보다 앞설 수 없습니다.")
    freq = _optional_choice(frequency, FREQUENCIES, FREQUENCY_LABEL)
    method = _optional_choice(aggregation_method, AGGREGATION_METHODS, AGGREGATION_LABEL)
    if method is not None and freq is None:
        raise ValueError("aggregation_method는 frequency와 함께 써야 합니다.")
    return _ObservationQuery(
        start=first,
        end=last,
        units=_optional_choice(units, UNITS, UNITS_LABEL),
        frequency=freq,
        aggregation_method=method,
    )


def _check_max_rows(value: object) -> int | None:
    """`max_rows`가 `None`이거나 1 이상 정수인지 확인한다."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(MAX_ROWS_MESSAGE)
    return value


def _series_id_list(series_ids: str | Iterable[str]) -> list[str]:
    """저장 함수의 `series_ids`를 모두 검사해 순서를 지킨 목록으로 바꾼다."""
    items = [series_ids] if isinstance(series_ids, str) else list(series_ids)
    names = _unique([_check_series_id(item) for item in items])
    if not names:
        raise ValueError("시계열 ID 목록이 비어 있습니다.")
    return names


def _unique(names: list[str]) -> list[str]:
    """같은 ID가 두 번 나오면 처음 것만 남긴다."""
    seen: set[str] = set()
    unique: list[str] = []
    for name in names:
        if name not in seen:
            seen.add(name)
            unique.append(name)
    return unique


def _base_params(api_key: ApiKey) -> dict[str, str]:
    """모든 요청에 붙는 키와 파일 형식 인자."""
    return {KEY_PARAM: api_key.secret, FILE_TYPE_PARAM: JSON_FILE_TYPE}


def _observations_url(
    api_key: ApiKey, series_id: str, query: _ObservationQuery, offset: int
) -> str:
    """관측값 요청 주소를 만든다(선택 인자는 준 것만 붙는다)."""
    params = _base_params(api_key)
    params[SERIES_ID_PARAM] = series_id
    params[LIMIT_PARAM] = str(OBSERVATIONS_LIMIT)
    params[OFFSET_PARAM] = str(offset)
    _add_if_present(params, START_PARAM, query.start)
    _add_if_present(params, END_PARAM, query.end)
    _add_if_present(params, UNITS_PARAM, query.units)
    _add_if_present(params, FREQUENCY_PARAM, query.frequency)
    _add_if_present(params, AGGREGATION_PARAM, query.aggregation_method)
    return f"{BASE_URL}{OBSERVATIONS_PATH}?{urllib.parse.urlencode(params)}"


def _search_url(api_key: ApiKey, text: str, offset: int) -> str:
    """시계열 검색 요청 주소를 만든다."""
    params = _base_params(api_key)
    params[SEARCH_TEXT_PARAM] = text
    params[LIMIT_PARAM] = str(SEARCH_LIMIT)
    params[OFFSET_PARAM] = str(offset)
    return f"{BASE_URL}{SEARCH_PATH}?{urllib.parse.urlencode(params)}"


def _add_if_present(params: dict[str, str], name: str, value: str | None) -> None:
    """값이 있으면 요청 인자에 더한다."""
    if value is not None:
        params[name] = value


def _pages(fetch: Callable[[int], _Page], max_rows: int | None) -> list[dict[str, Any]]:
    """`offset` 0부터 쪽을 받아 이어 붙이고, 다 받거나 `max_rows`에 닿으면 멈춘다."""
    rows: list[dict[str, Any]] = []
    offset = 0
    while True:
        page = fetch(offset)
        rows.extend(page.rows)
        if max_rows is not None and len(rows) >= max_rows:
            return rows[:max_rows]
        if not page.rows:
            return rows
        offset += len(page.rows)
        if page.count is None or offset >= page.count:
            return rows


def _page_from_body(body: bytes, status: int, row_key: str) -> _Page:
    """응답 본문을 한 쪽으로 푼다. 비-200은 `ApiError`, 429는 `ApiLimitExceeded`."""
    payload = _decode_json_object(body)
    if payload is not None:
        _raise_for_error(payload, status)
    if status != HTTP_OK:
        error_type = ApiLimitExceeded if status == LIMIT_STATUS else ApiError
        raise error_type(SERVICE, str(status), _UNREADABLE_RESPONSE, status=status)
    if payload is None:
        raise _invalid(_UNREADABLE_RESPONSE, status)
    return _Page(
        rows=_row_list(payload.get(row_key), row_key, status),
        count=_row_count(payload.get(COUNT_KEY), status),
    )


def _raise_for_error(payload: Mapping[str, Any], status: int) -> None:
    """`error_code`·`error_message`가 있는 오류 응답이면 HTTP 상태와 무관하게 오류를 낸다."""
    code = payload.get(ERROR_CODE)
    message = payload.get(ERROR_MESSAGE)
    if isinstance(code, bool) or not isinstance(code, int) or not isinstance(message, str):
        return
    error_type = ApiLimitExceeded if code == LIMIT_STATUS or status == LIMIT_STATUS else ApiError
    raise error_type(SERVICE, str(code), message, status=status)


def _row_list(value: object, name: str, status: int) -> list[dict[str, Any]]:
    """행 목록을 꺼낸다. 목록이 아니거나 객체가 아닌 값이 있으면 `invalid-response`."""
    if not isinstance(value, list):
        raise _invalid(f"{name}이(가) 목록이 아닙니다.", status)
    rows: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            raise _invalid("행 목록에 객체가 아닌 값이 있습니다.", status)
        rows.append({str(key): item_value for key, item_value in item.items()})
    return rows


def _row_count(value: object, status: int) -> int | None:
    """전체 행 수를 읽는다. 없으면 `None`, `bool` 아닌 0 이상 `int`만 받는다."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise _invalid(f"{COUNT_KEY} 값이 올바르지 않습니다.", status)
    return value


def _invalid(message: str, status: int) -> ApiError:
    """정해진 모양이 아닌 응답에 대한 오류를 만든다."""
    return ApiError(SERVICE, INVALID_RESPONSE, message, status=status)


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
