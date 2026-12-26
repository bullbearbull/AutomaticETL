"""엑셀 시트 이름의 UTF-16 길이 회귀 테스트."""

from __future__ import annotations

import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from autoetl.parser.xlsx_writer import XlsxSheet, XlsxText, _utf16_length, write_xlsx_workbook

_NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def _sheet_names(path: Path) -> list[str]:
    with zipfile.ZipFile(path) as zf:
        root = ET.fromstring(zf.read("xl/workbook.xml"))
    return [sheet.attrib["name"] for sheet in root.findall("m:sheets/m:sheet", _NS)]


def test_sheet_name_truncation_counts_utf16_units(tmp_path: Path) -> None:
    out = tmp_path / "book.xlsx"
    write_xlsx_workbook(out, [XlsxSheet("A" * 30 + "😀", [[XlsxText("값")]])])

    # 이모지는 UTF-16 두 단위이므로 31자 안에 넣을 수 없다.
    assert _sheet_names(out) == ["A" * 30]


def test_sheet_name_suffix_truncation_counts_utf16_units(tmp_path: Path) -> None:
    out = tmp_path / "book.xlsx"
    base = "😀" * 15 + "A"
    write_xlsx_workbook(out, [XlsxSheet(base, []), XlsxSheet(base, [])])

    names = _sheet_names(out)
    assert names[0] == base
    # 두 번째 이름은 `_2`를 붙이고도 UTF-16 31단위 이하여야 한다.
    assert names[1] == "😀" * 14 + "_2"
    assert _utf16_length(names[1]) <= 31
