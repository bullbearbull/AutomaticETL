"""검토에서 나온 회귀 시험."""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from autoetl.core.stages.s00_ingest import probe_source
from autoetl.parser import exporters


@pytest.mark.parametrize("last", [",", "4,", "-,-"])
def test_short_headerless_csv_keeps_first_record_when_last_row_is_incomplete(
    tmp_path: Path, last: str
) -> None:
    source = tmp_path / "a.csv"
    source.write_text(f"1,10\n2,20\n3,30\n{last}\n", encoding="utf-8", newline="")

    spec = probe_source(source)

    assert spec.header_row_count == 0
    assert spec.row_count == 4


@pytest.mark.skipif(os.name != "posix", reason="POSIX 권한")
def test_atomic_write_keeps_the_mode_of_the_replaced_file(tmp_path: Path) -> None:
    target = tmp_path / "parsed.json"
    target.write_text("{}", encoding="utf-8")
    target.chmod(0o600)

    exporters._atomic_write_text(target, "[]")

    assert target.read_text(encoding="utf-8") == "[]"
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
