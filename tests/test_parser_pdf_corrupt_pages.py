"""손상된 PDF 페이지 내용 처리 회귀 테스트.

페이지 하나의 내용 스트림이 깨져도 나머지 페이지는 읽고, 깨진 페이지만 경고와 함께
건너뛰어야 한다. 모든 페이지가 깨진 경우에만 사용자 입력 오류(CLI 종료 코드 1)로 끝난다.

PDF는 기존 PDF 테스트 빌더(`test_parser_pdf._build_pdf_bytes`)로 그 자리에서 만들고,
손상은 해당 페이지 FlateDecode 스트림의 압축 데이터를 덮어써 재현한다.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from autoetl.cli import main as cli_main
from autoetl.parser import ParseOptions, ParserInputError, parse_document

from .test_parser_pdf import _build_pdf_bytes, _PdfPageSpec

_CONTENT_STREAM_RE = re.compile(
    rb"<< /Length \d+ >>\s*stream\r?\n(?P<body>.*?)\r?\nendstream", re.DOTALL
)
_BODY_GROUP = "body"


def _flate_stream_payload(pdf_bytes: bytes, *, text: str) -> tuple[int, int]:
    """지정한 텍스트를 담은 페이지 내용 스트림(`<< /Length n >> stream ... endstream`) 본문 구간."""
    needle = text.encode("latin-1")
    for match in _CONTENT_STREAM_RE.finditer(pdf_bytes):
        if needle in match.group(_BODY_GROUP):
            return match.start(_BODY_GROUP), match.end(_BODY_GROUP)
    raise AssertionError("텍스트를 담은 페이지 내용 스트림을 찾지 못했다")


def _corrupt_page_stream(pdf_bytes: bytes, *, page_text: str) -> bytes:
    """해당 페이지 텍스트를 담은 내용 스트림을 `zlib`이 풀 수 없는 바이트로 덮어쓴다."""
    data = bytearray(pdf_bytes)
    start, end = _flate_stream_payload(pdf_bytes, text=page_text)
    data[start:end] = b"\xff" * (end - start)
    return bytes(data)


def _corrupt_pages(pdf_bytes: bytes, page_texts: list[str]) -> bytes:
    corrupted = pdf_bytes
    for text in page_texts:
        corrupted = _corrupt_page_stream(corrupted, page_text=text)
    return corrupted


def _build_multipage_pdf(page_texts: list[str]) -> bytes:
    pages: list[_PdfPageSpec] = []
    for text in page_texts:
        page = _PdfPageSpec()
        page.add_text(text, 60, 100, size=12.0)
        pages.append(page)
    return _build_pdf_bytes(pages)


def test_single_corrupt_page_is_skipped_with_warning(tmp_path: Path) -> None:
    """한 페이지의 내용 스트림만 깨지면 나머지 페이지 내용은 남고 경고가 붙는다."""
    page_texts = ["FirstPageContent", "SecondPageContent", "ThirdPageContent"]
    pdf_bytes = _build_multipage_pdf(page_texts)
    pdf_path = tmp_path / "partial.pdf"
    pdf_path.write_bytes(_corrupt_page_stream(pdf_bytes, page_text=page_texts[1]))

    doc = parse_document(pdf_path, options=ParseOptions(extract_crops=False))

    all_text = "\n".join(block.text for page in doc.pages for block in page.blocks)
    assert [page.page for page in doc.pages] == [1, 3]
    assert "FirstPageContent" in all_text
    assert "ThirdPageContent" in all_text
    assert any("건너뜀" in warning for warning in doc.warnings)


def test_all_corrupt_pages_raise_input_error_and_cli_exits_one(tmp_path: Path) -> None:
    """모든 페이지가 깨지면 입력 오류로 끝나고 CLI 종료 코드는 1이다."""
    page_texts = ["BrokenPageA", "BrokenPageB"]
    corrupted = _corrupt_pages(_build_multipage_pdf(page_texts), page_texts)
    pdf_path = tmp_path / "all_broken.pdf"
    pdf_path.write_bytes(corrupted)

    with pytest.raises(ParserInputError):
        parse_document(pdf_path, options=ParseOptions(extract_crops=False))

    assert cli_main(["parse", str(pdf_path)]) == 1


def test_page_parser_input_error_is_not_skipped(monkeypatch: pytest.MonkeyPatch) -> None:
    """페이지 추출 중 입력 오류는 경고로 건너뛰지 않고 그대로 전파한다."""
    import io

    import pypdf

    from autoetl.parser.pdf import extractor

    def _raise_input_error(_page: object, _page_number: int) -> object:
        raise ParserInputError("페이지 입력 오류")

    monkeypatch.setattr(extractor, "extract_page_primitives", _raise_input_error)
    reader = pypdf.PdfReader(io.BytesIO(_build_multipage_pdf(["PageA", "PageB"])))

    with pytest.raises(ParserInputError, match="페이지 입력 오류"):
        extractor._extract_pages_tolerating_errors(reader, [1, 2])
