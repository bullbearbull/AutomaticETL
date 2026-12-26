"""페이지 레이아웃 탐지의 중첩·좌표·출력 파싱 회귀 테스트."""

from __future__ import annotations

from pathlib import Path

from autoetl.parser.adapters import DetectedLayoutBox
from autoetl.parser.contracts import ElementKind, ParseStrategy
from autoetl.parser.layout_detector import (
    OnnxDocLayoutDetector,
    apply_layout_nms,
    boxes_to_visual_regions,
)


def _box(
    label: str,
    kind: ElementKind,
    bbox: tuple[float, float, float, float],
    score: float,
    *,
    strategy: ParseStrategy = ParseStrategy.EMBEDDED_IMAGE_OCR,
) -> DetectedLayoutBox:
    return DetectedLayoutBox(
        raw_label=label,
        element_kind=kind,
        recommended_strategy=strategy,
        bbox_px=bbox,
        score=score,
    )


def test_nms_removes_text_inside_a_lower_score_table() -> None:
    """표 안 텍스트가 표보다 점수가 높아도 표 하나만 남아야 한다."""
    inner_text = _box("text", ElementKind.PARAGRAPH, (10.0, 10.0, 90.0, 90.0), 0.95)
    table = _box(
        "table",
        ElementKind.TABLE,
        (0.0, 0.0, 100.0, 100.0),
        0.7,
        strategy=ParseStrategy.VLM_REGION,
    )

    assert apply_layout_nms([inner_text, table]) == [table]


def test_boxes_to_visual_regions_skips_a_box_wholly_outside_the_image() -> None:
    """이미지 밖 박스는 작은 이미지에서 끝자락 1px 크롭으로 바뀌지 않아야 한다."""
    outside = _box("text", ElementKind.PARAGRAPH, (60.0, 10.0, 70.0, 20.0), 0.9)

    assert (
        boxes_to_visual_regions(
            [outside],
            page=1,
            page_width_pt=595.0,
            page_height_pt=842.0,
            image_width_px=50,
            image_height_px=50,
            detector_name="made-up",
        )
        == []
    )


def test_onnx_parse_outputs_accepts_batched_labels_first(tmp_path: Path) -> None:
    """배치 래퍼가 있는 (labels, boxes, scores) 출력도 두 영역을 읽어야 한다."""
    model_path = tmp_path / "made-up-layout.onnx"
    model_path.write_bytes(b"fake-onnx")
    detector = OnnxDocLayoutDetector(
        model_path=model_path,
        labels=["doc_title", "table"],
    )
    outputs = [
        [[0, 1]],
        [[[10.0, 10.0, 100.0, 100.0], [10.0, 200.0, 100.0, 300.0]]],
        [[0.9, 0.8]],
    ]

    parsed = detector._parse_outputs(
        outputs,
        orig_w=600,
        orig_h=840,
        target_w=800,
        target_h=800,
    )

    assert [box.raw_label for box in parsed] == ["doc_title", "table"]
    assert [box.reading_order for box in parsed] == [1, 2]
