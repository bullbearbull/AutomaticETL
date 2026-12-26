"""pypdfium2 문서 열기 실패도 렌더러 실패로 처리하는지 확인한다."""

from __future__ import annotations

import importlib
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from autoetl.parser.adapters import Pypdfium2PageRenderer


def test_pdfium_document_open_failure_returns_none(monkeypatch: pytest.MonkeyPatch) -> None:
    class Document:
        def __init__(self, path: str) -> None:
            del path
            raise RuntimeError("가짜 문서 열기 실패")

    original_import = importlib.import_module

    def fake_import(name: str) -> Any:
        if name == "pypdfium2":
            return SimpleNamespace(PdfDocument=Document)
        return original_import(name)

    monkeypatch.setattr(importlib, "import_module", fake_import)
    renderer = Pypdfium2PageRenderer()

    assert renderer.render_region(Path("손상된.pdf"), 1, None) is None
