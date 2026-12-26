"""`xlsx_writer`가 깨진 파일이나 넓어진 권한을 남기지 않는지 보는 테스트."""

from __future__ import annotations

import os
import stat
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pytest

from autoetl.parser.xlsx_writer import XlsxNumber, XlsxSheet, XlsxText, write_xlsx_workbook

_NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def _sheet_names(path: Path) -> list[str]:
    with zipfile.ZipFile(path) as zf:
        root = ET.fromstring(zf.read("xl/workbook.xml"))
    return [sheet.attrib["name"] for sheet in root.findall("m:sheets/m:sheet", _NS)]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("표\ufffe제목", "표_제목"),
        ("표\uffff제목", "표_제목"),
        ("표\ud800제목", "표_제목"),
        ("표\x7f제목", "표_제목"),
        ("표\x85제목", "표_제목"),
    ],
)
def test_sheet_name_replaces_xml_unsafe_characters(tmp_path: Path, raw: str, expected: str) -> None:
    """XML에 쓸 수 없는 글자가 든 시트 이름도 읽을 수 있는 파일로 쓴다."""
    out = tmp_path / "book.xlsx"
    write_xlsx_workbook(out, [XlsxSheet(raw, [[XlsxText("값")]])])

    assert _sheet_names(out) == [expected]


@pytest.mark.parametrize(
    "value",
    ["", "NaN", "inf", "-inf", "1,000", "1 000", "12a", "1E+400", "-1E+400", "1E-400"],
)
def test_invalid_number_value_is_rejected_before_writing(tmp_path: Path, value: str) -> None:
    """엑셀이 담을 수 없는 숫자 값은 깨진 파일을 만들지 않고 거절한다."""
    out = tmp_path / "book.xlsx"
    write_xlsx_workbook(out, [XlsxSheet("s", [[XlsxText("이전")]])])
    before = out.read_bytes()

    sheets = [XlsxSheet("s", [[XlsxNumber(value, "0")]])]
    with pytest.raises(ValueError, match="숫자"):
        write_xlsx_workbook(out, sheets)

    assert out.read_bytes() == before


@pytest.mark.parametrize("format_code", ["", "0\x01", "0\ud800", "0\ufffe"])
def test_invalid_number_format_is_rejected_before_writing(tmp_path: Path, format_code: str) -> None:
    """빈 숫자 서식이나 XML에 쓸 수 없는 서식은 파일을 만들기 전에 거절한다."""
    out = tmp_path / "book.xlsx"

    sheets = [XlsxSheet("s", [[XlsxNumber("1", format_code)]])]
    with pytest.raises(ValueError, match="서식"):
        write_xlsx_workbook(out, sheets)

    assert not out.exists()


@pytest.mark.skipif(os.name != "posix", reason="파일 권한은 POSIX에서만 본다.")
def test_replacing_a_file_keeps_its_permissions(tmp_path: Path) -> None:
    """기존 파일을 바꿀 때 그 파일의 권한을 넓히지 않는다."""
    out = tmp_path / "book.xlsx"
    write_xlsx_workbook(out, [XlsxSheet("s", [[XlsxText("이전")]])])
    out.chmod(0o600)

    write_xlsx_workbook(out, [XlsxSheet("s", [[XlsxText("새 값")]])])

    assert stat.S_IMODE(out.stat().st_mode) == 0o600
