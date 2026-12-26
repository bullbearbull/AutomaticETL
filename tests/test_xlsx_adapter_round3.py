"""XLSX 시각 영역의 메모리 내 전달을 검증한다."""

from __future__ import annotations

from pathlib import Path

from autoetl.parser import CropStatus, ParseOptions, VisionRequest, VisionResult, parse_document
from tests.test_parser_xlsx import _build_rich_sample_xlsx


class _RecordingVision:
    name = "recording"

    def __init__(self) -> None:
        self.requests: list[VisionRequest] = []

    def parse_region(self, request: VisionRequest) -> VisionResult:
        self.requests.append(request)
        return VisionResult(adapter_name=self.name, succeeded=True, text="그림 인식")


def test_vision_receives_embedded_image_when_crop_saving_is_disabled(tmp_path: Path) -> None:
    """크롭 저장을 꺼도 시각 분석에는 내장 그림 바이트를 전달해야 한다."""
    path = _build_rich_sample_xlsx(tmp_path / "vision.xlsx")
    crop_dir = tmp_path / "crops"
    vision = _RecordingVision()

    doc = parse_document(
        path,
        options=ParseOptions(extract_crops=False, crop_dir=crop_dir),
        vision_adapter=vision,
    )

    assert len(vision.requests) == 1
    assert vision.requests[0].image_bytes is not None
    assert vision.requests[0].image_bytes.startswith(b"\x89PNG")
    assert doc.visual_regions[0].crop_status is CropStatus.SKIPPED
    assert doc.visual_regions[0].crop_path is None
    assert not crop_dir.exists()
