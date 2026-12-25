"""시각 인식·LibreOffice 변환 2차 회귀 테스트."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from autoetl.parser import (
    ElementKind,
    OllamaVisionAdapter,
    ParseStrategy,
    VisionRequest,
)
from autoetl.parser import vision as vision_mod
from autoetl.parser.adapters import ParserInputError
from autoetl.parser.legacy import converter as legacy_converter
from autoetl.parser.legacy.converter import convert_legacy_office_document
from autoetl.parser.pptx import renderer as pptx_renderer
from autoetl.parser.pptx.renderer import convert_ppt_to_pptx
from autoetl.parser.vision import _extract_chat_content, _parse_tesseract_tsv
from tests._parser_test_helpers import _bbox, _png_bytes

_TSV_HEADER = (
    "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\t"
    "left\ttop\twidth\theight\tconf\ttext\n"
)


def _tsv_row(
    page: int,
    block: int,
    par: int,
    line: int,
    word: int,
    conf: int,
    text: str,
) -> str:
    return f"5\t{page}\t{block}\t{par}\t{line}\t{word}\t0\t0\t10\t10\t{conf}\t{text}"


def test_tesseract_tsv_orders_and_separates_pages() -> None:
    """여러 페이지 TSV는 페이지 순서를 지키고 페이지 사이를 문단으로 나눈다."""
    tsv = _TSV_HEADER + "\n".join(
        [
            _tsv_row(1, 1, 1, 1, 0, 90, "첫쪽 첫줄"),
            _tsv_row(1, 1, 1, 2, 0, 80, "첫쪽 둘째줄"),
            _tsv_row(2, 1, 1, 1, 0, 70, "둘째쪽"),
        ]
    )

    assert _parse_tesseract_tsv(tsv, min_word_confidence=30.0) == (
        "첫쪽 첫줄\n첫쪽 둘째줄\n\n둘째쪽",
        80.0,
        3,
    )


def _fake_run_writing_partial(
    failure: str,
    cmd: list[str],
    **kwargs: Any,
) -> subprocess.CompletedProcess[bytes]:
    out_dir = Path(cmd[cmd.index("--outdir") + 1])
    fmt = cmd[cmd.index("--convert-to") + 1]
    src = Path(cmd[-1])
    (out_dir / f"{src.stem}.{fmt}").write_bytes(b"partial")
    if failure == "timeout":
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=float(kwargs.get("timeout", 1.0)))
    return subprocess.CompletedProcess(cmd, 7, stdout=b"", stderr=b"")


@pytest.mark.parametrize("failure", ["nonzero", "timeout"])
def test_legacy_conversion_discards_partial_output_on_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
) -> None:
    """실패·시간 초과 뒤 새로 생긴 부분 변환 파일을 남기지 않는다."""
    src = tmp_path / "가상 문서.v2.doc"
    src.write_bytes(b"fake-doc")
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    monkeypatch.setattr(legacy_converter, "find_libreoffice_binary", lambda _b: "/fake/soffice")
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda cmd, **kwargs: _fake_run_writing_partial(failure, cmd, **kwargs),
    )

    with pytest.raises(ParserInputError):
        convert_legacy_office_document(src, "docx", out_dir)

    assert not (out_dir / "가상 문서.v2.docx").exists()
    assert list(out_dir.iterdir()) == []


@pytest.mark.parametrize("failure", ["nonzero", "timeout"])
def test_ppt_conversion_discards_partial_output_on_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
) -> None:
    """PPT 변환 실패·시간 초과 뒤 부분 .pptx 파일을 남기지 않는다."""
    src = tmp_path / "가상 발표.v2.ppt"
    src.write_bytes(b"fake-ppt")
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    monkeypatch.setattr(pptx_renderer, "find_libreoffice_binary", lambda _b: "/fake/soffice")
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda cmd, **kwargs: _fake_run_writing_partial(failure, cmd, **kwargs),
    )

    with pytest.raises(ParserInputError):
        convert_ppt_to_pptx(src, out_dir)

    assert not (out_dir / "가상 발표.v2.pptx").exists()
    assert list(out_dir.iterdir()) == []


def test_extract_chat_content_accepts_more_content_shapes() -> None:
    """문자열 조각 목록과 단일 텍스트 조각도 실제 본문으로 추출한다."""
    assert (
        _extract_chat_content({"choices": [{"message": {"content": ["첫 줄", " 둘째 줄 "]}}]})
        == "첫 줄\n둘째 줄"
    )
    assert (
        _extract_chat_content({"choices": [{"message": {"content": {"text": " 단일 조각 "}}}]})
        == "단일 조각"
    )


def _request() -> VisionRequest:
    return VisionRequest(
        region_id="r1",
        page=1,
        element_kind=ElementKind.FIGURE_IMAGE,
        recommended_strategy=ParseStrategy.VLM_REGION,
        bbox=_bbox(),
        reason="합성 요청",
        image_bytes=_png_bytes(),
        image_extension=".png",
    )


def test_ollama_extracts_text_from_structured_content(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ollama(content가 조각 목록) 응답을 파이썬 repr이 아닌 본문으로 읽는다."""
    adapter = OllamaVisionAdapter(model="fake-vlm", base_url="http://127.0.0.1:9")
    monkeypatch.setattr(
        vision_mod,
        "_open_json_request",
        lambda *a, **k: {
            "model": "fake-vlm",
            "message": {
                "content": [
                    {"type": "text", "text": "가상 도식"},
                    {"type": "text", "text": "둘째 줄"},
                ]
            },
        },
    )

    res = adapter.parse_region(_request())

    assert res.succeeded is True
    assert res.text == "가상 도식\n둘째 줄"
