"""파이프라인 입력 경계 회귀 테스트 — 전부 지어낸 파일·이름이다."""

from __future__ import annotations

from pathlib import Path
from typing import cast

import pytest

from autoetl.parser import pipeline as pipeline_mod
from autoetl.parser.adapters import DocumentFormatAdapter, ParserInputError
from autoetl.parser.contracts import SourceFormat
from autoetl.parser.pdf.adapter import PdfDocumentAdapter
from autoetl.parser.pipeline import (
    get_adapter_for_path,
    inspect_document,
    parse_document,
    parse_page_selection,
    register_adapter,
    supported_extensions,
)


class _FakeAdapter:
    """점 없는 확장자를 선언하는 가짜 어댑터."""

    @property
    def format(self) -> SourceFormat:
        return SourceFormat.PDF

    @property
    def extensions(self) -> tuple[str, ...]:
        return ("FAKE",)


@pytest.mark.parametrize("name", ["빈문서.doc", "빈문서.ppt"])
def test_empty_legacy_file_is_rejected(tmp_path: Path, name: str) -> None:
    """0바이트 구형 문서는 빈 문서로 성공하지 않고 입력 오류여야 한다."""
    src = tmp_path / name
    src.write_bytes(b"")
    with pytest.raises(ParserInputError, match="빈 문서"):
        parse_document(src)
    with pytest.raises(ParserInputError, match="빈 문서"):
        inspect_document(src)


def test_extension_spelling_is_normalized(monkeypatch: pytest.MonkeyPatch) -> None:
    """점 없는 등록 확장자와 이름 끝 공백이 붙은 파일도 같은 형식으로 찾는다."""
    monkeypatch.setattr(pipeline_mod, "_ADAPTER_REGISTRY", dict(pipeline_mod._ADAPTER_REGISTRY))
    fake = cast("DocumentFormatAdapter", _FakeAdapter())
    register_adapter(fake)
    assert ".fake" in supported_extensions()
    assert get_adapter_for_path(Path("보기.fake")) is fake
    assert isinstance(get_adapter_for_path(Path("보기.PDF ")), PdfDocumentAdapter)
    assert isinstance(get_adapter_for_path(Path("보기.pdf.")), PdfDocumentAdapter)


@pytest.mark.parametrize("spec", ["1-1000001", "9" * 5000, "1-" + "9" * 5000])
def test_huge_page_selection_is_rejected(spec: str) -> None:
    """과대한 페이지 범위는 만들다 멈추지 않고 입력 오류여야 한다."""
    with pytest.raises(ParserInputError, match="페이지"):
        parse_page_selection(spec)
