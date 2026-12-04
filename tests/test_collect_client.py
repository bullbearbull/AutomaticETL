"""공통 수집 틀의 테스트 — 키 가리기, HTTPS 전송, 간격 제한, CSV 저장."""

from __future__ import annotations

import csv
import io
import urllib.error
import urllib.parse
import urllib.request
import xml.parsers.expat
from collections.abc import Mapping
from email.message import Message
from pathlib import Path
from typing import Any

import pytest

from autoetl.collect import client as collect_client
from autoetl.collect.client import (
    INVALID_RESPONSE,
    MAX_INT_DIGITS,
    ApiConnectionError,
    ApiError,
    ApiKey,
    ApiLimitExceeded,
    ApiResponseTooLargeError,
    CollectError,
    CsvTooWideError,
    DtdDeclarationError,
    MissingApiKeyError,
    RateLimiter,
    TooManyPagesError,
    ascii_int,
    check_page_echo,
    check_page_limit,
    decode_json,
    decode_json_object,
    mask_secret_in_error,
    mask_secret_params,
    pages_for,
    read_capped,
    read_int,
    reject_dtd_declarations,
    resolve_api_key,
    urllib_transport,
    write_rows_csv,
)
from autoetl.parser.exporters import spreadsheet_safe_cell

TEST_KEY = "test-key-1234567890"
ENV_NAME = "AUTOETL_TEST_API_KEY"
MASK = collect_client.MASK
#: 수집기가 만드는 결과 CSV 이름 — 여러 테스트가 같은 이름을 쓴다.
ROWS_CSV = "rows.csv"
#: `read_capped`의 상한을 살피는 본문들.
SHORT_BODY = b"abc"
EXACT_BODY = b"abcd"
LONG_BODY = b"abcdefghij"
#: 5,000자리 정수가 든 JSON — 파이썬 정수 자릿수 제한(기본 4,300자리)이 켜져 있어야 풀린다.
HUGE_INT_JSON_BODY = b'{"a": ' + b"1" * 5_000 + b"}"
#: `_Boom`이 글로 바뀌지 못할 때 내는 오류의 글.
BOOM_MESSAGE = "칸 값을 글로 바꾸지 못했습니다."
#: 쪽 상한·쪽 번호 대조를 살필 때 쓰는 지어낸 서비스 이름과 필드 이름.
LIMIT_SERVICE = "sample"
ECHO_FIELD = "pageNo"
#: 18자리(`MAX_INT_DIGITS`)와 그보다 한 자리 긴 숫자 글자.
MAX_DIGIT_TOKEN = "9" * MAX_INT_DIGITS
OVER_DIGIT_TOKEN = "9" * (MAX_INT_DIGITS + 1)
#: 테스트가 줄여 끼우는 쪽 상한.
SMALL_PAGE_LIMIT = 2


class _FakeResponse:
    """`OpenerDirector`가 돌려주는 응답 대역. 읽은 만큼 본문에서 덜어 낸다."""

    def __init__(self, body: bytes, status: int = 200, *, location: str | None = None) -> None:
        self._body = body
        self.status = status
        self.code = status
        self.msg = "OK"
        self.closed = False
        self._headers = Message()
        if location is not None:
            self._headers["Location"] = location

    def read(self, size: int = -1) -> bytes:
        if size < 0:
            data, self._body = self._body, b""
            return data
        data, self._body = self._body[:size], self._body[size:]
        return data

    def info(self) -> Message:
        return self._headers

    def geturl(self) -> str:
        return ""

    def close(self) -> None:
        self._body = b""
        self.closed = True

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        return None


class _FakeOpener:
    """`OpenerDirector.open` 대역 — 정해진 응답을 돌려주거나 오류를 낸다."""

    def __init__(
        self, *, response: _FakeResponse | None = None, error: Exception | None = None
    ) -> None:
        self._response = response
        self._error = error
        self.requests: list[str] = []
        self.request_objects: list[urllib.request.Request] = []

    def open(self, request: urllib.request.Request, timeout: float) -> _FakeResponse:
        self.requests.append(request.full_url)
        self.request_objects.append(request)
        if self._error is not None:
            raise self._error
        assert self._response is not None
        return self._response


class _FakeClock:
    """잠잔 시간만큼 흐르는 가짜 시계."""

    def __init__(self) -> None:
        self.now = 100.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def test_api_key_hides_its_value_from_repr_and_str() -> None:
    key = ApiKey(TEST_KEY)
    assert TEST_KEY not in repr(key)
    assert TEST_KEY not in str(key)
    assert key.masked() == "****7890"


def test_api_key_masks_short_values_entirely() -> None:
    assert ApiKey("short").masked() == "****"
    assert "short" not in str(ApiKey("short"))


def test_api_key_secret_returns_the_value() -> None:
    assert ApiKey(TEST_KEY).secret == TEST_KEY


def test_resolve_api_key_prefers_the_given_value(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_NAME, "from-env-123456")
    assert resolve_api_key(f"  {TEST_KEY}  ", ENV_NAME).secret == TEST_KEY


def test_resolve_api_key_reads_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_NAME, f"  {TEST_KEY}  ")
    assert resolve_api_key(None, ENV_NAME).secret == TEST_KEY


def test_resolve_api_key_rejects_a_missing_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(ENV_NAME, raising=False)
    with pytest.raises(MissingApiKeyError) as info:
        resolve_api_key(None, ENV_NAME)
    assert ENV_NAME in str(info.value)


def test_resolve_api_key_rejects_a_blank_value(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_NAME, "   ")
    with pytest.raises(MissingApiKeyError):
        resolve_api_key(None, ENV_NAME)


def test_resolve_api_key_falls_back_to_the_environment_for_a_blank_input(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(ENV_NAME, TEST_KEY)
    assert resolve_api_key("   ", ENV_NAME).secret == TEST_KEY


def test_mask_secret_params_hides_named_query_values() -> None:
    url = f"https://opendart.fss.or.kr/api/list.json?corp_code=00000001&crtfc_key={TEST_KEY}"
    masked = mask_secret_params(url, ["crtfc_key"])
    assert TEST_KEY not in masked
    assert "crtfc_key=****" in masked
    assert "corp_code=00000001" in masked


def test_mask_secret_params_leaves_urls_without_query_alone() -> None:
    url = "https://opendart.fss.or.kr/api/company.json"
    assert mask_secret_params(url, ["crtfc_key"]) == url


def test_urllib_transport_rejects_non_https_urls() -> None:
    with pytest.raises(ValueError) as info:
        urllib_transport("ftp://example.com/api/list.json")
    assert "https" in str(info.value)


def test_urllib_transport_keeps_the_key_out_of_the_scheme_error() -> None:
    with pytest.raises(ValueError) as info:
        urllib_transport(f"ftp://example.com/api/list.json?crtfc_key={TEST_KEY}")
    assert TEST_KEY not in str(info.value)


def test_urllib_transport_returns_body_and_status(monkeypatch: pytest.MonkeyPatch) -> None:
    opener = _FakeOpener(response=_FakeResponse(b'{"status":"000"}'))
    monkeypatch.setattr(collect_client, "_OPENER", opener)
    status, body = urllib_transport("https://example.com/api/company.json", 5.0)
    assert status == 200
    assert body == b'{"status":"000"}'


def test_urllib_transport_sends_extra_headers(monkeypatch: pytest.MonkeyPatch) -> None:
    opener = _FakeOpener(response=_FakeResponse(b"{}"))
    monkeypatch.setattr(collect_client, "_OPENER", opener)
    urllib_transport("https://example.com/api/list.json", 5.0, headers={"AUTH_KEY": TEST_KEY})
    request = opener.request_objects[0]
    assert request.get_header("Auth_key") == TEST_KEY
    assert request.get_header("User-agent") == "autoetl-collect/0.1"


def test_urllib_transport_sends_only_the_user_agent_without_extra_headers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opener = _FakeOpener(response=_FakeResponse(b"{}"))
    monkeypatch.setattr(collect_client, "_OPENER", opener)
    urllib_transport("https://example.com/api/list.json", 5.0)
    assert opener.request_objects[0].header_items() == [("User-agent", "autoetl-collect/0.1")]


def test_urllib_transport_does_not_follow_a_302(monkeypatch: pytest.MonkeyPatch) -> None:
    requested: list[str] = []

    def fake_https_open(handler: object, request: urllib.request.Request) -> _FakeResponse:
        requested.append(request.full_url)
        return _FakeResponse(b"moved body", 302, location="https://example.com/moved")

    monkeypatch.setattr(urllib.request.HTTPSHandler, "https_open", fake_https_open)
    status, body = urllib_transport("https://example.com/api/list.json", 5.0)
    assert status == 302
    assert body == b"moved body"
    assert requested == ["https://example.com/api/list.json"]


def test_reject_dtd_declarations_accepts_plain_xml() -> None:
    reject_dtd_declarations(b"<result><status>000</status></result>")


def test_reject_dtd_declarations_stops_at_the_declaration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    visited: list[str] = []
    create = xml.parsers.expat.ParserCreate

    def counting_create(encoding: str | None = None) -> xml.parsers.expat.XMLParserType:
        parser = create(encoding)

        def record(name: str, _attributes: dict[str, str]) -> None:
            visited.append(name)

        parser.StartElementHandler = record
        return parser

    monkeypatch.setattr(xml.parsers.expat, "ParserCreate", counting_create)
    with pytest.raises(DtdDeclarationError):
        reject_dtd_declarations(b"<!DOCTYPE result><result><item/></result>")
    assert visited == []


@pytest.mark.parametrize("encoding", ["utf-8", "utf-16"])
def test_reject_dtd_declarations_rejects_a_doctype(encoding: str) -> None:
    xml = "<?xml version='1.0'?><!DOCTYPE result [<!ENTITY x 'y'>]><result/>"
    data = xml.encode(encoding)
    with pytest.raises(DtdDeclarationError):
        reject_dtd_declarations(data)


def test_urllib_transport_rejects_an_oversized_body(monkeypatch: pytest.MonkeyPatch) -> None:
    opener = _FakeOpener(response=_FakeResponse(b"x" * 100))
    monkeypatch.setattr(collect_client, "_OPENER", opener)
    with pytest.raises(ApiResponseTooLargeError):
        urllib_transport("https://example.com/api/corpCode.xml", 5.0, max_bytes=10)


def test_urllib_transport_returns_http_error_status(monkeypatch: pytest.MonkeyPatch) -> None:
    error = urllib.error.HTTPError(
        "https://example.com/api/company.json",
        500,
        "server error",
        Message(),
        io.BytesIO(b'{"status":"900"}'),
    )
    monkeypatch.setattr(collect_client, "_OPENER", _FakeOpener(error=error))
    status, body = urllib_transport("https://example.com/api/company.json", 5.0)
    assert status == 500
    assert body == b'{"status":"900"}'


def test_urllib_transport_masks_the_key_in_connection_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opener = _FakeOpener(error=urllib.error.URLError("connection refused"))
    monkeypatch.setattr(collect_client, "_OPENER", opener)
    url = f"https://opendart.fss.or.kr/api/list.json?crtfc_key={TEST_KEY}"
    with pytest.raises(ApiConnectionError) as info:
        urllib_transport(url, 5.0)
    assert TEST_KEY not in str(info.value)
    assert "crtfc_key=****" in str(info.value)


def test_rate_limiter_waits_between_calls() -> None:
    fake = _FakeClock()
    limiter = RateLimiter(1.0, clock=fake.clock, sleep=fake.sleep)
    limiter.wait()
    limiter.wait()
    assert fake.sleeps == [1.0]


def test_rate_limiter_does_not_wait_after_enough_time() -> None:
    fake = _FakeClock()
    limiter = RateLimiter(1.0, clock=fake.clock, sleep=fake.sleep)
    limiter.wait()
    fake.now += 5.0
    limiter.wait()
    assert fake.sleeps == []


def test_rate_limiter_with_zero_interval_never_sleeps() -> None:
    fake = _FakeClock()
    limiter = RateLimiter(0.0, clock=fake.clock, sleep=fake.sleep)
    limiter.wait()
    limiter.wait()
    assert fake.sleeps == []


def test_write_rows_csv_starts_with_a_utf8_bom(tmp_path: Path) -> None:
    path = write_rows_csv([{"corp_name": "가나다전자"}], tmp_path / ROWS_CSV)
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")


def test_write_rows_csv_collects_keys_in_first_seen_order(tmp_path: Path) -> None:
    rows = [{"name": "가나다전자", "code": "00000001"}, {"extra": "값", "name": "라마바상사"}]
    path = write_rows_csv(rows, tmp_path / ROWS_CSV)
    with path.open(encoding="utf-8-sig", newline="") as stream:
        written = list(csv.reader(stream))
    assert written[0] == ["name", "code", "extra"]
    assert written[1] == ["가나다전자", "00000001", ""]
    assert written[2] == ["라마바상사", "", "값"]


def test_write_rows_csv_blanks_none_and_blocks_formulas(tmp_path: Path) -> None:
    row = {"a": None, "b": "=1+1", "c": "+SUM(A1)", "d": "@sum", "e": "-1,234", "f": "-"}
    path = write_rows_csv([row], tmp_path / ROWS_CSV)
    with path.open(encoding="utf-8-sig", newline="") as stream:
        written = list(csv.reader(stream))
    assert written[1] == ["", "'=1+1", "'+SUM(A1)", "'@sum", "-1,234", "-"]


def test_write_rows_csv_makes_parent_directories(tmp_path: Path) -> None:
    path = write_rows_csv([{"name": "가나다전자"}], tmp_path / "nested" / ROWS_CSV)
    assert path.is_file()


def test_api_error_message_carries_service_and_code() -> None:
    error = ApiError("opendart", "010", "등록되지 않은 키입니다.")
    assert str(error) == "opendart API 오류 [010] 등록되지 않은 키입니다."
    assert error.code == "010"


def test_api_limit_exceeded_is_an_api_error() -> None:
    error = ApiLimitExceeded("opendart", "020", "요청 제한을 초과하였습니다.")
    assert isinstance(error, ApiError)
    assert error.code == "020"


class _Boom:
    """`str()`을 부르면 실패하는 값 — 쓰다 실패하는 상황을 만든다."""

    def __str__(self) -> str:
        raise RuntimeError(BOOM_MESSAGE)


class _RecordingStream:
    """읽힌 크기를 기록하는 스트림 — 상한을 채운 뒤 더 읽지 않는지 본다."""

    def __init__(self, body: bytes) -> None:
        self._body = body
        self.reads: list[int] = []

    @property
    def remaining(self) -> int:
        """아직 읽지 않은 바이트 수."""
        return len(self._body)

    def read(self, size: int = -1) -> bytes:
        """최대 `size`바이트를 읽고, 읽으려 한 크기를 기록한다."""
        self.reads.append(size)
        if size < 0:
            size = len(self._body)
        data, self._body = self._body[:size], self._body[size:]
        return data


class _GreedyStream:
    """요청한 크기보다 늘 5바이트 더 돌려주는 스트림 — 마지막 자르기를 본다."""

    def read(self, size: int = -1) -> bytes:
        """요청한 크기를 넘긴 바이트를 돌려준다."""
        if size < 0:
            return b"x" * 10
        return b"x" * (size + 5)


def _written_rows(path: Path) -> list[list[str]]:
    """저장한 CSV를 행별 칸 목록으로 읽는다."""
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.reader(stream))


def test_write_rows_csv_leaves_no_temp_file_and_keeps_the_content(tmp_path: Path) -> None:
    path = write_rows_csv([{"a": "=1+1", "b": "값"}], tmp_path / ROWS_CSV)
    assert [entry.name for entry in tmp_path.iterdir()] == [ROWS_CSV]
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")
    assert _written_rows(path) == [["a", "b"], ["'=1+1", "값"]]


def test_write_rows_csv_keeps_the_old_file_when_a_later_row_fails(tmp_path: Path) -> None:
    path = write_rows_csv([{"a": "처음"}], tmp_path / ROWS_CSV)
    before = path.read_bytes()
    rows: list[Mapping[str, Any]] = [{"a": "둘째"}, {"a": _Boom()}]
    with pytest.raises(RuntimeError, match=BOOM_MESSAGE) as info:
        write_rows_csv(rows, path)
    assert str(info.value) == BOOM_MESSAGE
    assert path.read_bytes() == before
    assert [entry.name for entry in tmp_path.iterdir()] == [ROWS_CSV]


def test_write_rows_csv_leaves_no_file_when_the_first_row_fails(tmp_path: Path) -> None:
    rows: list[Mapping[str, Any]] = [{"a": _Boom()}]
    with pytest.raises(RuntimeError):
        write_rows_csv(rows, tmp_path / ROWS_CSV)
    assert list(tmp_path.iterdir()) == []


def test_write_rows_csv_accepts_a_row_as_wide_as_the_limit(tmp_path: Path) -> None:
    path = write_rows_csv([{"a": 1, "b": 2, "c": 3}], tmp_path / ROWS_CSV, max_columns=3)
    assert _written_rows(path) == [["a", "b", "c"], ["1", "2", "3"]]


def test_write_rows_csv_rejects_a_row_wider_than_the_limit(tmp_path: Path) -> None:
    row = {"a": 1, "b": 2, "c": 3, "d": 4}
    with pytest.raises(CsvTooWideError) as info:
        write_rows_csv([row], tmp_path / "out" / ROWS_CSV, max_columns=3)
    assert str(info.value) == "CSV 칸 수가 상한(3개)을 넘었습니다."
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("limit", [0, -1, True, 1.5])
def test_write_rows_csv_rejects_a_bad_column_limit(tmp_path: Path, limit: object) -> None:
    with pytest.raises(ValueError):
        write_rows_csv([{"a": 1}], tmp_path / ROWS_CSV, max_columns=limit)  # type: ignore[arg-type]


@pytest.mark.parametrize("value", ["\ud800", "\udc00", "\udfff"])
def test_write_rows_csv_replaces_a_lone_surrogate_in_a_cell(tmp_path: Path, value: str) -> None:
    path = write_rows_csv([{"a": value}], tmp_path / ROWS_CSV)
    assert _written_rows(path)[1] == ["\ufffd"]


def test_write_rows_csv_replaces_a_lone_surrogate_in_a_header(tmp_path: Path) -> None:
    path = write_rows_csv([{"\ud800": "값"}], tmp_path / ROWS_CSV)
    assert _written_rows(path)[0] == ["\ufffd"]


def test_write_rows_csv_keeps_a_paired_emoji(tmp_path: Path) -> None:
    path = write_rows_csv([{"a": "😀"}], tmp_path / ROWS_CSV)
    assert _written_rows(path)[1] == ["😀"]


def test_write_rows_csv_guards_formulas_after_replacing_a_surrogate(tmp_path: Path) -> None:
    path = write_rows_csv([{"a": "=\ud800"}], tmp_path / ROWS_CSV)
    assert _written_rows(path)[1] == [spreadsheet_safe_cell("=\ufffd")]


def test_read_capped_stops_at_the_limit() -> None:
    stream = _RecordingStream(LONG_BODY)
    assert read_capped(stream, 4) == EXACT_BODY


def test_read_capped_does_not_read_again_after_filling_the_limit() -> None:
    stream = _RecordingStream(LONG_BODY)
    read_capped(stream, 4)
    assert stream.reads == [4]


def test_read_capped_leaves_the_rest_of_the_body_unread() -> None:
    stream = _RecordingStream(LONG_BODY)
    read_capped(stream, 4)
    assert stream.remaining == 6


def test_read_capped_returns_a_shorter_body_whole() -> None:
    assert read_capped(_RecordingStream(SHORT_BODY), 10) == SHORT_BODY


def test_read_capped_reads_a_body_exactly_at_the_limit() -> None:
    assert read_capped(_RecordingStream(EXACT_BODY), 4) == EXACT_BODY


def test_read_capped_trims_a_stream_that_returns_more_than_asked() -> None:
    assert read_capped(_GreedyStream(), 4) == b"xxxx"


def test_read_capped_reads_nothing_for_a_zero_limit() -> None:
    stream = _RecordingStream(SHORT_BODY)
    assert read_capped(stream, 0) == b""


def test_read_capped_does_not_touch_the_stream_for_a_zero_limit() -> None:
    stream = _RecordingStream(SHORT_BODY)
    read_capped(stream, 0)
    assert stream.reads == []


@pytest.mark.parametrize("limit", [True, -1, 1.5])
def test_read_capped_rejects_a_bad_limit(limit: object) -> None:
    stream = _RecordingStream(SHORT_BODY)
    with pytest.raises(ValueError):
        read_capped(stream, limit)  # type: ignore[arg-type]


def test_urllib_transport_caps_a_large_error_body(monkeypatch: pytest.MonkeyPatch) -> None:
    url = "https://example.com/api/list.json"
    body = b"x" * (collect_client.MAX_ERROR_BODY_BYTES + 10)
    error = urllib.error.HTTPError(url, 429, "too many requests", Message(), io.BytesIO(body))
    monkeypatch.setattr(collect_client, "_OPENER", _FakeOpener(error=error))
    status, received = urllib_transport(url, 5.0)
    assert status == 429
    assert len(received) == collect_client.MAX_ERROR_BODY_BYTES


def test_urllib_transport_caps_an_error_body_to_the_smaller_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    url = "https://example.com/api/list.json"
    error = urllib.error.HTTPError(url, 429, "too many requests", Message(), io.BytesIO(b"abcdef"))
    monkeypatch.setattr(collect_client, "_OPENER", _FakeOpener(error=error))
    status, received = urllib_transport(url, 5.0, max_bytes=4)
    assert status == 429
    assert received == EXACT_BODY


@pytest.mark.parametrize(
    "body",
    [
        b"[" * 100_000,
        b'{"a":' * 100_000,
        b"\xff\xfe\x00",
        b"not json",
    ],
)
def test_decode_json_returns_none_for_an_unreadable_body(body: bytes) -> None:
    assert decode_json(body) is None


@pytest.mark.usefixtures("int_digit_limit")
def test_decode_json_returns_none_for_a_number_over_the_digit_limit() -> None:
    assert decode_json(HUGE_INT_JSON_BODY) is None


def test_decode_json_reads_an_object() -> None:
    assert decode_json(b'{"a": 1}') == {"a": 1}


def test_decode_json_reads_an_array() -> None:
    assert decode_json(b"[1, 2]") == [1, 2]


def test_decode_json_reads_a_number() -> None:
    assert decode_json(b"3") == 3


def test_decode_json_object_returns_a_string_keyed_dict() -> None:
    assert decode_json_object(b'{"a": 1}') == {"a": 1}


def test_decode_json_object_returns_none_for_an_array() -> None:
    assert decode_json_object(b"[1, 2]") is None


def test_mask_covers_the_raw_and_quoted_forms_of_a_secret() -> None:
    secret = "ab+cd/ef gh"
    forms = (
        secret,
        urllib.parse.quote(secret, safe=""),
        urllib.parse.quote_plus(secret),
    )
    text = " / ".join(forms)
    masked = mask_secret_in_error(ApiConnectionError(text), secret)
    assert str(masked) == f"{MASK} / {MASK} / {MASK}"


def test_mask_secret_in_error_hides_the_code_of_an_api_error() -> None:
    secret = "ab+cd/ef gh"
    error = ApiLimitExceeded("ecos", secret, f"키 {secret} 가 만료되었습니다.")
    masked = mask_secret_in_error(error, secret)
    assert isinstance(masked, ApiLimitExceeded)
    assert masked.code == MASK


def test_mask_secret_in_error_keeps_the_type_service_and_status() -> None:
    error = ApiLimitExceeded("ecos", "ERROR-602", "한도 초과", status=429)
    masked = mask_secret_in_error(error, "secret-key")
    assert type(masked) is ApiLimitExceeded
    assert isinstance(masked, ApiError)
    assert masked.service == "ecos"
    assert masked.status == 429


def test_mask_secret_in_error_replaces_the_longer_encoded_form_first() -> None:
    secret = "%25"
    encoded = urllib.parse.quote(secret, safe="")
    message = f"키 {encoded} 가 만료되었습니다."
    masked = mask_secret_in_error(ApiConnectionError(message), secret)
    assert str(masked) == "키 **** 가 만료되었습니다."


def test_mask_secret_in_error_masks_a_plain_collect_error() -> None:
    masked = mask_secret_in_error(MissingApiKeyError("키 abc 가 없습니다."), "abc")
    assert str(masked) == "키 **** 가 없습니다."


def test_mask_secret_in_error_returns_the_same_error_for_an_empty_secret() -> None:
    error = ApiError("ecos", "ERROR-100", "필수 값이 누락되었습니다.")
    assert mask_secret_in_error(error, "") is error


def test_ascii_int_reads_eighteen_digits() -> None:
    assert ascii_int(MAX_DIGIT_TOKEN) == int(MAX_DIGIT_TOKEN)


def test_ascii_int_rejects_nineteen_digits() -> None:
    assert ascii_int(OVER_DIGIT_TOKEN) is None


@pytest.mark.parametrize("token", ["", "-1", "+1", " 1", "\uff11", "\u00b2"])
def test_ascii_int_rejects_a_token_that_is_not_plain_digits(token: str) -> None:
    assert ascii_int(token) is None


@pytest.mark.parametrize("value", [True, False])
def test_read_int_ignores_a_boolean(value: bool) -> None:
    assert read_int(value) is None


def test_read_int_keeps_an_integer() -> None:
    assert read_int(5) == 5


def test_read_int_keeps_a_negative_integer() -> None:
    assert read_int(-3) == -3


def test_read_int_trims_a_string() -> None:
    assert read_int(" 12 ") == 12


def test_read_int_rejects_nineteen_digits() -> None:
    assert read_int(OVER_DIGIT_TOKEN) is None


@pytest.mark.parametrize("value", [1.5, None, []])
def test_read_int_ignores_another_type(value: object) -> None:
    assert read_int(value) is None


def test_pages_for_no_rows_is_no_page() -> None:
    assert pages_for(0, 10) == 0


def test_pages_for_negative_rows_is_no_page() -> None:
    assert pages_for(-15, 10) == 0


def test_pages_for_a_full_page_is_one_page() -> None:
    assert pages_for(10, 10) == 1


def test_pages_for_one_extra_row_needs_a_second_page() -> None:
    assert pages_for(11, 10) == 2


@pytest.mark.parametrize("page_size", [0, True, 1.5])
def test_pages_for_rejects_a_bad_page_size(page_size: object) -> None:
    with pytest.raises(ValueError):
        pages_for(10, page_size)  # type: ignore[arg-type]


def test_check_page_limit_allows_the_last_page_under_the_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(collect_client, "MAX_PAGES", SMALL_PAGE_LIMIT)
    check_page_limit(LIMIT_SERVICE, SMALL_PAGE_LIMIT)


def test_check_page_limit_rejects_the_next_page_past_the_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(collect_client, "MAX_PAGES", SMALL_PAGE_LIMIT)
    with pytest.raises(TooManyPagesError) as info:
        check_page_limit(LIMIT_SERVICE, SMALL_PAGE_LIMIT + 1)
    assert "상한(2쪽)" in str(info.value)


def test_check_page_limit_rejects_a_last_page_past_the_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(collect_client, "MAX_PAGES", SMALL_PAGE_LIMIT)
    with pytest.raises(TooManyPagesError):
        check_page_limit(LIMIT_SERVICE, SMALL_PAGE_LIMIT, SMALL_PAGE_LIMIT + 1)


def test_check_page_limit_accepts_an_unknown_last_page(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(collect_client, "MAX_PAGES", SMALL_PAGE_LIMIT)
    check_page_limit(LIMIT_SERVICE, SMALL_PAGE_LIMIT, None)


def test_check_page_echo_accepts_the_requested_page() -> None:
    check_page_echo(LIMIT_SERVICE, ECHO_FIELD, SMALL_PAGE_LIMIT, SMALL_PAGE_LIMIT, has_rows=True)


def test_check_page_echo_rejects_another_page_that_has_rows() -> None:
    with pytest.raises(ApiError) as info:
        check_page_echo(LIMIT_SERVICE, ECHO_FIELD, SMALL_PAGE_LIMIT, 1, has_rows=True)
    assert info.value.code == INVALID_RESPONSE
    assert "요청한 값(2)" in str(info.value)


def test_check_page_echo_ignores_another_page_without_rows() -> None:
    check_page_echo(LIMIT_SERVICE, ECHO_FIELD, SMALL_PAGE_LIMIT, 1, has_rows=False)


def test_check_page_echo_ignores_a_missing_echo() -> None:
    check_page_echo(LIMIT_SERVICE, ECHO_FIELD, SMALL_PAGE_LIMIT, None, has_rows=True)


def test_too_many_pages_is_a_collect_error() -> None:
    error = TooManyPagesError("sample: 넘음")
    assert isinstance(error, CollectError)


def test_too_many_pages_is_not_an_api_error() -> None:
    assert not isinstance(TooManyPagesError("sample: 넘음"), ApiError)
