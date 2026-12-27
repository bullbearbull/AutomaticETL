"""PDF 어댑터의 단계 실패와 새 표 판정을 검증한다."""

from __future__ import annotations

from pathlib import Path

from autoetl.parser import ParseOptions, parse_document
from autoetl.parser.adapters import DetectedLayoutBox, LayoutDetectionInput
from autoetl.parser.contracts import BBox
from autoetl.parser.image_io import EncodedImage
from tests.test_parser_pdf import _build_pdf_bytes, _PdfPageSpec


def _text_pdf(tmp_path: Path) -> Path:
    """본문 한 줄이 있는 PDF를 만든다."""
    page = _PdfPageSpec()
    page.add_text("KeepThisBodyText", 60, 100, size=12.0)
    path = tmp_path / "body.pdf"
    path.write_bytes(_build_pdf_bytes([page]))
    return path


class _ImageRenderer:
    """고정 이미지를 돌려주는 렌더러다."""

    @property
    def name(self) -> str:
        return "fake-renderer"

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
    ) -> EncodedImage:
        return EncodedImage(data=b"fake-image", extension=".png", width=100, height=100)


class _FailingRenderer(_ImageRenderer):
    """항상 실패하는 렌더러다."""

    def render_region(
        self,
        source_path: Path,
        page_number: int,
        bbox: BBox | None,
        *,
        dpi: int = 150,
    ) -> EncodedImage:
        raise RuntimeError("renderer failed")


class _FailingDetector:
    """항상 실패하는 레이아웃 탐지기다."""

    @property
    def name(self) -> str:
        return "fake-detector"

    @property
    def available(self) -> bool:
        return True

    def detect(self, inp: LayoutDetectionInput) -> list[DetectedLayoutBox]:
        raise RuntimeError("detector failed")


class _EmptyDetector:
    """아무 영역도 찾지 못하는 레이아웃 탐지기다."""

    @property
    def name(self) -> str:
        return "empty-detector"

    @property
    def available(self) -> bool:
        return True

    def detect(self, inp: LayoutDetectionInput) -> list[DetectedLayoutBox]:
        return []


def test_layout_detector_failure_keeps_page_text(tmp_path: Path) -> None:
    """레이아웃 탐지가 실패해도 이미 읽은 본문은 남아야 한다."""
    doc = parse_document(
        _text_pdf(tmp_path),
        options=ParseOptions(extract_crops=False, layout_detect_all_pages=True),
        page_renderer=_ImageRenderer(),
        layout_detector=_FailingDetector(),
    )

    assert any("KeepThisBodyText" in block.text for block in doc.pages[0].blocks)


def test_page_renderer_failure_keeps_page_text(tmp_path: Path) -> None:
    """페이지 렌더링이 실패해도 이미 읽은 본문은 남아야 한다."""
    doc = parse_document(
        _text_pdf(tmp_path),
        options=ParseOptions(extract_crops=False, layout_detect_all_pages=True),
        page_renderer=_FailingRenderer(),
        layout_detector=_EmptyDetector(),
    )

    assert any("KeepThisBodyText" in block.text for block in doc.pages[0].blocks)


def _add_table(
    page: _PdfPageSpec,
    top: float,
    headers: list[str],
    rows: list[list[str]],
) -> None:
    """세 열 격자 표 하나를 그린다."""
    row_h = 45.0
    bottom = top + row_h * (len(rows) + 1)
    for idx in range(len(rows) + 2):
        y = top + row_h * idx
        page.add_line(60, y, 520, y)
    for x in (60, 140, 310, 520):
        page.add_line(x, top, x, bottom)
    for col, text in enumerate(headers):
        page.add_text(text, (72, 155, 325)[col], top + 25, font="F2", size=10.0)
    for row_idx, row in enumerate(rows):
        for col, text in enumerate(row):
            page.add_text(text, (72, 155, 325)[col], top + 70 + row_idx * row_h, size=10.0)


def test_captioned_table_on_next_page_is_not_continuation(tmp_path: Path) -> None:
    """캡션이 붙은 다음 쪽 표는 앞 표의 이어짐이 아니라 새 표다."""
    p1 = _PdfPageSpec()
    _add_table(
        p1,
        600,
        ["Session", "Topic", "Details"],
        [["S1", "Intro", "Overview"], ["S2", "Prompting", "Design"], ["S3", "Writing", "Drafts"]],
    )
    p2 = _PdfPageSpec()
    p2.add_text("Table 2. Team Members", 60, 45, font="F2", size=11.0)
    _add_table(
        p2,
        60,
        ["Name", "Role", "City"],
        [["Ana", "Lead", "Seoul"], ["Ben", "Editor", "Busan"]],
    )
    path = tmp_path / "captioned.pdf"
    path.write_bytes(_build_pdf_bytes([p1, p2]))

    doc = parse_document(path, options=ParseOptions(extract_crops=False))

    table = doc.pages[1].tables[0]
    assert table.caption is not None
    assert "Table 2" in table.caption
    assert table.continued_from_table_id is None
    assert table.headers == ["Name", "Role", "City"]
    assert [row[0] for row in table.rows] == ["Ana", "Ben"]
