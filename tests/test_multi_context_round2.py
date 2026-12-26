"""다중 표 XLSX 적재의 경계 입력 회귀 테스트."""

from __future__ import annotations

import zipfile
from collections.abc import Sequence
from pathlib import Path

from autoetl.core.multi_context import MultiTableContext, profile_all_tables


def _column_letter(index: int) -> str:
    """0부터 세는 열 번호를 엑셀 열 글자(A, B, ..., AA)로 바꾼다."""
    letters = ""
    index += 1
    while index:
        index, remainder = divmod(index - 1, 26)
        letters = chr(ord("A") + remainder) + letters
    return letters


def _write_xlsx(
    path: Path,
    sheets: Sequence[tuple[str, str, list[list[str]]]],
) -> Path:
    """시트 이름·표시 상태·셀 값을 받아 최소 유효 `.xlsx`를 만든다."""
    ns_m = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    ns_r = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    ns_rel = "http://schemas.openxmlformats.org/package/2006/relationships"
    rel_doc = f"{ns_r}/officeDocument"
    rel_ws = f"{ns_r}/worksheet"
    ct_rels = "application/vnd.openxmlformats-package.relationships+xml"

    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            f'<Default Extension="rels" ContentType="{ct_rels}"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            "</Types>",
        )
        zf.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            f'<Relationships xmlns="{ns_rel}">'
            f'<Relationship Id="rId1" Type="{rel_doc}" Target="xl/workbook.xml"/>'
            "</Relationships>",
        )
        wb_sheets: list[str] = []
        wb_rels: list[str] = []
        for index, (name, state, rows) in enumerate(sheets, start=1):
            state_attr = f' state="{state}"' if state != "visible" else ""
            wb_sheets.append(
                f'<sheet name="{name}" sheetId="{index}"{state_attr} r:id="rId{index}"/>'
            )
            wb_rels.append(
                f'<Relationship Id="rId{index}" Type="{rel_ws}" '
                f'Target="worksheets/sheet{index}.xml"/>'
            )
            xml_rows: list[str] = []
            for row_index, row in enumerate(rows, start=1):
                cells = "".join(
                    f'<c r="{_column_letter(col_index)}{row_index}" t="inlineStr">'
                    f"<is><t>{value}</t></is></c>"
                    for col_index, value in enumerate(row)
                )
                xml_rows.append(f'<row r="{row_index}">{cells}</row>')
            zf.writestr(
                f"xl/worksheets/sheet{index}.xml",
                '<?xml version="1.0" encoding="UTF-8"?>'
                f'<worksheet xmlns="{ns_m}"><sheetData>{"".join(xml_rows)}</sheetData></worksheet>',
            )
        zf.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            f'<workbook xmlns="{ns_m}" xmlns:r="{ns_r}">'
            f"<sheets>{''.join(wb_sheets)}</sheets></workbook>",
        )
        zf.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            f'<Relationships xmlns="{ns_rel}">{"".join(wb_rels)}</Relationships>',
        )
    return path


def test_title_or_header_only_sheet_skips_without_breaking_other_tables(tmp_path: Path) -> None:
    """데이터 행이 없는 XLSX 시트 표는 경고 후 건너뛰고 다른 시트 표는 적재한다."""
    source = _write_xlsx(
        tmp_path / "mix.xlsx",
        [
            ("EmptySheet", "visible", []),
            ("TitleOnly", "visible", [["제목", "합계"]]),
            ("HeaderOnly", "visible", [["id", "name"]]),
            ("Orders", "visible", [["id", "name"], ["1", "노트북"], ["2", "키보드"]]),
        ],
    )

    with MultiTableContext(source, threads=1) as ctx:
        assert [slot.table_info.sheet_name for slot in ctx.slots] == ["Orders"]
        assert [slot.row_count for slot in ctx.slots] == [2]
        assert any("TitleOnly" in warning and "건너뛰" in warning for warning in ctx.warnings)
        assert any("HeaderOnly" in warning and "건너뛰" in warning for warning in ctx.warnings)
        assert ctx.connection is not None
        rows = ctx.connection.execute("SELECT c0, c1 FROM t0.raw ORDER BY c0").fetchall()
        assert rows == [("1", "노트북"), ("2", "키보드")]


def test_xlsx_truncation_warning_is_kept_in_context(tmp_path: Path) -> None:
    """안전 상한을 넘어 열이 잘린 시트는 잘렸다는 경고를 컨텍스트에 남긴다."""
    width = 130
    headers = [f"h{index}" for index in range(width)]
    values = [str(index) for index in range(width)]
    source = _write_xlsx(
        tmp_path / "wide.xlsx",
        [("Wide", "visible", [headers, values])],
    )

    with MultiTableContext(source, threads=1) as ctx:
        assert ctx.slots[0].table_info.column_count == 128
        truncation = [warning for warning in ctx.warnings if "안전 상한" in warning]
        assert truncation, ctx.warnings


def test_xlsx_manifest_uses_workbook_size_bytes(tmp_path: Path) -> None:
    """XLSX 시트의 수집 명세 파일 크기는 임시 CSV가 아니라 원본 워크북 크기다."""
    source = _write_xlsx(
        tmp_path / "products.xlsx",
        [("Products", "visible", [["id", "name"], ["1", "노트북"], ["2", "키보드"]])],
    )

    with MultiTableContext(source, threads=1) as ctx:
        bundle = profile_all_tables(ctx)[0]

    assert bundle.ingest.files[0].size_bytes == source.stat().st_size
