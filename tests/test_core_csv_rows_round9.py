"""CSV 행 정렬 회귀 시험 — 탭으로 나눈 파일의 닫히지 않은 따옴표. 값은 모두 지어냈다."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from autoetl.core.csv_rows import MisalignedRow, write_aligned_rows
from autoetl.core.errors import InputError
from autoetl.core.stages.s00_ingest import probe_source

if TYPE_CHECKING:
    from autoetl.core.csv_rows import CheckedRows


def _write(tmp_path: Path, lines: list[str]) -> Path:
    path = tmp_path / "가상.csv"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="")
    return path


def _checked(path: Path) -> tuple[CheckedRows, list[list[str]]]:
    spec = probe_source(path)
    target = path.with_name("정리.csv")
    checked = write_aligned_rows(spec, target, name=path.name)
    with target.open(encoding="utf-8", newline="") as source:
        return checked, list(csv.reader(source))


@pytest.mark.parametrize(
    "delimiter", ["\t", ",", ";", "|"], ids=["tab", "comma", "semicolon", "bar"]
)
def test_quote_closed_by_next_row_stops_load_with_every_delimiter(
    tmp_path: Path, delimiter: str
) -> None:
    """뒤의 행에서 칸을 여는 따옴표에 닫힌 깨진 따옴표는 어떤 구분자에서도 멈춘다."""
    lines = [delimiter.join(["번호", "이름", "메모", "비고"])]
    lines += [
        delimiter.join([str(number), f"이름{number}", f"메모{number}", f"비고{number}"])
        for number in range(1, 13)
    ]
    lines[5] = delimiter.join(["5", "이름5", '"메모5'])
    lines[6] = delimiter.join(["6", "이름6", '"메모6"', "비고6"])

    path = _write(tmp_path, lines)
    with pytest.raises(InputError, match="6번째 줄에서 연 따옴표"):
        _checked(path)


def test_two_line_cell_with_tab_delimiter_is_one_cell(tmp_path: Path) -> None:
    """탭으로 나눈 파일의 진짜 두 줄 칸은 그대로 한 칸으로 읽는다."""
    lines = ["\t".join(["번호", "이름", "메모", "비고"])]
    lines += [
        "\t".join([str(number), f"이름{number}", f"메모{number}", f"비고{number}"])
        for number in range(1, 13)
    ]
    lines[5] = "\t".join(["5", "이름5", '"급함\n연락"', "비고5"])

    checked, rows = _checked(_write(tmp_path, lines))

    assert checked.misaligned == ()
    assert checked.kept == 12
    assert rows[4][2] == "급함\n연락"


def test_tab_delimiter_file_with_one_extra_cell_sets_only_that_row_aside(tmp_path: Path) -> None:
    """탭으로 나눈 파일에서 칸이 하나 더 많은 행은 그 행만 따로 둔다."""
    lines = ["\t".join(["번호", "이름", "메모", "비고"])]
    lines += [
        "\t".join([str(number), f"이름{number}", f"메모{number}", f"비고{number}"])
        for number in range(1, 13)
    ]
    lines[5] = "\t".join(["5", "이름5", "급함", "연락", "비고5"])

    checked, rows = _checked(_write(tmp_path, lines))

    assert checked.misaligned == (MisalignedRow(5, first_line=6, last_line=6, cell_count=5),)
    assert checked.kept == 11
    assert [row[0] for row in rows] == [str(number) for number in range(1, 13) if number != 5]
