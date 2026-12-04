"""수집기 공통 틀 — API 키 가리기, HTTPS 전송, 호출 간격 제한, JSON 풀기, CSV 저장."""

from __future__ import annotations

import csv
import json
import os
import re
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.parsers.expat
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from http.client import HTTPMessage
from pathlib import Path
from typing import IO, Any, Protocol

from autoetl.parser.exporters import spreadsheet_safe_cell

DEFAULT_TIMEOUT = 30.0
#: 한 응답 본문으로 받아들이는 기본 상한. 넘으면 오류를 낸다.
MAX_RESPONSE_BYTES = 200 * 1024 * 1024
#: HTTP 오류 응답에서 오류 글을 읽는 본문 상한. 넘는 부분은 조용히 버린다.
MAX_ERROR_BODY_BYTES = 1024 * 1024
#: 결과 CSV의 칸(머리글) 수 상한.
MAX_CSV_COLUMNS = 1_000
#: 한 조건으로 받아들이는 쪽 수 상한. 넘으면 조건을 좁히라고 알린다.
MAX_PAGES = 1_000
#: 응답의 숫자 글자를 정수로 읽을 때 받아들이는 자릿수 상한.
MAX_INT_DIGITS = 18
#: 응답을 해석할 수 없거나 정해진 모양이 아닐 때의 오류 코드.
INVALID_RESPONSE = "invalid-response"
#: 비밀값을 가릴 때 쓰는 글.
MASK = "****"

_READ_CHUNK_BYTES = 64 * 1024
#: 짝 없는 서로게이트(U+D800~U+DFFF) — UTF-8로 쓸 수 없어 대체 문자로 바꾼다.
_LONE_SURROGATE = re.compile("[\ud800-\udfff]")
_USER_AGENT = "autoetl-collect/0.1"
#: 오류 메시지에 담기는 주소에서 값을 가릴 쿼리 파라미터 이름들.
SECRET_PARAM_NAMES = ("crtfc_key", "serviceKey", "service_key", "api_key", "apiKey")


class CollectError(Exception):
    """수집기에서 나는 오류의 뿌리."""


class MissingApiKeyError(CollectError):
    """직접 준 키도 환경 변수도 없을 때. 메시지에는 환경 변수 이름만 담는다."""


class ApiConnectionError(CollectError):
    """외부 API에 연결하지 못했을 때. 메시지의 주소는 키 값을 가린다."""


class ApiResponseTooLargeError(CollectError):
    """응답 본문(또는 압축을 푼 결과)이 정한 크기 상한을 넘었을 때."""


class DtdDeclarationError(CollectError):
    """받지 않는 DTD·엔티티 선언이 XML에 있을 때."""


class CsvTooWideError(CollectError):
    """결과 CSV의 칸 수가 정한 상한을 넘었을 때."""


class ApiError(CollectError):
    """외부 API가 오류 상태 코드나 HTTP 오류로 답했을 때."""

    def __init__(self, service: str, code: str, message: str, *, status: int | None = None) -> None:
        """서비스 이름·상태 코드·메시지·(있다면) HTTP 상태를 담는다."""
        self.service = service
        self.code = code
        self.message = message
        self.status = status
        super().__init__(f"{service} API 오류 [{code}] {message}".rstrip())


class ApiLimitExceeded(ApiError):
    """요청 한도를 넘었다는 상태 코드(020 등)를 받았을 때."""


class TooManyPagesError(CollectError):
    """한 조건으로 받을 쪽 수가 정한 상한을 넘을 때. 응답 오류가 아니라 조건의 문제다."""


def ascii_int(token: str) -> int | None:
    """ASCII 숫자로만 된 짧은 글자를 정수로 바꾼다(자릿수 상한을 `int()`보다 먼저 본다).

    길이가 1~`MAX_INT_DIGITS`가 아니거나 ASCII 숫자가 아니면 `None`이다. 앞뒤 공백은
    다듬지 않으므로 공백이 낀 값도 `None`이다.
    """
    if not 1 <= len(token) <= MAX_INT_DIGITS:
        return None
    if not token.isascii() or not token.isdigit():
        return None
    return int(token)


def read_int(value: object) -> int | None:
    """응답의 값을 정수로 읽는다. 참·거짓은 `None`, 문자열은 ASCII 숫자일 때만 정수다."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        return ascii_int(value.strip())
    return None


def pages_for(rows: int, page_size: int) -> int:
    """전체 행 수를 한 쪽 크기로 나눠 올린 쪽 수를 돌려준다(0행 이하면 0).

    `page_size`가 `bool`이 아닌 1 이상 정수가 아니면 `ValueError`다.
    """
    if isinstance(page_size, bool) or not isinstance(page_size, int) or page_size < 1:
        raise ValueError("page_size는 1 이상의 정수여야 합니다.")
    if rows <= 0:
        return 0
    return -(-rows // page_size)


def check_page_limit(service: str, next_page: int, last_page: int | None = None) -> None:
    """다음에 받을 쪽이 상한을 넘으면 `TooManyPagesError`를 낸다.

    부를 때마다 모듈의 `MAX_PAGES`를 읽으므로 테스트가 그 값을 줄여 끼울 수 있다.
    `last_page`(응답이 알려 준 마지막 쪽)가 상한을 넘어도 같은 오류다.
    """
    limit = MAX_PAGES
    if next_page > limit or (last_page is not None and last_page > limit):
        raise TooManyPagesError(
            f"{service}: 받을 쪽이 상한({limit}쪽)을 넘습니다. 조건을 좁혀 주세요."
        )


def check_page_echo(
    service: str, field: str, requested: int, echoed: int | None, *, has_rows: bool
) -> None:
    """응답이 되돌려준 쪽 번호가 요청한 값과 다르면 `ApiError`를 낸다.

    행이 있는 쪽에서만 대조하므로 빈 쪽이나 쪽 번호를 싣지 않은 응답은 그냥 지나간다.
    """
    if not has_rows or echoed is None or echoed == requested:
        return
    raise ApiError(
        service,
        INVALID_RESPONSE,
        f"응답의 {field} 값이 요청한 값({requested})과 다릅니다.",
    )


@dataclass(frozen=True)
class ApiKey:
    """API 키 값을 감싸 화면·로그에 값이 그대로 드러나지 않게 한다."""

    _value: str

    def __repr__(self) -> str:
        """키 값 대신 가린 표시를 보여 준다."""
        return f"ApiKey({self.masked()})"

    def __str__(self) -> str:
        """`str()`로도 키 값이 드러나지 않는다."""
        return self.masked()

    def masked(self) -> str:
        """끝 4자리만 남기고 가린 표시를 돌려준다(8자 미만이면 `****`)."""
        if len(self._value) < 8:
            return "****"
        return f"****{self._value[-4:]}"

    @property
    def secret(self) -> str:
        """전송 직전에만 쓰는 실제 키 값."""
        return self._value


class Transport(Protocol):
    """주소와 타임아웃을 받아 (HTTP 상태 코드, 본문)을 돌려주는 함수 꼴."""

    def __call__(self, url: str, timeout: float) -> tuple[int, bytes]:
        """요청을 보내고 상태 코드와 본문을 돌려준다."""
        ...


class Readable(Protocol):
    """바이트를 읽는 스트림의 최소 꼴(응답·압축 해제 스트림 모두 해당)."""

    def read(self, size: int = -1) -> bytes:
        """최대 `size`바이트를 읽는다."""
        ...


def resolve_api_key(explicit: str | None, env_var: str) -> ApiKey:
    """직접 준 키를 먼저 쓰고, 없거나 공백뿐이면 `env_var` 환경 변수에서 읽는다."""
    token = "" if explicit is None else explicit.strip()
    if not token:
        token = (os.environ.get(env_var) or "").strip()
    if not token:
        raise MissingApiKeyError(f"API 키가 없습니다. {env_var} 환경 변수를 설정하세요.")
    return ApiKey(token)


def mask_secret_params(url: str, names: Iterable[str]) -> str:
    """주소의 지정된 쿼리 파라미터 값을 `****`로 가린다."""
    parts = urllib.parse.urlsplit(url)
    if not parts.query:
        return url
    secrets = set(names)
    masked_pairs: list[str] = []
    for pair in parts.query.split("&"):
        key = pair.partition("=")[0]
        if urllib.parse.unquote_plus(key) in secrets:
            masked_pairs.append(f"{key}=****")
        else:
            masked_pairs.append(pair)
    return urllib.parse.urlunsplit(
        (parts.scheme, parts.netloc, parts.path, "&".join(masked_pairs), parts.fragment)
    )


def decode_json(body: bytes) -> object | None:
    """본문을 UTF-8 JSON으로 풀고, 풀 수 없으면 `None`을 돌려준다.

    UTF-8이 아니거나 JSON이 아니거나 너무 깊거나 자릿수가 큰 정수가 든 본문은 `None`이다.
    """
    try:
        parsed: object = json.loads(body.decode("utf-8"))
    except (ValueError, RecursionError):
        return None
    return parsed


def decode_json_object(body: bytes) -> dict[str, Any] | None:
    """본문이 JSON 객체면 문자열 키 사전으로 돌려주고, 아니면 `None`."""
    parsed = decode_json(body)
    if not isinstance(parsed, dict):
        return None
    return {str(key): value for key, value in parsed.items()}


def mask_secret_in_error(exc: CollectError, secret: str) -> CollectError:
    """오류의 글에서 비밀값을 가린 같은 종류의 새 오류를 만든다.

    원문과 `quote`·`quote_plus` 형태를 모두 `****`로 바꾸고, `ApiError`면 `code`도 가린다.
    종류·`service`·`status`는 그대로 두며, 비밀값이 빈 글자면 받은 오류를 그대로 돌려준다.
    """
    if not secret:
        return exc
    if isinstance(exc, ApiError):
        return type(exc)(
            exc.service,
            _mask_text(exc.code, secret),
            _mask_text(exc.message, secret),
            status=exc.status,
        )
    return type(exc)(_mask_text(str(exc), secret))


def _mask_text(text: str, secret: str) -> str:
    """글에 든 비밀값의 원문과 인코딩 형태를 `****`로 바꾼다(긴 형태부터)."""
    forms = {secret, urllib.parse.quote(secret, safe=""), urllib.parse.quote_plus(secret)}
    masked = text
    for form in sorted(forms, key=len, reverse=True):
        masked = masked.replace(form, MASK)
    return masked


def read_limited(stream: Readable, max_bytes: int) -> bytes:
    """본문을 정한 크기까지만 읽고, 넘으면 `ApiResponseTooLargeError`를 낸다."""
    buffer = bytearray()
    while True:
        chunk = stream.read(_READ_CHUNK_BYTES)
        if not chunk:
            return bytes(buffer)
        buffer.extend(chunk)
        if len(buffer) > max_bytes:
            raise ApiResponseTooLargeError(f"응답 본문이 상한({max_bytes}바이트)을 넘었습니다.")


def read_capped(stream: Readable, max_bytes: int) -> bytes:
    """본문을 최대 `max_bytes`바이트까지만 읽고, 넘어도 오류 없이 잘라 돌려준다."""
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes < 0:
        raise ValueError("max_bytes는 0 이상의 정수여야 합니다.")
    buffer = bytearray()
    remaining = max_bytes
    while remaining > 0:
        chunk = stream.read(min(_READ_CHUNK_BYTES, remaining))
        if not chunk:
            break
        buffer.extend(chunk)
        remaining -= len(chunk)
    return bytes(buffer)[:max_bytes]


class _DtdDeclarationSeen(Exception):
    """파서 처리기 안에서 DTD·엔티티 선언을 만나 파싱을 그 자리에서 멈출 때 쓴다."""


def reject_dtd_declarations(data: bytes) -> None:
    """XML에 DTD·엔티티 선언이 있으면 `DtdDeclarationError`를 낸다.

    `xml.parsers.expat` 파서로 훑어 `<!DOCTYPE`·`<!ENTITY` 선언을 만나면 그 자리에서
    파싱을 멈추고 거부하므로 UTF-8은 물론 UTF-16처럼 인코딩이 다른 XML도 걸러 낸다.
    XML 자체가 깨진 경우는 여기서 다루지 않고, 부르는 쪽의 파싱 오류 처리로 넘긴다.
    """
    parser = xml.parsers.expat.ParserCreate()

    def _stop(*_args: object) -> None:
        raise _DtdDeclarationSeen

    parser.StartDoctypeDeclHandler = _stop
    parser.EntityDeclHandler = _stop
    try:
        parser.Parse(data, True)
    except _DtdDeclarationSeen:
        raise DtdDeclarationError("DTD·엔티티 선언이 있는 XML은 받지 않습니다.") from None
    except xml.parsers.expat.ExpatError:
        return


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """리다이렉트를 따라가지 않는 핸들러 — 3xx는 `HTTPError`로 올라온다."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: HTTPMessage,
        newurl: str,
    ) -> urllib.request.Request | None:
        """어떤 3xx에도 새 요청을 만들지 않는다(`None`)."""
        return None


#: 리다이렉트를 따라가지 않는 오프너. 3xx 응답은 `HTTPError`로 돌아온다.
_OPENER = urllib.request.build_opener(_NoRedirectHandler())


def urllib_transport(
    url: str,
    timeout: float = DEFAULT_TIMEOUT,
    *,
    max_bytes: int = MAX_RESPONSE_BYTES,
    headers: Mapping[str, str] | None = None,
) -> tuple[int, bytes]:
    """표준 라이브러리로 HTTPS GET을 보내 (상태 코드, 본문)을 돌려준다.

    HTTPS가 아닌 주소는 `ValueError`로 거부하고, HTTP 오류는 상태 코드와 본문으로
    돌려준다. 리다이렉트는 따라가지 않고 3xx 상태 코드로 돌려준다. 연결 실패는
    `ApiConnectionError`이며, 메시지의 주소에서 키 파라미터 값은 가린다.
    `headers`는 요청 헤더에 더한다. 성공 응답은 `max_bytes`를 넘으면 오류지만, HTTP 오류
    응답의 본문은 `max_bytes`와 `MAX_ERROR_BODY_BYTES` 가운데 작은 값까지만 잘라 돌려준다.
    """
    scheme = urllib.parse.urlsplit(url).scheme.lower()
    if scheme != "https":
        raise ValueError(f"https 주소만 보낼 수 있습니다(받은 스킴: {scheme or '없음'}).")
    request_headers = {"User-Agent": _USER_AGENT}
    if headers is not None:
        request_headers.update(headers)
    request = urllib.request.Request(url, headers=request_headers)
    try:
        with _OPENER.open(request, timeout=timeout) as response:
            return int(response.status), read_limited(response, max_bytes)
    except urllib.error.HTTPError as exc:
        with exc:
            return int(exc.code), read_capped(exc, min(max_bytes, MAX_ERROR_BODY_BYTES))
    except OSError as exc:
        masked = mask_secret_params(url, SECRET_PARAM_NAMES)
        raise ApiConnectionError(f"연결하지 못했습니다({type(exc).__name__}): {masked}") from None


class RateLimiter:
    """요청 사이에 최소 간격을 두어 호출 속도를 늦춘다.

    테스트는 `clock`·`sleep`에 가짜 함수를 넣어 실제로 기다리지 않는다.
    """

    def __init__(
        self,
        min_interval: float = 1.0,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        """최소 간격(초)과 시계·잠자기 함수를 받는다."""
        self._min_interval = max(0.0, min_interval)
        self._clock = clock
        self._sleep = sleep
        self._last: float | None = None

    def wait(self) -> None:
        """다음 요청을 보내기 전에 필요한 만큼 기다린다."""
        now = self._clock()
        if self._last is not None:
            remaining = self._min_interval - (now - self._last)
            if remaining > 0:
                self._sleep(remaining)
                now = self._clock()
        self._last = now


def write_rows_csv(
    rows: Sequence[Mapping[str, Any]],
    path: Path,
    *,
    max_columns: int = MAX_CSV_COLUMNS,
) -> Path:
    """행들을 UTF-8 BOM CSV로 저장하고 경로를 돌려준다.

    머리글은 행들을 훑어 처음 나온 순서대로 모든 키를 모으고, `max_columns`개를 넘으면
    `CsvTooWideError`를 낸다(이때 폴더·파일은 만들지 않는다). `None`은 빈칸이고, 칸 값은
    `autoetl.parser.exporters.spreadsheet_safe_cell`을 거쳐 스프레드시트에서 수식으로
    실행되지 않게 하며, 짝 없는 서로게이트는 U+FFFD로 바꾼다.

    같은 폴더의 임시 파일에 다 쓴 뒤 `os.replace`로 한 번에 바꾸므로, 쓰다 실패해도 이전
    파일 내용은 그대로 남는다. 임시 파일은 `tempfile.mkstemp`가 0600(내 계정만 읽고 쓰기)
    으로 만들고 `os.replace`가 그 파일을 그대로 옮기므로, 결과 파일도 0600이 된다. 이미 있던
    파일을 다시 쓸 때도 이전 권한 대신 0600이 된다. `fsync`는 하지 않는다.
    """
    limit = _check_max_columns(max_columns)
    header = _collect_keys(rows, limit)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8-sig", newline="") as stream:
            _write_rows(stream, header, rows)
        os.replace(temp_path, path)
    except BaseException:
        temp_path.unlink(missing_ok=True)
        raise
    return path


def _check_max_columns(value: int) -> int:
    """칸 수 상한이 `bool`이 아닌 1 이상 정수인지 확인한다."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError("max_columns는 1 이상의 정수여야 합니다.")
    return value


def _collect_keys(rows: Sequence[Mapping[str, Any]], max_columns: int) -> list[str]:
    """행들을 훑어 처음 나온 순서대로 키를 모으되, 상한을 넘는 순간 멈추고 오류를 낸다."""
    keys: list[str] = []
    seen: set[str] = set()
    for row in rows:
        for name in row:
            if name not in seen:
                seen.add(name)
                keys.append(name)
                if len(keys) > max_columns:
                    raise CsvTooWideError(f"CSV 칸 수가 상한({max_columns}개)을 넘었습니다.")
    return keys


def _write_rows(stream: IO[str], header: Sequence[str], rows: Sequence[Mapping[str, Any]]) -> None:
    """머리글과 행을 이미 열어 둔 UTF-8 BOM 스트림에 쓴다."""
    writer = csv.writer(stream)
    if header:
        writer.writerow([spreadsheet_safe_cell(_replace_lone_surrogates(name)) for name in header])
    for row in rows:
        writer.writerow([_cell_text(row.get(name)) for name in header])


def _cell_text(value: Any) -> str:
    """칸 값으로 바꾼다. `None`은 빈칸, 나머지는 수식 방지 규칙을 거친다."""
    if value is None:
        return ""
    return spreadsheet_safe_cell(_replace_lone_surrogates(str(value)))


def _replace_lone_surrogates(text: str) -> str:
    """짝 없는 서로게이트 글자를 U+FFFD로 바꾼다(한 글자로 합쳐진 짝은 그대로)."""
    return _LONE_SURROGATE.sub("\ufffd", text)
