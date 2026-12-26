"""XLSX OOXML 리더 추가 회귀 테스트."""

from __future__ import annotations

import zipfile
from pathlib import Path

from autoetl.parser.xlsx.ooxml import XlsxPackage


def test_shared_string_decodes_a_utf16_surrogate_pair(tmp_path: Path) -> None:
    path = tmp_path / "emoji.xlsx"
    shared = (
        '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'count="1" uniqueCount="1">'
        "<si><t>_xD83D__xDE00_</t></si>"
        "</sst>"
    )
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("xl/sharedStrings.xml", shared)

    with XlsxPackage(path) as package:
        assert package.read_shared_strings() == ["😀"]
