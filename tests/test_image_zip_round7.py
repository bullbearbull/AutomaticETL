"""ZIP 컨테이너 가드(`parser/_zip`) 회귀 테스트 — LZMA로 압축된 부품이 손상된 문서.

`zipfile`은 LZMA(ZIP_LZMA) 멤버의 압축 스트림·속성 헤더가 깨지면 `lzma.LZMAError`를
올린다. 이 예외가 `ZIP_MEMBER_ERRORS` 밖이면 손상된 문서가 사용자용
`ParserInputError`(CLI 종료 코드 1) 대신 내부 오류(종료 코드 3)로 끝난다.

바이너리 픽스처는 커밋하지 않고, 기존 테스트 빌더가 만든 문서의 부품을 LZMA로
다시 압축한 뒤 스트림 한가운데 한 바이트만 뒤집어 손상을 만든다.
"""

from __future__ import annotations

import re
import struct
import zipfile
from pathlib import Path

import pytest

from autoetl.cli import main as cli_main
from autoetl.parser import ParseOptions, ParserInputError, parse_document
from autoetl.parser.docx.ooxml import DocxPackage

from .test_parser_docx import _build_rich_sample_docx
from .test_parser_pptx import _build_rich_demo_pptx
from .test_parser_xlsx import _build_rich_sample_xlsx

_LOCAL_HEADER_SIZE = 30
_PARSER_ERROR_MESSAGE = "문서를 처리할 수 없다"


def _rezip_with_lzma(source: Path, target: Path) -> Path:
    """모든 부품을 LZMA 압축 방식으로 다시 담은 같은 문서를 만든다."""
    with (
        zipfile.ZipFile(source) as zin,
        zipfile.ZipFile(target, "w", compression=zipfile.ZIP_LZMA) as zout,
    ):
        for info in zin.infolist():
            zout.writestr(info.filename, zin.read(info))
    return target


def _corrupt_member_stream(source: Path, target: Path, member_name: str) -> Path:
    """멤버의 압축 스트림 가운데 한 바이트를 뒤집어 LZMA 데이터만 깨뜨린다."""
    data = bytearray(source.read_bytes())
    with zipfile.ZipFile(source) as zf:
        info = zf.getinfo(member_name)
    header = info.header_offset
    name_len, extra_len = struct.unpack("<HH", data[header + 26 : header + 30])
    middle = header + _LOCAL_HEADER_SIZE + name_len + extra_len + info.compress_size // 2
    data[middle] ^= 0xFF
    target.write_bytes(bytes(data))
    return target


def _damaged_docx(tmp_path: Path) -> Path:
    source = _build_rich_sample_docx(tmp_path / "source.docx")
    intact = _rezip_with_lzma(source, tmp_path / "lzma.docx")
    return _corrupt_member_stream(intact, tmp_path / "damaged.docx", "word/document.xml")


def test_lzma_compressed_docx_without_damage_still_parses(tmp_path: Path) -> None:
    """손상이 없는 LZMA 압축 docx는 그대로 파싱돼야 한다(손상 픽스처의 대조군)."""
    source = _build_rich_sample_docx(tmp_path / "source.docx")
    intact = _rezip_with_lzma(source, tmp_path / "lzma.docx")
    doc = parse_document(intact, options=ParseOptions(extract_crops=False))
    assert len(doc.pages) == 4


def test_corrupt_lzma_member_read_returns_none(tmp_path: Path) -> None:
    """LZMA로 압축된 word/document.xml이 손상돼도 읽기는 예외 없이 None으로 낮춰진다."""
    damaged = _damaged_docx(tmp_path)
    with DocxPackage(damaged) as package:
        assert package.read_bytes("word/document.xml") is None


def test_corrupt_lzma_docx_parse_raises_parser_input_error(tmp_path: Path) -> None:
    """손상된 LZMA docx는 parse_document에서 내부 예외 대신 ParserInputError로 끝난다."""
    damaged = _damaged_docx(tmp_path)
    with pytest.raises(ParserInputError, match=re.escape("word/document.xml")):
        parse_document(damaged, options=ParseOptions(extract_crops=False))


def test_corrupt_lzma_docx_cli_exits_with_code_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """CLI는 손상된 LZMA 부품 문서를 사용자 입력 오류(종료 코드 1)로 보고한다."""
    damaged = _damaged_docx(tmp_path)
    assert cli_main(["parse", str(damaged), "--plan-only"]) == 1
    captured = capsys.readouterr()
    assert _PARSER_ERROR_MESSAGE in captured.err


def test_corrupt_lzma_pptx_slide_becomes_empty_with_warning(tmp_path: Path) -> None:
    """LZMA로 압축된 슬라이드 XML 손상은 전체 파싱 성공·빈 슬라이드·경고로 처리한다."""
    source = _build_rich_demo_pptx(tmp_path / "source.pptx")
    intact = _rezip_with_lzma(source, tmp_path / "lzma.pptx")
    damaged = _corrupt_member_stream(intact, tmp_path / "damaged.pptx", "ppt/slides/slide1.xml")

    doc = parse_document(damaged, options=ParseOptions(pages=(1,), extract_crops=False))

    assert len(doc.pages) == 1
    assert doc.pages[0].blocks == []
    assert any("슬라이드 XML(ppt/slides/slide1.xml)을 파싱할 수 없다." in w for w in doc.warnings)


def test_corrupt_lzma_xlsx_part_raises_parser_input_error(tmp_path: Path) -> None:
    """손상된 LZMA 부품을 가진 xlsx는 ParserInputError로 보고한다."""
    source = _build_rich_sample_xlsx(tmp_path / "source.xlsx")
    intact = _rezip_with_lzma(source, tmp_path / "lzma.xlsx")
    damaged = _corrupt_member_stream(intact, tmp_path / "damaged.xlsx", "xl/workbook.xml")
    with pytest.raises(ParserInputError, match=re.escape("xl/workbook.xml")):
        parse_document(damaged, options=ParseOptions(extract_crops=False))
