"""ZIP 컨테이너 손상 처리 회귀 테스트(PPTX·DOCX·XLSX·HWPX).

두 종류의 손상을 합성 문서 빌더로 그 자리에서 재현한다.

1. 중앙 디렉터리의 "version needed to extract" 값을 13.0(>= 130)으로 올리면
   `zipfile`이 `NotImplementedError`를 올린다. 이 예외가 내부 오류(CLI 종료 코드 3)로
   새지 않고 사용자용 `ParserInputError`(종료 코드 1)로 변환돼야 한다.
2. 본문이 아닌 멤버(관계 파일 등)의 deflate 스트림을 깨뜨리면 `zlib.error`가 올 수 있다.
   이런 부속 파트 손상으로 문서 전체 처리(내부 오류)가 중단되지 않아야 한다.

바이너리 픽스처는 커밋하지 않고, 기존 테스트 빌더가 만든 아카이브 바이트를 변형한다.
"""

from __future__ import annotations

import struct
import zipfile
from collections.abc import Callable
from pathlib import Path

import pytest

from autoetl.cli import main as cli_main
from autoetl.parser import ParseOptions, ParserInputError, parse_document
from autoetl.parser.docx.ooxml import DocxPackage
from autoetl.parser.hwp.adapter import _validate_hwpx_container
from autoetl.parser.pptx.ooxml import PptxPackage
from autoetl.parser.xlsx.ooxml import XlsxPackage

from .test_parser_docx import _build_rich_sample_docx
from .test_parser_hwpx import _build_rich_sample_hwpx
from .test_parser_pptx import _build_rich_demo_pptx
from .test_parser_xlsx import _build_rich_sample_xlsx

_CD_SIGNATURE = b"PK\x01\x02"
_EOCD_SIGNATURE = b"PK\x05\x06"
_CD_VERSION_NEEDED_OFFSET = 6
_CD_HEADER_SIZE = 46
_UNSUPPORTED_VERSION = 130  # 13.0 — zipfile이 지원하지 않는 버전
_LOCAL_HEADER_SIZE = 30

_PARSER_ERROR_MESSAGE = "문서를 처리할 수 없다"


def _inflate_central_directory_version(path: Path, version: int = _UNSUPPORTED_VERSION) -> Path:
    """모든 중앙 디렉터리 항목의 version-needed 필드를 `version`으로 덮어쓴다."""
    data = bytearray(path.read_bytes())
    eocd = data.rfind(_EOCD_SIGNATURE)
    assert eocd >= 0
    (entry_count,) = struct.unpack("<H", data[eocd + 10 : eocd + 12])
    (offset,) = struct.unpack("<I", data[eocd + 16 : eocd + 20])
    assert entry_count > 0
    for _ in range(entry_count):
        assert data[offset : offset + 4] == _CD_SIGNATURE
        struct.pack_into("<H", data, offset + _CD_VERSION_NEEDED_OFFSET, version)
        name_len, extra_len, comment_len = struct.unpack("<HHH", data[offset + 28 : offset + 34])
        offset += _CD_HEADER_SIZE + name_len + extra_len + comment_len
    path.write_bytes(bytes(data))
    return path


def _member_data_offset(data: bytes, info: zipfile.ZipInfo) -> int:
    header = info.header_offset
    assert data[header : header + 4] == b"PK\x03\x04"
    name_len, extra_len = struct.unpack("<HH", data[header + 26 : header + 30])
    return int(header + _LOCAL_HEADER_SIZE + name_len + extra_len)


def _corrupt_member_payload(source: Path, target: Path, member_name: str) -> Path:
    """멤버의 압축 스트림 전체를 반전해 deflate 데이터를 깨뜨린다."""
    data = bytearray(source.read_bytes())
    with zipfile.ZipFile(source) as zf:
        info = zf.getinfo(member_name)
    start = _member_data_offset(bytes(data), info)
    for index in range(start, start + info.compress_size):
        data[index] ^= 0xFF
    target.write_bytes(bytes(data))
    return target


def _package_opener(extension: str) -> Callable[[Path], object]:
    openers: dict[str, Callable[[Path], object]] = {
        ".pptx": PptxPackage,
        ".docx": DocxPackage,
        ".xlsx": XlsxPackage,
    }
    if extension == ".hwpx":

        def _open_hwpx(path: Path) -> object:
            return _validate_hwpx_container(path)

        return _open_hwpx
    return openers[extension]


_FORMAT_BUILDERS: dict[str, Callable[[Path], Path]] = {
    ".pptx": _build_rich_demo_pptx,
    ".docx": _build_rich_sample_docx,
    ".xlsx": _build_rich_sample_xlsx,
    ".hwpx": _build_rich_sample_hwpx,
}


def _build_mutated(extension: str, tmp_path: Path) -> Path:
    original = _FORMAT_BUILDERS[extension](tmp_path / f"source{extension}")
    target = tmp_path / f"version{extension}"
    target.write_bytes(original.read_bytes())
    return _inflate_central_directory_version(target)


@pytest.mark.parametrize("extension", sorted(_FORMAT_BUILDERS))
def test_unsupported_zip_version_raises_parser_input_error(extension: str, tmp_path: Path) -> None:
    """version-needed >= 130 ZIP은 패키지 개방 단계에서 ParserInputError가 된다."""
    mutated = _build_mutated(extension, tmp_path)
    opener = _package_opener(extension)
    with pytest.raises(ParserInputError):
        opener(mutated)


@pytest.mark.parametrize("extension", sorted(_FORMAT_BUILDERS))
def test_unsupported_zip_version_is_rejected_during_parse(extension: str, tmp_path: Path) -> None:
    """동일 손상 파일은 parse_document에서도 내부 예외 대신 ParserInputError로 끝난다."""
    mutated = _build_mutated(extension, tmp_path)
    with pytest.raises(ParserInputError):
        parse_document(mutated, options=ParseOptions(extract_crops=False))


@pytest.mark.parametrize("extension", sorted(_FORMAT_BUILDERS))
def test_unsupported_zip_version_cli_exits_with_code_1(
    extension: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """CLI는 미지원 ZIP 버전을 사용자 입력 오류(종료 코드 1)로 보고한다."""
    mutated = _build_mutated(extension, tmp_path)
    assert cli_main(["parse", str(mutated), "--plan-only"]) == 1
    captured = capsys.readouterr()
    assert _PARSER_ERROR_MESSAGE in captured.err


@pytest.mark.parametrize(
    ("extension", "member_name"),
    [
        (".pptx", "ppt/slides/_rels/slide1.xml.rels"),
        (".docx", "word/_rels/document.xml.rels"),
    ],
)
def test_corrupt_relationship_member_does_not_abort_processing(
    extension: str, member_name: str, tmp_path: Path
) -> None:
    """슬라이드/본문이 아닌 관계 파트의 deflate 손상으로 내부 오류가 나지 않는다."""
    source = _FORMAT_BUILDERS[extension](tmp_path / f"source{extension}")
    corrupted = _corrupt_member_payload(source, tmp_path / f"rels{extension}", member_name)
    doc = parse_document(corrupted, options=ParseOptions(extract_crops=False))
    assert doc.pages


@pytest.mark.parametrize(
    ("extension", "opener", "member_name"),
    [
        (".pptx", PptxPackage, "ppt/slides/slide1.xml"),
        (".docx", DocxPackage, "word/document.xml"),
    ],
)
def test_corrupt_core_member_is_contained(
    extension: str,
    opener: type[PptxPackage] | type[DocxPackage],
    member_name: str,
    tmp_path: Path,
) -> None:
    """본문 핵심 파트 손상도 내부 예외로 새지 않는다(빈 파트 또는 ParserInputError)."""
    source = _FORMAT_BUILDERS[extension](tmp_path / f"source{extension}")
    corrupted = _corrupt_member_payload(source, tmp_path / f"core{extension}", member_name)
    try:
        with opener(corrupted) as package:
            data = package.read_bytes(member_name)
    except ParserInputError:
        return
    assert data is None


def _corrupt_member_crc(source: Path, target: Path, member_name: str) -> Path:
    """중앙 디렉터리의 CRC 값만 덮어써 멤버 무결성 검사(CRC)만 깨뜨린다."""
    raw = bytearray(source.read_bytes())
    eocd = raw.rfind(_EOCD_SIGNATURE)
    offset = struct.unpack("<I", raw[eocd + 16 : eocd + 20])[0]
    while raw[offset : offset + 4] == _CD_SIGNATURE:
        name_len, extra_len, comment_len = struct.unpack("<HHH", raw[offset + 28 : offset + 34])
        name = bytes(raw[offset + _CD_HEADER_SIZE : offset + _CD_HEADER_SIZE + name_len])
        if name == member_name.encode("utf-8"):
            raw[offset + 16 : offset + 20] = b"\xde\xad\xbe\xef"
            target.write_bytes(bytes(raw))
            return target
        offset += _CD_HEADER_SIZE + name_len + extra_len + comment_len
    raise AssertionError(f"ZIP 중앙 디렉터리에 멤버가 없다: {member_name}")


def test_pptx_selected_slide_with_corrupt_xml_becomes_empty_with_warning(tmp_path: Path) -> None:
    """선택한 슬라이드 XML의 CRC가 깨지면 전체 파싱 성공·빈 페이지·경고로 처리한다."""
    source = _build_rich_demo_pptx(tmp_path / "source.pptx")
    corrupted = _corrupt_member_crc(
        source, tmp_path / "corrupt_slide3.pptx", "ppt/slides/slide3.xml"
    )
    with zipfile.ZipFile(corrupted) as zf:
        info = zf.getinfo("ppt/slides/slide3.xml")
        with pytest.raises(zipfile.BadZipFile, match="CRC"):
            zf.read(info)

    doc = parse_document(corrupted, options=ParseOptions(pages=(3,), extract_crops=False))

    assert len(doc.pages) == 1
    assert doc.pages[0].page == 3
    assert doc.pages[0].blocks == []
    assert doc.pages[0].tables == []
    assert any("슬라이드 XML(ppt/slides/slide3.xml)을 파싱할 수 없다." in w for w in doc.warnings)


def test_pptx_unselected_slides_are_unaffected_by_corrupt_slide_crc(tmp_path: Path) -> None:
    """선택하지 않은 슬라이드만 손상되면 선택된 슬라이드 결과와 경고가 그대로다."""
    source = _build_rich_demo_pptx(tmp_path / "source.pptx")
    corrupted = _corrupt_member_crc(
        source, tmp_path / "corrupt_slide3_unselected.pptx", "ppt/slides/slide3.xml"
    )

    doc = parse_document(corrupted, options=ParseOptions(pages=(2,), extract_crops=False))

    assert len(doc.pages) == 1
    assert doc.pages[0].page == 2
    assert any(b.text.strip() for b in doc.pages[0].blocks)
    assert not any("ppt/slides/slide3.xml" in w for w in doc.warnings)
