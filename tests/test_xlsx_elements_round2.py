"""XLSX 도형과 워크시트 목록의 실제 입력 경계를 검증한다."""

from __future__ import annotations

import zipfile
from pathlib import Path

from autoetl.parser.docx.elements import RawDocxTableItem
from autoetl.parser.image_io import encode_png
from autoetl.parser.pptx.elements import RawPptxImage
from autoetl.parser.xlsx.elements import (
    _CellValue,
    _extract_sheet_drawings,
    _segment_sheet_to_items,
)
from autoetl.parser.xlsx.ooxml import XlsxPackage, XlsxSheetRef

_NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_NS_REL = "http://schemas.openxmlformats.org/package/2006/relationships"


def _write_zip(path: Path, parts: dict[str, str | bytes]) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, text in parts.items():
            archive.writestr(name, text)
    return path


def _png() -> bytes:
    return encode_png(b"\x33\x66\x99" * 4, 2, 2)


def test_chart_sheet_is_not_returned_as_an_empty_worksheet(tmp_path: Path) -> None:
    workbook = (
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        f'xmlns:r="{_NS_R}"><sheets>'
        '<sheet name="자료" sheetId="1" r:id="rId1"/>'
        '<sheet name="차트" sheetId="2" r:id="rId2"/>'
        "</sheets></workbook>"
    )
    rels = (
        f'<Relationships xmlns="{_NS_REL}">'
        f'<Relationship Id="rId1" Type="{_NS_R}/worksheet" Target="worksheets/sheet1.xml"/>'
        f'<Relationship Id="rId2" Type="{_NS_R}/chartsheet" Target="chartsheets/sheet1.xml"/>'
        "</Relationships>"
    )
    path = _write_zip(
        tmp_path / "chart-sheet.xlsx",
        {
            "xl/workbook.xml": workbook,
            "xl/_rels/workbook.xml.rels": rels,
            "xl/worksheets/sheet1.xml": "<worksheet/>",
            "xl/chartsheets/sheet1.xml": "<chartsheet/>",
        },
    )
    with XlsxPackage(path) as package:
        assert [sheet.name for sheet in package.list_sheets()] == ["자료"]


def test_drawing_alternate_content_does_not_duplicate_picture(tmp_path: Path) -> None:
    sheet_rels = (
        f'<Relationships xmlns="{_NS_REL}"><Relationship Id="rId1" '
        f'Type="{_NS_R}/drawing" Target="../drawings/drawing1.xml"/></Relationships>'
    )
    drawing = (
        '<xdr:wsDr xmlns:xdr="http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing" '
        f'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="{_NS_R}" '
        'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
        'xmlns:asvg="http://schemas.microsoft.com/office/drawing/2016/SVG/main">'
        '<mc:AlternateContent><mc:Choice Requires="asvg"><xdr:pic>'
        '<xdr:nvPicPr><xdr:cNvPr id="2" name="선택 그림"/></xdr:nvPicPr>'
        '<xdr:blipFill><a:blip r:embed="rIdPng"><a:ext '
        'uri="{96DAC541-7B7A-43D3-8B79-37D633B846F1}">'
        '<asvg:svgBlip r:embed="rIdSvg"/></a:ext></a:blip></xdr:blipFill></xdr:pic>'
        "</mc:Choice><mc:Fallback><xdr:pic>"
        '<xdr:nvPicPr><xdr:cNvPr id="2" name="대체 그림"/></xdr:nvPicPr>'
        '<xdr:blipFill><a:blip r:embed="rIdFallback"/></xdr:blipFill></xdr:pic>'
        "</mc:Fallback></mc:AlternateContent></xdr:wsDr>"
    )
    drawing_rels = (
        f'<Relationships xmlns="{_NS_REL}">'
        f'<Relationship Id="rIdPng" Type="{_NS_R}/image" Target="../media/choice.png"/>'
        f'<Relationship Id="rIdSvg" Type="{_NS_R}/image" Target="../media/choice.svg"/>'
        f'<Relationship Id="rIdFallback" Type="{_NS_R}/image" Target="../media/fallback.png"/>'
        "</Relationships>"
    )
    path = _write_zip(
        tmp_path / "alternate.xlsx",
        {
            "xl/worksheets/_rels/sheet1.xml.rels": sheet_rels,
            "xl/drawings/drawing1.xml": drawing,
            "xl/drawings/_rels/drawing1.xml.rels": drawing_rels,
            "xl/media/choice.png": _png(),
            "xl/media/fallback.png": _png(),
        },
    )
    with XlsxPackage(path) as package:
        items = _extract_sheet_drawings(package, "xl/worksheets/sheet1.xml", [0])
    images = [item for item in items if isinstance(item, RawPptxImage)]
    assert [(image.name, image.media_part) for image in images] == [
        ("선택 그림", "xl/media/choice.png")
    ]


def test_side_by_side_tables_are_not_mixed_across_empty_column() -> None:
    sheet = XlsxSheetRef(1, "자료", "1", "xl/worksheets/sheet1.xml")
    cells = {}
    rows = [
        ["지점", "금액", "", "지점", "금액"],
        ["서울", "10", "", "부산", "20"],
        ["인천", "30", "", "대구", "40"],
    ]
    for row, values in enumerate(rows):
        for col, value in enumerate(values):
            if value:
                cells[(row, col)] = _CellValue(row, col, value, has_border=True)
    items = _segment_sheet_to_items(sheet, cells, [], [0])
    tables = [item.table for item in items if isinstance(item, RawDocxTableItem)]
    assert [table.headers for table in tables] == [["지점", "금액"], ["지점", "금액"]]
    assert [table.rows for table in tables] == [
        [["서울", "10"], ["인천", "30"]],
        [["부산", "20"], ["대구", "40"]],
    ]


def test_one_table_with_a_blank_spacer_column_stays_one_table() -> None:
    sheet = XlsxSheetRef(1, "자료", "1", "xl/worksheets/sheet1.xml")
    cells = {}
    rows = [["품목", "수량", "", "담당", "비고"], ["사과", "1", "", "가", "x"]]
    for row, values in enumerate(rows):
        for col, value in enumerate(values):
            if value:
                cells[(row, col)] = _CellValue(row, col, value, has_border=True)
    items = _segment_sheet_to_items(sheet, cells, [], [0])
    tables = [item.table for item in items if isinstance(item, RawDocxTableItem)]
    assert len(tables) == 1
