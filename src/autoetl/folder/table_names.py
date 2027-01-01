"""파일과 시트에 DB 표 이름을 붙이고, 표로 보기 어려운 시트를 골라낸다.

이름은 그 파일의 경로와 시트 이름만으로 정한다. 함께 넣은 파일이 무엇이든 같은 이름이고,
한 번 붙인 이름은 파일이 바뀌어도 그대로 쓴다.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from pathlib import PurePosixPath

from autoetl.core.header_rows import mostly_untitled
from autoetl.core.multi_context import SheetTable
from autoetl.core.naming import original_ident

# 엑셀이 저절로 붙인 첫 시트의 이름은 표 이름에 넣지 않는다.
_DEFAULT_SHEET_RE = re.compile(r"(?:sheet|시트)\s?1?", re.IGNORECASE)
_FEW_ROWS = 3
_SPARSE = 0.4
_LOOKED_ROWS = 200

# 여러 파일의 이름에서 같은 부분을 찾을 때 빼는 조각. 날짜와 번호는 파일마다 다르다.
_NUMBERED_RE = re.compile(
    r"\d+\s*(?:년도|년|월|일|분기|반기|주차|주|차|회|호|기|q|h)?", re.IGNORECASE
)
_WORD_RE = re.compile(r"[^\W\d_]+")


def _filled_share(rows: Sequence[Sequence[str]], width: int) -> float:
    looked = rows[:_LOOKED_ROWS]
    filled = sum(1 for row in looked for cell in row if cell.strip())
    return filled / max(1, len(looked) * width)


def _looks_like_form(table: SheetTable, *, has_text: bool) -> bool:
    titles = [found[0] for found in table.titles if found]
    return (
        mostly_untitled(table.titles, table.rows)
        or len(set(titles)) < len(titles)
        or (len(table.rows) < _FEW_ROWS and (table.has_merged_cells or has_text))
        or _filled_share(table.rows, len(table.titles)) < _SPARSE
    )


def is_form_sheet(tables: Sequence[SheetTable], *, has_text: bool) -> bool:
    """양식이나 보고서처럼 보이는 시트인가. 표가 하나라도 그렇게 보이면 그렇다고 본다."""
    return any(_looks_like_form(table, has_text=has_text) for table in tables)


def base_name(path: str) -> str:
    """하위 폴더와 파일 이름을 이어 붙인 이름. `영업/고객.csv`는 `영업_고객`이다."""
    pure = PurePosixPath(path)
    return "_".join([*pure.parts[:-1], pure.stem])


class FileTableNaming:
    """파일 하나에서 나온 표마다 이름을 정한다(`TableNaming`).

    ``known``은 이 파일의 표에 앞서 붙인 이름, ``taken``은 다른 파일이 쓰는 이름이다.
    ``take_forms``가 참이면 표로 보기 어려운 시트도 넣는다.
    """

    def __init__(
        self,
        path: str,
        *,
        known: Mapping[str, str],
        taken: set[str],
        take_forms: bool = False,
    ) -> None:
        self._base = base_name(path)
        self._stem = PurePosixPath(path).stem
        self._known = known
        self._used = set(taken) | set(known.values())
        self._take_forms = take_forms
        self.parts: dict[str, str] = {}
        self.forms: list[str] = []

    def _name(self, part: str, raw: str) -> str:
        name = self._known.get(part)
        if name is None:
            name = original_ident(raw, kind="table", used=self._used)
            self._used.add(name)
        self.parts[name] = part
        return name

    def file_table(self) -> str:
        return self._name("", self._base)

    def sheet_tables(
        self, sheet: str, tables: Sequence[SheetTable], *, has_text: bool
    ) -> list[str | None]:
        if not self._take_forms and is_form_sheet(tables, has_text=has_text):
            self.forms.append(sheet)
            return [None] * len(tables)
        plain = _DEFAULT_SHEET_RE.fullmatch(sheet) or sheet == self._stem
        raw = self._base if plain else f"{self._base}_{sheet}"
        names: list[str | None] = []
        for order in range(1, len(tables) + 1):
            # 시트 이름에는 대괄호를 쓸 수 없어 다른 시트와 겹치지 않는다.
            part = sheet if order == 1 else f"{sheet}[{order}]"
            while part in self.parts.values():
                part += "+"
            names.append(self._name(part, raw if order == 1 else f"{raw}_{order}"))
        return names


def without_numbers(name: str) -> str:
    """번호와 날짜를 뺀 이름. `매출_1월`과 `매출_2월`은 같은 이름이 된다."""
    return _NUMBERED_RE.sub(" ", name)


def common_name(names: Sequence[str]) -> str:
    """파일 이름에 모두 들어 있는 낱말. `매출_1월`과 `매출_2월`이면 `매출`이다."""
    listed = [_WORD_RE.findall(without_numbers(name)) for name in names]
    if not listed:
        return ""
    shared = [
        word
        for order, word in enumerate(listed[0])
        if word not in listed[0][:order] and all(word in words for words in listed[1:])
    ]
    return "_".join(shared)


__all__ = ["FileTableNaming", "base_name", "common_name", "is_form_sheet", "without_numbers"]
