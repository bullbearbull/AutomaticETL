"""PDF 어댑터의 시각 영역 이미지 전달을 검증한다."""

from __future__ import annotations

from pathlib import Path

from autoetl.parser import ParseOptions, VisionRequest, VisionResult, parse_document
from autoetl.parser.adapters import UnavailablePageRenderer
from tests.test_parser_pdf import _build_pdf_bytes, _PdfPageSpec


def test_vision_receives_embedded_image_when_crop_saving_is_disabled(tmp_path: Path) -> None:
    """크롭 저장을 꺼도 비전 어댑터에는 내장 그림 바이트가 전달되어야 한다."""
    page = _PdfPageSpec()
    page.add_image("Photo", 100, 100, 240, 180, px_w=60, px_h=45)
    path = tmp_path / "vision_without_crops.pdf"
    path.write_bytes(_build_pdf_bytes([page]))
    requests: list[VisionRequest] = []

    class FakeVision:
        @property
        def name(self) -> str:
            return "fake-vision"

        def parse_region(self, request: VisionRequest) -> VisionResult:
            requests.append(request)
            return VisionResult(adapter_name=self.name, succeeded=True, text="그림 인식")

    parse_document(
        path,
        options=ParseOptions(extract_crops=False),
        vision_adapter=FakeVision(),
        page_renderer=UnavailablePageRenderer(),
    )

    assert len(requests) == 1
    assert requests[0].image_bytes is not None
    assert requests[0].image_bytes.startswith(b"\x89PNG\r\n\x1a\n")
