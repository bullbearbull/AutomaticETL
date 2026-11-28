"""`tables.xlsx` 삭제·덮어쓰기 안내(CLI)와 `ExportManifest` 플래그 테스트.

표가 없는 문서를 이전 번들 폴더에 내보낼 때의 삭제 안내, 번들 소속이 아닌
같은 이름 파일을 덮어쓸 때의 안내, 원본이 그 자리인 경우의 동작 유지를
전부 지어낸 합성 DOCX/XLSX로 검증한다.
"""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from autoetl.cli import main
from autoetl.parser import parse_and_export
from autoetl.parser.exporters import TABLES_XLSX_NAME, export_parse_bundle
from autoetl.parser.xlsx_writer import XlsxSheet, XlsxText, write_xlsx_workbook

_DELETED_NOTICE = "이전 tables.xlsx 삭제"
_OVERWRITE_NOTICE = "같은 이름의 기존 파일을 덮어썼다"


def _write_docx(path: Path, *, with_table: bool) -> Path:
    """표 하나짜리 또는 글만 있는 최소 합성 DOCX."""
    ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    if with_table:

        def cell(text: str) -> str:
            return f"<w:tc><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:tc>"

        rows = [["구분", "값"], ["합성", "1"]]
        body = "<w:tbl>" + "".join("<w:tr>" + "".join(cell(c) for c in r) + "</w:tr>" for r in rows)
        body += "</w:tbl>"
    else:
        body = "<w:p><w:r><w:t>합성 본문</w:t></w:r></w:p>"
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(
            "word/document.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            f'<w:document xmlns:w="{ns}"><w:body>{body}</w:body></w:document>',
        )
    return path


def _write_foreign_workbook(path: Path) -> Path:
    """번들 소속이 아닌(같은 폴더에 parsed.json 없음) 합성 tables.xlsx."""
    path.parent.mkdir(parents=True, exist_ok=True)
    write_xlsx_workbook(path, [XlsxSheet("외부", [[XlsxText("합성 값")]])])
    return path


def _seed_previous_bundle(tmp_path: Path, out_dir: Path) -> None:
    """표 있는 문서를 먼저 내보내 `parsed.json` + `tables.xlsx`가 있는 번들 폴더를 만든다."""
    src = _write_docx(tmp_path / "표있는문서.docx", with_table=True)
    _doc, manifest = parse_and_export(src, out_dir)
    assert manifest.tables_xlsx == out_dir / TABLES_XLSX_NAME
    assert (out_dir / "parsed.json").is_file()


def test_tableless_export_into_previous_bundle_deletes_and_notices(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """이전 번들 폴더에 표 없는 문서를 내보내면 삭제 플래그가 서고 CLI가 안내한다."""
    plain = _write_docx(tmp_path / "표없는문서.docx", with_table=False)

    out_api = tmp_path / "api_out"
    _seed_previous_bundle(tmp_path, out_api)
    _doc, manifest = parse_and_export(plain, out_api)
    assert manifest.xlsx_deleted_existing is True
    assert manifest.xlsx_overwrote_foreign is False
    assert manifest.tables_xlsx is None
    assert not (out_api / TABLES_XLSX_NAME).exists()

    out_cli = tmp_path / "cli_out"
    _seed_previous_bundle(tmp_path, out_cli)
    assert main(["parse", str(plain), "--out", str(out_cli)]) == 0
    printed = capsys.readouterr().out
    assert _DELETED_NOTICE in printed
    assert _OVERWRITE_NOTICE not in printed
    assert not (out_cli / TABLES_XLSX_NAME).exists()


def test_tableless_export_into_fresh_folder_has_no_flags_or_notice(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """tables.xlsx가 한 번도 없던 폴더에서는 두 플래그 모두 False이고 안내도 없다."""
    plain = _write_docx(tmp_path / "표없는문서.docx", with_table=False)

    out_api = tmp_path / "api_out"
    _doc, manifest = parse_and_export(plain, out_api)
    assert manifest.xlsx_deleted_existing is False
    assert manifest.xlsx_overwrote_foreign is False
    assert manifest.tables_xlsx is None

    out_cli = tmp_path / "cli_out"
    assert main(["parse", str(plain), "--out", str(out_cli)]) == 0
    printed = capsys.readouterr().out
    assert _DELETED_NOTICE not in printed
    assert _OVERWRITE_NOTICE not in printed
    assert "추출 표 엑셀 파일" not in printed


def test_table_export_over_foreign_workbook_notices_and_reexport_is_quiet(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """parsed.json 없이 tables.xlsx만 있는 폴더에 표 있는 문서를 내보내면 덮어쓰기 안내."""
    src = _write_docx(tmp_path / "표있는문서.docx", with_table=True)

    out_api = tmp_path / "api_out"
    _write_foreign_workbook(out_api / TABLES_XLSX_NAME)
    _doc, manifest = parse_and_export(src, out_api)
    assert manifest.xlsx_overwrote_foreign is True
    assert manifest.xlsx_deleted_existing is False
    assert manifest.tables_xlsx == out_api / TABLES_XLSX_NAME

    # 같은 번들을 다시 내보내면 이제 번들 소속 파일이므로 플래그가 False다.
    _doc, again = parse_and_export(src, out_api)
    assert again.xlsx_overwrote_foreign is False
    assert again.xlsx_deleted_existing is False

    out_cli = tmp_path / "cli_out"
    _write_foreign_workbook(out_cli / TABLES_XLSX_NAME)
    assert main(["parse", str(src), "--out", str(out_cli)]) == 0
    printed = capsys.readouterr().out
    assert _OVERWRITE_NOTICE in printed
    assert _DELETED_NOTICE not in printed

    assert main(["parse", str(src), "--out", str(out_cli)]) == 0
    printed = capsys.readouterr().out
    assert _OVERWRITE_NOTICE not in printed
    assert _DELETED_NOTICE not in printed


def test_tableless_export_deletes_foreign_workbook_without_overwrite_flag(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """번들 소속이 아닌 tables.xlsx를 표 없는 문서가 지울 때는 삭제 플래그만 선다."""
    plain = _write_docx(tmp_path / "표없는문서.docx", with_table=False)
    out = tmp_path / "out"
    _write_foreign_workbook(out / TABLES_XLSX_NAME)

    _doc, manifest = parse_and_export(plain, out)
    assert manifest.xlsx_deleted_existing is True
    assert manifest.xlsx_overwrote_foreign is False
    assert not (out / TABLES_XLSX_NAME).exists()

    assert main(["parse", str(plain), "--out", str(out)]) == 0
    printed = capsys.readouterr().out
    assert _DELETED_NOTICE not in printed  # 이미 지워져 이번 실행에서는 지울 것이 없다


def test_source_workbook_at_target_location_keeps_behavior(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """원본이 그 자리의 tables.xlsx면 덮어쓰지도 지우지도 않고 새 플래그도 False다."""
    work = tmp_path / "work"
    source = work / TABLES_XLSX_NAME
    rows = [[XlsxText("구분"), XlsxText("값")], [XlsxText("합성"), XlsxText("1")]]
    write_xlsx_workbook(source, [XlsxSheet("원본", rows)])
    original = source.read_bytes()

    doc, manifest = parse_and_export(source, work)
    assert len(doc.tables) == 1
    assert manifest.xlsx_blocked_by_source is True
    assert manifest.xlsx_deleted_existing is False
    assert manifest.xlsx_overwrote_foreign is False
    assert manifest.tables_xlsx is None
    assert source.read_bytes() == original

    assert main(["parse", str(source), "--out", str(work)]) == 0
    printed = capsys.readouterr().out
    assert "추출 표 엑셀 파일: 만들지 않음" in printed
    assert _DELETED_NOTICE not in printed
    assert _OVERWRITE_NOTICE not in printed
    assert source.read_bytes() == original

    # 표가 없는 문서를 같은 자리에 내보낼 때도 원본은 그대로다.
    empty_doc = doc.model_copy(update={"tables": []})
    blocked = export_parse_bundle(empty_doc, work, source_file=source)
    assert blocked.xlsx_blocked_by_source is True
    assert blocked.xlsx_deleted_existing is False
    assert blocked.xlsx_overwrote_foreign is False
    assert source.read_bytes() == original
