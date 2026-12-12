"""손상된 PDF 페이지 내용 처리 회귀 테스트.

페이지 하나의 내용 스트림이 깨져도 나머지 페이지는 읽고, 깨진 페이지만 경고와 함께
건너뛰어야 한다. 모든 페이지가 깨진 경우에만 사용자 입력 오류(CLI 종료 코드 1)로 끝난다.

PDF는 기존 PDF 테스트 빌더(`test_parser_pdf._build_pdf_bytes`)로 그 자리에서 만들고,
손상은 해당 페이지 FlateDecode 스트림의 압축 데이터를 덮어써 재현한다.
"""

from __future__ import annotations

import io
import json
import re
from pathlib import Path

import pytest

from autoetl.cli import main as cli_main
from autoetl.docindex.store import build_document_index
from autoetl.parser import ParseOptions, ParserInputError, parse_document
from autoetl.parser.pdf.extractor import skipped_page_warnings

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
    import pypdf

    from autoetl.parser.pdf import extractor

    def _raise_input_error(_page: object, _page_number: int) -> object:
        raise ParserInputError("페이지 입력 오류")

    monkeypatch.setattr(extractor, "extract_page_primitives", _raise_input_error)
    reader = pypdf.PdfReader(io.BytesIO(_build_multipage_pdf(["PageA", "PageB"])))

    with pytest.raises(ParserInputError, match="페이지 입력 오류"):
        extractor._extract_pages_tolerating_errors(reader, [1, 2])


def _write_broken_pdf(path: Path) -> Path:
    """두 번째 페이지만 깨진 PDF(`partial.pdf`)를 쓰고 경로를 돌려준다."""
    page_texts = ["FirstPageContent", "SecondPageContent"]
    pdf_path = path / "partial.pdf"
    pdf_path.write_bytes(
        _corrupt_page_stream(_build_multipage_pdf(page_texts), page_text=page_texts[1])
    )
    return pdf_path


_BROKEN_PAGE_WARNING = "경고: 2쪽 내용을 읽지 못해 건너뜀"


def test_skipped_page_warnings_filters_only_skip_warnings() -> None:
    warnings = [
        "2쪽 내용을 읽지 못해 건너뜀",
        "p.1: 표 머리글이 없다",
        "3쪽 내용을 읽지 못해 건너뜀",
        "12쪽 내용을 읽지 못해 건너뜀 (일부만)",
        " 4쪽 내용을 읽지 못해 건너뜀",
    ]

    assert skipped_page_warnings(warnings) == [
        "2쪽 내용을 읽지 못해 건너뜀",
        "3쪽 내용을 읽지 못해 건너뜀",
    ]
    assert skipped_page_warnings([]) == []


def test_cli_chunks_prints_skip_warning_to_stderr(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """chunks 형식은 stdout이 JSONL만 유지되고, 건너뛴 페이지 경고는 stderr로 나간다."""
    pdf_path = _write_broken_pdf(tmp_path)

    code = cli_main(["parse", str(pdf_path), "--format", "chunks"])
    out, err = capsys.readouterr()

    assert code == 0
    lines = [line for line in out.splitlines() if line.strip()]
    assert all(isinstance(json.loads(line), dict) for line in lines)
    assert any("FirstPageContent" in line for line in lines)
    assert err == f"{_BROKEN_PAGE_WARNING}\n"


def test_cli_out_bundle_prints_skip_warning_to_stderr(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    pdf_path = _write_broken_pdf(tmp_path)
    out_dir = tmp_path / "bundle"

    code = cli_main(["parse", str(pdf_path), "--out", str(out_dir)])
    err = capsys.readouterr().err

    assert code == 0
    assert (out_dir / "parsed.json").exists()
    assert _BROKEN_PAGE_WARNING in err.splitlines()


def test_cli_normal_pdf_has_no_skip_warning(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    pdf_path = tmp_path / "normal.pdf"
    pdf_path.write_bytes(_build_multipage_pdf(["FirstPageContent", "SecondPageContent"]))

    code = cli_main(["parse", str(pdf_path), "--format", "chunks"])
    err = capsys.readouterr().err

    assert code == 0
    assert "건너뜀" not in err


@pytest.mark.parametrize("replace", [False, True])
def test_index_records_skip_warning_and_indexes_document(tmp_path: Path, replace: bool) -> None:
    pdf_path = _write_broken_pdf(tmp_path)

    summary = build_document_index(pdf_path, tmp_path / "index.sqlite", replace=replace)

    assert summary.documents_indexed == 1
    assert summary.documents_skipped == 0
    assert summary.warnings == ["partial.pdf: 2쪽 내용을 읽지 못해 건너뜀"]
