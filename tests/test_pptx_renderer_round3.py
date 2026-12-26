"""PPTX LibreOffice 렌더러 회귀 테스트."""

from __future__ import annotations

import subprocess
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import url2pathname

import pytest

from autoetl.parser.adapters import PageRenderer
from autoetl.parser.contracts import BBox
from autoetl.parser.image_io import EncodedImage
from autoetl.parser.pptx.renderer import LibreOfficePptxRenderer


class _PageCountPdfRenderer(PageRenderer):
    def __init__(self) -> None:
        self.requested_pages: list[int] = []

    @property
    def name(self) -> str:
        return "page-count-stub"

    @property
    def available(self) -> bool:
        return True

    def render_region(
        self,
        source_path: Path,
        page_number: int,
        bbox: BBox | None,
        *,
        dpi: int = 150,
    ) -> EncodedImage | None:
        _ = (bbox, dpi)
        self.requested_pages.append(page_number)
        page_count = int(source_path.read_text(encoding="ascii").removeprefix("pages="))
        if not 1 <= page_number <= page_count:
            return None
        return EncodedImage(data=b"fake-png", extension=".png", width=1, height=1)


def test_hidden_slides_keep_pdf_page_numbers_aligned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "hidden_deck.pptx"
    source.write_bytes(b"fake-pptx")
    binary = tmp_path / "soffice"
    binary.write_text("stub", encoding="utf-8")

    def _fake_run(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        out_dir = Path(cmd[cmd.index("--outdir") + 1])
        profile_uri = next(
            arg.split("=", 1)[1] for arg in cmd if arg.startswith("-env:UserInstallation=")
        )
        # Windows의 file:///C:/... 는 url2pathname으로 풀어야 드라이브 경로가 된다.
        profile_dir = Path(url2pathname(urlparse(profile_uri).path))
        config = (profile_dir / "user" / "registrymodifications.xcu").read_text(encoding="utf-8")
        page_count = 3 if "ExportHiddenSlides" in config and "<value>true</value>" in config else 2
        (out_dir / f"{source.stem}.pdf").write_text(f"pages={page_count}", encoding="ascii")
        return subprocess.CompletedProcess(cmd, 0, stdout=b"", stderr=b"")

    monkeypatch.setattr(subprocess, "run", _fake_run)
    pdf_renderer = _PageCountPdfRenderer()

    with LibreOfficePptxRenderer(binary=str(binary), pdf_renderer=pdf_renderer) as renderer:
        rendered = renderer.render_region(source, 3, None)

    assert rendered is not None
    assert pdf_renderer.requested_pages == [3]
