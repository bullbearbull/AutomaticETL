"""XLSX 텍스트 `_xHHHH_` 이스케이프 디코딩과 백분율 서식 비유한 값 회귀 테스트.

라이터(`xlsx_writer._xml_text`)는 XML에 그대로 쓸 수 없는 문자를 엑셀 `_xHHHH_`
표기로 쓰고, `_xHHHH_` 꼴 원문의 앞 `_`를 `_x005F_`로 이스케이프한다. 리더도 이를
왼쪽에서 오른쪽으로 한 번만 훑어 디코딩해야 하고(짝 없는 서로게이트는 그대로),
무한대·NaN은 백분율 서식에서도 원본 문자열을 반환해야 한다. 전부 지어낸 합성 값이다.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

import pytest

from autoetl.parser import BBox, ExtractedTable, ParseStrategy, parse_document
from autoetl.parser.exporters import export_tables_xlsx
from autoetl.parser.xlsx.ooxml import XlsxCellStyle, _extract_si_text, format_excel_number

_NS_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_NS_REL = "http://schemas.openxmlformats.org/package/2006/relationships"

_PERCENT_10 = XlsxCellStyle(num_fmt_id=10, fmt_code="0.00%")
_PERCENT_9 = XlsxCellStyle(num_fmt_id=9, fmt_code="0%")
_PERCENT_CUSTOM = XlsxCellStyle(num_fmt_id=164, fmt_code="0.0%")


# ---------------------------------------------------------------------------
# _extract_si_text: 공유 문자열(<si>)·인라인 문자열(<is>) 이스케이프 디코딩
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("root_tag", ["si", "is"])
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("a_x000D_b", "a\rb"),
        ("_x005F_x0041_", "_x0041_"),
        ("a_x000d_b", "a\rb"),
        ("_x0041_", "A"),
        ("_x005F_", "_"),
        ("_x005F__x0041_", "_A"),
        ("_x0041__x0042_", "AB"),
        ("_x000A_", "\n"),
        ("_xD800_", "_xD800_"),
        ("_xDFFF_", "_xDFFF_"),
        ("a_xDBFF_b_xDC00_c", "a_xDBFF_b_xDC00_c"),
        ("_x12_", "_x12_"),
        ("_x12345_", "_x12345_"),
        ("_xZZZZ_", "_xZZZZ_"),
        ("plain 한글 123", "plain 한글 123"),
    ],
    ids=[
        "cr",
        "guarded-lookalike-single-pass",
        "lowercase-cr",
        "basic-a",
        "underscore",
        "underscore-then-escape",
        "adjacent-escapes",
        "lf",
        "surrogate-d800",
        "surrogate-dfff",
        "surrogate-pair-stays",
        "two-hex-digits-stays",
        "five-hex-digits-stays",
        "non-hex-stays",
        "plain-text",
    ],
)
def test_extract_si_text_decodes_escapes(root_tag: str, raw: str, expected: str) -> None:
    """`_xHHHH_`(4자리 16진수, 대소문자 무관)만 한 번 훑어 디코딩한다."""
    elem = ET.fromstring(f'<{root_tag} xmlns="{_NS_MAIN}"><t>{raw}</t></{root_tag}>')
    assert _extract_si_text(elem) == expected


def test_extract_si_text_keeps_escape_split_across_runs_literal() -> None:
    """런 경계에 걸쳐 우연히 `_xHHHH_` 꼴로 이어진 텍스트는 디코딩하지 않는다.

    엑셀은 `_xHHHH_` 이스케이프를 한 `<t>` 안에서만 쓰므로, `_x00` + `41_`은
    합쳐진 뒤에도 원문 `_x0041_` 그대로다(`A`로 풀지 않는다).
    """
    si = ET.fromstring(f'<si xmlns="{_NS_MAIN}"><r><t>_x00</t></r><r><t>41_</t></r></si>')
    assert _extract_si_text(si) == "_x0041_"


@pytest.mark.parametrize("root_tag", ["si", "is"])
def test_extract_si_text_decodes_escape_inside_single_run(root_tag: str) -> None:
    """한 `<t>` 런 안에 온전히 들어 있는 `_x0041_`은 그대로 `A`로 디코딩한다."""
    elem = ET.fromstring(f'<{root_tag} xmlns="{_NS_MAIN}"><r><t>_x0041_</t></r></{root_tag}>')
    assert _extract_si_text(elem) == "A"


def test_extract_si_text_decodes_but_still_skips_ruby() -> None:
    """디코딩을 해도 `<rPh>` 발음 기호 루비는 계속 제외한다."""
    si = ET.fromstring(
        f'<si xmlns="{_NS_MAIN}"><t>_x0041_</t><rPh sb="0" eb="1"><t>_x0042_</t></rPh></si>'
    )
    assert _extract_si_text(si) == "A"


# ---------------------------------------------------------------------------
# 셀 단위 왕복: 공유 문자열·인라인 문자열 모두 디코딩 후 셀 정리를 거친다
# ---------------------------------------------------------------------------


def _build_escape_workbook(path: Path, rows: list[list[str]], *, inline: bool) -> Path:
    """이스케이프 꼴 원문 셀만 담은 최소 `.xlsx`를 만든다(모든 원문은 XML 안전 ASCII)."""
    shared: list[str] = []
    row_parts: list[str] = []
    for r_idx, row in enumerate(rows, start=1):
        cell_parts: list[str] = []
        for c_idx, text in enumerate(row):
            ref = f"{chr(ord('A') + c_idx)}{r_idx}"
            if inline:
                cell_parts.append(f'<c r="{ref}" t="inlineStr"><is><t>{escape(text)}</t></is></c>')
            else:
                cell_parts.append(f'<c r="{ref}" t="s"><v>{len(shared)}</v></c>')
                shared.append(text)
        row_parts.append(f'<row r="{r_idx}">{"".join(cell_parts)}</row>')

    parts: dict[str, str] = {
        "xl/workbook.xml": (
            f'<workbook xmlns="{_NS_MAIN}" xmlns:r="{_NS_R}">'
            '<sheets><sheet name="escapes" sheetId="1" r:id="rId1"/></sheets></workbook>'
        ),
        "xl/_rels/workbook.xml.rels": (
            f'<Relationships xmlns="{_NS_REL}">'
            f'<Relationship Id="rId1" Type="{_NS_R}/worksheet" Target="worksheets/sheet1.xml"/>'
            "</Relationships>"
        ),
        "xl/worksheets/sheet1.xml": (
            f'<worksheet xmlns="{_NS_MAIN}"><sheetData>{"".join(row_parts)}</sheetData></worksheet>'
        ),
    }
    if not inline:
        si_parts = "".join(f"<si><t>{escape(text)}</t></si>" for text in shared)
        parts["xl/sharedStrings.xml"] = (
            f'<sst xmlns="{_NS_MAIN}" count="{len(shared)}" uniqueCount="{len(shared)}">'
            f"{si_parts}</sst>"
        )
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, payload in parts.items():
            zf.writestr(name, payload)
    return path


@pytest.mark.parametrize("inline", [False, True], ids=["shared-strings", "inline-strings"])
def test_cell_text_decodes_escapes_after_cleanup(tmp_path: Path, inline: bool) -> None:
    """셀 값은 디코딩 후 CR→LF 정리·공백 제거를 거쳐 표에 담긴다."""
    rows = [
        ["label", "value"],
        ["cr", "a_x000D_b"],
        ["guarded", "_x005F_x0041_"],
        ["lower", "a_x000d_b"],
        ["lf", "a_x000A_b"],
        ["surrogate", "_xD800_"],
        ["short", "_x12_"],
    ]
    path = _build_escape_workbook(tmp_path / "escapes.xlsx", rows, inline=inline)

    doc = parse_document(path)

    assert len(doc.tables) == 1
    assert doc.tables[0].headers == ["label", "value"]
    # `_x000D_`는 `\r`로 풀린 뒤 셀 정리에서 `\n`으로 바뀐다.
    assert doc.tables[0].rows == [
        ["cr", "a\nb"],
        ["guarded", "_x0041_"],
        ["lower", "a\nb"],
        ["lf", "a\nb"],
        ["surrogate", "_xD800_"],
        ["short", "_x12_"],
    ]


# ---------------------------------------------------------------------------
# export_tables_xlsx → parse_document 왕복
# ---------------------------------------------------------------------------


def _sample_table(headers: list[str], rows: list[list[str]]) -> ExtractedTable:
    return ExtractedTable(
        table_id="p001_t01",
        page=1,
        bbox=BBox(x0=0, top=0, x1=1, bottom=1, norm_x0=0, norm_top=0, norm_x1=1, norm_bottom=1),
        strategy=ParseStrategy.RULED_TABLE,
        confidence=1.0,
        row_count=len(rows) + 1,
        col_count=len(headers),
        headers=headers,
        rows=rows,
    )


def test_export_tables_xlsx_round_trip_control_chars_and_lookalikes(tmp_path: Path) -> None:
    """줄바꿈·제어 문자·`_x0041_` 꼴 원문이 쓰고 읽은 뒤 원래 문자로 돌아온다."""
    headers = ["구분", "값"]
    rows = [
        ["줄바꿈", "첫 줄\n둘째 줄"],
        ["제어문자", "벨\x07세로탭\x0b폼피드\x0c끝"],
        ["탭", "왼쪽\t오른쪽"],
        ["리터럴", "_x0041_ 그대로"],
        ["겹침", "_x005F_x0042_"],
    ]
    out = tmp_path / "tables.xlsx"
    export_tables_xlsx([_sample_table(headers, rows)], out)

    doc = parse_document(out)

    assert len(doc.tables) == 1
    assert doc.tables[0].headers == headers
    assert doc.tables[0].rows == rows


# ---------------------------------------------------------------------------
# 백분율 서식의 비유한 값: 일반 서식과 같이 원본 문자열 반환
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("value", ["inf", "-inf", "NaN"])
@pytest.mark.parametrize(
    "style",
    [_PERCENT_10, _PERCENT_9, _PERCENT_CUSTOM],
    ids=["percent-10", "percent-9", "percent-custom"],
)
def test_non_finite_percent_returns_original_string(value: str, style: XlsxCellStyle) -> None:
    """무한대·NaN은 백분율 서식에서도 `Infinity%`·`NaN%`가 아닌 원본 문자열이다."""
    assert format_excel_number(value, style) == value


def test_non_finite_percent_strips_whitespace() -> None:
    """원본 문자열 반환 시 선행/후행 공백만 제거한다."""
    assert format_excel_number("  inf  ", _PERCENT_10) == "inf"


def test_snan_percent_returns_original_string() -> None:
    """sNaN percent의 기존 동작(원본 문자열)은 유지된다."""
    assert format_excel_number("sNaN", _PERCENT_10) == "sNaN"


def test_finite_percent_values_unchanged() -> None:
    """유한 값의 백분율 결과는 바뀌지 않는다."""
    assert format_excel_number("0.25", _PERCENT_10) == "25%"
    assert format_excel_number("-0.5", _PERCENT_9) == "-50%"
    assert format_excel_number("0.155", _PERCENT_CUSTOM) == "15.5%"
