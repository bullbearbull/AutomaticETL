"""표의 글 속에 섞여 든 개인정보를, SQL이 읽기 전에 가린다.

열 전체가 개인정보인지는 컬럼 사전이 알려 주지만, 메모처럼 글 속에 전화번호가 든 칸은 값을 봐야
안다. SQL이 글을 자르거나 이어 붙이면 결과에서는 번호의 모양을 알아볼 수 없으므로, 그런 칸이 있는
열은 읽을 때부터 가린다. 모든 열을 그렇게 하면 표를 이을 때 SQLite가 색인을 쓰지 못해 아주
느려지므로, 먼저 어느 열인지 찾는다.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from autoetl.agents.masking import hide_personal
from autoetl.agents.protocol import ToolError

_CLEAN = "autoetl_clean"
# DB 파일을 고친 때와 크기.
_Stamp = tuple[int, int]
# 전각 글자까지 본다. 가리는 번호 가운데 가장 짧은 것이 숫자 아홉 개다.
_AT = "*[@\uff20]*"
_DIGITS = "*" + "[0-9\uff10-\uff19]*" * 9
_STILL_LOOKING = (
    "표가 커서 가릴 개인정보가 있는지 아직 살피고 있습니다. 한 번 더 불러 주세요. 살핀 곳부터 "
    "이어집니다."
)


def quoted(name: str) -> str:
    """SQL에 적을 표나 열의 이름."""
    return '"' + name.replace('"', '""') + '"'


def _clean(value: Any) -> Any:
    return hide_personal(value) if isinstance(value, str) else value


def cleaned(column: str) -> str:
    """글 속의 개인정보를 가린 값을 읽는 SQL. 글자 열이던 성질은 그대로 둔다."""
    return f"CAST({_CLEAN}({quoted(column)}) AS TEXT)"


class PersonalCells:
    """개인정보가 섞인 칸이 있는 열. 한 번 찾은 것은 DB 파일이 바뀔 때까지 기억한다."""

    def __init__(self) -> None:
        self._known: dict[tuple[Path, _Stamp, str, str], bool] = {}

    def find(
        self, conn: sqlite3.Connection, db: Path, tables: Mapping[str, Iterable[str]]
    ) -> dict[str, set[str]]:
        """표마다 적은 열 가운데 읽을 때부터 가려야 하는 것.

        ``conn``은 ``db``를 읽기 시작한 연결이라, 그동안은 파일이 바뀌지 않는다.
        """
        conn.create_function(_CLEAN, 1, _clean, deterministic=True)
        file = db.stat()
        stamp = (file.st_mtime_ns, file.st_size)
        # 여러 물음이 함께 와도 서로의 것을 지우지 않게 제 것을 따로 쥔다.
        known = self._known = {
            key: has for key, has in self._known.items() if key[0] != db or key[1] == stamp
        }
        found: dict[str, set[str]] = {}
        for table, columns in tables.items():
            found[table] = set()
            for name in columns:
                key = (db, stamp, table, name)
                if key not in known:
                    known[key] = self._look(conn, table, name)
                if known[key]:
                    found[table].add(name)
        return found

    @staticmethod
    def _look(conn: sqlite3.Connection, table: str, name: str) -> bool:
        column = quoted(name)
        # 파이썬을 부르는 일이 느려 번호가 있을 만한 칸만 본다.
        sql = (
            f"SELECT EXISTS(SELECT 1 FROM main.{quoted(table)} WHERE typeof({column}) = 'text' "
            f"AND ({column} GLOB ? OR {column} GLOB ?) AND {_CLEAN}({column}) IS NOT {column})"
        )
        try:
            (found,) = conn.execute(sql, (_AT, _DIGITS)).fetchone()
        except sqlite3.OperationalError as exc:
            if str(exc) == "interrupted":
                raise ToolError(_STILL_LOOKING) from None
            raise
        return bool(found)


__all__ = ["PersonalCells", "cleaned", "quoted"]
