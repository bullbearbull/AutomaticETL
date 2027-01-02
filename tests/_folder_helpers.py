"""자료 폴더 테스트가 함께 쓰는 도구(모두 지어낸 값)."""

from __future__ import annotations

import sqlite3
import zipfile
from collections.abc import Sequence
from contextlib import closing
from pathlib import Path
from typing import Any

from autoetl.folder.places import Workspace, private_dir
from autoetl.folder.questions import Question
from autoetl.folder.report import FolderReport, folder_report
from autoetl.folder.sync import FolderSync
from autoetl.parser.xlsx_writer import XlsxSheet, XlsxText, write_xlsx_workbook

SALES = "날짜,상품,금액"


class Desk:
    """자료 폴더 하나와 그것을 정리하는 프로그램."""

    def __init__(self, root: Path) -> None:
        folder = root / "자료"
        folder.mkdir()
        self.workspace = Workspace(folder.resolve(), private_dir(root / "store"))
        self.folder = self.workspace.folder
        self.sync = self.another()

    def another(self, *, mask_personal: bool = True, settle_seconds: float = 0.0) -> FolderSync:
        return FolderSync(
            self.workspace, mask_personal=mask_personal, settle_seconds=settle_seconds
        )

    def put(self, path: str, text: str) -> Path:
        target = self.folder / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        return target

    def put_sales(self, path: str, days: Sequence[int], amount: str = "1000") -> Path:
        rows = [f"2031-01-{day:02d},상품{day % 3},{amount}" for day in days]
        return self.put(path, "\n".join([SALES, *rows]) + "\n")

    def tidy(self) -> FolderReport:
        result = self.sync.run_until_settled()
        assert not result.busy
        assert not result.folder_missing
        return self.report()

    def report(self) -> FolderReport:
        return folder_report(self.workspace)

    def ask(self, kind: str) -> Question:
        (question,) = [one for one in self.report().questions if one.kind == kind]
        return question

    def rows(self, sql: str) -> list[Any]:
        with closing(sqlite3.connect(self.workspace.data_db)) as conn:
            return conn.execute(sql).fetchall()

    def user_tables(self) -> set[str]:
        found = self.rows("SELECT name FROM sqlite_master WHERE type = 'table'")
        return {name for (name,) in found if not name.startswith(("_etl_", "sqlite_"))}


def names(report: FolderReport) -> dict[str, tuple[str, ...]]:
    """표 이름마다 거기 든 파일."""
    return {table.name: table.files for table in report.tables}


def write_xlsx(path: Path, **sheets: Sequence[Sequence[str]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    write_xlsx_workbook(
        path,
        [
            XlsxSheet(name, [[XlsxText(cell) if cell else None for cell in row] for row in rows])
            for name, rows in sheets.items()
        ],
    )
    return path


STOCK = [["품번", "품명", "수량"], *([f"P{n:03}", f"품목{n}", str(n)] for n in range(1, 9))]
FORM = [
    ["휴가 신청서", "", "", ""],
    ["성명", "가나다", "부서", "영업"],
    ["", "", "", ""],
    ["사유", "개인 사정", "", ""],
    ["", "", "", "확인"],
]


def write_docx(path: Path, text: str, table: Sequence[Sequence[str]] = ()) -> Path:
    def cell(value: str) -> str:
        return f"<w:tc><w:p><w:r><w:t>{value}</w:t></w:r></w:p></w:tc>"

    rows = "".join(f"<w:tr>{''.join(map(cell, row))}</w:tr>" for row in table)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "word/document.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f"<w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p>"
            f"{f'<w:tbl>{rows}</w:tbl>' if rows else ''}</w:body></w:document>",
        )
    return path
