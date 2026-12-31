"""공시 폴더의 설명 JSON에서 실제로 생길 수 있는 경계 입력을 본다."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from autoetl.xbrl import open_filing
from tests import _xbrl_helpers as x

BODY = (
    x.context("c", "2099-12-31")
    + x.unit("usd", "iso4217:USD")
    + '<us-gaap:Assets contextRef="c" unitRef="usd">1</us-gaap:Assets>'
)


def test_sidecar_uppercase_zip_sha256_matches_zip(tmp_path: Path) -> None:
    path = x.sec_zip(tmp_path, BODY)
    digest = hashlib.sha256(path.read_bytes()).hexdigest().upper()
    sidecar = x.write_sidecar(path, zip_sha256=digest)

    info = open_filing(path).info
    assert info.zip_sha256 == digest.lower()
    assert json.loads(sidecar.read_text(encoding="utf-8"))["zip_sha256"] == digest
