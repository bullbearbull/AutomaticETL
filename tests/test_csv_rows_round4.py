"""CSV 행 정렬 추가 회귀 시험 — 삼킨 행과 빈칸 뒤 따옴표."""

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


def _checked(path: Path) -> tuple[CheckedRows, list[list[str]]]:
    spec = probe_source(path)
    target = path.with_name("정리.csv")
    checked = write_aligned_rows(spec, target, name=path.name)
    with target.open(encoding="utf-8", newline="") as source:
        return checked, list(csv.reader(source))


def _write(tmp_path: Path, lines: list[str]) -> Path:
    path = tmp_path / "가상.csv"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="")
    return path


def test_quote_closed_by_next_row_stops_load_even_when_cell_count_matches(
    tmp_path: Path,
) -> None:
    """닫히지 않은 따옴표가 다음 행을 삼켜도 칸 수가 맞으면 조용히 합쳐지면 안 된다."""
    lines = ["번호,이름,메모,비고", *[f"{i},이름{i},메모{i},비고{i}" for i in range(1, 13)]]
    lines[5] = '5,이름5,"메모5'
    lines[6] = '6,이름6,"메모6",비고6'
    lines[12] = "12,이름12,급함, 연락,비고12"

    path = _write(tmp_path, lines)
    with pytest.raises(InputError, match="6번째 줄에서 연 따옴표"):
        _checked(path)


def test_quote_opened_in_an_early_cell_stops_load_when_it_swallows_rows(
    tmp_path: Path,
) -> None:
    """앞쪽 칸에서 연 따옴표가 여러 행을 삼키면 한 행만 따로 두고 지나가면 안 된다."""
    lines = [
        "주문번호,고객명,연락처,메모,비고",
        *[f"{100 + i},이름{i},010-000{i},메모{i},비고{i}" for i in range(1, 13)],
    ]
    lines[5] = '105,"메모5'
    lines[10] = '110,이름10,010-0010,"메모10",비고10'
    lines[12] = "112,이름12,010-0012,급함, 연락,비고12"

    path = _write(tmp_path, lines)
    with pytest.raises(InputError, match="6번째 줄에서 연 따옴표"):
        _checked(path)


def test_two_line_text_with_a_word_after_the_quote_sets_only_that_row_aside(
    tmp_path: Path,
) -> None:
    """쉼표 많은 두 줄 글 뒤에 말이 붙은 행은 삼킨 행이 아니므로 그 행만 따로 둔다."""
    lines = [
        "주문번호,고객명,연락처,메모,비고",
        *[f"{100 + i},이름{i},010-000{i},메모{i},비고{i}" for i in range(1, 13)],
    ]
    lines[5] = '105,이름5,010-0005,"급함, 연락, 확인\n다시, 연락, 확인" 바람,비고5,덤'

    checked, rows = _checked(_write(tmp_path, lines))

    assert checked.misaligned == (MisalignedRow(5, first_line=6, last_line=7, cell_count=6),)
    assert checked.kept == 11
    assert [row[0] for row in rows] == [str(100 + i) for i in range(1, 13) if i != 5]


def test_space_before_a_backslash_quoted_cell_is_understood(tmp_path: Path) -> None:
    """쉼표 뒤 빈칸과 역슬래시 따옴표를 함께 쓴 파일도 읽어야 한다."""
    lines = ["번호,이름,메모,비고", *[f"{i},이름{i},메모{i},비고{i}" for i in range(1, 13)]]
    for number in (5, 8):
        lines[number] = f'{number},이름{number}, "3\\" 나사, 볼트",비고{number}'

    checked, rows = _checked(_write(tmp_path, lines))

    assert checked.misaligned == ()
    assert checked.kept == 12
    assert [rows[number - 1][2] for number in (5, 8)] == ['3" 나사, 볼트'] * 2


def test_space_before_a_single_quoted_cell_is_understood(tmp_path: Path) -> None:
    """쉼표 뒤 빈칸과 작은따옴표 묶음을 함께 쓴 파일도 읽어야 한다."""
    lines = ["번호,이름,메모,비고"]
    lines += [f"'{i}', '이름{i}', '메모{i}', '비고{i}'" for i in range(1, 13)]
    lines[5] = "'5', '이름5', '급함, 연락', '비고5'"

    checked, rows = _checked(_write(tmp_path, lines))

    assert checked.misaligned == ()
    assert checked.kept == 12
    assert rows[4] == ["5", "이름5", "급함, 연락", "비고5"]
    assert rows[0] == ["1", "이름1", "메모1", "비고1"]


def test_whole_rows_inside_a_broken_quote_stop_the_load(tmp_path: Path) -> None:
    """온전한 행을 삼킨 깨진 따옴표는 한 행으로 따로 두지 않고 멈춘다."""
    lines = ["번호,이름,메모", *[f"{i},이름{i},메모{i}" for i in range(1, 13)]]
    lines[5] = '"5,이름5,메모5'
    lines[7] = '7,이름7" 끝,메모7'

    path = _write(tmp_path, lines)
    with pytest.raises(InputError, match="6번째 줄에서 연 따옴표"):
        _checked(path)
