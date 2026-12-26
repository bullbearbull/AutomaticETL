"""DeepSeek grounding 잘린 답 정리·JPEG 2000(JP2) MIME 판별 회귀 테스트."""

from __future__ import annotations

import pytest

from autoetl.parser import (
    ElementKind,
    OpenAICompatibleVlmAdapter,
    ParseStrategy,
    VisionPromptPreset,
    VisionRequest,
)
from autoetl.parser import vision as vision_mod
from autoetl.parser.vision import (
    _clean_vlm_output,
    _detect_image_mime,
    _resolve_request_image,
)
from tests._parser_test_helpers import _bbox, _png_bytes

# PDF JPXDecode 그림(image_io)이 저장하는 JP2 상자 머리와 원본 코드스트림 머리.
_JP2 = b"\x00\x00\x00\x0cjP  \r\n\x87\nsynthetic-jp2-payload"
_JP2_CODESTREAM = b"\xff\x4f\xff\x51synthetic-j2k-payload"


def test_deepseek_cut_answer_drops_unterminated_det_block() -> None:
    """답이 <|det|> 좌표 도중에 잘려도 라벨·좌표 숫자가 본문으로 새지 않는다."""
    raw = (
        "<|ref|>title<|/ref|><|det|>[[10, 20, 300, 60]]<|/det|>\n"
        "# 제목\n"
        "<|ref|>text<|/ref|><|det|>[[10, 70, 500, 120]]<|/det|>\n"
        "본문 내용\n"
        "<|ref|>text<|/ref|><|det|>[[10, 190, 500, 240"
    )

    assert _clean_vlm_output(raw, VisionPromptPreset.DEEPSEEK_OCR) == "# 제목\n본문 내용"


def test_deepseek_cut_answer_that_starts_mid_block_is_empty() -> None:
    """첫 블록부터 잘린 답은 라벨과 좌표만 남지 않고 빈 본문이 된다."""
    assert (
        _clean_vlm_output(
            "<|ref|>text<|/ref|><|det|>[[10, 70, 500",
            VisionPromptPreset.DEEPSEEK_OCR,
        )
        == ""
    )


def test_openai_compat_deepseek_cut_response_has_no_coordinates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OpenAI 호환 DeepSeek-OCR 답이 잘려 와도 결과 본문에 좌표가 섞이지 않는다."""
    cut = (
        "<|ref|>text<|/ref|><|det|>[[10, 70, 500, 120]]<|/det|>\n"
        "첫 문단\n"
        "<|ref|>text<|/ref|><|det|>[[10, 130, 500, 180"
    )
    monkeypatch.setattr(
        vision_mod,
        "_open_json_request",
        lambda *a, **k: {
            "model": "deepseek-ocr",
            "choices": [{"message": {"content": cut}, "finish_reason": "length"}],
        },
    )
    adapter = OpenAICompatibleVlmAdapter(model="deepseek-ocr", base_url="http://127.0.0.1:9/v1")
    request = VisionRequest(
        region_id="p001_v01",
        page=1,
        element_kind=ElementKind.SCANNED_PAGE,
        recommended_strategy=ParseStrategy.EMBEDDED_IMAGE_OCR,
        bbox=_bbox(),
        reason="합성 스캔 쪽",
        image_bytes=_png_bytes(),
        image_extension=".png",
    )

    result = adapter.parse_region(request)

    assert result.succeeded is True
    assert result.text == "첫 문단"
    assert "[[" not in result.markdown


def test_detect_image_mime_jpeg2000() -> None:
    """PDF JPXDecode 그림(.jp2)을 PNG로 잘못 판별하지 않는다."""
    assert _detect_image_mime(_JP2, ".jp2") == "image/jp2"
    assert _detect_image_mime(_JP2, None) == "image/jp2"
    assert _detect_image_mime(_JP2_CODESTREAM, ".jp2") == "image/jp2"
    assert _detect_image_mime(b"plain", ".jp2") == "image/jp2"


def test_resolve_request_image_reports_jp2_mime() -> None:
    """JP2 스캔 쪽 요청은 image/jp2 MIME으로 전달된다."""
    request = VisionRequest(
        region_id="p001_v01",
        page=1,
        element_kind=ElementKind.SCANNED_PAGE,
        recommended_strategy=ParseStrategy.EMBEDDED_IMAGE_OCR,
        bbox=_bbox(),
        reason="JPX 스캔 쪽",
        image_bytes=_JP2,
        image_extension=".jp2",
    )

    assert _resolve_request_image(request) == (_JP2, "image/jp2")
