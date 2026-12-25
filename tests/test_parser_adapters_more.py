"""Additional regression tests for document adapters and ZIP guards."""

from __future__ import annotations

import importlib
import zlib
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from autoetl.parser.adapters import Pypdfium2PageRenderer


def _png_rgb_pixel(png: bytes) -> tuple[int, int, int]:
    assert png[25] == 2  # PNG color type: truecolor RGB
    offset = 8
    compressed = bytearray()
    while offset < len(png):
        length = int.from_bytes(png[offset : offset + 4], "big")
        kind = png[offset + 4 : offset + 8]
        data = png[offset + 8 : offset + 8 + length]
        if kind == b"IDAT":
            compressed.extend(data)
        offset += length + 12
    scanlines = zlib.decompress(bytes(compressed))
    assert scanlines[0] == 0
    return scanlines[1], scanlines[2], scanlines[3]


def test_pypdfium2_renderer_accepts_default_bgr_bitmap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Bitmap:
        width = 1
        height = 1
        # pypdfium2의 기본 render 형식은 픽셀당 3바이트 BGR다.
        buffer = b"\x0a\x14\x1e"

        def close(self) -> None:
            pass

    class Page:
        def get_size(self) -> tuple[float, float]:
            return 72.0, 72.0

        def render(self, **kwargs: Any) -> Bitmap:
            del kwargs
            return Bitmap()

        def close(self) -> None:
            pass

    class Document:
        def __init__(self, path: str) -> None:
            del path

        def __getitem__(self, index: int) -> Page:
            assert index == 0
            return Page()

        def close(self) -> None:
            pass

    original_import = importlib.import_module

    def fake_import(name: str) -> Any:
        if name == "pypdfium2":
            return SimpleNamespace(PdfDocument=Document)
        return original_import(name)

    monkeypatch.setattr(importlib, "import_module", fake_import)
    image = Pypdfium2PageRenderer().render_region(Path("가상.pdf"), 1, None)

    assert image is not None
    assert (image.width, image.height) == (1, 1)
    assert _png_rgb_pixel(image.data) == (0x1E, 0x14, 0x0A)
