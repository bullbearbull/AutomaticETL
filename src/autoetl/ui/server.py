"""무의존성 표준 라이브러리(`http.server`) 기반 Auto Parser 로컬 웹 UI 서버(`autoetl ui`).

보안 원칙:
- 바인딩은 `127.0.0.1` 루프백으로 고정하며, 외부 네트워크 바인딩을 차단한다.
- 업로드 파일은 요청 단위 임시 디렉터리에서 파싱 직후 삭제한다.
- 오류 응답에 문서 원문이나 스택 트레이스를 노출하지 않는다.
- 요청의 Host·Origin·Content-Type 헤더를 확인해, 루프백이 아닌 호스트 이름이나 다른 출처에서
  온 요청, JSON이 아닌 요청 본문은 처리하지 않는다.
"""

from __future__ import annotations

import base64
import contextlib
import csv
import html
import io
import ipaddress
import json
import os
import re
import secrets
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import unicodedata
import webbrowser
import zipfile
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast
from urllib.parse import parse_qs, parse_qsl, quote, urlencode, urlsplit

from autoetl.contracts import NameStyle
from autoetl.core.errors import InputError
from autoetl.doctor import collect_doctor_report
from autoetl.error_reporting import report_current_exception
from autoetl.parser.adapters import ParseOptions, ParserInputError, ProvidedTextVisionAdapter
from autoetl.parser.chunker import ChunkOptions, chunk_document
from autoetl.parser.exporters import (
    render_document_markdown,
    render_routing_report_markdown,
    render_table_markdown,
    spreadsheet_safe_cell,
)
from autoetl.parser.layout_detector import create_layout_detector
from autoetl.parser.pipeline import parse_and_export, parse_page_selection, supported_extensions
from autoetl.ui.folder_api import FOLDER_ACTIONS
from autoetl.ui.provision_snapshots import ProvisionSnapshotStore
from autoetl.ui.static_files import STATIC_RESPONSE_HEADERS, load_static_bundle, lookup_static_file

if TYPE_CHECKING:
    from collections.abc import Iterator

    from autoetl.docindex.contracts import ProvisionTreeNode
    from autoetl.docindex.doc_type import DocumentType
    from autoetl.folder.watch import FolderWatcher
    from autoetl.ui.file_history import FileHistoryStore

DEFAULT_PORT = 8765
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_MAX_REQUEST_BYTES = 70 * 1024 * 1024  # base64 ~50MB 원본 대응
_MAX_UPLOAD_BYTES = 50 * 1024 * 1024
_MAX_CACHED_BUNDLES = 10
_MAX_INLINE_CROP_BYTES = 4 * 1024 * 1024
# 본문을 읽지 않고 거절한 POST의 본문을 읽어 버리는 상한(바이트).
# 읽지 않은 본문이 남은 소켓을 닫으면 Windows는 RST를 보내서 클라이언트가 4xx 응답 대신
# 연결 중단(WinError 10053)을 겪을 수 있다. 그래서 거절 응답 앞에서 상한까지만 읽어 버리고,
# 상한을 넘는 본문은 거절된 요청을 끝까지 읽는 것이 DoS가 될 수 있어 읽지 않는다.
_MAX_REJECTED_BODY_DRAIN_BYTES = 64 * 1024
_UNSAFE_FILENAME_RE = re.compile(r'[\x00-\x1f\x7f/\\:*?"<>|]+')
_MASKING_KEY_PATH_WARNING_RE = re.compile(r"(비밀 키를 만들었습니다)\s*\(.+\)(?=\.\s|$)")
# 파일 이력 적용 기간 날짜 형식(`YYYY-MM-DD`). 달력상 유효성은 `date.fromisoformat`으로 따로 본다.
_HISTORY_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
# 적용 시작 날짜의 가장 이른 날: 같은 날 시작 규칙이 시작 하루 전 날짜를 쓰므로 0001-01-02부터다.
_HISTORY_MIN_START_DATE = "0001-01-02"

# 로컬 웹 UI 접근 토큰: 서버마다 새로 만들며, 이 값을 아는 클라이언트만 UI에 접근한다.
# 개발·테스트에서 재현 가능하게 `AUTOETL_UI_TOKEN` 환경변수나 `access_token` 인자로 덮어쓸 수 있다.
_ACCESS_TOKEN_ENV = "AUTOETL_UI_TOKEN"
_MIN_ACCESS_TOKEN_LENGTH = 16
# 허용 문자는 `secrets.token_urlsafe`가 만드는 문자 집합과 같다. `+`·`&`·`;`·`%` 같은
# 문자는 로그인 URL(`parse_qs`)이나 쿠키 값이 깨져 UI에 접근할 수 없게 만든다.
_ACCESS_TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]+")
# 평문 응답(리다이렉트·거절 시 빈 본문)에 쓰는 Content-Type.
_TEXT_PLAIN_CONTENT_TYPE = "text/plain; charset=utf-8"
# HTML 응답(로그인 이동 페이지·안내 쪽)에 쓰는 Content-Type.
_HTML_CONTENT_TYPE = "text/html; charset=utf-8"
# 로그인 성공 시 토큰을 저장하는 HttpOnly 쿠키 이름의 접두사(뒤에 실제 포트 번호가 붙는다).
# 포트마다 쿠키 이름이 달라 서로 다른 포트의 서버가 쿠키를 덮어쓰지 않는다.
_UI_ACCESS_COOKIE_PREFIX = "autoetl_ui_"
# 비-API 경로에서 토큰 없이 접근했을 때 보여 주는 짧은 안내 문구.
_ACCESS_DENIED_HTML = (
    '<!doctype html><html lang="ko"><head><meta charset="utf-8">'
    "<title>접근 안내</title></head><body>"
    "<h1>접근이 필요합니다</h1>"
    "<p>보안을 위해 <code>autoetl ui</code>가 연 창이나 "
    "터미널에 나온 주소로 다시 접속해 주세요.</p>"
    "</body></html>"
)

# 화면이 없는 주소를 열었을 때 보여 주는 안내. 요청한 주소는 본문에 넣지 않는다.
_PAGE_NOT_FOUND_HTML = (
    '<!doctype html><html lang="ko"><head><meta charset="utf-8">'
    '<meta name="viewport" content="width=device-width, initial-scale=1">'
    "<title>화면을 찾을 수 없어요 · AutoETL</title></head><body>"
    "<h1>이 주소에는 화면이 없어요</h1>"
    "<p>주소를 잘못 적었거나 화면의 주소가 바뀌었을 수 있어요.</p>"
    '<p><a href="/">AutoETL 첫 화면으로 가기</a></p>'
    "</body></html>"
)

# 패키지에 화면 파일(빌드 결과)이 없을 때 첫 주소에서 보여 주는 안내.
_SCREEN_MISSING_HTML = (
    '<!doctype html><html lang="ko"><head><meta charset="utf-8">'
    '<meta name="viewport" content="width=device-width, initial-scale=1">'
    "<title>화면을 열 수 없어요 · AutoETL</title></head><body>"
    "<h1>화면 파일이 없어서 열 수 없어요</h1>"
    "<p>설치가 덜 되었거나 파일이 지워졌을 수 있어요. <code>automaticetl</code>을 다시 "
    "설치한 뒤 <code>autoetl ui</code>를 다시 실행해 주세요.</p>"
    "</body></html>"
)

# 주소가 정해진 GET 경로와 처리 메서드 이름.
_GET_HANDLERS = {
    "/": "_send_first_page",
    "/index.html": "_send_first_page",
    "/api/doctor": "_handle_doctor",
    "/api/etl/masking-key/status": "_handle_masking_key_status",
    "/api/folder": "_handle_folder_view",
    "/api/history": "_handle_history_list",
    "/api/history/usage": "_handle_history_usage",
}
# JSON 객체를 받는 POST 경로와 처리 메서드 이름.
_JSON_POST_HANDLERS = {
    "/api/parse": "_handle_parse",
    "/api/analyze-tables": "_handle_analyze_tables",
    "/api/etl/load-db": "_handle_etl_load_db",
    "/api/history/add": "_handle_history_add",
    "/api/history/get": "_handle_history_get",
    "/api/history/effective": "_handle_history_effective",
    "/api/history/pin": "_handle_history_pin",
    "/api/history/policy": "_handle_history_policy",
    "/api/history/delete": "_handle_history_delete",
    "/api/history/delete-all": "_handle_history_delete_all",
    "/api/docindex/build": "_handle_docindex_build",
    "/api/docindex/query": "_handle_docindex_query",
    "/api/docindex/section": "_handle_docindex_section",
    "/api/docindex/table-sql": "_handle_docindex_table_sql",
    "/api/docindex/provisions": "_handle_docindex_provisions",
    "/api/docindex/provision-dates": "_handle_docindex_provision_dates",
    **{f"/api/folder/{action}": "_handle_folder_action" for action in FOLDER_ACTIONS},
}
# 새 화면의 탭 이름. `/next/<이름>`을 그 탭의 주소로 보낸다.
_TAB_SLUGS = frozenset({"folder", "extract", "database", "search", "settings"})
_FOLDER_NOT_WATCHED = "자료 폴더를 살피고 있지 않다."
_PROVISION_DATE_FIELDS = ("start_date", "end_date")
_BASE64_DECODE_ERROR = "파일 Base64 디코딩에 실패했다."
_DOCINDEX_DOWNLOAD_NAME = "autoetl_docindex.sqlite"
_DOCINDEX_CONTENT_TYPE = "application/vnd.sqlite3"
_DOCINDEX_NOT_FOUND = "문서 인덱스를 찾을 수 없다(만료되었거나 잘못된 index_id)."


def _decode_docindex_file(item: Any, allowed: Sequence[str]) -> tuple[str, bytes]:
    if not isinstance(item, dict):
        raise ParserInputError("각 파일 항목은 `filename`과 `content_base64` 객체여야 한다.")
    filename = _normalize_upload_filename(item.get("filename", ""))
    b64_data = item.get("content_base64")
    if not filename or not isinstance(b64_data, str) or not b64_data:
        raise ParserInputError("각 항목에 파일명(`filename`)과 내용(`content_base64`)이 필요하다.")
    ext = Path(filename).suffix.lower()
    if ext not in allowed:
        raise ParserInputError(
            f"지원하지 않는 문서 파일 형식이다: '{ext or '(없음)'}' (지원: {', '.join(allowed)})"
        )
    try:
        return filename, base64.b64decode(b64_data, validate=True)
    except ValueError as exc:
        raise ParserInputError(_BASE64_DECODE_ERROR) from exc


def _snapshot_sqlite(source: Path, destination: Path) -> None:
    """Copy a SQLite database, including committed WAL pages, into a single file."""
    with (
        contextlib.closing(sqlite3.connect(source)) as src,
        contextlib.closing(sqlite3.connect(destination)) as dst,
    ):
        src.backup(dst)


def _requested_provision_dates(req: Mapping[str, Any]) -> dict[str, str | None]:
    dates: dict[str, str | None] = {}
    for key in _PROVISION_DATE_FIELDS:
        if key in req:
            value = req[key]
            if value is not None and not isinstance(value, str):
                raise ValueError("날짜는 YYYY-MM-DD 문자열 또는 null이어야 한다.")
            dates[key] = value
    if not dates:
        raise ValueError("시작일 또는 종료일을 지정해야 한다.")
    return dates


def _serialise_provision_tree(
    node: ProvisionTreeNode,
    references: Mapping[str, list[dict[str, Any]]],
    flat: list[dict[str, Any]],
) -> dict[str, Any]:
    payload = node.model_dump(mode="json", exclude={"children"})
    payload["references"] = references.get(node.provision_id, [])
    flat.append(payload)
    return {
        **payload,
        "children": [_serialise_provision_tree(child, references, flat) for child in node.children],
    }


def _sanitize_load_warning(warning: str) -> str:
    """적재 경고에 포함된 로컬 비밀 키 파일 경로를 제거해 응답/UI 노출을 막는다."""
    return _MASKING_KEY_PATH_WARNING_RE.sub(r"\1", warning)


def _validate_access_token(token: str) -> None:
    """UI 접근 토큰 값을 검사한다(길이·허용 문자). 토큰 값 자체는 오류에 담지 않는다."""
    if len(token) < _MIN_ACCESS_TOKEN_LENGTH:
        raise ParserInputError(f"UI 접근 토큰은 {_MIN_ACCESS_TOKEN_LENGTH}자 이상이어야 한다.")
    if _ACCESS_TOKEN_PATTERN.fullmatch(token) is None:
        raise ParserInputError(
            "UI 접근 토큰에는 영문 대소문자·숫자·하이픈(-)·밑줄(_)만 쓸 수 있다."
        )


def _resolve_access_token(access_token: str | None) -> str:
    """접근 토큰을 결정한다: 인자 → 환경변수 → 새로 생성 순으로 우선한다.

    인자나 환경변수에서 받은 값은 길이·문자 검사를 거치고, 없으면 `secrets.token_urlsafe(32)`로
    새로 만든다.
    """
    if access_token is None:
        access_token = os.environ.get(_ACCESS_TOKEN_ENV)
    if access_token is None:
        return secrets.token_urlsafe(32)
    _validate_access_token(access_token)
    return access_token


def _path_only_location(location: str) -> str:
    """이동 위치를 같은 서버의 경로로만 남긴다.

    앞에 붙은 ``/``·``\\`` 문자를 모두 떼고 ``/`` 하나만 붙인다. ``//example.com`` 나
    ``/\\example.com`` 처럼 앞이 ``/``·``\\``로 겹치면 브라우저가 외부 호스트로 해석하므로,
    어떤 조합이 와도 항상 서버 안 경로가 되게 한다.
    """
    return "/" + location.lstrip("/\\")


def _tokens_equal(provided: str, expected: str) -> bool:
    """상수 시간 비교로 두 토큰이 같은지 확인한다(타이밍 공격 완화)."""
    return secrets.compare_digest(
        provided.encode("utf-8", "surrogatepass"), expected.encode("utf-8", "surrogatepass")
    )


def _parse_name_style_options(options: dict[str, Any]) -> NameStyle:
    """요청 옵션의 `name_style`을 검증해 `NameStyle`로 바꾼다.

    키가 없을 때만 기본값(`original`)을 쓰고, 키가 있으면 문자열 `original`·
    `english`만 받는다. `false`·`0`·`""`·`[]`처럼 거짓인 값이 기본값으로 조용히
    바뀌지 않도록 `ValueError`를 낸다(값은 예외 메시지에 담는다).
    """
    if "name_style" not in options:
        return NameStyle.ORIGINAL
    raw = options["name_style"]
    if isinstance(raw, str):
        try:
            return NameStyle(raw)
        except ValueError:
            pass
    raise ValueError(repr(raw))


def _parse_host_header(raw: str | None) -> str | None:
    """`Host` 헤더 값에서 포트를 뗀 소문자 호스트명을 반환한다(비었거나 형식 오류면 `None`).

    대괄호 안에는 IPv6 주소만 받는다.
    """
    value = (raw or "").strip()
    if value.startswith("["):
        end = value.find("]")
        if end < 0:
            return None
        hostname, rest = value[1:end], value[end + 1 :]
        try:
            ipaddress.IPv6Address(hostname)
        except ValueError:
            return None
        port = rest[1:] if rest.startswith(":") else None
        if rest and port is None:
            return None
    else:
        hostname, sep, port_str = value.partition(":")
        port = port_str if sep else None
    if port is not None and not (port.isascii() and port.isdigit()):
        return None
    return hostname.lower() or None


def _is_allowed_host(hostname: str) -> bool:
    """루프백 호스트명인지 판정한다."""
    return hostname in _LOOPBACK_HOSTS


def _parse_cookie_header(raw: str | None) -> dict[str, str]:
    """`Cookie` 헤더 값을 `이름 → 값` 딕셔너리로 파싱한다(빈 값·중복은 뒤 값 우선)."""
    cookies: dict[str, str] = {}
    for part in (raw or "").split(";"):
        name, sep, value = part.strip().partition("=")
        if sep and name:
            cookies[name.strip()] = value.strip()
    return cookies


def _parse_content_length(raw: str) -> int | None:
    """`Content-Length` 헤더 값을 정수로 반환한다(십진 숫자가 아니거나 변환할 수 없으면 `None`).

    `²`는 `isdigit()`를 통과하지만 `int()`가 거부한다. 자릿수가 정수 변환 상한(기본 4300자리)을 넘는
    ASCII 숫자도 `int()`가 `ValueError`를 일으키는데, 둘 다 길이를 알 수 없는 것으로 본다.
    """
    if not raw.isdigit():
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def _normalize_upload_filename(raw_name: Any) -> str:
    """업로드 파일명에서 경로 성분을 제거하고 macOS NFD 한글을 표준 NFC로 정규화한다."""
    name = Path(str(raw_name or "").strip()).name
    return unicodedata.normalize("NFC", name)


def _build_content_disposition(dl_name: str, file_path: Path, content_type: str) -> str:
    """한글·유니코드 파일명을 보존하는 RFC 5987 Content-Disposition 헤더를 생성한다."""
    nfc_name = unicodedata.normalize("NFC", dl_name).strip()
    safe_utf8 = _UNSAFE_FILENAME_RE.sub("_", nfc_name).strip(" .")
    if content_type == "application/zip":
        if not safe_utf8.lower().endswith(".zip"):
            safe_utf8 = f"{safe_utf8 or 'autoetl_bundle'}.zip"
    elif not Path(safe_utf8).suffix:
        safe_utf8 = f"{safe_utf8 or 'download'}{file_path.suffix or '.bin'}"

    raw_ascii = "".join(
        ch if (ch.isascii() and (ch.isalnum() or ch in "._-")) else "_" for ch in safe_utf8
    )
    ascii_stem = re.sub(r"_+", "_", Path(raw_ascii).stem).strip("._-")
    ascii_suffix = Path(raw_ascii).suffix
    if content_type == "application/zip":
        ascii_suffix = ".zip"
    elif not ascii_suffix:
        ascii_suffix = file_path.suffix or ".bin"
    if not ascii_stem:
        ascii_stem = "autoetl_bundle" if content_type == "application/zip" else "download"
    safe_ascii = f"{ascii_stem}{ascii_suffix}"

    encoded_utf8 = quote(safe_utf8, safe="")
    return f"attachment; filename=\"{safe_ascii}\"; filename*=UTF-8''{encoded_utf8}"


_MIME_BY_EXT: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
}

# `/api/parse`의 `options.vision_texts`: 서버 밖(체험판은 브라우저 안 OCR)에서 이미 읽어 온 글자.
_MAX_VISION_TEXTS = 1000
_MAX_VISION_TEXT_CHARS = 100_000
_DEFAULT_VISION_SOURCE = "provided_text"
_VISION_REGION_ID_RE = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
_VISION_SOURCE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
# `options.replaces_bundle_id`: 같은 파일을 다시 읽어 앞 결과를 대신할 때(체험판은 OCR 글자를 넣어
# 한 번 더 묻는다), 쓰이지 않게 된 앞 결과의 묶음을 지워 다운로드 보관함 칸을 아낀다.
_BUNDLE_ID_RE = re.compile(r"[0-9a-f]{24}")


def _provided_vision_from_options(opts_in: Mapping[str, Any]) -> ProvidedTextVisionAdapter | None:
    """`options.vision_texts`(시각 영역 ID → 글자)와 `vision_source`(읽은 도구 이름)를 읽는다.

    `vision_texts`가 없으면 None이다. 모양이 맞지 않으면 `ParserInputError`.
    """
    raw_texts = opts_in.get("vision_texts")
    if raw_texts is None:
        return None
    if not isinstance(raw_texts, dict) or len(raw_texts) > _MAX_VISION_TEXTS:
        raise ParserInputError(
            f"`vision_texts`는 시각 영역 ID별 글자 객체(최대 {_MAX_VISION_TEXTS}개)여야 한다."
        )
    texts: dict[str, str] = {}
    for region_id, text in raw_texts.items():
        if not isinstance(region_id, str) or not _VISION_REGION_ID_RE.fullmatch(region_id):
            raise ParserInputError("`vision_texts`의 시각 영역 ID가 올바르지 않다.")
        if not isinstance(text, str) or len(text) > _MAX_VISION_TEXT_CHARS:
            raise ParserInputError(
                f"`vision_texts`의 글자는 {_MAX_VISION_TEXT_CHARS:,}자 이하 문자열이어야 한다."
            )
        texts[region_id] = text
    source = opts_in.get("vision_source", _DEFAULT_VISION_SOURCE)
    if not isinstance(source, str) or not _VISION_SOURCE_RE.fullmatch(source):
        raise ParserInputError("`vision_source`는 영문·숫자·`._-`로 된 64자 이하 이름이어야 한다.")
    return ProvidedTextVisionAdapter(texts, name=source)


def _replaced_bundle_from_options(opts_in: Mapping[str, Any]) -> str | None:
    """`options.replaces_bundle_id`: 이 결과가 대신하는 앞 결과의 `bundle_id`. 없으면 None.

    모양이 맞지 않으면 `ParserInputError`.
    """
    raw = opts_in.get("replaces_bundle_id")
    if raw is None:
        return None
    if not isinstance(raw, str) or not _BUNDLE_ID_RE.fullmatch(raw):
        raise ParserInputError("`replaces_bundle_id`는 앞 결과의 `bundle_id`(16진수 24자)여야 한다")
    return raw


def _table_to_csv_text(headers: list[str], rows: list[list[str]]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    if headers:
        writer.writerow([spreadsheet_safe_cell(h) for h in headers])
    for r in rows:
        writer.writerow([spreadsheet_safe_cell(c) for c in r])
    return buf.getvalue()


def _zip_directory(src_dir: Path, dst_zip: Path) -> None:
    with zipfile.ZipFile(dst_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(src_dir.rglob("*")):
            if p.is_file():
                zf.write(p, p.relative_to(src_dir).as_posix())


_MAX_CACHED_DOC_INDEXES = 6
_MAX_CACHED_RERANKERS = 2


class _BundleStore:
    """다운로드용 번들 ZIP 및 SQLite 인덱스 파일을 임시 디렉터리에 LRU 캐싱한다."""

    def __init__(self, max_items: int = _MAX_CACHED_BUNDLES) -> None:
        self._dir = Path(tempfile.mkdtemp(prefix="autoetl_ui_bundles_"))
        self._max_items = max_items
        self._lock = threading.Lock()
        self._items: OrderedDict[str, tuple[Path, str, str]] = OrderedDict()

    def _evict_locked(self) -> None:
        while len(self._items) > self._max_items:
            _old_tok, (old_path, _old_name, _old_ct) = self._items.popitem(last=False)
            old_path.unlink(missing_ok=True)

    def _retire_locked(self, token: str, download_name: str) -> None:
        """새 묶음이 대신하는 `token`을 뺀다. 내려받기 이름이 같은 묶음(같은 파일의 결과)만 뺀다.

        다른 파일의 결과나 DB 파일은 그대로 둔다. 파일을 지우지 못해도(다른 요청이 내려받는 중 등)
        새 묶음은 넣어야 하므로 넘어가고, 남은 파일은 `close()`에서 폴더째 지운다.
        """
        entry = self._items.get(token)
        if entry is None or entry[1] != download_name:
            return
        del self._items[token]
        with contextlib.suppress(OSError):
            entry[0].unlink(missing_ok=True)

    def put_zip(self, bundle_dir: Path, download_name: str, *, replaces: str | None = None) -> str:
        """`bundle_dir`를 ZIP으로 묶어 보관하고 내려받기 토큰을 돌려준다.

        `replaces`: 이 묶음이 대신하는 앞 묶음의 토큰. 새 묶음을 넣는 잠금 안에서 먼저 빼므로,
        보관함이 차 있어도 상관없는 오래된 묶음이 아니라 그 칸이 비워진다(`_retire_locked`).
        """
        token = secrets.token_hex(12)
        zip_path = self._dir / f"{token}.zip"
        _zip_directory(bundle_dir, zip_path)
        with self._lock:
            if replaces is not None:
                self._retire_locked(replaces, download_name)
            self._items[token] = (zip_path, download_name, "application/zip")
            self._evict_locked()
        return token

    def put_file(
        self,
        src_path: Path,
        download_name: str,
        *,
        content_type: str = "application/octet-stream",
    ) -> str:
        token = secrets.token_hex(12)
        ext = src_path.suffix.lower() if src_path.suffix else ".bin"
        dst_path = self._dir / f"{token}{ext}"
        shutil.copy2(src_path, dst_path)
        with self._lock:
            self._items[token] = (dst_path, download_name, content_type)
            self._evict_locked()
        return token

    def get(self, token: str) -> tuple[Path, str, str] | None:
        if not token or not all(ch in "0123456789abcdef" for ch in token):
            return None
        with self._lock:
            entry = self._items.get(token)
            if entry is None:
                return None
            file_path, dl_name, content_type = entry
            if not file_path.is_file():
                self._items.pop(token, None)
                return None
            self._items.move_to_end(token)
            return file_path, dl_name, content_type

    def close(self) -> None:
        shutil.rmtree(self._dir, ignore_errors=True)


class _DocIndexEntry:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.edit_lock = threading.Lock()
        self.active_edits = 0


class _DocIndexCapacityError(RuntimeError):
    """The index cache has no slot available outside of active edits."""


class _DocIndexStore:
    """로컬 웹 UI의 원문 문서 인덱스(`.sqlite`)와 선택 ONNX 리랭커 인스턴스를 LRU 관리한다."""

    def __init__(self, max_items: int = _MAX_CACHED_DOC_INDEXES) -> None:
        self._dir = Path(tempfile.mkdtemp(prefix="autoetl_ui_docindex_"))
        self.provision_snapshots = ProvisionSnapshotStore()
        self._max_items = max_items
        self._lock = threading.Lock()
        self._items: OrderedDict[str, _DocIndexEntry] = OrderedDict()
        self._rerankers: OrderedDict[str, Any] = OrderedDict()

    def allocate(self) -> tuple[str, Path]:
        token = secrets.token_hex(12)
        return token, self._dir / f"{token}.sqlite"

    def register(self, token: str, db_path: Path, bundles: _BundleStore) -> str:
        """Publish an index and its initial download when a cache slot is available."""
        with self._lock:
            oldest = self._eviction_candidate_locked()
            download_token = bundles.put_file(
                db_path, _DOCINDEX_DOWNLOAD_NAME, content_type=_DOCINDEX_CONTENT_TYPE
            )
            if oldest is not None:
                self._items[oldest].path.unlink(missing_ok=True)
                del self._items[oldest]
            self._items[token] = _DocIndexEntry(db_path)
            return download_token

    def _eviction_candidate_locked(self) -> str | None:
        if len(self._items) < self._max_items:
            return None
        for token, entry in self._items.items():
            if entry.active_edits == 0:
                return token
        raise _DocIndexCapacityError("모든 문서 인덱스 캐시 항목이 사용 중이다.")

    def _get_entry_locked(self, token: str) -> _DocIndexEntry | None:
        if not token or not all(ch in "0123456789abcdef" for ch in token):
            return None
        entry = self._items.get(token)
        if entry is None:
            return None
        if not entry.path.is_file():
            self._items.pop(token, None)
            return None
        self._items.move_to_end(token)
        return entry

    def get(self, token: str) -> Path | None:
        with self._lock:
            entry = self._get_entry_locked(token)
            return entry.path if entry is not None else None

    @contextlib.contextmanager
    def edit(self, token: str) -> Iterator[Path | None]:
        """Serialize date edits and their snapshots for this index."""
        with self._lock:
            entry = self._get_entry_locked(token)
            if entry is not None:
                entry.active_edits += 1
        if entry is None:
            yield None
            return
        try:
            with entry.edit_lock:
                yield entry.path
        finally:
            with self._lock:
                entry.active_edits -= 1

    def get_onnx_reranker(self, model_path_raw: str) -> Any:
        from autoetl.docindex.reranker import OnnxCrossEncoderReranker

        cleaned = model_path_raw.strip()
        if not cleaned:
            raise ParserInputError("ONNX 리랭커 모델 파일 경로(`reranker_model`)가 필요하다.")
        resolved = Path(cleaned).expanduser().resolve()
        if resolved.suffix.lower() != ".onnx":
            raise ParserInputError("리랭커 모델 파일은 `.onnx` 확장자여야 한다.")
        if not resolved.is_file():
            raise ParserInputError(f"ONNX 리랭커 모델 파일을 찾을 수 없다: {resolved.name}")
        key = str(resolved)
        with self._lock:
            cached = self._rerankers.get(key)
            if cached is not None:
                self._rerankers.move_to_end(key)
                return cached
        reranker = OnnxCrossEncoderReranker(resolved)
        reranker._ensure_ready()
        with self._lock:
            self._rerankers[key] = reranker
            while len(self._rerankers) > _MAX_CACHED_RERANKERS:
                self._rerankers.popitem(last=False)
        return reranker

    def close(self) -> None:
        self.provision_snapshots.close()
        with self._lock:
            self._rerankers.clear()
            self._items.clear()
        shutil.rmtree(self._dir, ignore_errors=True)


_MAX_CACHED_ETL_SESSIONS = 6


class _EtlSessionStore:
    """엑셀·CSV 구조 확정 및 1클릭 DB 저장을 위한 업로드 세션 파일 LRU 캐시."""

    def __init__(self, max_items: int = _MAX_CACHED_ETL_SESSIONS) -> None:
        self._dir = Path(tempfile.mkdtemp(prefix="autoetl_ui_etlsess_"))
        self._max_items = max_items
        self._lock = threading.Lock()
        self._items: OrderedDict[str, Path] = OrderedDict()

    def create(self, files: list[tuple[str, bytes]]) -> tuple[str, Path]:
        token = secrets.token_hex(12)
        sess_dir = self._dir / token
        sess_dir.mkdir(parents=True, exist_ok=True)
        for fname, fbytes in files:
            (sess_dir / fname).write_bytes(fbytes)
        with self._lock:
            self._items[token] = sess_dir
            while len(self._items) > self._max_items:
                _old_tok, old_dir = self._items.popitem(last=False)
                shutil.rmtree(old_dir, ignore_errors=True)
        return token, sess_dir

    def get(self, token: str) -> Path | None:
        if not token or not all(ch in "0123456789abcdef" for ch in token):
            return None
        with self._lock:
            sess_dir = self._items.get(token)
            if sess_dir is None:
                return None
            if not sess_dir.is_dir():
                self._items.pop(token, None)
                return None
            self._items.move_to_end(token)
            return sess_dir

    def close(self) -> None:
        with self._lock:
            self._items.clear()
        shutil.rmtree(self._dir, ignore_errors=True)


class _ParserUiHttpServer(ThreadingHTTPServer):
    """번들·문서 인덱스·ETL 세션 스토어와 HTML 캐시를 보유하는 `ThreadingHTTPServer` 확장."""

    # 자료 폴더를 살피는 일. `autoetl ui`로 켰을 때만 있다.
    folder_watcher: FolderWatcher | None = None

    # Windows에서 이 값이 참이면 이미 쓰는 포트에도 열려서 두 서버가 한 주소를 나눠 갖는다.
    allow_reuse_address = sys.platform != "win32"

    def __init__(
        self,
        server_address: tuple[str, int],
        handler_cls: type[BaseHTTPRequestHandler],
        *,
        access_token: str,
    ):
        self.static_bundle = load_static_bundle()
        self.bundle_store = _BundleStore()
        self.docindex_store = _DocIndexStore()
        self.etl_session_store = _EtlSessionStore()
        self._file_history_store: FileHistoryStore | None = None
        self._file_history_lock = threading.Lock()
        self.access_token = access_token
        super().__init__(server_address, handler_cls)

    # 파일 이력 저장소 -----------------------------------------------------

    @property
    def file_history_store(self) -> FileHistoryStore:
        """첫 사용 시에만 저장소를 만든다(서버 기동만으로 사용자 폴더를 만들지 않는다)."""
        from autoetl.ui.file_history import FileHistoryStore

        store = self._file_history_store
        if store is not None:
            return store
        with self._file_history_lock:
            if self._file_history_store is None:
                self._file_history_store = FileHistoryStore()
            return self._file_history_store

    def has_file_history_store(self) -> bool:
        """저장소가 이미 만들어졌는지 반환한다(폴더를 새로 만들지 않는다)."""
        return self._file_history_store is not None

    def server_close(self) -> None:
        try:
            super().server_close()
        finally:
            if self.folder_watcher is not None:
                self.folder_watcher.close()
            self.bundle_store.close()
            self.docindex_store.close()
            self.etl_session_store.close()

    def handle_error(self, request: Any, client_address: Any) -> None:
        """처리기 밖으로 새어 나온 예외를 개발용 오류 보고로 보낸 뒤 기본 처리(stderr 출력)를 한다.

        브라우저가 연결을 먼저 끊은 경우(`ConnectionError`)는 버그가 아니므로 보내지도 출력하지도
        않는다. 화면이 몇 초마다 물어보므로 탭을 닫거나 새로 고칠 때마다 생길 수 있다.
        """
        if isinstance(sys.exc_info()[1], ConnectionError):
            return
        report_current_exception("ui")
        super().handle_error(request, client_address)


class _ParserUiRequestHandler(BaseHTTPRequestHandler):
    """Auto Parser 로컬 웹 UI HTTP 요청 핸들러."""

    server: _ParserUiHttpServer

    def log_message(self, format: str, *args: object) -> None:
        # 문서 파일명·요청 본문이 콘솔 로그로 과도하게 남지 않도록 접근 로그 억제
        return

    def _send_bytes(
        self,
        status: int,
        body: bytes,
        *,
        content_type: str,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _send_json(
        self,
        status: int,
        payload: dict[str, Any],
        *,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        if status == HTTPStatus.INTERNAL_SERVER_ERROR:
            # 화면에는 일반 문구만 보내는 내부 오류다. 개발용 오류 보고가 켜져 있으면
            # 지금 처리 중인 예외를 보낸다(꺼져 있거나 처리 중인 예외가 없으면 아무 일도 없다).
            # 응답을 쓰다 브라우저가 연결을 끊은 경우(`ConnectionError`)는 버그가 아니므로 뺀다.
            report_current_exception("ui", ignore=(ConnectionError,))
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(
            status,
            raw,
            content_type="application/json; charset=utf-8",
            extra_headers=extra_headers,
        )

    def _unread_body_length(self) -> int | None:
        """아직 읽지 않은 요청 본문의 길이를 `Content-Length`에서 구한다(알 수 없으면 `None`)."""
        if self.headers.get("Transfer-Encoding"):
            return None
        cl_str = self.headers.get("Content-Length", "0")
        # `²`는 `isdigit()`를 통과하지만 `int()`가 거부하므로 ASCII 숫자만 길이로 인정한다.
        return _parse_content_length(cl_str) if cl_str.isascii() and cl_str.isdigit() else None

    def _expects_continue(self) -> bool:
        """클라이언트가 `Expect: 100-continue`를 보냈는지 돌려준다.

        헤더 이름의 대소문자는 헤더 파서가 무시하고, 값의 대소문자는 이 함수가 무시한다.
        """
        return any("100-continue" in value.lower() for value in self.headers.get_all("Expect", []))

    def _reject_request(self, status: int, payload: dict[str, Any]) -> None:
        """본문을 읽지 않고 거절한 POST에 4xx JSON을 보내고 연결을 닫는다.

        응답하기 전에 남은 본문을 `_MAX_REJECTED_BODY_DRAIN_BYTES`까지만 읽어 버린다.
        상한을 넘거나 길이를 알 수 없는 본문, `Expect: 100-continue`를 보낸 요청의 본문은 읽지 않고
        응답만 보낸 뒤 연결을 닫는다.
        """
        # `Expect: 100-continue`를 보낸 클라이언트는 응답을 받기 전까지 본문을 보내지 않는다.
        # 이 서버는 `protocol_version`이 HTTP/1.0 기본값이라 `100 Continue`를 보내지 않으므로,
        # 본문을 읽으면 서버는 본문을, 클라이언트는 응답을 서로 기다리게 된다.
        length = None if self._expects_continue() else self._unread_body_length()
        if length is not None and 0 < length <= _MAX_REJECTED_BODY_DRAIN_BYTES:
            # 클라이언트가 본문 도중에 연결을 끊는 등 읽기에 실패하면 거절 응답만 보낸다
            with contextlib.suppress(OSError):
                self.rfile.read(length)
        self.close_connection = True
        self._send_json(status, payload, extra_headers={"Connection": "close"})

    def _check_host(self, *, drain_body: bool = False) -> bool:
        """`Host` 헤더의 호스트명이 허용 목록에 있는지 확인하고, 아니면 403을 응답한다.

        본문이 뒤따르는 POST는 `drain_body=True`로 호출해 거절 응답 전에 본문을 읽어 버린다.
        """
        hostname = _parse_host_header(self.headers.get("Host"))
        if hostname is not None and _is_allowed_host(hostname):
            return True
        error = {"error": "허용하지 않는 Host 헤더다."}
        if drain_body:
            self._reject_request(HTTPStatus.FORBIDDEN, error)
        else:
            self._send_json(HTTPStatus.FORBIDDEN, error)
        return False

    def _check_origin(self) -> bool:
        """`Origin` 헤더가 있으면 `http://<Host>`와 같은지 확인하고, 다르면 403을 응답한다."""
        origin = self.headers.get("Origin")
        if origin is None:
            return True
        expected = "http://" + (self.headers.get("Host") or "").strip()
        if origin.strip().lower() == expected.lower():
            return True
        self._reject_request(
            HTTPStatus.FORBIDDEN, {"error": "다른 출처에서 온 요청은 허용하지 않는다."}
        )
        return False

    # 접근 토큰 확인 -----------------------------------------------------

    def _check_access(self, *, drain_body: bool = False) -> bool:
        """요청의 접근 자격(토큰)을 확인한다.

        - GET ``?token=<TOKEN>``: 성공 시 HttpOnly 쿠키로 교환하고 200 HTML로 이동, 실패 시 401.
        - 그 외 모든 요청: 쿠키 ``autoetl_ui_<포트>`` 또는 ``X-AutoETL-Token`` 헤더 값을
          토큰과 비교.

        자격 추출(`_extract_access_credentials`)과 검증(`_verify_access_credentials`)을 나눠,
        나중에 사내 서버 모드의 로그인 세션 검사를 끼워 넣을 지점을 만든다.
        """
        # 로그인: GET ``?token=<TOKEN>`` 을 HttpOnly 쿠키로 교환한다.
        if self.command == "GET" and self._login_with_token_query():
            return False  # 로그인 응답(200 또는 401)을 이미 보냈다.
        credentials = self._extract_access_credentials()
        if self._verify_access_credentials(credentials):
            return True
        self._reject_access(drain_body=drain_body)
        return False

    def _access_cookie_name(self) -> str:
        """이 서버가 실제로 열린 포트를 붙인 접근 쿠키 이름(예: ``autoetl_ui_8765``).

        포트마다 이름이 달라 같은 PC의 다른 `autoetl ui` 서버 쿠키와 섞이지 않는다.
        """
        return f"{_UI_ACCESS_COOKIE_PREFIX}{self.server.server_address[1]}"

    def _extract_access_credentials(self) -> list[str]:
        """요청에서 접근 자격 후보를 모은다(헤더 우선, 그다음 쿠키)."""
        credentials: list[str] = []
        header = self.headers.get("X-AutoETL-Token")
        if header is not None:
            credentials.append(header)
        cookie = _parse_cookie_header(self.headers.get("Cookie"))
        value = cookie.get(self._access_cookie_name())
        if value is not None:
            credentials.append(value)
        return credentials

    def _verify_access_credentials(self, credentials: list[str]) -> bool:
        """후보 자격 중 하나라도 토큰과 상수 시간 비교로 같으면 통과시킨다."""
        token = self.server.access_token
        return any(_tokens_equal(credential, token) for credential in credentials)

    def _login_with_token_query(self) -> bool:
        """GET ``?token=<TOKEN>`` 로그인 요청을 처리한다(처리했으면 True).

        토큰이 맞으면 HttpOnly ``SameSite=Strict`` 쿠키를 심고, ``token`` 쿼리를 뗀 같은 경로로
        이동하는 200 HTML 페이지를 보낸다. 브라우저는 이 페이지에서 같은 출처로 다시 이동하므로
        이후 요청에 Strict 쿠키가 실린다(``file:`` 페이지에서 시작해 3xx로 리다이렉트하면 첫 요청이
        교차 사이트가 되어 쿠키가 빠진다). 이동 위치는 경로만 쓰고, 본문에는 토큰 값을 담지 않는다.
        틀리면 401을 보낸다. ``token`` 쿼리가 없으면 False를 돌려주며 아무 응답도 하지 않는다.
        """
        parsed = urlsplit(self.path)
        provided_values = parse_qs(parsed.query, keep_blank_values=True).get("token")
        if not provided_values:
            return False
        if _tokens_equal(provided_values[0], self.server.access_token):
            remaining = [
                (key, value)
                for key, value in parse_qsl(parsed.query, keep_blank_values=True)
                if key != "token"
            ]
            location = parsed.path
            if remaining:
                location += "?" + urlencode(remaining)
            location = _path_only_location(location)
            cookie = (
                f"{self._access_cookie_name()}={self.server.access_token}; "
                "HttpOnly; SameSite=Strict; Path=/"
            )
            body = (
                '<!doctype html><meta charset="utf-8">'
                f'<meta http-equiv="refresh" content="0;url={html.escape(location, quote=True)}">'
                f"<script>location.replace({json.dumps(location)});</script>"
            ).encode()
            self._send_bytes(
                HTTPStatus.OK,
                body,
                content_type=_HTML_CONTENT_TYPE,
                extra_headers={
                    "Set-Cookie": cookie,
                    "Cache-Control": "no-store",
                    "Referrer-Policy": "no-referrer",
                },
            )
        else:
            self._reject_access(drain_body=False)
        return True

    def _reject_access(self, *, drain_body: bool) -> None:
        """접근 토큰이 없거나 틀렸을 때 401을 보낸다(토큰 값은 노출하지 않는다).

        ``/api/`` 경로는 JSON 오류로, 그 외 경로는 짧은 안내 HTML로 답한다. POST 본문은
        `drain_body=True`일 때 상한까지만 읽어 버린다.
        """
        path_only = self.path.split("?", 1)[0]
        if path_only.startswith("/api/"):
            error = {"error": "접근이 거부되었다."}
            if drain_body:
                self._reject_request(HTTPStatus.UNAUTHORIZED, error)
            else:
                self._send_json(HTTPStatus.UNAUTHORIZED, error)
            return
        if drain_body:
            length = None if self._expects_continue() else self._unread_body_length()
            if length is not None and 0 < length <= _MAX_REJECTED_BODY_DRAIN_BYTES:
                with contextlib.suppress(OSError):
                    self.rfile.read(length)
            self.close_connection = True
        self._send_bytes(
            HTTPStatus.UNAUTHORIZED,
            _ACCESS_DENIED_HTML.encode("utf-8"),
            content_type=_HTML_CONTENT_TYPE,
            extra_headers={"Connection": "close"} if drain_body else None,
        )

    def _send_first_page(self) -> None:
        """첫 화면(`/`)의 HTML을 보낸다.

        `/next/`와 같은 `index.html`이다. 이 파일은 자원을 `/next/…` 주소로 부르므로 어느
        주소에서 열어도 같다. 빌드 결과가 없으면 다시 설치하라는 안내를 500으로 보낸다.
        """
        found = lookup_static_file(self.server.static_bundle, "")
        if found is None:
            self._send_bytes(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                _SCREEN_MISSING_HTML.encode("utf-8"),
                content_type=_HTML_CONTENT_TYPE,
            )
            return
        body, content_type = found
        self._send_bytes(
            HTTPStatus.OK,
            body,
            content_type=content_type,
            extra_headers=STATIC_RESPONSE_HEADERS,
        )

    def do_GET(self) -> None:
        if not self._check_host():
            return
        if not self._check_access():
            return
        path_only = self.path.split("?", 1)[0]
        if path_only == "/next":
            self._send_bytes(
                HTTPStatus.TEMPORARY_REDIRECT,
                b"",
                content_type=_TEXT_PLAIN_CONTENT_TYPE,
                extra_headers={"Location": "/next/"},
            )
            return

        if path_only.startswith("/next/"):
            found_static = lookup_static_file(self.server.static_bundle, path_only[len("/next/") :])
            if found_static is None:
                tab_slug = path_only[len("/next/") :].strip("/")
                if tab_slug in _TAB_SLUGS:
                    self._send_bytes(
                        HTTPStatus.TEMPORARY_REDIRECT,
                        b"",
                        content_type=_TEXT_PLAIN_CONTENT_TYPE,
                        extra_headers={"Location": f"/next/#{tab_slug}"},
                    )
                    return
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "알 수 없는 경로다."})
                return
            body, content_type = found_static
            self._send_bytes(
                HTTPStatus.OK,
                body,
                content_type=content_type,
                extra_headers=STATIC_RESPONSE_HEADERS,
            )
            return

        handler = _GET_HANDLERS.get(path_only)
        if handler is not None:
            getattr(self, handler)()
            return

        if path_only.startswith("/api/download/"):
            token = path_only[len("/api/download/") :].strip("/")
            self._handle_download(token)
            return

        self._send_unknown_path(path_only)

    def _send_unknown_path(self, path_only: str) -> None:
        """없는 주소에 404로 답한다. API 호출에는 JSON, 브라우저 주소에는 안내 쪽을 보낸다."""
        if path_only.startswith("/api/"):
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "알 수 없는 경로다."})
            return
        self._send_bytes(
            HTTPStatus.NOT_FOUND,
            _PAGE_NOT_FOUND_HTML.encode("utf-8"),
            content_type=_HTML_CONTENT_TYPE,
        )

    def _handle_doctor(self) -> None:
        """이 PC에서 쓸 수 있는 기능을 돌려준다."""
        report = collect_doctor_report()
        self._send_json(HTTPStatus.OK, report.model_dump(mode="json"))

    def _handle_download(self, token: str) -> None:
        snapshot = self.server.docindex_store.provision_snapshots.read(token)
        if snapshot is None:
            found = self.server.bundle_store.get(token)
            if found is None:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "요청한 번들을 찾을 수 없다."})
                return
            file_path, dl_name, content_type = found
            content = file_path.read_bytes()
        else:
            file_path = Path(_DOCINDEX_DOWNLOAD_NAME)
            dl_name, content_type = _DOCINDEX_DOWNLOAD_NAME, _DOCINDEX_CONTENT_TYPE
            content = snapshot
        self._send_bytes(
            HTTPStatus.OK,
            content,
            content_type=content_type,
            extra_headers={
                "Content-Disposition": _build_content_disposition(dl_name, file_path, content_type)
            },
        )

    def _read_json_body(self) -> dict[str, Any] | None:
        content_type = self.headers.get("Content-Type", "")
        if content_type.split(";", 1)[0].strip().lower() != "application/json":
            self._reject_request(
                HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
                {"error": "요청 본문은 application/json 형식이어야 한다."},
            )
            return None
        # `isdigit()`를 통과하지만 `int()`가 거부하는 값(`²`, 4300자리를 넘는 숫자)은
        # 길이를 알 수 없다.
        content_len = _parse_content_length(self.headers.get("Content-Length", "0"))
        if content_len is None:
            self._reject_request(
                HTTPStatus.BAD_REQUEST, {"error": "유효하지 않은 Content-Length다."}
            )
            return None
        if content_len <= 0 or content_len > _MAX_REQUEST_BYTES:
            max_mb = _MAX_UPLOAD_BYTES // (1024 * 1024)
            self._reject_request(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                {"error": f"요청 본문 크기가 허용 상한({max_mb}MB)을 초과했다."},
            )
            return None
        try:
            raw_body = self.rfile.read(content_len)
            req = json.loads(raw_body.decode("utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "유효한 JSON 요청 본문이 아니다."})
            return None
        if not isinstance(req, dict):
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "JSON 객체 형식이 필요하다."})
            return None
        return req

    def do_POST(self) -> None:
        if not self._check_host(drain_body=True):
            return
        if not self._check_access(drain_body=True):
            return
        if not self._check_origin():
            return
        path_only = self.path.split("?", 1)[0]
        if path_only == "/api/etl/masking-key/export":
            req = self._read_json_body()
            if req is not None:
                self._handle_masking_key_export()
            return
        handler = _JSON_POST_HANDLERS.get(path_only)
        if handler is not None:
            req = self._read_json_body()
            if req is not None:
                getattr(self, handler)(req)
            return
        self._reject_request(HTTPStatus.NOT_FOUND, {"error": "알 수 없는 API 경로다."})

    def _resolve_docindex_db(self, req: dict[str, Any]) -> Path | None:
        index_id = str(req.get("index_id", "")).strip()
        db_path = self.server.docindex_store.get(index_id)
        if db_path is None:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": _DOCINDEX_NOT_FOUND})
            return None
        return db_path

    def _decode_docindex_files(self, raw_files: Any) -> list[tuple[str, bytes]] | None:
        if not isinstance(raw_files, list) or not raw_files:
            raise ParserInputError("인덱싱할 문서 파일 목록(`files`)이 1개 이상 필요하다.")

        allowed = supported_extensions()
        decoded_files: list[tuple[str, bytes]] = []
        total_bytes = 0
        seen_names: set[str] = set()
        for idx, item in enumerate(raw_files):
            filename, content = _decode_docindex_file(item, allowed)
            total_bytes += len(content)
            if total_bytes > _MAX_UPLOAD_BYTES:
                self._send_json(
                    HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                    {"error": "업로드 파일 합계 크기가 50MB 상한을 초과했다."},
                )
                return None
            safe_name = f"{idx + 1}_{filename}" if filename in seen_names else filename
            seen_names.add(safe_name)
            decoded_files.append((safe_name, content))
        return decoded_files

    def _build_docindex_response(
        self,
        files: Sequence[tuple[str, bytes]],
        index_id: str,
        db_path: Path,
        doc_type: DocumentType | None,
    ) -> dict[str, Any]:
        from autoetl.docindex import DocumentToolkit, build_document_index

        t0 = time.perf_counter()
        with tempfile.TemporaryDirectory(prefix="autoetl_ui_docbuild_") as td:
            in_dir = Path(td) / "docs"
            in_dir.mkdir()
            for filename, content in files:
                (in_dir / filename).write_bytes(content)

            summary = build_document_index(
                in_dir, db_path, doc_type=doc_type, include_analysis=True
            )
            with DocumentToolkit(db_path) as kit:
                outline = kit.get_outline()
                tables = kit.list_tables()

        documents: list[dict[str, Any]] = []
        for doc in outline["documents"]:
            analysis = summary.document_analyses.get(doc["doc_id"])
            documents.append({**doc, **analysis.model_dump(mode="json")} if analysis else doc)
        download_token = self.server.docindex_store.register(
            index_id, db_path, self.server.bundle_store
        )
        return {
            "index_id": index_id,
            "download_token": download_token,
            "elapsed_seconds": round(time.perf_counter() - t0, 3),
            "summary": summary.model_dump(mode="json"),
            "documents": documents,
            "sections": outline["sections"],
            "tables": tables["tables"],
        }

    def _handle_docindex_build(self, req: dict[str, Any]) -> None:
        raw_type = req.get("doc_type", "auto")
        if raw_type not in ("auto", "general", "provision"):
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "`doc_type`은 auto, general, provision 중 하나여야 한다."},
            )
            return
        doc_type = None if raw_type == "auto" else cast("DocumentType", raw_type)
        try:
            decoded_files = self._decode_docindex_files(req.get("files"))
        except ParserInputError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return
        if decoded_files is None:
            return

        index_id, db_path = self.server.docindex_store.allocate()
        try:
            payload = self._build_docindex_response(decoded_files, index_id, db_path, doc_type)
        except _DocIndexCapacityError as exc:
            db_path.unlink(missing_ok=True)
            self._send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": str(exc)})
            return
        except ParserInputError:
            db_path.unlink(missing_ok=True)
            self._send_json(
                HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "문서 인덱스를 구축할 수 없다."}
            )
            return
        except Exception:
            db_path.unlink(missing_ok=True)
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"error": "문서 인덱스 구축 중 내부 오류가 발생했다."},
            )
            return
        self._send_json(HTTPStatus.OK, payload)

    def _docindex_required_id(self, req: Mapping[str, Any], key: str) -> str | None:
        value = req.get(key)
        if isinstance(value, str) and (identifier := value.strip()):
            return identifier
        self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"`{key}`가 필요하다."})
        return None

    def _handle_docindex_provisions(self, req: dict[str, Any]) -> None:
        from autoetl.docindex import DocumentIndex

        db_path = self._resolve_docindex_db(req)
        if db_path is None:
            return
        doc_id = self._docindex_required_id(req, "doc_id")
        if doc_id is None:
            return
        try:
            with DocumentIndex(db_path) as index:
                if not index.has_document(doc_id):
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "문서를 찾을 수 없다."})
                    return
                tree = index.get_provision_tree(doc_id)
                references: dict[str, list[dict[str, Any]]] = {}
                for ref in index.list_provision_references(doc_id):
                    references.setdefault(ref.from_id, []).append(ref.model_dump(mode="json"))
            flat: list[dict[str, Any]] = []
            roots = [_serialise_provision_tree(node, references, flat) for node in tree]
        except Exception:
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "조항 조회 중 내부 오류가 발생했다."}
            )
            return
        self._send_json(HTTPStatus.OK, {"doc_id": doc_id, "provisions": flat, "tree": roots})

    def _handle_docindex_provision_dates(self, req: dict[str, Any]) -> None:
        index_id = str(req.get("index_id", "")).strip()
        with self.server.docindex_store.edit(index_id) as db_path:
            if db_path is None:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": _DOCINDEX_NOT_FOUND})
                return
            payload = self._edit_docindex_provision_dates(db_path, req)
        if payload is not None:
            self._send_json(HTTPStatus.OK, payload)

    def _edit_docindex_provision_dates(
        self, db_path: Path, req: dict[str, Any]
    ) -> dict[str, Any] | None:
        from autoetl.docindex import DocumentIndex

        provision_id = self._docindex_required_id(req, "provision_id")
        if provision_id is None:
            return None
        try:
            dates = _requested_provision_dates(req)
            with DocumentIndex(db_path) as index:
                edited = index.edit_provision_dates_with_details(provision_id, dates)
        except ValueError:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {
                    "error": (
                        "날짜는 YYYY-MM-DD 또는 null이어야 하고 종료일은 시작일보다 빠를 수 없다."
                    )
                },
            )
            return None
        except KeyError:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "조항을 찾을 수 없다."})
            return None
        except Exception:
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"error": "조항 날짜 변경 중 내부 오류가 발생했다."},
            )
            return None
        return {
            "provision": edited.provision.model_dump(mode="json"),
            "review_changed_provision_ids": edited.review_changed_provision_ids,
            "start_restore_source": edited.start_restore_source,
            **self._provision_download(db_path),
        }

    def _provision_download(self, db_path: Path) -> dict[str, str | None]:
        """Publish a download after the date edit has committed."""
        try:
            token = self.server.docindex_store.provision_snapshots.create(
                lambda target: _snapshot_sqlite(db_path, target)
            )
        except Exception:
            return {
                "download_token": None,
                "download_error": "날짜는 저장됐지만 내려받기 파일을 만들 수 없다.",
            }
        return {"download_token": token, "download_error": None}

    def _handle_docindex_query(self, req: dict[str, Any]) -> None:
        from autoetl.docindex import DocumentToolkit

        db_path = self._resolve_docindex_db(req)
        if db_path is None:
            return
        query_text = str(req.get("query", "")).strip()
        if not query_text:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "검색 질의(`query`)가 필요하다."})
            return
        try:
            top_k = max(1, min(20, int(req.get("top_k", 5))))
        except (TypeError, ValueError):
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "`top_k`는 정수여야 한다."})
            return
        doc_id_raw = req.get("doc_id")
        doc_id = (
            str(doc_id_raw).strip() if isinstance(doc_id_raw, str) and doc_id_raw.strip() else None
        )
        reranker_kind = str(req.get("reranker", "none") or "none").strip().lower()
        reranker_model = str(req.get("reranker_model", "") or "").strip()
        synonyms_raw = req.get("synonyms")
        synonyms: dict[str, list[str]] | None = None
        if isinstance(synonyms_raw, dict):
            synonyms = {
                str(k).strip(): (
                    [str(v).strip()]
                    if isinstance(v, str) and v.strip()
                    else [str(x).strip() for x in v if str(x).strip()]
                    if isinstance(v, list)
                    else []
                )
                for k, v in synonyms_raw.items()
                if str(k).strip()
            }
            synonyms = {k: v for k, v in synonyms.items() if v} or None
        elif isinstance(synonyms_raw, str) and synonyms_raw.strip():
            parsed_syn: dict[str, list[str]] = {}
            for entry in synonyms_raw.split(","):
                if "=" not in entry:
                    continue
                left, right = entry.split("=", 1)
                key = left.strip()
                vals = [v.strip() for v in right.split("|") if v.strip()]
                if key and vals:
                    parsed_syn.setdefault(key, []).extend(vals)
            synonyms = parsed_syn or None

        try:
            reranker_obj: Any = None
            if reranker_kind == "onnx":
                if not reranker_model:
                    self._send_json(
                        HTTPStatus.UNPROCESSABLE_ENTITY,
                        {
                            "error": "ONNX 리랭커 모델 파일 경로(`reranker_model`)가 필요하다.",
                            "error_code": "missing_reranker_model",
                        },
                    )
                    return
                try:
                    reranker_obj = self.server.docindex_store.get_onnx_reranker(reranker_model)
                except ParserInputError as exc:
                    self._send_json(
                        HTTPStatus.UNPROCESSABLE_ENTITY,
                        {"error": str(exc), "error_code": "reranker_error"},
                    )
                    return
            elif reranker_kind != "none":
                raise ParserInputError(
                    f"지원하지 않는 리랭커 유형이다: '{reranker_kind}' (지원: none, onnx)"
                )

            with DocumentToolkit(db_path, reranker=reranker_obj) as kit:
                pack = kit.search_documents(
                    query_text,
                    top_k=top_k,
                    doc_id=doc_id,
                    synonyms=synonyms,
                )
            self._send_json(HTTPStatus.OK, pack)
        except ParserInputError as exc:
            self._send_json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": str(exc)})
        except Exception:
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {
                    "error": (
                        "문서 검색 중 내부 오류가 발생했다(문서 본문 보호를 위해 상세 원문 생략)."
                    )
                },
            )

    def _handle_docindex_section(self, req: dict[str, Any]) -> None:
        from autoetl.docindex import DocumentToolkit

        db_path = self._resolve_docindex_db(req)
        if db_path is None:
            return
        section_id = str(req.get("section_id", "")).strip()
        if not section_id:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "`section_id`가 필요하다."})
            return
        try:
            with DocumentToolkit(db_path) as kit:
                content = kit.read_section(section_id)
            self._send_json(HTTPStatus.OK, content)
        except ParserInputError as exc:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
        except Exception:
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"error": "원문 섹션 조회 중 내부 오류가 발생했다."},
            )

    def _handle_docindex_table_sql(self, req: dict[str, Any]) -> None:
        from autoetl.docindex import DocumentToolkit

        db_path = self._resolve_docindex_db(req)
        if db_path is None:
            return
        table_uid = str(req.get("table_uid", "")).strip()
        sql = str(req.get("sql", "SELECT * FROM tbl LIMIT 50")).strip()
        if not table_uid:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "`table_uid`가 필요하다."})
            return
        try:
            with DocumentToolkit(db_path) as kit:
                result = kit.query_table(table_uid, sql)
            self._send_json(HTTPStatus.OK, result)
        except ParserInputError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        except Exception:
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"error": "표 SQL 실행 중 내부 오류가 발생했다."},
            )

    def _parse_schema_overrides(self, raw_overrides: Any) -> Any:
        from pydantic import ValidationError

        from autoetl.contracts import SchemaOverrideSpec

        if raw_overrides is None:
            return None
        if not isinstance(raw_overrides, dict):
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "컬럼 설정(`overrides`)은 JSON 객체 형식이어야 합니다."},
            )
            return False
        try:
            return SchemaOverrideSpec.model_validate(raw_overrides)
        except ValidationError:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {
                    "error": (
                        "DB 저장 항목 이름은 문자로 시작하고 문자·숫자·밑줄(_)만 사용할 수 "
                        "있으며 UTF-8 63바이트 이하여야 합니다(예: customer_id, 고객번호)."
                    )
                },
            )
            return False

    def _handle_analyze_tables(self, req: dict[str, Any]) -> None:
        from autoetl.contracts import Purpose
        from autoetl.core.db_loader import render_management_tables_ddl
        from autoetl.core.load_planner import render_analysis_report
        from autoetl.core.multi_analyze import analyze_tables
        from autoetl.core.multi_context import SUPPORTED_TABLE_EXTENSIONS
        from autoetl.core.pipeline import InputError

        raw_opts = req.get("options")
        opts_in: dict[str, Any] = raw_opts if isinstance(raw_opts, dict) else {}
        purpose_raw = str(opts_in.get("purpose", Purpose.OLTP.value) or Purpose.OLTP.value).lower()
        try:
            purpose = Purpose(purpose_raw)
        except ValueError:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": f"지원하지 않는 분석 목적(`purpose`)이다: '{purpose_raw}'"},
            )
            return
        decompose_strings = bool(opts_in.get("decompose_strings", True))
        try:
            name_style = _parse_name_style_options(opts_in)
        except ValueError as exc:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": f"지원하지 않는 이름 방식(`name_style`)이다: {exc}"},
            )
            return

        overrides_spec = self._parse_schema_overrides(req.get("overrides"))
        if overrides_spec is False:
            return

        session_id = str(req.get("session_id", "") or "").strip()
        raw_files = req.get("files")
        in_dir: Path | None = None

        if isinstance(raw_files, list) and raw_files:
            decoded_files: list[tuple[str, bytes]] = []
            total_bytes = 0
            seen_names: set[str] = set()
            allowed_exts = sorted(SUPPORTED_TABLE_EXTENSIONS)

            for idx, item in enumerate(raw_files):
                if not isinstance(item, dict):
                    self._send_json(
                        HTTPStatus.BAD_REQUEST,
                        {"error": "각 파일 항목은 `filename`과 `content_base64` 객체여야 한다."},
                    )
                    return
                filename = _normalize_upload_filename(item.get("filename", ""))
                b64_data = item.get("content_base64")
                if not filename or not isinstance(b64_data, str) or not b64_data:
                    self._send_json(
                        HTTPStatus.BAD_REQUEST,
                        {
                            "error": (
                                "각 항목에 파일명(`filename`)과 내용(`content_base64`)이 필요하다."
                            )
                        },
                    )
                    return
                ext = Path(filename).suffix.lower()
                if ext not in SUPPORTED_TABLE_EXTENSIONS:
                    self._send_json(
                        HTTPStatus.BAD_REQUEST,
                        {
                            "error": f"지원하지 않는 테이블 파일 형식이다: '{ext or '(없음)'}' "
                            f"(지원: {', '.join(allowed_exts)})"
                        },
                    )
                    return
                try:
                    fbytes = base64.b64decode(b64_data, validate=True)
                except ValueError:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": _BASE64_DECODE_ERROR})
                    return
                total_bytes += len(fbytes)
                if total_bytes > _MAX_UPLOAD_BYTES:
                    self._send_json(
                        HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                        {"error": "업로드 파일 합계 크기가 50MB 상한을 초과했다."},
                    )
                    return
                safe_name = filename
                if safe_name in seen_names:
                    safe_name = f"{idx + 1}_{filename}"
                seen_names.add(safe_name)
                decoded_files.append((safe_name, fbytes))

            session_id, in_dir = self.server.etl_session_store.create(decoded_files)
        elif session_id:
            in_dir = self.server.etl_session_store.get(session_id)
            if in_dir is None:
                self._send_json(
                    HTTPStatus.NOT_FOUND,
                    {"error": "분석 세션을 찾을 수 없습니다. 파일을 다시 올려 주세요."},
                )
                return
        else:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "분석할 테이블 파일 목록(`files`) 또는 `session_id`가 필요합니다."},
            )
            return

        t0 = time.perf_counter()
        try:
            with tempfile.TemporaryDirectory(prefix="autoetl_ui_tables_") as td:
                bundle_dir = Path(td) / "bundle"
                bundle = analyze_tables(
                    sources=[in_dir],
                    purpose=purpose,
                    decompose_strings=decompose_strings,
                    overrides=overrides_spec,
                    out_dir=bundle_dir,
                    name_style=name_style,
                )
                mgmt_ddl = render_management_tables_ddl("postgres")
                (bundle_dir / "management_tables.sql").write_text(mgmt_ddl, encoding="utf-8")
                bundle_id = self.server.bundle_store.put_zip(
                    bundle_dir,
                    "autoetl_multi_table_plan.zip",
                )
                report_md = render_analysis_report(bundle)

                payload: dict[str, Any] = {
                    "session_id": session_id,
                    "bundle_id": bundle_id,
                    "elapsed_seconds": round(time.perf_counter() - t0, 3),
                    "purpose": bundle.purpose.value,
                    "selected_candidate_id": bundle.load_plan.selected_candidate_id,
                    "tables": [tb.model_dump(mode="json") for tb in bundle.tables],
                    "relations": bundle.relations.model_dump(mode="json"),
                    "load_plan": bundle.load_plan.model_dump(mode="json"),
                    "management_ddl_sql": mgmt_ddl,
                    "analysis_report_markdown": report_md,
                    "warnings": list(bundle.warnings),
                }
            self._send_json(HTTPStatus.OK, payload)
        except (InputError, ValueError) as exc:
            self._send_json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": str(exc)})
        except Exception:
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {
                    "error": (
                        "다중 테이블 분석 중 내부 오류가 발생했다"
                        "(데이터 보호를 위해 상세 원문 생략)."
                    )
                },
            )

    def _has_local_masking_key(self) -> bool:
        from autoetl.core.errors import InputError
        from autoetl.security.masking_key import read_masking_key

        try:
            return read_masking_key() is not None
        except InputError:
            return False

    def _handle_masking_key_status(self) -> None:
        from autoetl.core.errors import InputError
        from autoetl.security.masking_key import read_masking_key

        try:
            key = read_masking_key()
            if key is None:
                self._send_json(HTTPStatus.OK, {"exists": False})
                return
            self._send_json(
                HTTPStatus.OK,
                {
                    "exists": True,
                    "key_id": key.key_id,
                    "created_at": key.created_at,
                    "has_permission_warning": bool(key.permission_warning),
                },
            )
        except InputError as exc:
            self._send_json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": str(exc)})
        except Exception:
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"error": "비밀 키 상태를 확인하는 중 내부 오류가 발생했다."},
            )

    def _handle_masking_key_export(self) -> None:
        from autoetl.core.errors import InputError
        from autoetl.security.masking_key import export_masking_key

        try:
            with tempfile.TemporaryDirectory(prefix="autoetl_ui_keyexport_") as td:
                dest = Path(td) / "masking_key.json"
                exported = export_masking_key(dest)
                data = dest.read_bytes()
            dl_name = f"autoetl_masking_key_{exported.key_id}.json"
            content_disp = _build_content_disposition(
                dl_name, Path(dl_name), "application/json; charset=utf-8"
            )
            self._send_bytes(
                HTTPStatus.OK,
                data,
                content_type="application/json; charset=utf-8",
                extra_headers={"Content-Disposition": content_disp},
            )
        except InputError as exc:
            msg = str(exc)
            status = (
                HTTPStatus.NOT_FOUND
                if msg == "마스킹 키 파일이 없습니다."
                else HTTPStatus.UNPROCESSABLE_ENTITY
            )
            self._send_json(status, {"error": msg})
        except Exception:
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"error": "비밀 키 백업 파일을 만드는 중 내부 오류가 발생했다."},
            )

    @staticmethod
    def _history_name(req: dict[str, Any], field: str = "name") -> str | None:
        """본문의 파일명(`name`/`filename`)을 정규화한다(비었거나 문자열이 아니면 `None`)."""
        raw_name = req.get(field)
        if not isinstance(raw_name, str):
            return None
        return _normalize_upload_filename(raw_name) or None

    @staticmethod
    def _history_version_id(value: object) -> str | None:
        """문자열 버전 id만 인정한다(빈 문자열·다른 형식이면 `None`)."""
        if isinstance(value, str) and value.strip():
            return value.strip()
        return None

    @staticmethod
    def _history_date(value: object) -> str | None:
        """`YYYY-MM-DD` 문자열이고 달력상 유효한 날짜면 그대로, 아니면 `None`.

        `date.fromisoformat`은 `YYYYMMDD` 같은 형식도 받으므로 먼저 모양을 확인한다.
        """
        from datetime import date

        if not isinstance(value, str) or _HISTORY_DATE_RE.fullmatch(value) is None:
            return None
        try:
            date.fromisoformat(value)
        except ValueError:
            return None
        return value

    @staticmethod
    def _history_start_date(value: object) -> str | None:
        """유효한 `YYYY-MM-DD`이면서 0001-01-02 이상인 적용 시작 날짜면 그대로, 아니면 `None`.

        같은 날 시작 규칙이 시작 하루 전 날짜를 쓰므로 0001-01-01은 이어 붙일 수 없다.
        """
        checked = _ParserUiRequestHandler._history_date(value)
        if checked is None or checked < _HISTORY_MIN_START_DATE:
            return None
        return checked

    @staticmethod
    def _history_public_version(version: Mapping[str, Any]) -> dict[str, Any]:
        """응답에 저장 폴더 기준 상대 파일 이름만 남기고 보관 경로 전체는 숨긴다.

        적용 기간(`effective_start_date`~`effective_end_date`)과 사용자가 정한 값인지
        나타내는 `effective_start_set`·`effective_end_set`은 그대로 실어 보낸다.
        """
        public = dict(version)
        stored = public.get("stored_file")
        public["stored_file"] = Path(stored).name if isinstance(stored, str) else ""
        return public

    def _history_versions_for(self, version_id: str) -> list[dict[str, Any]]:
        """`version_id`가 속한 이름의 버전 목록을 최신순 공개 형식으로 읽는다.

        저장소가 그 사이에 바뀌어 버전이 사라졌으면 빈 목록을 돌려준다.
        """
        for group in self.server.file_history_store.list()["names"]:
            if any(entry["version_id"] == version_id for entry in group["versions"]):
                return [self._history_public_version(entry) for entry in group["versions"]]
        return []

    def _history_internal_error(self) -> None:
        self._send_json(
            HTTPStatus.INTERNAL_SERVER_ERROR,
            {"error": "파일 이력 저장소를 처리하는 중 내부 오류가 발생했다."},
        )

    def _history_unusable_error(self) -> None:
        """저장소가 이력 폴더를 읽거나 쓰지 못했을 때(OSError) 원인을 단정하지 않고 409로 알린다.

        디스크 공간 부족·권한 문제로도 `OSError`가 나므로 `files` 폴더 문제로만 말하지 않는다.
        """
        self._send_json(
            HTTPStatus.CONFLICT,
            {
                "error": (
                    "파일 이력 폴더를 읽거나 쓸 수 없어요. "
                    "폴더 위치와 권한, 남은 공간을 확인한 뒤 다시 시도해 주세요."
                )
            },
        )

    def _handle_history_list(self) -> None:
        try:
            listing = self.server.file_history_store.list()
        except OSError:
            self._history_unusable_error()
            return
        except Exception:
            self._history_internal_error()
            return
        self._send_json(
            HTTPStatus.OK,
            {
                "names": [
                    {
                        **group,
                        "versions": [
                            self._history_public_version(entry) for entry in group["versions"]
                        ],
                    }
                    for group in listing["names"]
                ],
                "policy": listing["policy"],
                "broken_index_copies": listing["broken_index_copies"],
            },
        )

    def _handle_history_usage(self) -> None:
        try:
            usage = self.server.file_history_store.usage()
        except OSError:
            self._history_unusable_error()
            return
        except Exception:
            self._history_internal_error()
            return
        self._send_json(HTTPStatus.OK, dict(usage))

    def _handle_history_add(self, req: dict[str, Any]) -> None:
        filename = self._history_name(req, "filename")
        b64_data = req.get("content_base64")
        if filename is None or not isinstance(b64_data, str) or not b64_data:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "파일명(`filename`)과 파일 내용(`content_base64`)이 필요하다."},
            )
            return
        # 본문을 디코딩하기 전에 적용 시작 날짜를 먼저 확인한다.
        raw_start = req.get("effective_start_date")
        effective_start_date: str | None = None
        if raw_start is not None:
            effective_start_date = self._history_start_date(raw_start)
            if effective_start_date is None:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "error": (
                            "`effective_start_date`는 0001-01-02 이후의 `YYYY-MM-DD` "
                            "날짜 문자열이어야 한다."
                        )
                    },
                )
                return
        # 디코딩 전에 알 수 있는 최대 크기(줄바꿈 없는 Base64는 3바이트당 4글자)로 먼저 거절한다.
        if len(b64_data) > 4 * ((_MAX_UPLOAD_BYTES + 2) // 3):
            max_mb = _MAX_UPLOAD_BYTES // (1024 * 1024)
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": f"업로드 파일 크기가 {max_mb}MB 상한을 초과했다."},
            )
            return
        try:
            data = base64.b64decode(b64_data, validate=True)
        except ValueError:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": _BASE64_DECODE_ERROR})
            return
        if len(data) > _MAX_UPLOAD_BYTES:
            max_mb = _MAX_UPLOAD_BYTES // (1024 * 1024)
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": f"업로드 파일 크기가 {max_mb}MB 상한을 초과했다."},
            )
            return
        try:
            info = self.server.file_history_store.add(
                filename, data, effective_start_date=effective_start_date
            )
        except ValueError:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "파일 이력에 추가할 수 없는 값이다."})
            return
        except OSError:
            self._history_unusable_error()
            return
        except Exception:
            self._history_internal_error()
            return
        self._send_json(HTTPStatus.OK, {"version": self._history_public_version(dict(info))})

    def _handle_history_get(self, req: dict[str, Any]) -> None:
        name = self._history_name(req)
        if name is None:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "파일명(`name`)이 필요하다."})
            return
        insert_date_ms = req.get("insert_date_ms")
        # `True`/`False`는 int의 하위형이므로 정수로 받지 않는다.
        if insert_date_ms is not None and (type(insert_date_ms) is not int or insert_date_ms < 0):
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "`insert_date_ms`는 0 이상의 정수여야 한다."},
            )
            return
        raw_as_of = req.get("as_of")
        as_of: str | None = None
        if raw_as_of is not None:
            as_of = self._history_date(raw_as_of)
            if as_of is None:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {"error": "`as_of`는 `YYYY-MM-DD` 날짜 문자열이어야 한다."},
                )
                return
        try:
            found = self.server.file_history_store.get(name, insert_date_ms, as_of)
        except ValueError:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "파일 이력 조회 값이 올바르지 않다."})
            return
        except OSError:
            self._history_unusable_error()
            return
        except Exception:
            self._history_internal_error()
            return
        if found is None:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "요청한 파일 이력을 찾을 수 없다."})
            return
        version, data = found
        self._send_json(
            HTTPStatus.OK,
            {
                "version": self._history_public_version(dict(version)),
                "content_base64": base64.b64encode(data).decode("ascii"),
            },
        )

    def _handle_history_effective(self, req: dict[str, Any]) -> None:
        """버전의 적용 시작·끝 날짜를 고정하거나(`null`이면) 자동 계산으로 되돌린다.

        키가 없는 값은 그대로 두고, 문자열은 그 날짜로 고정한다. 성공하면 바뀐 버전이 속한
        이름의 버전 목록 전체를 돌려줘 다른 버전의 자동 끝 날짜 변화까지 한 번에 보낸다.
        """
        from autoetl.ui.file_history import UNSET, Unset

        version_id = self._history_version_id(req.get("version_id"))
        if version_id is None:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "버전 id(`version_id`)가 필요하다."})
            return
        start: str | Unset | None = UNSET
        end: str | Unset | None = UNSET
        for field in ("start", "end"):
            if field not in req:
                continue
            raw = req[field]
            value: str | None = None
            if raw is not None:
                # `null`은 자동 계산으로 되돌린다는 뜻이므로 그대로 `None`을 넘긴다.
                if field == "start":
                    value = self._history_start_date(raw)
                else:
                    value = self._history_date(raw)
                if value is None:
                    label = "시작" if field == "start" else "끝"
                    detail = (
                        "0001-01-02 이후의 `YYYY-MM-DD`" if field == "start" else "`YYYY-MM-DD`"
                    )
                    self._send_json(
                        HTTPStatus.BAD_REQUEST,
                        {"error": f"적용 {label} 날짜는 {detail} 형식이어야 한다."},
                    )
                    return
            if field == "start":
                start = value
            else:
                end = value
        # 끝 날짜가 시작 날짜보다 빠른지는 저장소가 잠금 안에서 판단해 `ValueError`를 올린다.
        # 저장된 시작 날짜를 여기서 미리 읽어 비교하면 `null`(자동 계산으로 되돌리기) 요청과
        # 어긋나거나, 잠금 밖에서 읽은 값으로 잘못 거절할 수 있다.
        try:
            changed = self.server.file_history_store.set_effective(version_id, start=start, end=end)
        except ValueError:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "적용 끝 날짜가 시작 날짜보다 빠르거나 쓸 수 없는 날짜이다."},
            )
            return
        except OSError:
            self._history_unusable_error()
            return
        except Exception:
            self._history_internal_error()
            return
        if not changed:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "요청한 파일 이력을 찾을 수 없다."})
            return
        try:
            versions = self._history_versions_for(version_id)
        except OSError:
            self._history_unusable_error()
            return
        except Exception:
            self._history_internal_error()
            return
        self._send_json(HTTPStatus.OK, {"versions": versions})

    def _handle_history_pin(self, req: dict[str, Any]) -> None:
        name = self._history_name(req)
        if name is None:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "파일명(`name`)이 필요하다."})
            return
        raw_version_id = req.get("version_id")
        version_id: str | None = None
        if raw_version_id is not None:
            version_id = self._history_version_id(raw_version_id)
            if version_id is None:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {"error": "`version_id`는 문자열이거나 null이어야 한다."},
                )
                return
        try:
            self.server.file_history_store.set_pinned(name, version_id)
        except ValueError:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "지정한 파일에 고정할 수 있는 버전이 아니다."},
            )
            return
        except OSError:
            self._history_unusable_error()
            return
        except Exception:
            self._history_internal_error()
            return
        self._send_json(HTTPStatus.OK, {"name": name, "pinned": version_id})

    def _handle_history_policy(self, req: dict[str, Any]) -> None:
        policy = req.get("policy")
        if policy not in ("latest", "oldest"):
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "`policy`는 `latest` 또는 `oldest`여야 한다."},
            )
            return
        try:
            self.server.file_history_store.set_policy(policy)
        except ValueError:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "`policy`는 `latest` 또는 `oldest`여야 한다."},
            )
            return
        except OSError:
            self._history_unusable_error()
            return
        except Exception:
            self._history_internal_error()
            return
        self._send_json(HTTPStatus.OK, {"policy": policy})

    def _handle_history_delete(self, req: dict[str, Any]) -> None:
        version_id = req.get("version_id")
        if not isinstance(version_id, str) or not version_id.strip():
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "삭제할 버전 id(`version_id`)가 필요하다."},
            )
            return
        try:
            deleted = self.server.file_history_store.delete(version_id)
        except ValueError:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "삭제할 버전 id가 올바르지 않다."})
            return
        except OSError:
            self._history_unusable_error()
            return
        except Exception:
            self._history_internal_error()
            return
        self._send_json(HTTPStatus.OK, {"deleted": deleted})

    def _handle_history_delete_all(self, _req: dict[str, Any]) -> None:
        try:
            self.server.file_history_store.delete_all()
        except OSError:
            self._history_unusable_error()
            return
        except Exception:
            self._history_internal_error()
            return
        self._send_json(HTTPStatus.OK, {})

    # 자료 폴더 ------------------------------------------------------------

    def _handle_folder_view(self) -> None:
        """자료 폴더의 지금 모습을 돌려준다."""
        watcher = self.server.folder_watcher
        if watcher is None:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": _FOLDER_NOT_WATCHED})
            return
        self._send_json(HTTPStatus.OK, watcher.view())

    def _handle_folder_action(self, req: dict[str, Any]) -> None:
        """화면에서 시킨 일을 하고, 물어본 것이나 그 뒤의 모습을 돌려준다."""
        watcher = self.server.folder_watcher
        if watcher is None:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": _FOLDER_NOT_WATCHED})
            return
        act = FOLDER_ACTIONS[self.path.split("?", 1)[0].rsplit("/", 1)[-1]]
        try:
            found = act(watcher, req)
            self._send_json(HTTPStatus.OK, watcher.view() if found is None else found)
        except InputError as exc:
            self._send_json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": str(exc)})
        except Exception:
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"error": "자료 폴더를 정리하는 중 내부 오류가 발생했다."},
            )

    def _handle_etl_load_db(self, req: dict[str, Any]) -> None:
        from autoetl.contracts import Purpose
        from autoetl.core.db_loader import (
            inspect_db_catalog,
            load_tables,
            render_management_tables_ddl,
        )
        from autoetl.core.pipeline import InputError

        session_id = str(req.get("session_id", "") or "").strip()
        in_dir = self.server.etl_session_store.get(session_id)
        if in_dir is None:
            self._send_json(
                HTTPStatus.NOT_FOUND,
                {"error": "분석 세션을 찾을 수 없습니다. 파일을 먼저 분석해 주세요."},
            )
            return

        db_engine = str(req.get("db_engine", "sqlite") or "sqlite").strip().lower()
        if db_engine not in {"sqlite", "duckdb"}:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "웹 UI DB 파일 생성은 `sqlite` 또는 `duckdb` 엔진만 지원합니다."},
            )
            return

        raw_opts = req.get("options")
        opts_in: dict[str, Any] = raw_opts if isinstance(raw_opts, dict) else {}
        purpose_raw = str(opts_in.get("purpose", Purpose.OLTP.value) or Purpose.OLTP.value).lower()
        try:
            purpose = Purpose(purpose_raw)
        except ValueError:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": f"지원하지 않는 분석 목적(`purpose`)이다: '{purpose_raw}'"},
            )
            return
        decompose_strings = bool(opts_in.get("decompose_strings", True))
        try:
            name_style = _parse_name_style_options(opts_in)
        except ValueError as exc:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": f"지원하지 않는 이름 방식(`name_style`)이다: {exc}"},
            )
            return
        notes = str(req.get("notes", "") or "").strip()[:300]

        overrides_spec = self._parse_schema_overrides(req.get("overrides"))
        if overrides_spec is False:
            return

        ext = "sqlite" if db_engine == "sqlite" else "duckdb"
        content_type = (
            "application/vnd.sqlite3" if db_engine == "sqlite" else "application/octet-stream"
        )
        dl_name = f"autoetl_data.{ext}"

        try:
            had_key_before = self._has_local_masking_key()
            with tempfile.TemporaryDirectory(prefix="autoetl_ui_dbload_") as td:
                db_file = Path(td) / dl_name
                _bundle, load_res = load_tables(
                    sources=[in_dir],
                    db_path=db_file,
                    engine=db_engine,
                    purpose=purpose,
                    decompose_strings=decompose_strings,
                    overrides=overrides_spec,
                    notes=notes,
                    name_style=name_style,
                )
                catalog = inspect_db_catalog(db_file, engine=db_engine, limit=50)
                download_token = (
                    self.server.bundle_store.put_file(
                        db_file,
                        dl_name,
                        content_type=content_type,
                    )
                    if db_file.is_file()
                    else None
                )
            has_key_after = self._has_local_masking_key()
            explicit_created = getattr(load_res, "masking_key_created", None)
            if isinstance(explicit_created, bool):
                masking_key_created = explicit_created
            else:
                has_created_warning = any("비밀 키를 만들었습니다" in w for w in load_res.warnings)
                masking_key_created = (not had_key_before) and has_key_after and has_created_warning
            masking_key_available = has_key_after
            load_payload = load_res.model_dump(mode="json", exclude={"db_target"})
            raw_warnings = load_payload.get("warnings")
            if isinstance(raw_warnings, list):
                load_payload["warnings"] = [_sanitize_load_warning(str(w)) for w in raw_warnings]
            catalog_payload = {k: v for k, v in catalog.items() if k != "db_target"}
            self._send_json(
                HTTPStatus.OK,
                {
                    "download_token": download_token,
                    "download_filename": dl_name,
                    "load_result": load_payload,
                    "catalog": catalog_payload,
                    "management_ddl_sql": render_management_tables_ddl(db_engine),
                    "masking_key_created": masking_key_created,
                    "masking_key_available": masking_key_available,
                },
            )
        except (InputError, ValueError) as exc:
            self._send_json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": str(exc)})
        except Exception:
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {
                    "error": (
                        "DB 저장 중 내부 오류가 발생했습니다(데이터 보호를 위해 상세 원문 생략)."
                    )
                },
            )

    def _handle_parse(self, req: dict[str, Any]) -> None:
        filename = _normalize_upload_filename(req.get("filename", ""))
        b64_data = req.get("content_base64")
        raw_opts = req.get("options")
        opts_in: dict[str, Any] = raw_opts if isinstance(raw_opts, dict) else {}

        if not filename or not isinstance(b64_data, str) or not b64_data:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "파일명(`filename`)과 파일 내용(`content_base64`)이 필요하다."},
            )
            return

        ext = Path(filename).suffix.lower()
        if ext not in supported_extensions():
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {
                    "error": f"지원하지 않는 파일 형식이다: '{ext or '(없음)'}' "
                    f"(지원: {', '.join(supported_extensions())})"
                },
            )
            return

        try:
            file_bytes = base64.b64decode(b64_data, validate=True)
        except ValueError:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": _BASE64_DECODE_ERROR})
            return

        if len(file_bytes) > _MAX_UPLOAD_BYTES:
            self._send_json(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                {"error": "업로드 파일 크기가 50MB 상한을 초과했다."},
            )
            return

        t0 = time.perf_counter()
        try:
            pages_spec = opts_in.get("pages")
            pages = parse_page_selection(str(pages_spec)) if pages_spec else None
            include_comments = bool(opts_in.get("include_comments", True))
            extract_crops = bool(opts_in.get("extract_crops", True))
            include_chunks = bool(opts_in.get("include_chunks", True))
            raw_chunk_max = opts_in.get("chunk_max_chars", 1500)
            raw_chunk_overlap = opts_in.get("chunk_overlap", 150)
            try:
                chunk_max_val = 1500 if raw_chunk_max is None else int(raw_chunk_max)
                chunk_overlap_val = 150 if raw_chunk_overlap is None else int(raw_chunk_overlap)
            except (TypeError, ValueError) as exc:
                raise ParserInputError(
                    "청크 옵션(`chunk_max_chars`, `chunk_overlap`)은 정수여야 한다."
                ) from exc
            chunk_max = max(200, min(20000, chunk_max_val))
            chunk_overlap = max(0, min(2000, chunk_overlap_val))
            layout_kind = str(opts_in.get("layout_detector", "none") or "none").lower()
            if layout_kind not in ("none", "heuristic"):
                layout_kind = "none"
            layout_detector = (
                create_layout_detector("heuristic") if layout_kind == "heuristic" else None
            )
            provided_vision = _provided_vision_from_options(opts_in)
            replaced_bundle_id = _replaced_bundle_from_options(opts_in)

            parse_opts = ParseOptions(
                pages=pages,
                extract_crops=extract_crops,
                include_comments=include_comments,
            )
            chunk_opts = ChunkOptions(max_chars=chunk_max, overlap_chars=chunk_overlap)

            with tempfile.TemporaryDirectory(prefix="autoetl_ui_req_") as td:
                td_path = Path(td)
                src_path = td_path / filename
                src_path.write_bytes(file_bytes)
                bundle_dir = td_path / "bundle"

                doc, _manifest = parse_and_export(
                    src_path,
                    bundle_dir,
                    options=parse_opts,
                    layout_detector=layout_detector,
                    include_chunks=include_chunks,
                    chunk_options=chunk_opts,
                    provided_vision=provided_vision,
                )

                bundle_id = self.server.bundle_store.put_zip(
                    bundle_dir,
                    f"{src_path.stem}_autoetl_bundle.zip",
                    replaces=replaced_bundle_id,
                )

                chunks = chunk_document(doc, options=chunk_opts) if include_chunks else []
                tables_out: list[dict[str, Any]] = [
                    {
                        "table_id": t.table_id,
                        "page": t.page,
                        "caption": t.caption,
                        "strategy": t.strategy.value,
                        "row_count": t.row_count,
                        "col_count": t.col_count,
                        "header_row_count": t.header_row_count,
                        "has_merged_cells": t.has_merged_cells,
                        "headers": t.headers,
                        "rows": t.rows,
                        "cells": [
                            {
                                "row": c.row,
                                "col": c.col,
                                "row_span": c.row_span,
                                "col_span": c.col_span,
                                "text": c.text,
                                "is_header": c.is_header,
                            }
                            for c in t.cells
                        ],
                        "csv": _table_to_csv_text(t.headers, t.rows),
                        "markdown": render_table_markdown(t),
                    }
                    for t in doc.tables
                ]

                hf_count = 0
                hf_samples: list[str] = []
                hf_seen: set[str] = set()
                for parsed_page in doc.pages:
                    for blk in parsed_page.header_footer_blocks:
                        hf_count += 1
                        cleaned = " ".join(blk.text.split()).strip()
                        if cleaned and cleaned not in hf_seen:
                            hf_seen.add(cleaned)
                            hf_samples.append(cleaned)

                visuals_out: list[dict[str, Any]] = []
                for v in doc.visual_regions:
                    data_url: str | None = None
                    if v.crop_path:
                        cp = Path(v.crop_path)
                        if not cp.is_file():
                            cp = bundle_dir / v.crop_path
                        if cp.is_file() and cp.stat().st_size <= _MAX_INLINE_CROP_BYTES:
                            mime = _MIME_BY_EXT.get(cp.suffix.lower())
                            if mime:
                                b64_img = base64.b64encode(cp.read_bytes()).decode("ascii")
                                data_url = f"data:{mime};base64,{b64_img}"
                    visuals_out.append(
                        {
                            "region_id": v.region_id,
                            "page": v.page,
                            "element_kind": v.element_kind.value,
                            "recommended_strategy": v.recommended_strategy.value,
                            "reason": v.reason,
                            "caption": v.caption,
                            "crop_status": v.crop_status.value,
                            "image_data_url": data_url,
                        }
                    )

                response_payload: dict[str, Any] = {
                    "bundle_id": bundle_id,
                    "elapsed_seconds": round(time.perf_counter() - t0, 3),
                    "document": doc.document.model_dump(mode="json"),
                    "routing_plan": doc.routing_plan.model_dump(mode="json"),
                    "markdown": render_document_markdown(doc),
                    "routing_report_markdown": render_routing_report_markdown(doc.routing_plan),
                    "tables": tables_out,
                    "chunks": [c.model_dump(mode="json") for c in chunks],
                    "visuals": visuals_out,
                    "header_footer": {
                        "removed_count": hf_count,
                        "samples": hf_samples[:5],
                    },
                    "warnings": list(doc.warnings),
                }

            self._send_json(HTTPStatus.OK, response_payload)
        except ParserInputError as exc:
            self._send_json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": str(exc)})
        except Exception:
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {
                    "error": (
                        "문서 파싱 중 내부 오류가 발생했다(문서 본문 보호를 위해 상세 원문 생략)."
                    )
                },
            )


class LocalParserUiServer:
    """컨텍스트 매니저로 수명 주기를 관리하는 Auto Parser 로컬 웹 UI 서버.

    보안상 루프백(127.0.0.1/localhost/::1) 바인딩만 허용하며, 그 외 호스트로 바인딩하려 하면
    `ParserInputError`로 거절한다.
    """

    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = DEFAULT_PORT,
        access_token: str | None = None,
    ) -> None:
        if host not in _LOOPBACK_HOSTS:
            raise ParserInputError(
                f"로컬 웹 UI는 보안상 루프백(127.0.0.1/localhost) 바인딩만 기본 허용한다: '{host}'"
            )
        self._access_token = _resolve_access_token(access_token)
        self._httpd = _ParserUiHttpServer(
            (host, port), _ParserUiRequestHandler, access_token=self._access_token
        )
        self._thread: threading.Thread | None = None

    @property
    def host(self) -> str:
        return str(self._httpd.server_address[0])

    @property
    def port(self) -> int:
        return int(self._httpd.server_address[1])

    @property
    def access_token(self) -> str:
        """이 서버 인스턴스의 접근 토큰(로그인 주소·쿠키·헤더에 쓰는 값)."""
        return self._access_token

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def watch_folder(self) -> None:
        """자료 폴더를 뒤에서 살피기 시작한다. 처음이면 기본 폴더를 만든다."""
        from autoetl.folder.watch import FolderWatcher

        self._httpd.folder_watcher = FolderWatcher()
        self._httpd.folder_watcher.start()

    def start_background(self) -> str:
        self._thread = threading.Thread(
            target=self._httpd.serve_forever,
            kwargs={"poll_interval": 0.2},
            daemon=True,
        )
        self._thread.start()
        return self.url

    def serve_forever(self) -> None:
        self._httpd.serve_forever()

    def close(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            self._httpd.shutdown()
        self._httpd.server_close()
        if self._thread is not None:
            self._thread.join(timeout=3.0)

    def __enter__(self) -> LocalParserUiServer:
        self.start_background()
        return self

    def __exit__(self, *args: object) -> None:
        self.close()


def create_ui_server(
    *,
    host: str = "127.0.0.1",
    port: int = DEFAULT_PORT,
    access_token: str | None = None,
) -> LocalParserUiServer:
    """백그라운드 테스트 또는 인터랙티브 실행용 `LocalParserUiServer` 인스턴스를 생성한다."""
    return LocalParserUiServer(host=host, port=port, access_token=access_token)


def _remove_quietly(path: str | None) -> None:
    """임시 리디렉션 파일을 지운다. 이미 지워졌거나 권한이 없어도 예외를 내지 않는다."""
    if not path:
        return
    with contextlib.suppress(FileNotFoundError, PermissionError, OSError):
        Path(path).unlink()


def _open_browser_without_exposing_url(login_url: str) -> str | None:
    """토큰이 든 주소를 프로세스 인자로 넘기지 않고 브라우저로 연다.

    토큰이 든 주소를 `webbrowser.open`에 그대로 넘기면 같은 PC의 다른 계정도 프로세스
    목록에서 토큰을 볼 수 있다. 그래서 토큰이 든 주소로 즉시 이동하는 `file:` 주소만
    넘기고, 만든 임시 HTML 파일은 잠시 뒤(`threading.Timer`) 지운다.

    Returns:
        만든 임시 파일 경로(정리용). 파일을 만들지 못했으면 `None`.
    """
    redirect_html = (
        '<!doctype html><html><head><meta charset="utf-8">'
        f'<meta http-equiv="refresh" content="0;url={html.escape(login_url, quote=True)}">'
        f"<script>location.replace({json.dumps(login_url)});</script>"
        "</head><body></body></html>"
    )
    try:
        fd, path = tempfile.mkstemp(prefix="autoetl-ui-", suffix=".html")
    except OSError:
        return None
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(redirect_html)
    except OSError:
        _remove_quietly(path)
        return None
    webbrowser.open(Path(path).as_uri())
    timer = threading.Timer(30, _remove_quietly, args=(path,))
    timer.daemon = True
    timer.start()
    return path


def _start_on(host: str, port: int | None, access_token: str | None) -> LocalParserUiServer:
    if port is not None:
        return LocalParserUiServer(host=host, port=port, access_token=access_token)
    try:
        return LocalParserUiServer(host=host, port=DEFAULT_PORT, access_token=access_token)
    except OSError:
        return LocalParserUiServer(host=host, port=0, access_token=access_token)


def serve_ui(
    *,
    host: str = "127.0.0.1",
    port: int | None = None,
    open_browser: bool = True,
    access_token: str | None = None,
) -> None:
    """`autoetl ui` CLI용 포그라운드 로컬 웹 UI 서버를 기동한다.

    켜져 있는 동안 자료 폴더를 살펴 새 파일을 저절로 넣는다.

    `port`를 정하지 않으면 `DEFAULT_PORT`에서 열고, 거기서 열 수 없으면(이미 켜 둔 화면이
    있을 때 등) 빈 포트에서 연다.
    """
    srv = _start_on(host, port, access_token)
    srv.watch_folder()
    login_url = f"{srv.url}/?token={srv.access_token}"
    # 다른 프로그램이 출력을 이어받아 주소를 읽을 때도 바로 보이게 한다.
    print(f"Auto Parser 로컬 웹 UI 실행 중: {login_url} (종료: Ctrl+C)", flush=True)
    redirect_file = _open_browser_without_exposing_url(login_url) if open_browser else None
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n로컬 웹 UI 서버를 종료합니다.")
    finally:
        _remove_quietly(redirect_file)
        srv.close()


__all__ = [
    "LocalParserUiServer",
    "create_ui_server",
    "serve_ui",
]
