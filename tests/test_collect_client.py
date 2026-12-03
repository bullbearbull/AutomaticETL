"""공통 수집 틀의 테스트 — 키 가리기, HTTPS 전송, 간격 제한, CSV 저장."""

from __future__ import annotations

import csv
import io
import urllib.error
import urllib.request
import xml.parsers.expat
from email.message import Message
from pathlib import Path

import pytest

from autoetl.collect import client as collect_client
from autoetl.collect.client import (
    ApiConnectionError,
    ApiError,
    ApiKey,
    ApiLimitExceeded,
    ApiResponseTooLargeError,
    DtdDeclarationError,
    MissingApiKeyError,
    RateLimiter,
    mask_secret_params,
    reject_dtd_declarations,
    resolve_api_key,
    urllib_transport,
    write_rows_csv,
)

TEST_KEY = "test-key-1234567890"
ENV_NAME = "AUTOETL_TEST_API_KEY"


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
    path = write_rows_csv([{"corp_name": "가나다전자"}], tmp_path / "rows.csv")
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")


def test_write_rows_csv_collects_keys_in_first_seen_order(tmp_path: Path) -> None:
    rows = [{"name": "가나다전자", "code": "00000001"}, {"extra": "값", "name": "라마바상사"}]
    path = write_rows_csv(rows, tmp_path / "rows.csv")
    with path.open(encoding="utf-8-sig", newline="") as stream:
        written = list(csv.reader(stream))
    assert written[0] == ["name", "code", "extra"]
    assert written[1] == ["가나다전자", "00000001", ""]
    assert written[2] == ["라마바상사", "", "값"]


def test_write_rows_csv_blanks_none_and_blocks_formulas(tmp_path: Path) -> None:
    row = {"a": None, "b": "=1+1", "c": "+SUM(A1)", "d": "@sum", "e": "-1,234", "f": "-"}
    path = write_rows_csv([row], tmp_path / "rows.csv")
    with path.open(encoding="utf-8-sig", newline="") as stream:
        written = list(csv.reader(stream))
    assert written[1] == ["", "'=1+1", "'+SUM(A1)", "'@sum", "-1,234", "-"]


def test_write_rows_csv_makes_parent_directories(tmp_path: Path) -> None:
    path = write_rows_csv([{"name": "가나다전자"}], tmp_path / "nested" / "rows.csv")
    assert path.is_file()


def test_api_error_message_carries_service_and_code() -> None:
    error = ApiError("opendart", "010", "등록되지 않은 키입니다.")
    assert str(error) == "opendart API 오류 [010] 등록되지 않은 키입니다."
    assert error.code == "010"


def test_api_limit_exceeded_is_an_api_error() -> None:
    error = ApiLimitExceeded("opendart", "020", "요청 제한을 초과하였습니다.")
    assert isinstance(error, ApiError)
    assert error.code == "020"
