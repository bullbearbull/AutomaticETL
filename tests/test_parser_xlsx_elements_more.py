"""XLSX 시트 분할 추가 회귀 테스트."""

from __future__ import annotations

from autoetl.parser.docx.elements import RawDocxTableItem
from autoetl.parser.xlsx.elements import (
    _CellValue,
    _segment_sheet_to_items,
)
from autoetl.parser.xlsx.ooxml import XlsxSheetRef


def test_bordered_one_column_band_stays_a_table() -> None:
    sheet = XlsxSheetRef(
        sheet_index=1,
        name="가상 시트",
        sheet_id="1",
        part_path="xl/worksheets/sheet1.xml",
    )
    cells = {
        (0, 0): _CellValue(0, 0, "항목", has_border=True),
        (1, 0): _CellValue(1, 0, "사과", has_border=True),
        (2, 0): _CellValue(2, 0, "바나나", has_border=True),
    }

    items = _segment_sheet_to_items(sheet, cells, [], [0])
    tables = [item for item in items if isinstance(item, RawDocxTableItem)]

    assert len(tables) == 1
    assert tables[0].table.headers == ["항목"]
    assert tables[0].table.rows == [["사과"], ["바나나"]]


def test_single_bordered_title_above_a_table_stays_its_caption() -> None:
    sheet = XlsxSheetRef(
        sheet_index=1,
        name="가상 시트",
        sheet_id="1",
        part_path="xl/worksheets/sheet1.xml",
    )
    cells = {
        (0, 0): _CellValue(0, 0, "가상 현황", has_border=True),
        (2, 0): _CellValue(2, 0, "지점", has_border=True),
        (2, 1): _CellValue(2, 1, "금액", has_border=True),
        (3, 0): _CellValue(3, 0, "서울", has_border=True),
        (3, 1): _CellValue(3, 1, "10", has_border=True),
    }

    items = _segment_sheet_to_items(sheet, cells, [], [0])
    tables = [item for item in items if isinstance(item, RawDocxTableItem)]

    assert [table.table.caption for table in tables] == ["가상 현황"]
