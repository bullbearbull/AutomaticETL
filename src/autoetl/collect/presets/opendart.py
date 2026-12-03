"""OpenDART 프리셋 — 고유번호·기업개황·공시검색·전체 재무제표 수집."""

from __future__ import annotations

import io
import json
import urllib.parse
import xml.etree.ElementTree as ElementTree
import zipfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from autoetl.collect.client import (
    ApiError,
    ApiLimitExceeded,
    DtdDeclarationError,
    RateLimiter,
    Transport,
    read_limited,
    reject_dtd_declarations,
    resolve_api_key,
    urllib_transport,
    write_rows_csv,
)

SERVICE = "opendart"
BASE_URL = "https://opendart.fss.or.kr/api"
KEY_ENV_VAR = "AUTOETL_OPENDART_API_KEY"
KEY_PARAM = "crtfc_key"

HTTP_OK = 200
STATUS_OK = "000"
STATUS_NO_DATA = "013"
STATUS_LIMIT_EXCEEDED = "020"

#: 공시검색 한 페이지 최대 건수(문서: `page_count` 1~100).
MAX_PAGE_COUNT = 100
#: 고유번호 ZIP을 풀어 받아들이는 XML 크기 상한.
MAX_CORP_CODE_XML_BYTES = 100 * 1024 * 1024
DEFAULT_REPORT_CODE = "11011"

#: 정기보고서 코드(문서: `fnlttSinglAcntAll.json`의 `reprt_code`).
REPORT_CODES: dict[str, str] = {
    "11013": "1분기보고서",
    "11012": "반기보고서",
    "11014": "3분기보고서",
    "11011": "사업보고서",
}
#: `fs_div` 값(문서: OFS 개별, CFS 연결).
FS_DIVISIONS = ("CFS", "OFS")
#: 개발 가이드(공시정보·재무정보 상세)의 공통 상태 코드 표.
STATUS_CODES: dict[str, str] = {
    "000": "정상",
    "010": "등록되지 않은 키입니다.",
    "011": "사용할 수 없는 키입니다.",
    "012": "접근할 수 없는 IP입니다.",
    "013": "조회된 데이타가 없습니다.",
    "014": "파일이 존재하지 않습니다.",
    "020": "요청 제한을 초과하였습니다.",
    "021": "조회 가능한 회사 개수가 초과하였습니다.(최대 100건)",
    "100": "필드의 부적절한 값입니다.",
    "101": "부적절한 접근입니다.",
    "800": "시스템 점검으로 인한 서비스가 중지 중입니다.",
    "900": "정의되지 않은 오류가 발생하였습니다.",
    "901": "사용자 계정의 개인정보 보유기간이 만료되어 사용할 수 없는 키입니다.",
}

_STATUS_KEYS = frozenset({"status", "message"})
_CORP_CODE_FIELDS = ("corp_code", "corp_name", "corp_eng_name", "stock_code", "modify_date")


class OpenDartClient:
    """OpenDART 공개 API를 표준 라이브러리만으로 호출한다.

    키는 직접 준 값을 먼저 쓰고, 없으면 `AUTOETL_OPENDART_API_KEY` 환경 변수를 읽는다.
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
        return f"OpenDartClient(api_key={self._api_key.masked()})"

    def corp_codes(self, *, max_bytes: int = MAX_CORP_CODE_XML_BYTES) -> list[dict[str, str]]:
        """고유번호·회사명·종목코드·변경일자 목록을 모두 읽는다.

        응답은 ZIP(binary)이고 그 안 XML의 `<list>`마다 문서화된 다섯 필드를 꺼낸다.
        ZIP이 아닌 응답은 JSON 오류로 보고 상태 코드에 따라 오류를 내며, `013`은
        빈 목록으로 본다.
        """
        status, body = self._get("corpCode.xml", {})
        if status == HTTP_OK and _looks_like_zip(body):
            return _parse_corp_codes(_zip_xml(body, max_bytes=max_bytes))
        payload = _decode_error_payload(body)
        if payload is not None and _text(payload.get("status")) == STATUS_NO_DATA:
            return []
        raise _error_from_body(body, status)

    def company(self, corp_code: str) -> dict[str, Any]:
        """기업 개황 한 건을 읽는다. 데이터가 없으면(013) 빈 사전."""
        payload = self._call("company.json", {"corp_code": _text(corp_code)})
        if _text(payload.get("status")) == STATUS_NO_DATA:
            return {}
        return {key: value for key, value in payload.items() if key not in _STATUS_KEYS}

    def disclosures(
        self,
        *,
        corp_code: str | None = None,
        bgn_de: str | None = None,
        end_de: str | None = None,
        pblntf_ty: str | None = None,
        page_count: int = MAX_PAGE_COUNT,
        max_pages: int | None = None,
    ) -> list[dict[str, Any]]:
        """공시 목록을 `total_page`까지 `page_no`를 넘기며 모두 모은다.

        `max_pages`를 주면 그 수만큼만 받는다(문서의 `page_count` 상한 100을 넘는
        값은 `ValueError`).
        """
        if not 1 <= page_count <= MAX_PAGE_COUNT:
            raise ValueError(f"page_count는 1~{MAX_PAGE_COUNT} 사이여야 합니다.")
        if max_pages is not None and max_pages < 1:
            raise ValueError("max_pages는 1 이상이어야 합니다.")
        base = _optional_params(
            corp_code=corp_code, bgn_de=bgn_de, end_de=end_de, pblntf_ty=pblntf_ty
        )
        rows: list[dict[str, Any]] = []
        page_no = 1
        while True:
            params = {**base, "page_no": str(page_no), "page_count": str(page_count)}
            payload = self._call("list.json", params)
            if _text(payload.get("status")) == STATUS_NO_DATA:
                break
            rows.extend(_rows(payload))
            if max_pages is not None and page_no >= max_pages:
                break
            total_page = _int_field(payload, "total_page")
            if total_page is None or page_no >= total_page:
                break
            page_no += 1
        return rows

    def financial_statements(
        self,
        corp_code: str,
        bsns_year: str,
        reprt_code: str,
        fs_div: str = "CFS",
    ) -> list[dict[str, Any]]:
        """단일회사 전체 재무제표를 계정과목별 행으로 읽는다."""
        if reprt_code not in REPORT_CODES:
            raise ValueError(f"보고서 코드는 {', '.join(REPORT_CODES)} 중 하나여야 합니다.")
        if fs_div not in FS_DIVISIONS:
            raise ValueError(f"fs_div는 {', '.join(FS_DIVISIONS)} 중 하나여야 합니다.")
        params = {
            "corp_code": _text(corp_code),
            "bsns_year": _text(bsns_year),
            "reprt_code": reprt_code,
            "fs_div": fs_div,
        }
        return _rows(self._call("fnlttSinglAcntAll.json", params))

    def _get(self, endpoint: str, params: Mapping[str, str]) -> tuple[int, bytes]:
        """키를 붙인 주소로 GET을 보낸다(호출 사이 최소 간격 적용)."""
        query = dict(params)
        query[KEY_PARAM] = self._api_key.secret
        url = f"{BASE_URL}/{endpoint}?{urllib.parse.urlencode(query)}"
        self._limiter.wait()
        return self._transport(url, self._timeout)

    def _call(self, endpoint: str, params: Mapping[str, str]) -> dict[str, Any]:
        """공통 상태 코드를 검사하며 JSON 응답 하나를 받아 온다.

        `status`가 없거나 문자열이 아니거나 비어 있으면 성공으로 보지 않고
        `invalid-response` 오류를 낸다.
        """
        status, body = self._get(endpoint, params)
        payload = _decode_json_object(body)
        if status != HTTP_OK:
            if payload is None:
                raise ApiError(SERVICE, str(status), "응답을 해석하지 못했습니다.", status=status)
            raise _status_error(payload, status)
        if payload is None:
            raise ApiError(
                SERVICE, "invalid-response", "응답이 JSON 객체가 아닙니다.", status=status
            )
        code = _text(payload.get("status"))
        if not code:
            raise ApiError(
                SERVICE, "invalid-response", "응답에 상태 코드가 없습니다.", status=status
            )
        if code not in (STATUS_OK, STATUS_NO_DATA):
            raise _status_error(payload, status)
        return payload


def collect_opendart(
    out_dir: Path,
    *,
    corp_code: str,
    bgn_de: str,
    end_de: str,
    bsns_year: str | None = None,
    reprt_code: str = DEFAULT_REPORT_CODE,
    api_key: str | None = None,
    transport: Transport | None = None,
    limiter: RateLimiter | None = None,
) -> list[Path]:
    """기업 개황·공시 목록·(연도를 주면) 전체 재무제표를 `out_dir`에 CSV로 저장한다.

    만든 파일 경로를 저장 순서대로 돌려준다. 저장 파일은 `company.csv`,
    `disclosures.csv`, 그리고 `bsns_year`가 있을 때만 `financial_statements.csv`다.
    """
    client = OpenDartClient(api_key, transport=transport, limiter=limiter)
    directory = Path(out_dir)
    directory.mkdir(parents=True, exist_ok=True)
    paths = [
        write_rows_csv([client.company(corp_code)], directory / "company.csv"),
        write_rows_csv(
            client.disclosures(corp_code=corp_code, bgn_de=bgn_de, end_de=end_de),
            directory / "disclosures.csv",
        ),
    ]
    if bsns_year and bsns_year.strip():
        paths.append(
            write_rows_csv(
                client.financial_statements(corp_code, bsns_year.strip(), reprt_code),
                directory / "financial_statements.csv",
            )
        )
    return paths


def _text(value: Any) -> str:
    """JSON 값을 다듬은 문자열로 바꾼다. 문자열이 아니면 빈 문자열."""
    if isinstance(value, str):
        return value.strip()
    return ""


def _int_field(payload: Mapping[str, Any], name: str) -> int | None:
    """JSON 값에서 정수를 꺼낸다. 정수나 ASCII 숫자 문자열이 아니면 `None`."""
    value = payload.get(name)
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        token = value.strip()
        if token.isascii() and token.isdigit():
            return int(token)
    return None


def _optional_params(**values: str | None) -> dict[str, str]:
    """값을 다듬어 남은 것만 요청 인자 사전으로 만든다(빈 값·공백뿐인 값은 뺀다)."""
    params: dict[str, str] = {}
    for name, value in values.items():
        if value is None:
            continue
        cleaned = value.strip()
        if cleaned:
            params[name] = cleaned
    return params


def _decode_json_object(body: bytes) -> dict[str, Any] | None:
    """본문이 JSON 객체면 사전으로 돌려주고, 아니면 `None`."""
    try:
        parsed: object = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(parsed, dict):
        return None
    return {str(key): value for key, value in parsed.items()}


def _decode_error_payload(body: bytes) -> dict[str, Any] | None:
    """오류 응답 본문을 JSON으로 먼저, 안 되면 XML로 읽어 상태·메시지를 꺼낸다."""
    payload = _decode_json_object(body)
    if payload is not None:
        return payload
    return _decode_xml_status(body)


def _decode_xml_status(body: bytes) -> dict[str, Any] | None:
    """XML 오류 응답(`<result><status>…</status>`)에서 상태·메시지를 꺼낸다."""
    try:
        reject_dtd_declarations(body)
    except DtdDeclarationError:
        return None
    try:
        root = ElementTree.fromstring(body)
    except ElementTree.ParseError:
        return None
    status = (root.findtext("status") or "").strip()
    if not status:
        return None
    return {"status": status, "message": (root.findtext("message") or "").strip()}


def _status_error(payload: Mapping[str, Any], http_status: int) -> ApiError:
    """응답의 상태 코드·메시지로 오류를 만든다. 020은 `ApiLimitExceeded`."""
    code = _text(payload.get("status")) or str(http_status)
    message = _text(payload.get("message")) or STATUS_CODES.get(code, "")
    if code == STATUS_LIMIT_EXCEEDED:
        return ApiLimitExceeded(SERVICE, code, message, status=http_status)
    return ApiError(SERVICE, code, message, status=http_status)


def _error_from_body(body: bytes, http_status: int) -> ApiError:
    """오류 응답 본문에서 상태 코드·메시지를 읽어 오류로 만든다."""
    payload = _decode_error_payload(body)
    if payload is None:
        return ApiError(
            SERVICE, str(http_status), "응답을 해석하지 못했습니다.", status=http_status
        )
    return _status_error(payload, http_status)


def _rows(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    """응답의 `list`를 행 목록으로 꺼낸다. 데이터 없음(013)은 빈 목록."""
    if _text(payload.get("status")) == STATUS_NO_DATA:
        return []
    raw = payload.get("list")
    if not isinstance(raw, list):
        return []
    return [
        {str(key): value for key, value in item.items()} for item in raw if isinstance(item, dict)
    ]


def _looks_like_zip(body: bytes) -> bool:
    """ZIP 파일 시그니처(`PK`)로 시작하는지 본다."""
    return body.startswith(b"PK")


def _zip_xml(data: bytes, *, max_bytes: int) -> bytes:
    """ZIP 안의 XML 하나를 꺼낸다. ZIP이 깨졌으면 `ApiError`."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return _first_xml(archive, max_bytes)
    except zipfile.BadZipFile:
        raise ApiError(SERVICE, "invalid-zip", "고유번호 ZIP을 열 수 없습니다.") from None


def _first_xml(archive: zipfile.ZipFile, max_bytes: int) -> bytes:
    """ZIP의 첫 XML 항목을 크기 상한 안에서 읽는다."""
    for info in archive.infolist():
        if info.is_dir() or not info.filename.lower().endswith(".xml"):
            continue
        with archive.open(info) as handle:
            return read_limited(handle, max_bytes)
    raise ApiError(SERVICE, "invalid-zip", "고유번호 ZIP 안에 XML 파일이 없습니다.")


def _parse_corp_codes(xml_bytes: bytes) -> list[dict[str, str]]:
    """고유번호 XML의 `<list>`마다 문서화된 다섯 필드를 꺼낸다.

    DTD·엔티티 선언이 있는 XML은 인코딩과 상관없이 `invalid-xml` 오류로 거부한다.
    """
    try:
        reject_dtd_declarations(xml_bytes)
    except DtdDeclarationError:
        raise ApiError(
            SERVICE, "invalid-xml", "DTD·엔티티 선언이 있는 XML은 받지 않습니다."
        ) from None
    try:
        root = ElementTree.fromstring(xml_bytes)
    except ElementTree.ParseError:
        raise ApiError(SERVICE, "invalid-xml", "고유번호 XML을 해석하지 못했습니다.") from None
    return [
        {field: (node.findtext(field) or "").strip() for field in _CORP_CODE_FIELDS}
        for node in root.iter("list")
    ]
