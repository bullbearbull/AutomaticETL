"""XLSX 어댑터 8차 버그 수정 테스트."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from autoetl.parser import ParseOptions, ParserInputError, parse_document

_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_NS_REL = "http://schemas.openxmlformats.org/package/2006/relationships"


def _build(path: Path, sheet_data: str, *, target: str, member: str) -> Path:
    """시트 하나짜리 작은 워크북을 만든다."""
    workbook = (
        f'<workbook xmlns="{_NS}" xmlns:r="{_NS_R}"><sheets>'
        '<sheet name="표" sheetId="1" r:id="rId1"/></sheets></workbook>'
    )
    rels = (
        f'<Relationships xmlns="{_NS_REL}">'
        f'<Relationship Id="rId1" Type="{_NS_R}/worksheet" Target="{target}"/>'
        "</Relationships>"
    )
    sheet = f'<worksheet xmlns="{_NS}"><sheetData>{sheet_data}</sheetData></worksheet>'
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("xl/workbook.xml", workbook)
        zf.writestr("xl/_rels/workbook.xml.rels", rels)
        zf.writestr(member, sheet)
    return path


def _two_col_sheet(second_row: str) -> str:
    return (
        '<row r="1">'
        '<c r="A1" t="inlineStr"><is><t>이름</t></is></c>'
        '<c r="B1" t="inlineStr"><is><t>값</t></is></c></row>'
        f'<row r="2"><c r="A2" t="inlineStr"><is><t>가</t></is></c>{second_row}</row>'
    )


def test_percent_encoded_sheet_target_is_read(tmp_path: Path) -> None:
    """관계 대상이 퍼센트 인코딩돼 있어도 공백 든 시트 파트를 찾는다."""
    path = _build(
        tmp_path / "encoded.xlsx",
        _two_col_sheet('<c r="B2"><v>3</v></c>'),
        target="worksheets/sheet%201.xml",
        member="xl/worksheets/sheet 1.xml",
    )
    doc = parse_document(path, options=ParseOptions(extract_crops=False))
    assert doc.tables[0].rows == [["가", "3"]]


def test_empty_boolean_cell_stays_empty(tmp_path: Path) -> None:
    """값 없는 불리언 셀을 거짓으로 지어내지 않는다."""
    path = _build(
        tmp_path / "empty-bool.xlsx",
        _two_col_sheet('<c r="B2" t="b"/>'),
        target="worksheets/sheet1.xml",
        member="xl/worksheets/sheet1.xml",
    )
    doc = parse_document(path, options=ParseOptions(extract_crops=False))
    assert doc.tables[0].rows == [["가", ""]]


@pytest.mark.parametrize("pages", [(), (True,), (1.0,), ("1",)])
def test_invalid_sheet_selection_is_rejected(tmp_path: Path, pages: tuple[object, ...]) -> None:
    """빈 선택이나 정수가 아닌 시트 번호는 입력 오류로 거절한다."""
    path = _build(
        tmp_path / "pages.xlsx",
        _two_col_sheet('<c r="B2"><v>3</v></c>'),
        target="worksheets/sheet1.xml",
        member="xl/worksheets/sheet1.xml",
    )
    with pytest.raises(ParserInputError):
        parse_document(
            path,
            options=ParseOptions(pages=pages, extract_crops=False),  # type: ignore[arg-type]
        )
