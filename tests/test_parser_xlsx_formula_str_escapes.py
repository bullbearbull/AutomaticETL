"""XLSX 수식 결과 셀(`t="str"`)의 `_xHHHH_` 이스케이프 디코딩 회귀 테스트.

수식 결과 셀의 `<v>`도 ECMA-376 `ST_Xstring`이라 공유 문자열과 같은 `_xHHHH_`
이스케이프를 쓴다. 리더는 공유 문자열과 같이 왼쪽에서 오른쪽으로 한 번만 훑어
디코딩해야 하고(짝 없는 서로게이트는 그대로), 오류 값 셀(`t="e"`)은 건드리지 않는다.
전부 지어낸 합성 값이다.
"""

from __future__ import annotations

import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

import pytest

from autoetl.parser import parse_document

_NS_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_NS_REL = "http://schemas.openxmlformats.org/package/2006/relationships"


def _build_formula_workbook(path: Path, cell_type: str, raw_value: str) -> Path:
    """수식 결과 셀 하나(B2)를 담은 최소 `.xlsx`를 만든다.

    A열은 레이블, B열은 값이고 첫 행은 머리글이다. B2는 `cell_type`(`str`·`e`)과
    `<v>` 원문 `raw_value`를 그대로 쓴다.
    """
    sheet_xml = (
        f'<worksheet xmlns="{_NS_MAIN}"><sheetData>'
        '<row r="1">'
        '<c r="A1" t="inlineStr"><is><t>label</t></is></c>'
        '<c r="B1" t="inlineStr"><is><t>value</t></is></c>'
        "</row>"
        '<row r="2">'
        '<c r="A2" t="inlineStr"><is><t>cell</t></is></c>'
        f'<c r="B2" t="{cell_type}"><f>"unused"</f><v>{escape(raw_value)}</v></c>'
        "</row>"
        "</sheetData></worksheet>"
    )
    parts: dict[str, str] = {
        "xl/workbook.xml": (
            f'<workbook xmlns="{_NS_MAIN}" xmlns:r="{_NS_R}">'
            '<sheets><sheet name="formula" sheetId="1" r:id="rId1"/></sheets></workbook>'
        ),
        "xl/_rels/workbook.xml.rels": (
            f'<Relationships xmlns="{_NS_REL}">'
            f'<Relationship Id="rId1" Type="{_NS_R}/worksheet" Target="worksheets/sheet1.xml"/>'
            "</Relationships>"
        ),
        "xl/worksheets/sheet1.xml": sheet_xml,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, payload in parts.items():
            zf.writestr(name, payload)
    return path


@pytest.mark.parametrize(
    ("cell_type", "raw_value", "expected"),
    [
        # `_x000D_`는 CR로 풀린 뒤 셀 정리에서 다른 셀 값과 같이 `\n`으로 바뀐다.
        ("str", "a_x000D_b", "a\nb"),
        ("str", "_x005F_x0041_", "_x0041_"),
        ("str", "_xD800_", "_xD800_"),
        ("e", "#N/A", "#N/A"),
        ("str", "a_x0009_b", "a\tb"),
        ("str", "plain text", "plain text"),
    ],
    ids=[
        "str-cr",
        "str-guarded-lookalike-single-pass",
        "str-unpaired-surrogate-stays",
        "error-value-stays",
        "str-tab",
        "str-plain",
    ],
)
def test_formula_result_cell_decodes_x_text_escapes(
    tmp_path: Path, cell_type: str, raw_value: str, expected: str
) -> None:
    """`t="str"` 셀만 `_xHHHH_`를 디코딩하고 `t="e"` 셀은 원문 그대로 둔다."""
    path = _build_formula_workbook(tmp_path / "formula.xlsx", cell_type, raw_value)

    doc = parse_document(path)

    assert len(doc.tables) == 1
    assert doc.tables[0].headers == ["label", "value"]
    assert doc.tables[0].rows == [["cell", expected]]
