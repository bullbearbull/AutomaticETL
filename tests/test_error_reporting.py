"""Opt-in development error reporting: off by default, scrubbed before anything is sent."""

import json
import os
import subprocess
import sys
from collections.abc import Iterator
from http import HTTPStatus
from pathlib import Path
from typing import Any, cast

import pytest
from sentry_sdk.envelope import Envelope
from sentry_sdk.transport import Transport

from autoetl import __version__, error_reporting
from autoetl.cli import main
from autoetl.ui.server import _ParserUiRequestHandler, create_ui_server

FAKE_DSN = "https://public@o0.ingest.sentry.io/0"
OTHER_DSN = "https://other@o0.ingest.sentry.io/1"
SECRET_PATH = "/Users/hong/급여_2026.csv"
SECRET_CELL = "홍길동 010-1234-5678"


class _CaptureTransport(Transport):
    """Keeps envelopes in memory instead of sending them."""

    def __init__(self) -> None:
        super().__init__()
        self.envelopes: list[Envelope] = []

    def capture_envelope(self, envelope: Envelope) -> None:
        self.envelopes.append(envelope)

    def events(self) -> list[dict[str, Any]]:
        return [
            item.payload.json
            for envelope in self.envelopes
            for item in envelope.items
            if item.type == "event" and item.payload.json is not None
        ]


@pytest.fixture
def capture() -> Iterator[_CaptureTransport]:
    transport = _CaptureTransport()
    assert error_reporting.init_error_reporting(
        {error_reporting.DSN_ENV: FAKE_DSN}, transport=transport
    )
    try:
        yield transport
    finally:
        error_reporting.shutdown_error_reporting()


def _raise_with_private_data(path: str) -> None:
    cell_value = SECRET_CELL  # a local variable the SDK attaches by default
    raise ValueError(f"빈 CSV: {path} {cell_value}")


def _event_text(event: dict[str, Any]) -> str:
    return json.dumps(event, ensure_ascii=False)


def test_reporting_stays_off_without_our_dsn() -> None:
    assert not error_reporting.init_error_reporting({})
    assert not error_reporting.init_error_reporting({error_reporting.DSN_ENV: "   "})
    # Sentry's own variable must not switch it on.
    assert not error_reporting.init_error_reporting({"SENTRY_DSN": FAKE_DSN})
    assert not error_reporting.is_enabled()


def test_cli_without_dsn_never_imports_sentry(tmp_path: Path) -> None:
    code = (
        "import sys\n"
        "from autoetl.cli import main\n"
        f"rc = main(['catalog', {str(tmp_path / 'missing.sqlite')!r}])\n"
        "print(rc, 'sentry_sdk' in sys.modules)\n"
    )
    env = {k: v for k, v in os.environ.items() if k != error_reporting.DSN_ENV}
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        env=env,
        check=True,
        timeout=120,
    )
    assert result.stdout.split() == ["2", "False"]


def test_bad_dsn_or_missing_sdk_leaves_reporting_off(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert not error_reporting.init_error_reporting({error_reporting.DSN_ENV: "not-a-dsn-value"})
    err = capsys.readouterr().err
    assert error_reporting.DSN_ENV in err
    assert "not-a-dsn-value" not in err

    monkeypatch.setitem(sys.modules, "sentry_sdk", None)
    assert not error_reporting.init_error_reporting({error_reporting.DSN_ENV: FAKE_DSN})
    assert "sentry-sdk" in capsys.readouterr().err
    assert not error_reporting.is_enabled()


def _report_value_error(where: str) -> None:
    try:
        raise ValueError("boom")
    except ValueError:
        error_reporting.report_current_exception(where)


def test_removing_or_changing_the_dsn_stops_the_old_reporting() -> None:
    first, second = _CaptureTransport(), _CaptureTransport()
    try:
        assert error_reporting.init_error_reporting(
            {error_reporting.DSN_ENV: FAKE_DSN}, transport=first
        )
        # The same DSN again (e.g. a second CLI call in one process) keeps the client.
        assert error_reporting.init_error_reporting({error_reporting.DSN_ENV: FAKE_DSN})
        _report_value_error("first")
        # A different DSN closes the old client and reports only to the new one.
        assert error_reporting.init_error_reporting(
            {error_reporting.DSN_ENV: OTHER_DSN}, transport=second
        )
        _report_value_error("second")
        # Without a DSN, reporting is switched off instead of staying on silently.
        assert not error_reporting.init_error_reporting({})
        assert not error_reporting.is_enabled()
        _report_value_error("after-off")
    finally:
        error_reporting.shutdown_error_reporting()

    assert [e["tags"] for e in first.events()] == [{"where": "first"}]
    assert [e["tags"] for e in second.events()] == [{"where": "second"}]


def test_events_reaching_the_sdk_after_reporting_is_off_are_dropped(
    capture: _CaptureTransport,
) -> None:
    raw = {"event_id": "e1", "exception": {"values": [{"type": "ValueError", "value": "x"}]}}
    assert error_reporting._before_send(raw, {}) is not None
    error_reporting.shutdown_error_reporting()
    # e.g. the SDK's own excepthook firing after a failed close, or a capture racing shutdown
    assert error_reporting._before_send(raw, {}) is None


def test_reported_event_keeps_type_and_stack_but_no_private_data(
    capture: _CaptureTransport,
) -> None:
    try:
        _raise_with_private_data(SECRET_PATH)
    except ValueError:
        error_reporting.report_current_exception("test")
    error_reporting.shutdown_error_reporting()

    (event,) = capture.events()
    text = _event_text(event)
    for private in (SECRET_PATH, SECRET_CELL, "hong", "급여"):
        assert private not in text
    assert '"vars"' not in text
    assert "abs_path" not in text
    (exc,) = event["exception"]["values"]
    assert exc["type"] == "ValueError"
    assert exc["value"] == error_reporting.REDACTED
    assert "_raise_with_private_data" in [f["function"] for f in exc["stacktrace"]["frames"]]
    assert event["server_name"] == "autoetl"
    assert event["tags"] == {"where": "test"}
    assert event["release"] == f"autoetl@{__version__}"
    assert event["environment"] == "development"
    for dropped in ("breadcrumbs", "user", "request", "extra", "modules"):
        assert dropped not in event


def test_scrub_event_keeps_only_allowed_fields() -> None:
    raw = {
        "event_id": "e1",
        "level": "error",
        "server_name": "hong-macbook",
        "user": {"ip_address": "10.0.0.7"},
        "request": {"data": SECRET_CELL},
        "breadcrumbs": {"values": [{"message": SECRET_CELL}]},
        "extra": {"sys.argv": ["autoetl", "analyze", SECRET_PATH]},
        "modules": {"duckdb": "1.5.6"},
        "tags": {"where": "cli.analyze", "file": SECRET_PATH},
        "fingerprint": ["{{ default }}", SECRET_CELL],
        "contexts": {
            "runtime": {"name": "CPython", "version": "3.13.1", "build": "x"},
            "device": {"hostname": "hong-macbook"},
        },
        "exception": {
            "values": [
                {
                    "type": "ValueError",
                    "value": f"빈 CSV: {SECRET_PATH}",
                    "mechanism": {"type": "generic", "handled": True, "data": {"x": 1}},
                    "stacktrace": {
                        "frames": [
                            {
                                "filename": "autoetl/cli.py",
                                "abs_path": "/Users/hong/app/autoetl/cli.py",
                                "module": "autoetl.cli",
                                "function": "_run_analyze",
                                "lineno": 10,
                                "context_line": "    bundle = analyze_tables(",
                                "vars": {"src": SECRET_PATH},
                            },
                            {
                                "filename": "C:\\Users\\hong\\script.py",
                                "module": "__main__",
                                "function": "<module>",
                                "lineno": 3,
                                "context_line": f"main(['analyze', '{SECRET_PATH}'])",
                            },
                            {
                                "filename": "/home/hong/run.py",
                                "module": "run",
                                "function": "go",
                                "lineno": 4,
                            },
                        ]
                    },
                }
            ]
        },
    }

    cleaned = error_reporting.scrub_event(raw)

    assert set(cleaned) == {"event_id", "level", "server_name", "contexts", "exception", "tags"}
    assert cleaned["server_name"] == "autoetl"
    assert cleaned["tags"] == {"where": "cli.analyze"}
    assert cleaned["contexts"] == {"runtime": {"name": "CPython", "version": "3.13.1"}}
    (exc,) = cleaned["exception"]["values"]
    assert exc["value"] == error_reporting.REDACTED
    assert exc["mechanism"] == {"type": "generic", "handled": True}
    own, script, other = exc["stacktrace"]["frames"]
    assert own == {
        "filename": "autoetl/cli.py",
        "module": "autoetl.cli",
        "function": "_run_analyze",
        "lineno": 10,
        "context_line": "    bundle = analyze_tables(",
    }
    assert script == {
        "filename": "script.py",
        "module": "__main__",
        "function": "<module>",
        "lineno": 3,
    }
    assert other["filename"] == "run.py"
    text = _event_text(cleaned)
    assert "hong" not in text
    assert SECRET_CELL not in text


def test_nothing_is_sent_without_an_active_or_wanted_exception(
    capture: _CaptureTransport,
) -> None:
    error_reporting.report_current_exception("test")
    try:
        raise ConnectionResetError("peer closed")
    except ConnectionResetError:
        error_reporting.report_current_exception("ui", ignore=(ConnectionError,))
    error_reporting.shutdown_error_reporting()

    assert capture.events() == []


def test_cli_internal_error_is_reported_and_output_is_unchanged(
    capture: _CaptureTransport,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import autoetl.core.db_loader as db_loader

    def broken_catalog(*args: object, **kwargs: object) -> None:
        _raise_with_private_data(SECRET_PATH)

    monkeypatch.setattr(db_loader, "inspect_db_catalog", broken_catalog)
    # main() reads the DSN from the environment; the same DSN keeps the capturing client.
    monkeypatch.setenv(error_reporting.DSN_ENV, FAKE_DSN)
    db = tmp_path / "catalog.sqlite"
    db.write_bytes(b"")

    assert main(["catalog", str(db)]) == 3
    err = capsys.readouterr().err
    assert "카탈로그 조회 중 내부 오류" in err
    assert SECRET_CELL not in err
    error_reporting.shutdown_error_reporting()

    (event,) = capture.events()
    assert event["tags"] == {"where": "cli.catalog"}
    assert SECRET_CELL not in _event_text(event)


class _ResponseStub:
    def __init__(self) -> None:
        self.statuses: list[int] = []

    def _send_bytes(self, status: int, raw: bytes, **kwargs: object) -> None:
        self.statuses.append(status)


def test_ui_internal_error_response_reports_the_handled_exception(
    capture: _CaptureTransport,
) -> None:
    stub = _ResponseStub()
    send_json = _ParserUiRequestHandler._send_json
    try:
        _raise_with_private_data(SECRET_PATH)
    except ValueError:
        send_json(cast(Any, stub), HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "bad input"})
        send_json(cast(Any, stub), HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "internal"})
    try:
        raise BrokenPipeError("browser went away while the response was written")
    except BrokenPipeError:
        send_json(cast(Any, stub), HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "internal"})
    error_reporting.shutdown_error_reporting()

    assert stub.statuses == [
        HTTPStatus.UNPROCESSABLE_ENTITY,
        HTTPStatus.INTERNAL_SERVER_ERROR,
        HTTPStatus.INTERNAL_SERVER_ERROR,
    ]
    (event,) = capture.events()
    assert event["tags"] == {"where": "ui"}
    assert event["exception"]["values"][0]["type"] == "ValueError"


def test_ui_server_reports_uncaught_handler_errors_but_not_disconnects(
    capture: _CaptureTransport, capsys: pytest.CaptureFixture[str]
) -> None:
    server = create_ui_server(host="127.0.0.1", port=0)
    try:
        for exc in (ConnectionResetError("peer closed"), RuntimeError(SECRET_CELL)):
            try:
                raise exc
            except Exception:
                server._httpd.handle_error(None, ("127.0.0.1", 0))
    finally:
        server.close()
    printed = capsys.readouterr().err  # the default handler still prints the traceback locally
    assert "RuntimeError" in printed
    assert "ConnectionResetError" not in printed
    error_reporting.shutdown_error_reporting()

    (event,) = capture.events()
    assert event["exception"]["values"][0]["type"] == "RuntimeError"
    assert SECRET_CELL not in _event_text(event)
