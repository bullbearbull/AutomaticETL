"""세계은행 개발 지표 프리셋 — 나라별 지표 값과 지표·나라 목록을 CSV로 모은다."""

from __future__ import annotations

import decimal
import json
import re
import urllib.parse
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from autoetl.collect.client import (
    ApiError,
    ApiLimitExceeded,
    RateLimiter,
    Transport,
    ascii_int,
    check_page_echo,
    check_page_limit,
    pages_for,
    read_int,
    urllib_transport,
    write_rows_csv,
)

SERVICE = "worldbank"
BASE_URL = "https://api.worldbank.org/v2"
PER_PAGE = 1000

FORMAT_PARAM = "format"
JSON_FORMAT = "json"
PER_PAGE_PARAM = "per_page"
PAGE_PARAM = "page"
DATE_PARAM = "date"
MRV_PARAM = "mrv"
MRNEV_PARAM = "mrnev"
SOURCE_PARAM = "source"

COUNTRY_SEPARATOR = ";"
COLON = ":"
YTD = "YTD"
VALUE_KEY = "value"
NAME_SUFFIX = "name"
MESSAGE_KEY = "message"
ID_KEY = "id"
PAGES_KEY = "pages"

DATA_FILE = "worldbank_data.csv"
INDICATORS_FILE = "worldbank_indicators.csv"
COUNTRIES_FILE = "worldbank_countries.csv"

HTTP_OK = 200
LIMIT_STATUS = 429
#: 고정소수점으로 풀어 쓸 지수의 상한 — 짧은 지수 글자가 수백만 자로 불어나지 않게 막고,
#: 넘으면 받은 글자를 그대로 둔다.
_MAX_FIXED_POINT_EXPONENT = 30
#: 응답을 해석할 수 없거나 정해진 모양이 아닐 때의 오류 코드.
INVALID_RESPONSE = "invalid-response"
_UNREADABLE_RESPONSE = "응답을 해석하지 못했습니다."
_BAD_PAGES = f"{PAGES_KEY} 값이 올바르지 않습니다."
_BAD_ARRAY = "응답이 두 칸 배열이 아닙니다."
_BAD_FIRST = "응답의 첫 칸이 객체가 아닙니다."
_BAD_ROWS = "행 목록이 목록도 null도 아닙니다."
_BAD_ROW = "행이 객체가 아닙니다."
DATE_LABEL = "date"
MRV_LABEL = "mrv"
MRNEV_LABEL = "mrnev"
SOURCE_LABEL = "source"
MAX_ROWS_LABEL = "max_rows"

#: 지표 코드 — `per_allsp.adq_pop_tot`처럼 소문자·`_`가 들어갈 수 있다.
_INDICATOR = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*", re.ASCII)
#: 나라 코드 — ISO2(`KR`)·ISO3(`KOR`)·지역 묶음(`EAS`)·`all`이 모두 2~3자다.
_COUNTRY = re.compile(r"[A-Za-z0-9]{2,3}", re.ASCII)
#: 기간 하나 — `2020`, `2012M01`, `2013Q1`.
_PERIOD = re.compile(r"\d{4}(?:M(?:0[1-9]|1[0-2])|Q[1-4])?", re.ASCII)
#: 연도 하나 — `YTD:2013`의 끝 쪽.
_YEAR = re.compile(r"\d{4}", re.ASCII)


@dataclass(frozen=True)
class _DataQuery:
    """지표 값 요청에 붙일, 검사를 마친 선택 인자."""

    date: str | None = None
    mrv: int | None = None
    mrnev: int | None = None
    source: int | None = None


@dataclass(frozen=True)
class _Page:
    """응답 한 쪽에서 읽은 행과 전체 쪽 수, 되돌려받은 쪽 번호(`None`이면 모름)."""

    rows: list[dict[str, Any]]
    pages: int
    page: int | None = None


class WorldBankClient:
    """세계은행 지표 API를 표준 라이브러리만으로 호출한다.

    인증키가 없는 API라서 키 처리 없이 부른다. 문서에 한도는 없지만 여러 요청을 한꺼번에
    보내면 HTML 502가 돌아와서 기본 간격은 1초다. `transport`와 `limiter`는 테스트가
    가짜 구현으로 바꿔 끼울 수 있다.
    """

    def __init__(
        self,
        *,
        transport: Transport | None = None,
        limiter: RateLimiter | None = None,
        timeout: float = 60.0,
    ) -> None:
        """전송·간격 제한 도구와 타임아웃을 준비한다."""
        self._transport: Transport = urllib_transport if transport is None else transport
        self._limiter = RateLimiter() if limiter is None else limiter
        self._timeout = timeout

    def data(
        self,
        indicator: str,
        countries: str | Iterable[str] = "all",
        *,
        date: str | None = None,
        mrv: int | None = None,
        mrnev: int | None = None,
        source: int | None = None,
    ) -> list[dict[str, Any]]:
        """한 지표의 나라별 값을 쪽을 넘겨 가며 모두 모아 돌려준다."""
        name = _check_indicator(indicator)
        codes = _country_codes(countries)
        query = _data_query(date, mrv, mrnev, source)
        return _pages(lambda page: self._fetch(_data_url(name, codes, query, page)), None)

    def indicators(
        self, *, source: int | None = None, max_rows: int | None = None
    ) -> list[dict[str, Any]]:
        """지표 목록을 모아 돌려준다(최대 `max_rows`행).

        보통은 `source=2`(세계개발지표, 약 1,500개)로 좁혀 부른다.
        """
        code = _check_count(source, SOURCE_LABEL)
        limit = _check_count(max_rows, MAX_ROWS_LABEL)
        return _pages(lambda page: self._fetch(_indicators_url(code, page)), limit)

    def countries(self, *, max_rows: int | None = None) -> list[dict[str, Any]]:
        """나라와 지역 묶음 목록을 모아 돌려준다(최대 `max_rows`행)."""
        limit = _check_count(max_rows, MAX_ROWS_LABEL)
        return _pages(lambda page: self._fetch(_countries_url(page)), limit)

    def _fetch(self, url: str) -> _Page:
        """한 쪽을 요청하고 응답을 한 쪽으로 푼다."""
        self._limiter.wait()
        status, body = self._transport(url, self._timeout)
        return _page_from_body(body, status)


def collect_worldbank(
    out_dir: Path,
    indicators: str | Iterable[str],
    countries: str | Iterable[str] = "all",
    *,
    date: str | None = None,
    mrv: int | None = None,
    mrnev: int | None = None,
    source: int | None = None,
    transport: Transport | None = None,
    limiter: RateLimiter | None = None,
) -> Path:
    """지표 값들을 모아 `worldbank_data.csv`로 저장하고 경로를 돌려준다."""
    names = _indicator_list(indicators)
    codes = _country_codes(countries)
    query = _data_query(date, mrv, mrnev, source)
    client = WorldBankClient(transport=transport, limiter=limiter)
    rows: list[dict[str, Any]] = []
    for name in names:
        rows.extend(
            client.data(
                name,
                codes,
                date=query.date,
                mrv=query.mrv,
                mrnev=query.mrnev,
                source=query.source,
            )
        )
    return write_rows_csv(rows, Path(out_dir) / DATA_FILE)


def collect_worldbank_indicators(
    out_dir: Path,
    *,
    source: int | None = None,
    max_rows: int | None = None,
    transport: Transport | None = None,
    limiter: RateLimiter | None = None,
) -> Path:
    """지표 목록을 `worldbank_indicators.csv`로 저장하고 경로를 돌려준다."""
    client = WorldBankClient(transport=transport, limiter=limiter)
    rows = client.indicators(source=source, max_rows=max_rows)
    return write_rows_csv(rows, Path(out_dir) / INDICATORS_FILE)


def collect_worldbank_countries(
    out_dir: Path,
    *,
    max_rows: int | None = None,
    transport: Transport | None = None,
    limiter: RateLimiter | None = None,
) -> Path:
    """나라 목록을 `worldbank_countries.csv`로 저장하고 경로를 돌려준다."""
    client = WorldBankClient(transport=transport, limiter=limiter)
    rows = client.countries(max_rows=max_rows)
    return write_rows_csv(rows, Path(out_dir) / COUNTRIES_FILE)


def _check_indicator(value: object) -> str:
    """지표 코드가 문서의 모양인지 확인하고 앞뒤 공백만 다듬어 돌려준다."""
    token = value.strip() if isinstance(value, str) else ""
    if _INDICATOR.fullmatch(token) is None:
        raise ValueError(f"지표 코드 모양이 올바르지 않습니다: {value!r}")
    return token


def _check_country(value: object) -> str:
    """나라 코드가 2~3자인지 확인하고 앞뒤 공백만 다듬어 돌려준다."""
    token = value.strip() if isinstance(value, str) else ""
    if _COUNTRY.fullmatch(token) is None:
        raise ValueError(f"나라 코드 모양이 올바르지 않습니다: {value!r}")
    return token


def _indicator_list(indicators: str | Iterable[str]) -> list[str]:
    """저장 함수의 `indicators`를 모두 검사해 순서를 지킨 목록으로 바꾼다."""
    names = _unique([_check_indicator(item) for item in _items(indicators, "지표 코드")])
    if not names:
        raise ValueError("지표 코드 목록이 비어 있습니다.")
    return names


def _country_codes(countries: object) -> list[str]:
    """`countries`를 모두 검사해 순서를 지킨 나라 코드 목록으로 바꾼다."""
    codes = _unique([_check_country(item) for item in _items(countries, "나라 코드")])
    if not codes:
        raise ValueError("나라 코드 목록이 비어 있습니다.")
    return codes


def _items(value: object, label: str) -> list[object]:
    """문자열 하나 또는 문자열 목록을 검사할 항목 목록으로 바꾼다."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, (bytes, bytearray, Mapping)) or not isinstance(value, Iterable):
        raise ValueError(f"{label}는 문자열 또는 문자열 목록이어야 합니다.")
    return list(value)


def _unique(codes: list[str]) -> list[str]:
    """같은 코드가 두 번 나오면 처음 것만 남긴다(대소문자는 그대로)."""
    seen: set[str] = set()
    unique: list[str] = []
    for code in codes:
        if code not in seen:
            seen.add(code)
            unique.append(code)
    return unique


def _data_query(date: object, mrv: object, mrnev: object, source: object) -> _DataQuery:
    """지표 값 요청의 선택 인자를 한꺼번에 검사해 한 묶음으로 만든다."""
    period = _check_date(date)
    recent = _check_count(mrv, MRV_LABEL)
    nonempty = _check_count(mrnev, MRNEV_LABEL)
    if recent is not None and nonempty is not None:
        raise ValueError(f"{MRV_LABEL}와 {MRNEV_LABEL}는 함께 쓸 수 없습니다.")
    if period is not None and (recent is not None or nonempty is not None):
        raise ValueError(f"{DATE_LABEL}와 {MRV_LABEL}·{MRNEV_LABEL}는 함께 쓸 수 없습니다.")
    return _DataQuery(
        date=period,
        mrv=recent,
        mrnev=nonempty,
        source=_check_count(source, SOURCE_LABEL),
    )


def _check_date(value: object) -> str | None:
    """`date`가 문서의 기간 모양인지 확인하고 그대로 돌려준다."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{DATE_LABEL}는 문자열이어야 합니다.")
    if not _is_date(value):
        raise ValueError(f"{DATE_LABEL} 모양이 올바르지 않습니다: {value!r}")
    return value


def _is_date(token: str) -> bool:
    """한 기간, 같은 모양의 두 기간 범위, `YTD:YYYY` 가운데 하나인지 본다."""
    first, separator, last = token.partition(COLON)
    if not separator:
        return _PERIOD.fullmatch(token) is not None
    if first == YTD:
        return _YEAR.fullmatch(last) is not None
    if _PERIOD.fullmatch(first) is None or _PERIOD.fullmatch(last) is None:
        return False
    if _period_shape(first) != _period_shape(last):
        return False
    return _period_key(last) >= _period_key(first)


def _period_shape(token: str) -> int:
    """기간이 연(0)·분기(1)·월(2) 가운데 무엇인지 가려낸다."""
    if len(token) == 4:
        return 0
    return 1 if token[4] == "Q" else 2


def _period_key(token: str) -> tuple[int, int]:
    """기간을 범위 비교용 (연, 안쪽 값)으로 바꾼다(연은 안쪽 값이 0)."""
    if len(token) == 4:
        return (int(token), 0)
    return (int(token[:4]), int(token[5:]))


def _check_count(value: object, label: str) -> int | None:
    """값이 `None`이거나 1 이상 정수인지 확인한다(`bool`·`float`은 거부)."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{label}는 1 이상의 정수여야 합니다.")
    return value


def _page_params(page: int) -> dict[str, str]:
    """모든 요청에 붙는 파일 형식·쪽 크기·쪽 번호 인자를 만든다."""
    params = {FORMAT_PARAM: JSON_FORMAT, PER_PAGE_PARAM: str(PER_PAGE)}
    params[PAGE_PARAM] = str(page)
    return params


def _query_url(path: str, params: Mapping[str, str]) -> str:
    """경로와 인자로 요청 주소를 만든다(날짜 범위의 `:`는 그대로 둔다)."""
    query = urllib.parse.urlencode(params, safe=COLON)
    return f"{BASE_URL}{path}?{query}"


def _data_url(indicator: str, codes: list[str], query: _DataQuery, page: int) -> str:
    """지표 값 요청 주소를 만든다(준 선택 인자만 붙는다)."""
    params = _page_params(page)
    if query.date is not None:
        params[DATE_PARAM] = query.date
    if query.mrv is not None:
        params[MRV_PARAM] = str(query.mrv)
    if query.mrnev is not None:
        params[MRNEV_PARAM] = str(query.mrnev)
    if query.source is not None:
        params[SOURCE_PARAM] = str(query.source)
    joined = COUNTRY_SEPARATOR.join(codes)
    return _query_url(f"/country/{joined}/indicator/{indicator}", params)


def _indicators_url(source: int | None, page: int) -> str:
    """지표 목록 요청 주소를 만든다(`source`가 있으면 그 출처로 좁힌다)."""
    path = "/indicator" if source is None else f"/source/{source}/indicator"
    return _query_url(path, _page_params(page))


def _countries_url(page: int) -> str:
    """나라 목록 요청 주소를 만든다."""
    return _query_url("/country", _page_params(page))


def _pages(fetch: Callable[[int], _Page], max_rows: int | None) -> list[dict[str, Any]]:
    """쪽 1부터 받아 이어 붙이고, 다 받거나 `max_rows`에 닿으면 멈춘다.

    받을 쪽이 상한을 넘으면 `TooManyPagesError`를 내고, 행이 있는 쪽의 쪽 번호가
    요청한 값과 다르면 `ApiError`를 낸다.
    """
    rows: list[dict[str, Any]] = []
    page = 1
    while True:
        current = fetch(page)
        check_page_echo(SERVICE, "page", page, current.page, has_rows=bool(current.rows))
        rows.extend(current.rows)
        if max_rows is not None and len(rows) >= max_rows:
            return rows[:max_rows]
        if not current.rows or page >= current.pages:
            return rows
        next_page = page + 1
        last_page = current.pages
        if max_rows is not None:
            last_page = min(last_page, pages_for(max_rows, PER_PAGE))
        check_page_limit(SERVICE, next_page, last_page)
        page = next_page


def _page_from_body(body: bytes, status: int) -> _Page:
    """응답 본문을 한 쪽으로 푼다(오류 모양이면 HTTP 상태와 무관하게 `ApiError`)."""
    payload = _decode_json(body)
    _raise_for_message(payload, status)
    if status != HTTP_OK:
        _raise_for_status(status)
    if payload is None:
        raise _invalid(_UNREADABLE_RESPONSE, status)
    return _page(payload, status)


def _page(payload: object, status: int) -> _Page:
    """두 칸 배열에서 쪽 수와 행 목록을 꺼낸다(모양이 틀리면 `invalid-response`)."""
    if not isinstance(payload, list) or len(payload) != 2:
        raise _invalid(_BAD_ARRAY, status)
    meta = payload[0]
    rows = payload[1]
    if not isinstance(meta, dict):
        raise _invalid(_BAD_FIRST, status)
    pages = _page_count(meta.get(PAGES_KEY), status)
    page = read_int(meta.get(PAGE_PARAM))
    if rows is None:
        return _Page(rows=[], pages=pages, page=page)
    if not isinstance(rows, list):
        raise _invalid(_BAD_ROWS, status)
    return _Page(rows=[_row(item, status) for item in rows], pages=pages, page=page)


def _page_count(value: object, status: int) -> int:
    """`pages`를 읽는다(0 이상 정수 또는 짧은 ASCII 숫자 글자만 받는다)."""
    if isinstance(value, bool):
        raise _invalid(_BAD_PAGES, status)
    if isinstance(value, int):
        if value < 0:
            raise _invalid(_BAD_PAGES, status)
        return value
    if isinstance(value, str):
        number = ascii_int(value)
        if number is not None:
            return number
    raise _invalid(_BAD_PAGES, status)


def _row(item: object, status: int) -> dict[str, Any]:
    """행 하나를 한 단계 펼친다(칸 순서는 받은 순서 그대로)."""
    if not isinstance(item, dict):
        raise _invalid(_BAD_ROW, status)
    row: dict[str, Any] = {}
    for key, value in item.items():
        _add_cells(row, str(key), value)
    return row


def _add_cells(row: dict[str, Any], name: str, value: object) -> None:
    """값 하나를 칸으로 펼쳐 넣는다(객체는 안쪽 키마다, 목록은 한 칸)."""
    if isinstance(value, dict):
        for inner_key, inner in value.items():
            suffix = NAME_SUFFIX if inner_key == VALUE_KEY else inner_key
            row[f"{name}_{suffix}"] = _cell(inner)
    elif isinstance(value, list):
        row[name] = _list_cell(value)
    else:
        row[name] = value


def _cell(value: object) -> Any:
    """안쪽 값이 또 객체나 목록이면 JSON 글자로, 아니면 그대로 돌려준다."""
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return value


def _list_cell(value: list[object]) -> Any:
    """모든 항목이 문자열 `value`를 가진 객체면 그 값들을 `"; "`로 잇고, 아니면 JSON 글자."""
    texts = [_text_value(item) for item in value]
    if any(text is None for text in texts):
        return json.dumps(value, ensure_ascii=False)
    return "; ".join(text for text in texts if text is not None)


def _text_value(item: object) -> str | None:
    """객체의 `value`가 문자열이면 그것을, 아니면 `None`을 돌려준다."""
    if not isinstance(item, dict):
        return None
    text = item.get(VALUE_KEY)
    return text if isinstance(text, str) else None


def _decode_json(body: bytes) -> object:
    """본문이 UTF-8 JSON이면 푼 값을, 아니면 `None`을 돌려준다(실수는 고정소수점 글자)."""
    try:
        parsed: object = json.loads(body, parse_float=_fixed_point)
    except (ValueError, RecursionError, decimal.InvalidOperation):
        return None
    return parsed


def _fixed_point(text: str) -> str:
    """JSON의 실수 글자를 고정소수점 글자로 바꾼다(`1.5e-07` → `0.00000015`).

    지수가 너무 크면 받은 글자 그대로 돌려준다.
    """
    number = decimal.Decimal(text)
    if abs(number.adjusted()) > _MAX_FIXED_POINT_EXPONENT:
        return text
    return format(number, "f")


def _raise_for_message(payload: object, status: int) -> None:
    """`message` 오류 모양이면 HTTP 상태와 무관하게 `ApiError`를 낸다."""
    pair = _first_message(payload)
    if pair is None:
        return
    error_type = ApiLimitExceeded if status == LIMIT_STATUS else ApiError
    raise error_type(SERVICE, pair[0], pair[1], status=status)


def _first_message(payload: object) -> tuple[str, str] | None:
    """첫 칸이 `message` 목록을 가진 오류 모양이면 그 첫 항목을 돌려준다."""
    if not isinstance(payload, list) or not payload:
        return None
    head = payload[0]
    if not isinstance(head, dict):
        return None
    messages = head.get(MESSAGE_KEY)
    if not isinstance(messages, list) or not messages:
        return None
    return _message_pair(messages[0])


def _message_pair(item: object) -> tuple[str, str] | None:
    """`id`·`value`가 모두 문자열인 오류 항목이면 그 둘을 돌려준다."""
    if not isinstance(item, dict):
        return None
    code = item.get(ID_KEY)
    text = item.get(VALUE_KEY)
    if not isinstance(code, str) or not isinstance(text, str):
        return None
    return (code, text)


def _raise_for_status(status: int) -> None:
    """HTTP 200이 아닌 응답을 상태 코드에 맞는 오류로 바꾼다."""
    error_type = ApiLimitExceeded if status == LIMIT_STATUS else ApiError
    raise error_type(SERVICE, str(status), _UNREADABLE_RESPONSE, status=status)


def _invalid(message: str, status: int) -> ApiError:
    """정해진 모양이 아닌 응답에 대한 오류를 만든다."""
    return ApiError(SERVICE, INVALID_RESPONSE, message, status=status)
