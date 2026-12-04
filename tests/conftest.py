"""Keep every masking-key operation isolated from the user's configuration."""

import hmac
import json
import os
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

#: 기본 정수 자릿수 제한 — 5,000자리 정수가 풀리지 않는 값.
INT_DIGIT_LIMIT = 4300


@pytest.fixture
def int_digit_limit() -> Iterator[None]:
    """5,000자리 정수가 풀리지 않도록 파이썬 정수 자릿수 제한을 기본값으로 맞춘다.

    제한이 없는 파이썬(3.10.7 이전)에서는 기대하는 오류가 나지 않으므로 건너뛴다.
    """
    if not hasattr(sys, "set_int_max_str_digits"):
        pytest.skip("파이썬 정수 자릿수 제한이 없는 버전입니다.")
    previous = sys.get_int_max_str_digits()
    sys.set_int_max_str_digits(INT_DIGIT_LIMIT)
    try:
        yield
    finally:
        sys.set_int_max_str_digits(previous)


@pytest.fixture(autouse=True)
def _isolated_masking_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> None:
    key_file = tmp_path / "masking_key.json"
    monkeypatch.setenv("AUTOETL_MASKING_KEY_FILE", str(key_file))
    if request.node.path.name in {
        "test_etl_value_transforms.py",
        "test_etl_key_masking_reporting.py",
    }:
        # Existing assertions use fixed digests derived from a synthetic key.
        key = bytes(32)
        key_id = "k_" + hmac.digest(key, b"autoetl-masking-key-id", "sha256").hex()[:12]
        fd = os.open(key_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(
                {
                    "version": 1,
                    "key_id": key_id,
                    "key": key.hex(),
                    "created_at": "2031-01-01T00:00:00+00:00",
                },
                stream,
            )


@pytest.fixture(autouse=True)
def _no_error_reporting(monkeypatch: pytest.MonkeyPatch) -> None:
    """A developer's AUTOETL_SENTRY_DSN must not make the test run send error reports."""
    monkeypatch.delenv("AUTOETL_SENTRY_DSN", raising=False)
