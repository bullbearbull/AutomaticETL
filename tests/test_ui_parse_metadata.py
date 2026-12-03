"""`/api/parse` 응답의 머리글·바닥글 제거 요약 및 표 병합·다중 헤더 메타데이터 테스트."""

from __future__ import annotations

import base64
import http.client
import json
import zipfile
from io import BytesIO
from urllib.parse import urlparse

from autoetl.parser.ui import create_ui_server


def _build_repeated_header_footer_pdf() -> bytes:
    objs: list[bytes] = [b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"]
    kids: list[str] = []
    page_objs: list[bytes] = []
    content_objs: list[bytes] = []
    for idx in range(4):
        p_id = 4 + idx * 2
        c_id = 5 + idx * 2
        kids.append(f"{p_id} 0 R")
        page_objs.append(
            (
                f"{p_id} 0 obj\n"
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                f"/Resources << /Font << /F1 3 0 R >> >> /Contents {c_id} 0 R >>\n"
                f"endobj\n"
            ).encode("ascii")
        )
        stream = (
            "BT\n"
            "/F1 10 Tf 72 760 Td (Sample Document Header) Tj\n"
            f"/F1 12 Tf 0 -300 Td (Unique paragraph on page {idx + 1}.) Tj\n"
            f"/F1 10 Tf 0 -410 Td (Sample Footer - {idx + 1}) Tj\n"
            "ET\n"
        ).encode("ascii")
        content_objs.append(
            f"{c_id} 0 obj\n<< /Length {len(stream)} >>\nstream\n".encode("ascii")
            + stream
            + b"endstream\nendobj\n"
        )
    objs.append(
        f"2 0 obj\n<< /Type /Pages /Kids [{' '.join(kids)}] /Count 4 >>\nendobj\n".encode("ascii")
    )
    objs.append(b"3 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n")
    for p_obj, c_obj in zip(page_objs, content_objs, strict=True):
        objs.append(p_obj)
        objs.append(c_obj)

    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref = len(out)
    out.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode(
            "ascii"
        )
    )
    return bytes(out)


def _build_merged_header_xlsx() -> bytes:
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" '
            'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType='
            '"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType='
            '"application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            '<Override PartName="/xl/styles.xml" ContentType='
            '"application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
            "</Types>",
        )
        zf.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/'
            '2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            "</Relationships>",
        )
        zf.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<sheets><sheet name="Summary" sheetId="1" r:id="rId1"/></sheets>'
            "</workbook>",
        )
        zf.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/'
            '2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/'
            '2006/relationships/styles" Target="styles.xml"/>'
            "</Relationships>",
        )
        zf.writestr(
            "xl/styles.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<fonts count="1"><font><sz val="11"/><name val="Calibri"/></font></fonts>'
            '<fills count="2"><fill><patternFill patternType="none"/></fill>'
            '<fill><patternFill patternType="gray125"/></fill></fills>'
            '<borders count="2"><border/><border><left style="thin"/><right style="thin"/>'
            '<top style="thin"/><bottom style="thin"/></border></borders>'
            '<cellStyleXfs count="1">'
            '<xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
            '<cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
            '<xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0" applyBorder="1"/>'
            "</cellXfs>"
            "</styleSheet>",
        )
        zf.writestr(
            "xl/worksheets/sheet1.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            "<sheetData>"
            '<row r="1">'
            '<c r="A1" s="1" t="inlineStr"><is><t>Item</t></is></c>'
            '<c r="B1" s="1" t="inlineStr"><is><t>Score</t></is></c>'
            '<c r="C1" s="1"/>'
            "</row>"
            '<row r="2">'
            '<c r="A2" s="1"/>'
            '<c r="B2" s="1" t="inlineStr"><is><t>First Half</t></is></c>'
            '<c r="C2" s="1" t="inlineStr"><is><t>Second Half</t></is></c>'
            "</row>"
            '<row r="3">'
            '<c r="A3" s="1" t="inlineStr"><is><t>Alpha</t></is></c>'
            '<c r="B3" s="1"><v>80</v></c>'
            '<c r="C3" s="1"><v>90</v></c>'
            "</row>"
            "</sheetData>"
            '<mergeCells count="2"><mergeCell ref="A1:A2"/><mergeCell ref="B1:C1"/></mergeCells>'
            "</worksheet>",
        )
    return buf.getvalue()


def _post_parse(url: str, filename: str, content: bytes, token: str) -> dict[str, object]:
    parsed = urlparse(url)
    conn = http.client.HTTPConnection(parsed.hostname or "127.0.0.1", parsed.port or 80, timeout=15)
    try:
        origin = f"{parsed.scheme}://{parsed.netloc}"
        payload = json.dumps(
            {
                "filename": filename,
                "content_base64": base64.b64encode(content).decode("ascii"),
                "options": {},
            }
        ).encode("utf-8")
        conn.request(
            "POST",
            "/api/parse",
            body=payload,
            headers={
                "Content-Type": "application/json",
                "Origin": origin,
                "Host": parsed.netloc,
                "X-AutoETL-Token": token,
            },
        )
        resp = conn.getresponse()
        body = resp.read().decode("utf-8")
        assert resp.status == 200, body
        return json.loads(body)  # type: ignore[no-any-return]
    finally:
        conn.close()


def test_parse_returns_header_footer_summary_and_sample_lines() -> None:
    """`/api/parse`는 반복 머리글·바닥글 제거 줄 수와 예시 줄을 반환한다."""
    with create_ui_server(port=0) as server:
        data = _post_parse(
            server.url, "hf_sample.pdf", _build_repeated_header_footer_pdf(), server.access_token
        )
    hf = data.get("header_footer")
    assert isinstance(hf, dict)
    assert hf["removed_count"] >= 4
    samples = hf["samples"]
    assert isinstance(samples, list)
    assert any("Sample Document Header" in s for s in samples)


def test_parse_returns_table_header_row_count_and_merged_cells() -> None:
    """`/api/parse`는 다중·병합 헤더 표의 `header_row_count`와 `cells`를 반환한다."""
    with create_ui_server(port=0) as server:
        data = _post_parse(
            server.url, "merged.xlsx", _build_merged_header_xlsx(), server.access_token
        )
    tables = data.get("tables")
    assert isinstance(tables, list)
    assert len(tables) == 1
    table = tables[0]
    assert isinstance(table, dict)
    assert table["header_row_count"] == 2
    assert table["has_merged_cells"] is True
    cells = table["cells"]
    assert isinstance(cells, list)
    assert any(c.get("col_span") == 2 and c.get("text") == "Score" for c in cells)
