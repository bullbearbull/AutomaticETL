"""LibreOffice conversion regression tests using a fake subprocess."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from autoetl.parser.adapters import ParserInputError
from autoetl.parser.legacy import converter as legacy_converter
from autoetl.parser.legacy.converter import convert_legacy_office_document
from autoetl.parser.pptx import renderer as pptx_renderer
from autoetl.parser.pptx.renderer import convert_ppt_to_pptx


def _completed_without_output(
    cmd: list[str], **_kwargs: object
) -> subprocess.CompletedProcess[bytes]:
    return subprocess.CompletedProcess(cmd, 0, stdout=b"", stderr=b"")


def test_legacy_conversion_does_not_accept_a_stale_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "가상 문서.doc"
    source.write_bytes(b"fake-doc")
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    stale = out_dir / "가상 문서.docx"
    stale.write_bytes(b"stale")
    monkeypatch.setattr(
        legacy_converter, "find_libreoffice_binary", lambda _binary: "/fake/soffice"
    )
    monkeypatch.setattr(subprocess, "run", _completed_without_output)

    with pytest.raises(ParserInputError, match="찾을 수 없다"):
        convert_legacy_office_document(source, "docx", out_dir)

    assert stale.read_bytes() == b"stale"


def test_ppt_conversion_does_not_accept_a_stale_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "가상 발표.ppt"
    source.write_bytes(b"fake-ppt")
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    stale = out_dir / "가상 발표.pptx"
    stale.write_bytes(b"stale")
    monkeypatch.setattr(pptx_renderer, "find_libreoffice_binary", lambda _binary: "/fake/soffice")
    monkeypatch.setattr(subprocess, "run", _completed_without_output)

    with pytest.raises(ParserInputError, match="찾을 수 없다"):
        convert_ppt_to_pptx(source, out_dir)

    assert stale.read_bytes() == b"stale"
