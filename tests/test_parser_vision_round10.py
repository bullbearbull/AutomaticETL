"""비전 라우팅·모델 답 정리·전각 설정값 회귀 테스트."""

from __future__ import annotations

import pytest

from autoetl.parser import (
    ElementKind,
    OllamaVisionAdapter,
    ParseStrategy,
    RoutedVisionAdapter,
    TesseractOcrAdapter,
    VisionPromptPreset,
    VisionRequest,
    VisionResult,
    build_vision_prompts,
    create_vision_adapter,
    resolve_prompt_preset,
)
from autoetl.parser import vision as vision_mod
from tests._parser_test_helpers import _bbox, _png_bytes


def _request(strategy: ParseStrategy) -> VisionRequest:
    return VisionRequest(
        region_id="p001_v01",
        page=1,
        element_kind=ElementKind.FIGURE_IMAGE,
        recommended_strategy=strategy,
        bbox=_bbox(),
        reason="합성 그림 영역",
        image_bytes=_png_bytes(),
        image_extension=".png",
    )


class _StubAdapter:
    def __init__(self, name: str, result: VisionResult) -> None:
        self._name = name
        self._result = result
        self.calls = 0

    @property
    def name(self) -> str:
        return self._name

    def parse_region(self, request: VisionRequest) -> VisionResult:
        self.calls += 1
        return self._result


def _ok(name: str, text: str) -> VisionResult:
    return VisionResult(adapter_name=name, succeeded=True, text=text, markdown=text)


def test_empty_result_falls_back_to_other_adapter() -> None:
    """한쪽이 빈 글자로 성공해도 다른 쪽이 읽을 기회를 잃지 않는다."""
    ocr = _StubAdapter("ocr", _ok("ocr", ""))
    vlm = _StubAdapter("vlm", _ok("vlm", "차트 설명"))
    router = RoutedVisionAdapter(ocr_adapter=ocr, vlm_adapter=vlm)

    result = router.parse_region(_request(ParseStrategy.EMBEDDED_IMAGE_OCR))

    assert result.adapter_name == "vlm"
    assert result.text == "차트 설명"
    assert vlm.calls == 1

    ocr2 = _StubAdapter("ocr", _ok("ocr", "그림 속 글자"))
    vlm2 = _StubAdapter("vlm", _ok("vlm", "  "))
    router2 = RoutedVisionAdapter(ocr_adapter=ocr2, vlm_adapter=vlm2, inject_ocr_hints_to_vlm=False)

    result2 = router2.parse_region(_request(ParseStrategy.VLM_REGION))

    assert result2.adapter_name == "ocr"
    assert result2.text == "그림 속 글자"


def test_think_block_is_not_document_text(monkeypatch: pytest.MonkeyPatch) -> None:
    """추론 모델의 생각 블록은 문서 본문으로 새지 않는다."""
    answers = iter(
        [
            "<think>값을 짐작해 볼까</think>\n| 항목 | 값 |\n|---|---|\n| 가 | 3 |",
            "<think>아직 생각 중",
        ]
    )
    monkeypatch.setattr(
        vision_mod,
        "_open_json_request",
        lambda url, **_: (
            {
                "model": "합성-모델",
                "choices": [{"message": {"content": next(answers)}}],
            }
            if url.endswith("/chat/completions")
            else {}
        ),
    )
    from autoetl.parser import OpenAICompatibleVlmAdapter

    adapter = OpenAICompatibleVlmAdapter(model="합성-모델", base_url="http://127.0.0.1:9/v1")

    result = adapter.parse_region(_request(ParseStrategy.VLM_REGION))
    assert result.succeeded is True
    assert result.text == "| 항목 | 값 |\n|---|---|\n| 가 | 3 |"

    cut = adapter.parse_region(_request(ParseStrategy.VLM_REGION))
    assert cut.succeeded is False
    assert cut.error == "empty_response"


def test_fullwidth_config_values_are_normalized() -> None:
    """전각으로 적은 설정값도 반각과 같은 뜻으로 읽는다."""
    assert isinstance(
        create_vision_adapter("\uff4f\uff4c\uff4c\uff41\uff4d\uff41", model="합성-모델"),
        OllamaVisionAdapter,
    )
    assert (
        resolve_prompt_preset("\uff47\uff4c\uff4d\uff0d\uff4f\uff43\uff52")
        is VisionPromptPreset.GLM_OCR
    )
    assert resolve_prompt_preset("auto", model="합성 GLM OCR") is VisionPromptPreset.GLM_OCR

    system, _user = build_vision_prompts(
        _request(ParseStrategy.VLM_REGION), language="\uff4b\uff4f"
    )
    assert system is not None
    assert "문서 구조 복원" in system

    tesseract = TesseractOcrAdapter(
        lang="\uff2b\uff2f\uff32\uff0b\uff25\uff2e\uff27", binary_path="/nonexistent/tesseract"
    )
    assert tesseract._requested_lang == "kor+eng"


@pytest.mark.parametrize("strategy", [ParseStrategy.EMBEDDED_IMAGE_OCR, ParseStrategy.VLM_REGION])
def test_markdown_only_vlm_result_is_kept(strategy: ParseStrategy) -> None:
    """마크다운만 채운 VLM 성공 결과를 버리고 OCR로 바꾸지 않는다."""
    only = VisionResult(adapter_name="vlm", succeeded=True, markdown="| 항목 | 값 |")
    router = RoutedVisionAdapter(
        ocr_adapter=_StubAdapter("ocr", _ok("ocr", "")),
        vlm_adapter=_StubAdapter("vlm", only),
        inject_ocr_hints_to_vlm=False,
    )

    result = router.parse_region(_request(strategy))

    assert result.markdown == "| 항목 | 값 |"


def test_empty_ocr_placeholder_still_falls_back_to_vlm() -> None:
    """못 읽은 OCR의 안내 문구는 읽은 결과로 치지 않는다."""
    empty = VisionResult(
        adapter_name="ocr",
        succeeded=True,
        markdown="*(OCR 추출 텍스트 없음)*",
        metadata={"empty_ocr": "true"},
    )
    router = RoutedVisionAdapter(
        ocr_adapter=_StubAdapter("ocr", empty),
        vlm_adapter=_StubAdapter("vlm", _ok("vlm", "차트 설명")),
    )

    result = router.parse_region(_request(ParseStrategy.EMBEDDED_IMAGE_OCR))

    assert result.text == "차트 설명"
