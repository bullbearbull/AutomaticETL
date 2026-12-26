"""어댑터 렌더러 경계 조건 회귀 테스트."""

from __future__ import annotations

import importlib
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from autoetl.parser import BBox
from autoetl.parser.adapters import (
    PdftoppmPageRenderer,
    Pypdfium2PageRenderer,
    resolve_default_page_renderer,
)
from autoetl.parser.image_io import encode_png


def _bbox(x0: float, top: float, x1: float, bottom: float) -> BBox:
    """정규화 좌표는 고정하고 pt 좌표만 바꾼 상자를 만든다."""
    return BBox(
        x0=x0,
        top=top,
        x1=x1,
        bottom=bottom,
        norm_x0=0.0,
        norm_top=0.0,
        norm_x1=1.0,
        norm_bottom=1.0,
    )


class _FakeBitmap:
    """작은 BGRA 비트맵을 흉내 낸다."""

    width = 2
    height = 2
    buffer = bytes([30, 20, 10, 255] * 4)

    def close(self) -> None:
        """닫기를 흉내 낸다."""


class _FakePage:
    """612x792pt 페이지를 흉내 낸다."""

    def get_size(self) -> tuple[float, float]:
        """페이지 크기를 돌려준다."""
        return 612.0, 792.0

    def render(self, **kwargs: Any) -> _FakeBitmap:
        """비트맵을 돌려준다."""
        del kwargs
        return _FakeBitmap()

    def close(self) -> None:
        """닫기를 흉내 낸다."""


def _install_fake_pdfium(monkeypatch: pytest.MonkeyPatch, created: list[Any]) -> None:
    """가짜 pypdfium2 모듈을 설치한다."""

    class _FakeDoc:
        def __init__(self, path: str) -> None:
            del path
            created.append(self)

        def __getitem__(self, index: int) -> _FakePage:
            del index
            return _FakePage()

        def close(self) -> None:
            """닫기를 흉내 낸다."""

    original_import = importlib.import_module

    def _fake_import(name: str) -> Any:
        if name == "pypdfium2":
            return SimpleNamespace(PdfDocument=_FakeDoc)
        return original_import(name)

    monkeypatch.setattr(importlib, "import_module", _fake_import)


def _install_fake_pdftoppm(
    monkeypatch: pytest.MonkeyPatch, calls: list[list[str]]
) -> PdftoppmPageRenderer:
    """가짜 pdftoppm 실행을 설치하고 렌더러를 돌려준다."""
    png = encode_png(bytes([1, 2, 3] * 4), 2, 2, channels=3)

    def _which(name: str) -> str | None:
        return "/fake/bin/pdftoppm" if name == "pdftoppm" else None

    def _run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        del kwargs
        calls.append(cmd)
        Path(cmd[-1] + ".png").write_bytes(png)
        return subprocess.CompletedProcess(cmd, 0, stdout=b"", stderr=b"")

    monkeypatch.setattr(shutil, "which", _which)
    monkeypatch.setattr(subprocess, "run", _run)
    return PdftoppmPageRenderer()


def test_page_number_below_one_renders_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0번 페이지는 첫 페이지로 바꿔 렌더링하지 않는다."""
    calls: list[list[str]] = []
    renderer = _install_fake_pdftoppm(monkeypatch, calls)

    assert renderer.render_region(tmp_path / "문서.pdf", 0, None) is None
    assert calls == []


def test_pdfium_import_os_error_falls_back(monkeypatch: pytest.MonkeyPatch) -> None:
    """네이티브 라이브러리를 못 불러오면 예외 대신 폴백한다."""
    original_import = importlib.import_module

    def _fake_import(name: str) -> Any:
        if name == "pypdfium2":
            raise OSError("가짜 네이티브 라이브러리 오류")
        return original_import(name)

    monkeypatch.setattr(importlib, "import_module", _fake_import)
    monkeypatch.setattr(shutil, "which", lambda name: "/fake/bin/pdftoppm")

    assert Pypdfium2PageRenderer().available is False
    assert isinstance(resolve_default_page_renderer(), PdftoppmPageRenderer)


def test_pdfium_bbox_outside_page_renders_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    """페이지 밖에 있는 영역은 전체 페이지로 바꿔 렌더링하지 않는다."""
    created: list[Any] = []
    _install_fake_pdfium(monkeypatch, created)
    renderer = Pypdfium2PageRenderer()

    img = renderer.render_region(Path("문서.pdf"), 1, _bbox(700.0, 100.0, 800.0, 300.0))

    assert img is None


def test_pdftoppm_bbox_partly_off_page_keeps_right_edge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """왼쪽이 페이지 밖인 영역은 오른쪽 경계를 넓히지 않는다."""
    calls: list[list[str]] = []
    renderer = _install_fake_pdftoppm(monkeypatch, calls)

    # dpi=72라 scale=1이다. (-20, -10)~(80, 90)이면 보이는 부분은 80x90이다.
    img = renderer.render_region(tmp_path / "문서.pdf", 1, _bbox(-20.0, -10.0, 80.0, 90.0), dpi=72)

    assert img is not None
    cmd = calls[0]
    crop_idx = cmd.index("-x")
    assert cmd[crop_idx : crop_idx + 8] == ["-x", "0", "-y", "0", "-W", "80", "-H", "90"]


def test_pdftoppm_bbox_fully_left_of_page_renders_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """페이지 왼쪽 밖에 있는 영역은 왼쪽 띠로 바꿔 렌더링하지 않는다."""
    calls: list[list[str]] = []
    renderer = _install_fake_pdftoppm(monkeypatch, calls)

    img = renderer.render_region(tmp_path / "문서.pdf", 1, _bbox(-120.0, 10.0, -20.0, 90.0), dpi=72)

    assert img is None
    assert calls == []
