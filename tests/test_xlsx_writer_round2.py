"""`xlsx_writer`의 `_xHHHH_` 이스케이프 경계 회귀 테스트."""

from __future__ import annotations

import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pytest

from autoetl.parser.xlsx.ooxml import XlsxPackage, _decode_x_text_escapes
from autoetl.parser.xlsx_writer import XlsxSheet, XlsxText, write_xlsx_workbook

_NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def _sheet_names(path: Path) -> list[str]:
    with zipfile.ZipFile(path) as zf:
        root = ET.fromstring(zf.read("xl/workbook.xml"))
    return [sheet.attrib["name"] for sheet in root.findall("m:sheets/m:sheet", _NS)]


def _shared_strings(path: Path) -> list[str]:
    with zipfile.ZipFile(path) as zf:
        root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
    return [
        "".join(t.text or "" for t in si.iterfind("m:t", _NS)) for si in root.iterfind("m:si", _NS)
    ]


@pytest.mark.parametrize("name", ["_x0041_", "_x000D_", "_x005F_x0041_"])
def test_sheet_name_keeps_literal_x_escape_text(tmp_path: Path, name: str) -> None:
    """시트 이름의 `_xHHHH_` 꼴 글자는 엑셀이 풀지 않도록 이스케이프해 적는다."""
    out = tmp_path / "book.xlsx"
    write_xlsx_workbook(out, [XlsxSheet(name, [[XlsxText("값")]])])

    assert [_decode_x_text_escapes(n) for n in _sheet_names(out)] == [name]
    with XlsxPackage(out) as package:
        assert [ref.name for ref in package.list_sheets()] == [name]


@pytest.mark.parametrize("text", ["_x0041\r", "_x0041\r\n", "_x0041\x00", "_x0041\ufffe"])
def test_cell_text_keeps_literal_x_escape_text_before_control_char(
    tmp_path: Path, text: str
) -> None:
    """제어 문자 앞의 `_xHHHH`는 그 문자가 `_xHHHH_`로 적혀도 엑셀이 풀지 않게 한다."""
    out = tmp_path / "book.xlsx"
    write_xlsx_workbook(out, [XlsxSheet("s", [[XlsxText(text)]])])

    assert [_decode_x_text_escapes(raw) for raw in _shared_strings(out)] == [text]
