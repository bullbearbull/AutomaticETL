"""표 엑셀 파일 이름에 만든 시각을 넣어 기존 파일을 덮어쓰거나 지우지 않는지 보는 테스트.

같은 출력 폴더에 여러 번 내보낼 때, 예전 이름 `tables.xlsx`나 같은 이름의 사용자 파일이
있을 때, 표가 없는 문서를 내보낼 때, 엑셀 쓰기에 실패할 때를 전부 지어낸 합성
DOCX/XLSX로 검증한다.
"""

from __future__ import annotations

import os
import zipfile
from datetime import datetime
from pathlib import Path

import pytest

from autoetl.cli import main
from autoetl.parser import parse_and_export
from autoetl.parser.exporters import TABLES_XLSX_NAME, tables_xlsx_name
from autoetl.parser.xlsx_writer import XlsxSheet, XlsxText, write_xlsx_workbook

_FIXED_NOW = datetime(2026, 12, 1, 17, 9, 41)
_FIXED_NAME = "tables_20261201_170941.xlsx"


@pytest.fixture(autouse=True)
def _fixed_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """모든 내보내기가 같은 초에 일어난 것처럼 시각을 고정한다(이름 겹침을 일부러 만든다)."""
    monkeypatch.setattr("autoetl.parser.exporters._local_now", lambda: _FIXED_NOW)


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


def _write_other_workbook(path: Path) -> bytes:
    """이번 내보내기와 상관없는 합성 엑셀 파일을 두고 그 바이트를 돌려준다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    write_xlsx_workbook(path, [XlsxSheet("외부", [[XlsxText("합성 값")]])])
    return path.read_bytes()


def _xlsx_names(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.glob("*.xlsx"))


def test_name_holds_the_creation_time() -> None:
    assert tables_xlsx_name(_FIXED_NOW) == _FIXED_NAME
    assert tables_xlsx_name(datetime(2027, 1, 2, 3, 4, 5)) == "tables_20270102_030405.xlsx"


def test_reexport_into_same_folder_keeps_every_workbook(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """같은 폴더에 같은 초에 세 번 내보내도 앞의 파일을 덮어쓰지 않고 `_2`, `_3`을 붙인다."""
    src = _write_docx(tmp_path / "표있는문서.docx", with_table=True)
    out = tmp_path / "out"

    _doc, first = parse_and_export(src, out)
    assert first.tables_xlsx == out / _FIXED_NAME
    first_bytes = first.tables_xlsx.read_bytes()

    _doc, second = parse_and_export(src, out)
    assert second.tables_xlsx == out / "tables_20261201_170941_2.xlsx"

    assert main(["parse", str(src), "--out", str(out)]) == 0
    third = out / "tables_20261201_170941_3.xlsx"
    assert f"추출 표 엑셀 파일: {third} (표마다 시트 하나)" in capsys.readouterr().out

    assert _xlsx_names(out) == [
        _FIXED_NAME,
        "tables_20261201_170941_2.xlsx",
        "tables_20261201_170941_3.xlsx",
    ]
    # 앞의 파일은 그대로이고, 세 파일 모두 같은 표를 담는다.
    assert first.tables_xlsx.read_bytes() == first_bytes
    assert second.tables_xlsx.read_bytes() == first_bytes
    assert third.read_bytes() == first_bytes


def test_existing_files_with_our_names_are_left_alone(tmp_path: Path) -> None:
    """예전 `tables.xlsx`와, 지금 만들 이름과 같은 사용자 파일을 둘 다 건드리지 않는다."""
    src = _write_docx(tmp_path / "표있는문서.docx", with_table=True)
    out = tmp_path / "out"
    legacy = _write_other_workbook(out / TABLES_XLSX_NAME)
    same_name = _write_other_workbook(out / _FIXED_NAME)

    _doc, manifest = parse_and_export(src, out)

    assert manifest.tables_xlsx == out / "tables_20261201_170941_2.xlsx"
    assert (out / TABLES_XLSX_NAME).read_bytes() == legacy
    assert (out / _FIXED_NAME).read_bytes() == same_name


def test_tableless_export_keeps_earlier_workbooks(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """표가 없는 문서는 엑셀 파일을 만들지 않고, 이전 실행의 엑셀 파일도 지우지 않는다."""
    out = tmp_path / "out"
    _doc, earlier = parse_and_export(_write_docx(tmp_path / "표.docx", with_table=True), out)
    assert earlier.tables_xlsx is not None
    earlier_bytes = earlier.tables_xlsx.read_bytes()
    legacy = _write_other_workbook(out / TABLES_XLSX_NAME)
    plain = _write_docx(tmp_path / "표없는문서.docx", with_table=False)

    _doc, manifest = parse_and_export(plain, out)
    assert manifest.tables_xlsx is None

    assert main(["parse", str(plain), "--out", str(out)]) == 0
    assert "추출 표 엑셀 파일" not in capsys.readouterr().out

    assert _xlsx_names(out) == sorted([TABLES_XLSX_NAME, _FIXED_NAME])
    assert earlier.tables_xlsx.read_bytes() == earlier_bytes
    assert (out / TABLES_XLSX_NAME).read_bytes() == legacy


def test_source_workbook_with_our_name_is_never_overwritten(tmp_path: Path) -> None:
    """입력 파일 이름이 지금 만들 이름과 같아도 원본을 그대로 두고 `_2`로 쓴다."""
    work = tmp_path / "work"
    source = work / _FIXED_NAME
    rows = [[XlsxText("구분"), XlsxText("값")], [XlsxText("합성"), XlsxText("1")]]
    write_xlsx_workbook(source, [XlsxSheet("원본", rows)])
    original = source.read_bytes()

    doc, manifest = parse_and_export(source, work)

    assert len(doc.tables) == 1
    assert manifest.tables_xlsx == work / "tables_20261201_170941_2.xlsx"
    assert source.read_bytes() == original


@pytest.mark.parametrize("failure", ["xlsx-write-raises", "windows-file-lock"])
def test_failed_xlsx_write_leaves_no_placeholder_and_keeps_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    """엑셀을 쓰다가 실패하면 잡아 둔 빈 파일을 지우고, 이미 있던 파일은 그대로 둔다."""
    src = _write_docx(tmp_path / "표있는문서.docx", with_table=True)
    out = tmp_path / "out"
    legacy = _write_other_workbook(out / TABLES_XLSX_NAME)

    if failure == "xlsx-write-raises":

        def _fail_xlsx(*_args: object, **_kwargs: object) -> tuple[str, ...]:
            raise OSError("disk full")

        monkeypatch.setattr("autoetl.parser.exporters.export_tables_xlsx", _fail_xlsx)
        message = "disk full"
    else:
        real_replace = os.replace

        def _locked_replace(src_path: Path, dst: Path) -> None:
            # 새 엑셀 파일 자리가 다른 프로세스에 잠긴 것처럼 `os.replace`만 실패시킨다.
            if Path(dst).name == _FIXED_NAME:
                raise PermissionError(13, "file is locked by another process")
            real_replace(src_path, dst)

        monkeypatch.setattr(os, "replace", _locked_replace)
        message = "locked"

    with pytest.raises(OSError, match=message):
        parse_and_export(src, out)

    assert _xlsx_names(out) == [TABLES_XLSX_NAME]
    assert not list(out.glob("*.tmp"))
    assert (out / TABLES_XLSX_NAME).read_bytes() == legacy
    # 실패한 실행은 번들 표시인 parsed.json을 남기지 않는다.
    assert not (out / "parsed.json").exists()

    monkeypatch.undo()
    monkeypatch.setattr("autoetl.parser.exporters._local_now", lambda: _FIXED_NOW)
    _doc, rerun = parse_and_export(src, out)
    assert rerun.tables_xlsx == out / _FIXED_NAME
    assert (out / TABLES_XLSX_NAME).read_bytes() == legacy
