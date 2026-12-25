"""자음과 모음이 나뉜 한글도 합친 한글과 똑같이 저장한다. 값은 모두 지어낸 것이다."""

import csv
import sqlite3
import unicodedata
from collections.abc import Callable
from pathlib import Path

import pytest

from autoetl.core import hangul
from autoetl.core.db_loader import load_tables
from autoetl.core.hangul import compose_hangul, holds_separated_hangul
from autoetl.core.multi_context import NamedTableInput
from autoetl.core.naming import original_ident
from autoetl.core.naming_english import english_ident
from autoetl.core.stages.s00_ingest import probe_source
from tests.test_header_rows import _write_xlsx

_NAMES = [f"{family}{given}" for given in ("민호", "서연", "지우") for family in "김이박최정강조윤"]
_TITLES = ["번호", "성명", "담당", "생년월일", "입금 계좌", "배송지", "첨부"]
_ROWS = [
    [
        str(number),
        name,
        _NAMES[-number],
        f"19{60 + number}-03-1{number % 9}",
        f"110-{200 + number}-{400100 + number * 7919}",
        f"서울시 강남구 가상로 {number}",
        f"{name} 신청서.pdf",
    ]
    for number, name in enumerate(_NAMES, start=1)
]


def _separate(text: str) -> str:
    return unicodedata.normalize("NFD", text)


def _as_is(text: str) -> str:
    return text


def _write_table(folder: Path, kind: str, change: Callable[[str], str]) -> Path:
    folder.mkdir()
    rows = [[change(cell) for cell in row] for row in [_TITLES, *_ROWS]]
    if kind == "xlsx":
        return _write_xlsx(folder, rows, name=change("고객"))
    if kind == "xlsx 두 줄 제목":
        upper = [change(cell) for cell in ("사람 정보", "", "", "", "보낼 곳", "", "")]
        return _write_xlsx(folder, [upper, *rows], "A1:D1", "E1:G1", name=change("고객"))
    if kind == "xlsx 문서 이름":
        above = [[change("고객 명단")], [change("작성일: 2026-01-05")]]
        return _write_xlsx(folder, [*above, *rows], name=change("고객"))
    path = folder / f"{change('고객')}.csv"
    with path.open("w", encoding=kind, newline="") as target:
        csv.writer(target).writerows(rows)
    return path


def _stored(db_path: Path) -> dict[str, list[tuple[object, ...]]]:
    """관리 표와 관리 열을 뺀 표마다 열 이름과 모든 행, 그리고 컬럼 사전에 적힌 원본 제목."""
    stored: dict[str, list[tuple[object, ...]]] = {}
    with sqlite3.connect(db_path) as connection:
        tables = connection.execute(
            r"SELECT name FROM sqlite_master WHERE type = 'table'"
            r" AND name NOT LIKE '\_etl%' ESCAPE '\' AND name NOT LIKE 'sqlite%'"
        ).fetchall()
        for (table,) in tables:
            info = connection.execute(f'PRAGMA table_info("{table}")').fetchall()
            columns = [column[1] for column in info if not column[1].startswith("_etl")]
            chosen = ", ".join(f'"{column}"' for column in columns)
            stored[table] = [tuple(columns), *connection.execute(f'SELECT {chosen} FROM "{table}"')]
        stored["_etl_column_registry"] = connection.execute(
            "SELECT target_table, source_column, target_column, masking_policy"
            " FROM _etl_column_registry ORDER BY target_table, column_order"
        ).fetchall()
    return stored


@pytest.mark.parametrize(
    "kind", ["utf-8", "utf-8-sig", "utf-16", "xlsx", "xlsx 두 줄 제목", "xlsx 문서 이름"]
)
def test_separated_hangul_file_is_masked_and_named_like_a_composed_one(
    tmp_path: Path, kind: str
) -> None:
    stored = []
    for folder, change in (("composed", _as_is), ("separated", _separate)):
        source = _write_table(tmp_path / folder, kind, change)
        db_path = tmp_path / f"{folder}.db"
        load_tables([source], db_path=db_path, auto_mask_pii=True)
        stored.append(_stored(db_path))

    assert stored[1] == stored[0]
    assert "고객" in stored[0]
    written = str(stored[1])
    for row in _ROWS:
        assert not [value for value in row[1:] if value in written]


def test_separated_hangul_table_from_a_document_is_masked_like_a_composed_one(
    tmp_path: Path,
) -> None:
    stored = []
    for folder, change in (("composed", _as_is), ("separated", _separate)):
        table = NamedTableInput(
            name=change("고객"),
            headers=tuple(map(change, _TITLES)),
            rows=tuple(tuple(map(change, row)) for row in _ROWS),
        )
        db_path = tmp_path / f"{folder}.db"
        load_tables(extra_tables=[table], db_path=db_path, auto_mask_pii=True)
        stored.append(_stored(db_path))

    assert stored[1] == stored[0]
    assert "김민호" not in str(stored[1])


def test_names_do_not_depend_on_how_hangul_is_written() -> None:
    title = _separate("고객")
    assert title != "고객"
    assert original_ident(title, kind="table", used=set()) == "고객"
    assert english_ident(title, kind="table", used=set()) == "customer"


@pytest.mark.parametrize(
    ("text", "composed"),
    [
        ("\u1100\u1161\u11a8", "각"),
        ("가\u11a8", "각"),
        ("\uf914 cafe\u0301 \u1112\u1161\u11ab", "\uf914 cafe\u0301 한"),
        ("\u1112\u119e\u11ab", "\u1112\u119e\u11ab"),
        ("ㅋㅋ 가나다", "ㅋㅋ 가나다"),
    ],
)
def test_only_separated_hangul_is_composed(text: str, composed: str) -> None:
    assert compose_hangul(text) == composed


def test_only_a_file_with_separated_hangul_is_copied(tmp_path: Path) -> None:
    plain = tmp_path / "plain.csv"
    plain.write_text("이름,값\n가,1\n나,2\n", encoding="utf-8", newline="")
    spec = probe_source(plain)
    assert (spec.load_path, spec.converted, spec.applied_normalizations) == (plain, False, [])

    separated = tmp_path / "separated.csv"
    before = _separate("이름,값\r\n가,\uf914\r\n나,2\r\n").replace("樂", "\uf914").encode()
    separated.write_bytes(before)
    spec = probe_source(separated)
    try:
        assert spec.converted
        assert spec.encoding == "utf-8"
        assert spec.applied_normalizations[0] == "나뉜 한글을 합침"
        assert spec.load_path.read_bytes() == "이름,값\r\n가,\uf914\r\n나,2\r\n".encode()
        assert separated.read_bytes() == before
    finally:
        spec.load_path.unlink()


def test_converting_another_encoding_is_not_reported_as_composing(tmp_path: Path) -> None:
    source = tmp_path / "source.csv"
    source.write_text("이름,값\n가,1\n나,2\n", encoding="utf-16", newline="")
    spec = probe_source(source)
    try:
        assert (spec.converted, spec.applied_normalizations) == (True, [])
    finally:
        spec.load_path.unlink()


def test_separated_hangul_is_found_across_chunks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "source.csv"
    for before in range(4):
        path.write_text("a" * before + "\u1100", encoding="utf-8")
        monkeypatch.setattr(hangul, "_CHUNK_BYTES", 4)
        assert holds_separated_hangul(path)
    path.write_text("가나다ㅋ\uf914", encoding="utf-8")
    assert not holds_separated_hangul(path)
