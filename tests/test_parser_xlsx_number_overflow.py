"""거대 지수 숫자 셀이 전체 `.xlsx` 파싱을 중단시키지 않는지 검증하는 회귀 테스트.

`1e999999999`처럼 float64/decimal 컨텍스트 범위를 벗어난 값은 다른 잘못된 숫자
입력과 동일하게 원본 문자열(공백 제거)을 그대로 반환해야 하며, 같은 시트의 나머지
셀 값은 계속 파싱되어야 한다. 현재 동작하는 일반·천단위·소수·백분율·날짜 서식의
결과는 바뀌지 않아야 한다.
"""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from autoetl.parser import parse_document
from autoetl.parser.xlsx.ooxml import XlsxCellStyle, format_excel_number

_GENERAL: XlsxCellStyle | None = None
_COMMA = XlsxCellStyle(num_fmt_id=4, fmt_code="#,##0.00")
_PERCENT = XlsxCellStyle(num_fmt_id=10, fmt_code="0.00%")
_DATE = XlsxCellStyle(num_fmt_id=14, fmt_code="")

_EXTREME_VALUES = ["1e999999999", "-1e999999999", "1e-999999999"]


@pytest.mark.parametrize("value", _EXTREME_VALUES)
@pytest.mark.parametrize("style", [_GENERAL, _COMMA, _PERCENT], ids=["general", "comma", "percent"])
def test_extreme_exponent_returns_original_string(value: str, style: XlsxCellStyle | None) -> None:
    """범위 밖 지수는 예외 없이 원본 문자열을 그대로 반환한다(일반·천단위·백분율)."""
    assert format_excel_number(value, style) == value


@pytest.mark.parametrize("style", [_GENERAL, _COMMA, _PERCENT], ids=["general", "comma", "percent"])
def test_extreme_exponent_whitespace_stripped(style: XlsxCellStyle | None) -> None:
    """원본 문자열 반환 시 선행/후행 공백만 제거한다."""
    assert format_excel_number("  1e999999999  ", style) == "1e999999999"


@pytest.mark.parametrize("value", ["1e999999", "9.99e999999"])
def test_percent_multiply_overflow_returns_original_string(value: str) -> None:
    """백분율 곱셈(`*100`)이 decimal `Emax`를 넘겨도 원본 문자열을 반환한다."""
    assert format_excel_number(value, _PERCENT) == value


def test_normal_values_keep_current_results() -> None:
    """현재 동작하는 대표 값(잔차 정리·천단위·백분율)의 결과가 유지된다."""
    assert format_excel_number("0.30000000000000004", _GENERAL) == "0.3"
    assert format_excel_number("1234.5", _COMMA) == "1,234.5"
    assert format_excel_number("0.25", _PERCENT) == "25%"
    assert format_excel_number("1e-10", _GENERAL) == "1e-10"
    assert format_excel_number("42.0", _GENERAL) == "42"
    assert format_excel_number("0.155", _PERCENT) == "15.5%"
    assert format_excel_number("1234567.890123456789", _COMMA) == "1,234,567.890123456789"
    assert format_excel_number("46023", _DATE) == "2026-01-01"


@pytest.mark.parametrize(
    ("value", "style", "expected"),
    [
        ("1e309", _GENERAL, "1e+309"),
        ("1e309", _PERCENT, "1e+311%"),
        ("1e-400", _GENERAL, "1e-400"),
        ("1e-1000000", _GENERAL, "1e-1000000"),
        ("1e-1000026", _GENERAL, "1e-1000026"),
        ("1.0e-1000026", _GENERAL, "1e-1000026"),
        ("1e-1000026", _PERCENT, "1e-1000024%"),
        ("1e999999", _GENERAL, "1e+999999"),
        ("0e999999999", _GENERAL, "0"),
        ("0e999999999", _PERCENT, "0%"),
        ("inf", _GENERAL, "inf"),
        ("inf", _PERCENT, "Infinity%"),
        ("NaN", _PERCENT, "NaN%"),
        ("sNaN", _PERCENT, "sNaN"),
        ("1e999999999", _DATE, "1e999999999"),
    ],
    ids=[
        "1e309-general",
        "1e309-percent",
        "1e-400-general",
        "1e-1000000-general",
        "1e-1000026-general",
        "1.0e-1000026-general",
        "1e-1000026-percent",
        "1e999999-general",
        "0e999999999-general",
        "0e999999999-percent",
        "inf-general",
        "inf-percent",
        "nan-percent",
        "snan-percent",
        "1e999999999-date",
    ],
)
def test_working_edge_values_unchanged(
    value: str, style: XlsxCellStyle | None, expected: str
) -> None:
    """decimal 컨텍스트 경계·무한대·NaN 등 기존 동작 값의 결과가 바뀌지 않는다."""
    assert format_excel_number(value, style) == expected


def _build_minimal_overflow_xlsx(path: Path) -> Path:
    """거대 지수 셀 1개와 정상 셀 여러 개를 담은 최소 `.xlsx`를 생성한다."""
    ns_main = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    ns_r = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    ns_rel = "http://schemas.openxmlformats.org/package/2006/relationships"

    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<workbook xmlns="{ns_main}" xmlns:r="{ns_r}">'
        '<sheets><sheet name="overflow" sheetId="1" r:id="rId1"/></sheets>'
        "</workbook>"
    )
    wb_rels = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<Relationships xmlns="{ns_rel}">'
        f'<Relationship Id="rId1" Type="{ns_r}/worksheet" Target="worksheets/sheet1.xml"/>'
        "</Relationships>"
    )
    # xf 0=일반, 1=천단위(numFmtId 4), 2=백분율(numFmtId 10)
    styles_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<styleSheet xmlns="{ns_main}">'
        '<cellXfs count="3">'
        '<xf numFmtId="0" fontId="0" borderId="0"/>'
        '<xf numFmtId="4" fontId="0" borderId="0"/>'
        '<xf numFmtId="10" fontId="0" borderId="0"/>'
        "</cellXfs></styleSheet>"
    )
    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<worksheet xmlns="{ns_main}"><sheetData>'
        '<row r="1">'
        '<c r="A1" t="inlineStr"><is><t>alpha</t></is></c>'
        '<c r="B1"><v>1e999999999</v></c>'
        '<c r="C1" s="1"><v>1234.5</v></c>'
        '<c r="D1" s="2"><v>0.25</v></c>'
        "</row>"
        '<row r="2">'
        '<c r="A2" t="inlineStr"><is><t>beta</t></is></c>'
        '<c r="B2" s="1"><v>-1e999999999</v></c>'
        '<c r="C2" s="2"><v>1e-999999999</v></c>'
        '<c r="D2"><v>0.30000000000000004</v></c>'
        "</row>"
        "</sheetData></worksheet>"
    )
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("xl/workbook.xml", workbook_xml)
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        zf.writestr("xl/styles.xml", styles_xml)
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)
    return path


def test_minimal_xlsx_with_extreme_cell_parses_fully(tmp_path: Path) -> None:
    """거대 지수 셀이 있어도 `parse_document`가 완료되고 나머지 셀 값이 유지된다."""
    xlsx_path = _build_minimal_overflow_xlsx(tmp_path / "overflow.xlsx")
    doc = parse_document(xlsx_path)

    assert len(doc.pages) == 1
    page = doc.pages[0]
    texts = [blk.text for blk in page.blocks]
    for tbl in page.tables:
        texts.extend(tbl.headers)
        for row in tbl.rows:
            texts.extend(row)
    joined = "\n".join(texts)

    # 거대 지수 셀은 원본 문자열로 살아남아야 한다.
    assert "1e999999999" in joined
    assert "-1e999999999" in joined
    assert "1e-999999999" in joined
    # 같은 시트의 다른 셀 값도 그대로 반환되어야 한다.
    assert "alpha" in joined
    assert "beta" in joined
    assert "1,234.5" in joined
    assert "25%" in joined
    assert "0.3" in joined
