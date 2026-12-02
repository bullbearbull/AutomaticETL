"""개발용 오류 보고(Sentry). 기본으로 꺼져 있다.

환경 변수 `AUTOETL_SENTRY_DSN`을 줄 때만 켜진다. 값이 없으면 `sentry_sdk`를 불러오지도 않고
네트워크도 쓰지 않는다. `SENTRY_DSN`처럼 Sentry가 원래 읽는 환경 변수만으로는 켜지지 않는다.

이 앱은 로컬 문서·데이터를 다루므로, 켜진 경우에도 보내기 전에 다음을 지운다.

- 예외 메시지: 파일 경로·셀 값이 f-string으로 들어가므로 `[redacted]`로 바꾼다.
- 스택 프레임의 지역 변수와 절대 경로, autoetl 밖 코드의 원문 줄
- 사용자·요청·breadcrumb·extra·설치 모듈 목록 등 허용 목록에 없는 항목
- 호스트 이름(`server_name`은 고정값 `autoetl`)

남는 것은 예외 종류, 스택(모듈·파일 이름·함수·줄 번호, autoetl 코드 줄), autoetl 버전,
Python 버전, 실행 환경 이름(`AUTOETL_SENTRY_ENVIRONMENT`, 기본 `development`), 보고 위치
태그(`where`)다. 다른 태그와 fingerprint는 지운다.

앱은 내부 오류의 상세 원문을 사용자에게 숨기고 일반 문구만 보여 준다. 그 자리에서
`report_current_exception()`을 불러 처리 중인 예외를 보낸다. 보고가 실패해도 앱 동작은 그대로다.
"""

from __future__ import annotations

import contextlib
import ntpath
import os
import posixpath
import sys
import threading
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from autoetl import __version__

if TYPE_CHECKING:
    from sentry_sdk._types import DataCollectionUserOptions

DSN_ENV = "AUTOETL_SENTRY_DSN"
ENVIRONMENT_ENV = "AUTOETL_SENTRY_ENVIRONMENT"
REDACTED = "[redacted]"

_SERVER_NAME = "autoetl"
_DEFAULT_ENVIRONMENT = "development"
_OWN_PACKAGE = "autoetl"

_KEPT_EVENT_KEYS = frozenset(
    {
        "event_id",
        "timestamp",
        "level",
        "platform",
        "sdk",
        "release",
        "environment",
        "exception",
    }
)
_KEPT_TAG_KEYS = ("where",)
_KEPT_RUNTIME_KEYS = ("name", "version")
_KEPT_MECHANISM_KEYS = frozenset(
    {"type", "handled", "exception_id", "parent_id", "source", "is_exception_group"}
)
_KEPT_FRAME_KEYS = ("filename", "module", "function", "lineno", "in_app")
_SOURCE_LINE_KEYS = ("pre_context", "context_line", "post_context")


class _ReporterState:
    """오류 보고가 켜졌는지, 켤 때 쓴 DSN, 켜기·끄기를 한 번에 하나만 하도록 막는 잠금."""

    def __init__(self) -> None:
        self.enabled = False
        self.dsn = ""
        self.lock = threading.Lock()


_STATE = _ReporterState()


def is_enabled() -> bool:
    """오류 보고가 켜져 있는지 돌려준다."""
    return _STATE.enabled


def init_error_reporting(
    environ: Mapping[str, str] | None = None,
    *,
    transport: Any = None,
) -> bool:
    """`AUTOETL_SENTRY_DSN`이 있을 때만 오류 보고를 켠다. 켜졌으면 `True`.

    이미 켜진 뒤 다시 부를 때 DSN이 없어졌으면 끄고, 바뀌었으면 이전 연결을 닫고 새 DSN으로
    다시 켠다(같은 프로세스에서 이전 Sentry 프로젝트로 계속 보내지 않게).
    `transport`는 테스트에서 실제로 보내지 않고 이벤트를 받아 보기 위한 자리다.
    DSN이 잘못됐거나 `sentry-sdk`가 없으면 짧은 안내만 stderr에 쓰고 꺼진 채로 둔다
    (DSN 값은 출력하지 않는다).
    """
    env = os.environ if environ is None else environ
    dsn = env.get(DSN_ENV, "").strip()
    if not dsn and not _STATE.enabled:
        return False
    with _STATE.lock:
        if _STATE.enabled:
            if _STATE.dsn == dsn:
                return True
            # DSN이 없어졌거나 바뀌었다: 이전 프로젝트로 더 보내지 않게 기다리지 않고 닫는다.
            _close_locked(flush=False)
        if not dsn:
            return False
        try:
            import sentry_sdk
            from sentry_sdk.integrations.atexit import AtexitIntegration
            from sentry_sdk.integrations.dedupe import DedupeIntegration
            from sentry_sdk.integrations.excepthook import ExcepthookIntegration
        except ImportError:
            print(
                f"{DSN_ENV}가 설정됐지만 sentry-sdk가 설치되지 않아 오류 보고를 켜지 않는다"
                "(`pip install 'autoetl[error-reporting]'` 또는 `uv sync`).",
                file=sys.stderr,
            )
            return False
        environment = env.get(ENVIRONMENT_ENV, "").strip() or _DEFAULT_ENVIRONMENT
        try:
            sentry_sdk.init(
                dsn=dsn,
                release=f"autoetl@{__version__}",
                environment=environment,
                server_name=_SERVER_NAME,
                data_collection=_data_collection(),
                max_breadcrumbs=0,
                max_request_body_size="never",
                auto_session_tracking=False,
                send_client_reports=False,
                default_integrations=False,
                auto_enabling_integrations=False,
                integrations=[
                    AtexitIntegration(callback=_quiet_atexit),
                    DedupeIntegration(),
                    ExcepthookIntegration(),
                ],
                before_send=_before_send,
                transport=transport,
            )
        except Exception:
            print(
                f"{DSN_ENV} 값으로 오류 보고를 켜지 못했다. 오류 보고 없이 계속한다.",
                file=sys.stderr,
            )
            return False
        _STATE.enabled = True
        _STATE.dsn = dsn
        return True


def shutdown_error_reporting() -> None:
    """남은 보고를 보내고 오류 보고를 끈다(켜져 있지 않으면 아무 일도 하지 않는다)."""
    with _STATE.lock:
        if _STATE.enabled:
            _close_locked(flush=True)


def _close_locked(*, flush: bool) -> None:
    """`_STATE.lock`을 쥔 채로 부른다. 오류 보고를 끄고 SDK 연결을 닫는다.

    `flush`가 참이면 남은 보고를 최대 2초 동안 보낸 뒤 닫고, 거짓이면 기다리지 않고 닫는다.
    닫기에 실패해도 꺼진 뒤 SDK에 남은 이벤트는 `_before_send`가 버린다.
    """
    _STATE.enabled = False
    _STATE.dsn = ""
    with contextlib.suppress(Exception):
        import sentry_sdk

        sentry_sdk.get_client().close(timeout=2.0 if flush else 0.0)


def report_current_exception(where: str, *, ignore: tuple[type[BaseException], ...] = ()) -> None:
    """지금 `except` 블록에서 처리 중인 예외를 보낸다(켜져 있을 때만).

    `where`는 보고 위치를 가리키는 고정 문자열(예: `cli.analyze`, `ui`)이다. 사용자 입력을
    넣지 않는다. `ignore`에 든 종류의 예외는 보내지 않는다. 보고가 실패해도 예외를 밖으로
    내보내지 않는다.
    """
    if not _STATE.enabled:
        return
    exc = sys.exc_info()[1]
    if exc is None or isinstance(exc, ignore):
        return
    with contextlib.suppress(Exception):
        import sentry_sdk

        with sentry_sdk.new_scope() as scope:
            scope.set_tag("where", where)
            sentry_sdk.capture_exception(exc)


def scrub_event(event: Mapping[str, Any]) -> dict[str, Any]:
    """Sentry 이벤트에서 허용 목록의 항목만 남기고 예외 메시지·경로·변수를 지운 사본을 만든다."""
    cleaned: dict[str, Any] = {k: v for k, v in event.items() if k in _KEPT_EVENT_KEYS}
    cleaned["server_name"] = _SERVER_NAME
    runtime = _mapping(_mapping(event.get("contexts")).get("runtime"))
    kept_runtime = {k: runtime[k] for k in _KEPT_RUNTIME_KEYS if isinstance(runtime.get(k), str)}
    if kept_runtime:
        cleaned["contexts"] = {"runtime": kept_runtime}
    tags = _mapping(event.get("tags"))
    kept_tags = {k: tags[k] for k in _KEPT_TAG_KEYS if isinstance(tags.get(k), str)}
    if kept_tags:
        cleaned["tags"] = kept_tags
    exception = _mapping(event.get("exception"))
    values = exception.get("values")
    if isinstance(values, list):
        cleaned["exception"] = {"values": [_scrub_exception(_mapping(v)) for v in values]}
    else:
        cleaned.pop("exception", None)
    return cleaned


def _scrub_exception(value: Mapping[str, Any]) -> dict[str, Any]:
    cleaned: dict[str, Any] = {"value": REDACTED}
    for key in ("type", "module"):
        if isinstance(value.get(key), str):
            cleaned[key] = value[key]
    mechanism = _mapping(value.get("mechanism"))
    if mechanism:
        cleaned["mechanism"] = {k: v for k, v in mechanism.items() if k in _KEPT_MECHANISM_KEYS}
    frames = _mapping(value.get("stacktrace")).get("frames")
    if isinstance(frames, list):
        cleaned["stacktrace"] = {"frames": [_scrub_frame(_mapping(f)) for f in frames]}
    return cleaned


def _scrub_frame(frame: Mapping[str, Any]) -> dict[str, Any]:
    cleaned = {k: frame[k] for k in _KEPT_FRAME_KEYS if k in frame}
    filename = cleaned.get("filename")
    if isinstance(filename, str):
        cleaned["filename"] = _relative_filename(filename)
    module = frame.get("module")
    if isinstance(module, str) and (
        module == _OWN_PACKAGE or module.startswith(_OWN_PACKAGE + ".")
    ):
        cleaned.update({k: frame[k] for k in _SOURCE_LINE_KEYS if k in frame})
    return cleaned


def _relative_filename(filename: str) -> str:
    """절대 경로(사용자 이름·폴더가 들어감)는 파일 이름만 남긴다."""
    if posixpath.isabs(filename) or ntpath.isabs(filename) or filename.startswith("~"):
        return ntpath.basename(posixpath.basename(filename))
    return filename


def _data_collection() -> DataCollectionUserOptions:
    """개인정보·본문이 들어갈 수 있는 SDK 수집 항목을 모두 끈다(지역 변수 포함)."""
    return {
        "user_info": False,
        "cookies": {"mode": "off", "terms": []},
        "http_headers": {"request": {"mode": "off", "terms": []}},
        "http_bodies": [],
        "url_query_params": {"mode": "off", "terms": []},
        "graphql": {"document": False, "variables": False},
        "gen_ai": {"inputs": False, "outputs": False},
        "database_query_data": False,
        "queues": False,
        "stack_frame_variables": False,
    }


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _before_send(event: Any, hint: Any) -> Any:
    # 꺼진 뒤(DSN 제거·닫기 실패 포함) SDK가 따로 잡은 예외는 보내지 않는다.
    if not _STATE.enabled:
        return None
    return scrub_event(event)


def _quiet_atexit(pending: int, timeout: float) -> None:
    """종료 때 남은 보고를 보내는 동안 안내 문구를 출력하지 않는다."""
