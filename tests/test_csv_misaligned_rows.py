"""CSV rows whose cell count differs from the header row are set aside, never shifted."""

from __future__ import annotations

import csv
from collections.abc import Iterator, Sequence
from itertools import islice
from pathlib import Path

import pytest

from autoetl.contracts import DbLoadResult, OrphanPolicy, SchemaOverrideSpec
from autoetl.core.context import RAW_TABLE
from autoetl.core.csv_rows import (
    CheckedRows,
    LineSpan,
    MisalignedRow,
    aligned_row_numbers,
    misaligned_reason,
    misaligned_summary,
    write_aligned_rows,
)
from autoetl.core.db_loader import load_tables
from autoetl.core.errors import InputError
from autoetl.core.multi_context import MultiTableContext
from autoetl.core.stages.s00_ingest import SourceSpec, probe_source
from tests._append_db import ENGINES, AppendDb, open_append_db

_HEADER = "주문번호,고객명,연락처,메모,비고"
_NAMES = ("이서준", "박하린", "최도별", "정하늘", "강라온", "윤새봄", "임가람", "한누리")
_AT = 5  # 바꿔 쓰는 데이터 행. 제목 줄이 있어 파일에서는 여섯째 줄이다.
_SHIFTED = "105,강라온,010-5505-7005,급함, 연락,비고5"


def _phone(number: int) -> str:
    return f"010-{5500 + number}-{7000 + number}"


def _cells(number: int) -> list[str]:
    name = _NAMES[number % len(_NAMES)]
    return [str(100 + number), name, _phone(number), f"메모{number}", f"비고{number}"]


def _lines(*changed: str, count: int = 12, at: int = _AT) -> list[str]:
    """`at`번째 행 하나를 `changed`로 바꾼 데이터 줄."""
    lines = [",".join(_cells(number)) for number in range(1, count + 1)]
    lines[at - 1 : at] = changed or lines[at - 1 : at]
    return lines


def _write(
    folder: Path, lines: Sequence[str], *, header: str | None = _HEADER, end: str = "\n"
) -> Path:
    path = folder / "주문.csv"
    text = end.join([*([header] if header is not None else []), *lines]) + end
    path.write_text(text, encoding="utf-8", newline="")
    return path


def _aligned(path: Path) -> tuple[SourceSpec, CheckedRows, list[list[str]]]:
    spec = probe_source(path)
    target = path.with_name("aligned.csv")
    checked = write_aligned_rows(spec, target, name=path.name)
    with target.open(encoding="utf-8", newline="") as source:
        rows = list(csv.reader(source))
    assert checked.kept == len(rows)
    return spec, checked, rows


def _checked(path: Path) -> tuple[SourceSpec, tuple[MisalignedRow, ...], list[list[str]]]:
    spec, checked, rows = _aligned(path)
    return spec, checked.misaligned, rows


def _others(*skipped: int, count: int = 12) -> list[list[str]]:
    return [_cells(number) for number in range(1, count + 1) if number not in skipped]


@pytest.mark.parametrize(
    "line",
    [
        pytest.param('105,강라온,010-5505-7005,"급함, 연락",비고5', id="quoted-comma"),
        pytest.param('105,강라온,010-5505-7005,"급함\n연락",비고5', id="quoted-line-break"),
        pytest.param('105,강라온,010-5505-7005,"3"" 나사",비고5', id="doubled-quotes"),
        pytest.param("105,강라온,010-5505-7005,,", id="blank-cells"),
        pytest.param("", id="blank-line"),
    ],
)
def test_files_with_matching_rows_are_read_as_before(tmp_path: Path, line: str) -> None:
    assert not probe_source(_write(tmp_path, _lines(line))).uneven


def test_upper_header_line_with_fewer_cells_is_not_a_misaligned_row(tmp_path: Path) -> None:
    lines = [f"지점{number},품목{number},{number},{number * 3},메모" for number in range(1, 13)]
    header = "구분,,수량 합계,금액 합계\n지점,품목,수량,금액,비고"
    spec = probe_source(_write(tmp_path, lines, header=header))

    assert (spec.header_row_count, spec.header[0], spec.uneven) == (2, "지점", False)


@pytest.mark.parametrize(
    ("line", "cell_count"),
    [
        pytest.param(_SHIFTED, 6, id="comma-in-the-middle"),
        pytest.param("105,강라온,010-5505-7005,메모5,급함, 연락", 6, id="comma-in-the-last-cell"),
        pytest.param("105,강라온,010-5505-7005,급함, 연락,", 6, id="comma-before-a-blank-cell"),
        pytest.param("105,강라온,010-5505-7005,메모5,비고5,", 6, id="one-more-blank-cell"),
        pytest.param("105,강라온,010-5505-7005,메모5,비고5, ,,", 8, id="three-more-blank-cells"),
        pytest.param('105,강라온,010-5505-7005,"급함" 바로, 연락,비고5', 6, id="text-after-quote"),
        pytest.param("105,강라온,010-5505-7005,메모5", 4, id="last-cell-missing"),
        pytest.param("105,010-5505-7005,메모5,비고5", 4, id="name-missing"),
        pytest.param('105,강라온,010-5505-7005,"급함, 연락"', 4, id="quoted-comma-and-missing"),
    ],
)
@pytest.mark.parametrize("end", ["\n", "\r\n"], ids=["lf", "crlf"])
def test_row_with_another_cell_count_is_set_aside(
    tmp_path: Path, line: str, cell_count: int, end: str
) -> None:
    spec, misaligned, rows = _checked(_write(tmp_path, _lines(line), end=end))

    assert spec.uneven
    assert misaligned == (MisalignedRow(_AT, first_line=6, last_line=6, cell_count=cell_count),)
    assert rows == _others(_AT)


@pytest.mark.parametrize("delimiter", ["\t", ";", "|"], ids=["tab", "semicolon", "bar"])
def test_cells_are_counted_with_the_delimiter_of_the_file(tmp_path: Path, delimiter: str) -> None:
    lines = [line.replace(",", delimiter) for line in _lines(_SHIFTED)]
    lines[7] = delimiter.join(["108", "이서준", _phone(8), "급함, 연락", "비고8"])
    _, misaligned, rows = _checked(_write(tmp_path, lines, header=_HEADER.replace(",", delimiter)))

    assert misaligned == (MisalignedRow(_AT, first_line=6, last_line=6, cell_count=6),)
    assert rows[6] == ["108", "이서준", _phone(8), "급함, 연락", "비고8"]
    assert len(rows) == 11


def test_unquoted_line_break_sets_both_halves_aside(tmp_path: Path) -> None:
    path = _write(tmp_path, _lines("105,강라온,010-5505-7005,급함", "연락,비고5"))
    spec, misaligned, rows = _checked(path)

    assert [(row.row_number, row.place, row.cell_count) for row in misaligned] == [
        (5, "6", 4),
        (6, "7", 2),
    ]
    assert rows == _others(_AT)
    numbers = aligned_row_numbers([row.row_number for row in misaligned])
    assert list(islice(numbers, 6)) == [1, 2, 3, 4, 7, 8]
    assert misaligned_reason(misaligned[1], spec) == (
        "파일의 7번째 줄은 칸이 2개(제목 줄은 5개), 6번째 줄에서 끊긴 글일 수 있음"
    )


def test_short_first_row_does_not_point_at_the_header(tmp_path: Path) -> None:
    spec, misaligned, _ = _checked(_write(tmp_path, _lines("101,박하린", at=1)))

    assert [misaligned_reason(row, spec) for row in misaligned] == [
        "파일의 2번째 줄은 칸이 2개(제목 줄은 5개)"
    ]


def test_places_are_the_line_numbers_an_editor_shows(tmp_path: Path) -> None:
    lines = _lines('105,강라온,010-5505-7005,"급함\n연락",비고5')
    lines.insert(2, "")
    lines[9] = '109,박하린,010-5509-7009,"급함\n확인", 연락,비고9'
    spec, misaligned, rows = _checked(_write(tmp_path, lines))

    assert misaligned == (MisalignedRow(9, first_line=12, last_line=13, cell_count=6),)
    assert misaligned_reason(misaligned[0], spec) == (
        "파일의 12~13번째 줄은 칸이 6개(제목 줄은 5개)"
    )
    assert rows[4] == ["105", "강라온", "010-5505-7005", "급함\n연락", "비고5"]
    assert [row[0] for row in rows[-3:]] == ["110", "111", "112"]


def test_summary_lists_the_first_places(tmp_path: Path) -> None:
    lines = _lines(count=20)
    for index in range(0, 14, 2):
        lines[index] += ",덤"
    spec, misaligned, _ = _checked(_write(tmp_path, lines))

    assert misaligned_summary(misaligned[:2], spec) == (
        "제목 줄과 칸 수가 맞지 않는 2행(파일의 2, 4번째 줄)"
    )
    assert misaligned_summary(misaligned, spec) == (
        "제목 줄과 칸 수가 맞지 않는 7행(파일의 2, 4, 6, 8, 10번째 줄 등)"
    )


def test_summary_joins_neighbouring_lines(tmp_path: Path) -> None:
    lines = _lines("105,강라온,010-5505-7005,급함", "연락,비고5")
    lines[2] += ",덤"
    lines[6] = '106,윤새봄,010-5506-7006,"메모\n6",비고6,덤'
    spec, misaligned, _ = _checked(_write(tmp_path, lines))

    assert [row.place for row in misaligned] == ["4", "6", "7", "8~9"]
    assert misaligned_summary(misaligned, spec) == (
        "제목 줄과 칸 수가 맞지 않는 4행(파일의 4, 6~9번째 줄)"
    )


def test_file_without_a_header_is_compared_with_its_other_rows(tmp_path: Path) -> None:
    lines = [f"{number},2031-04-{number:02d},품목{number},{number * 3}" for number in range(1, 13)]
    lines[4] = "5,2031-04-05,나사, 볼트,15"
    spec, misaligned, rows = _checked(_write(tmp_path, lines, header=None))

    assert spec.header_row_count == 0
    assert [misaligned_reason(row, spec) for row in misaligned] == [
        "파일의 5번째 줄은 칸이 5개(다른 줄은 4개)"
    ]
    assert len(rows) == 11


_CAUTION = "엑셀 같은 프로그램에서 열어 그대로 다시 저장하면 어긋난 자리를 찾을 수 없게 된다."


@pytest.mark.parametrize(
    "lines",
    [
        pytest.param(
            _lines('105,강라온,010-5505-7005,"급함 연락,비고5'), id="quote-open-until-the-end"
        ),
        pytest.param(
            [
                *_lines('105,강라온,010-5505-7005,"급함 연락,비고5')[:9],
                '110,최도별,010-5510-7010,"확인, 연락",비고10',
                *_lines()[10:],
            ],
            id="quote-closed-by-a-later-row",
        ),
        pytest.param(
            [*_lines()[:4], '105,강라온,010-5505-7005,메모5,"급함', "이상 5건"],
            id="quote-open-above-a-closing-remark",
        ),
    ],
)
def test_quote_that_swallows_rows_stops_the_load(tmp_path: Path, lines: list[str]) -> None:
    path = _write(tmp_path, lines)

    with pytest.raises(InputError) as raised:
        _checked(path)
    assert str(raised.value) == (
        "파일의 6번째 줄에서 연 따옴표가 제자리에서 닫히지 않아 뒤의 줄까지 한 칸으로 읽힌다"
        f"(주문.csv). 메모장 같은 글 편집기에서 그 줄의 따옴표를 고쳐야 한다. {_CAUTION}"
    )


def test_quoted_text_that_looks_like_rows_is_one_cell(tmp_path: Path) -> None:
    lines = _lines(_SHIFTED)
    lines[7] = '108,이서준,010-5508-7008,"1,2,3,4,5\n6,7,8,9,10",비고8'
    _, misaligned, rows = _checked(_write(tmp_path, lines))

    assert [row.row_number for row in misaligned] == [_AT]
    assert rows[6] == ["108", "이서준", _phone(8), "1,2,3,4,5\n6,7,8,9,10", "비고8"]


@pytest.mark.parametrize(
    "text",
    [
        pytest.param('"1,2,3,4,5\n6,7,8,9,10"', id="text-that-looks-like-rows"),
        pytest.param('"급함\n연락" 바람', id="text-after-the-quote"),
    ],
)
def test_one_more_cell_beside_text_of_two_lines_sets_only_that_row_aside(
    tmp_path: Path, text: str
) -> None:
    line = f"105,강라온,010-5505-7005,{text},비고5,덤"
    _, misaligned, rows = _checked(_write(tmp_path, _lines(line)))

    assert misaligned == (MisalignedRow(_AT, first_line=6, last_line=7, cell_count=6),)
    assert rows == _others(_AT)


@pytest.mark.parametrize(
    ("header", "lines", "hint"),
    [
        pytest.param(
            _HEADER.removesuffix(",비고"), _lines(), "제목 줄에 빠진 이름", id="name-missing"
        ),
        pytest.param("주문 목록", _lines(), "제목 줄 위에 다른 글", id="only-a-document-name"),
        pytest.param(
            _HEADER,
            [f"{line}," for line in _lines()],
            "줄 끝에 쉼표가 하나씩 더",
            id="comma-after-every-row",
        ),
        pytest.param(
            _HEADER,
            [line.rsplit(",", 1)[0] for line in _lines()],
            "빈 칸 자리에도 쉼표",
            id="last-cell-missing-in-every-row",
        ),
    ],
)
def test_file_whose_rows_mostly_disagree_is_not_saved(
    tmp_path: Path, header: str, lines: list[str], hint: str
) -> None:
    path = _write(tmp_path, lines, header=header)

    with pytest.raises(InputError) as raised:
        _checked(path)
    message = str(raised.value)
    assert "칸이라 값이 어느 열의 것인지 알 수 없다(주문.csv). 제목 줄에 빠진 이름이" in message
    assert hint in message
    assert message.endswith(f"메모장 같은 글 편집기에서 확인해야 한다. {_CAUTION}")


def test_line_numbers_count_the_lines_above_the_titles(tmp_path: Path) -> None:
    path = _write(tmp_path, _lines(_SHIFTED), header=f"주문 목록\n{_HEADER}")
    spec, misaligned, rows = _checked(path)

    assert spec.header == _HEADER.split(",")
    assert misaligned == (MisalignedRow(_AT, first_line=7, last_line=7, cell_count=6),)
    assert rows == _others(_AT)


def test_file_is_saved_only_when_at_least_half_of_its_rows_fit(tmp_path: Path) -> None:
    lines = [f"{line}, 덤" if number < 6 else line for number, line in enumerate(_lines())]
    _, misaligned, rows = _checked(_write(tmp_path, lines))
    assert (len(misaligned), len(rows)) == (6, 6)

    lines[6] += ", 덤"
    path = _write(tmp_path, lines)
    with pytest.raises(InputError, match="자료는 대부분 6칸"):
        _checked(path)


def test_rows_with_nothing_in_them_are_not_reported(tmp_path: Path) -> None:
    lines = [*_lines(_SHIFTED), ",,,,,,", ", ,"]
    _, misaligned, rows = _checked(_write(tmp_path, lines))

    assert [row.row_number for row in misaligned] == [_AT]
    assert rows == _others(_AT)

    path = _write(tmp_path, [",,,,,,", ",,"])
    with pytest.raises(InputError, match="저장할 행이 없다"):
        _checked(path)


@pytest.mark.parametrize(
    ("line", "row_number", "loaded"),
    [
        pytest.param(",,,,,,", 6, [1, 2, 3, 4, 7, 8], id="only-commas"),
        pytest.param("", 5, [1, 2, 3, 4, 6, 7], id="blank-line"),
    ],
)
def test_row_numbers_count_a_row_of_commas_but_not_a_blank_line(
    tmp_path: Path, line: str, row_number: int, loaded: list[int]
) -> None:
    with MultiTableContext([_write(tmp_path, _lines(line, _SHIFTED))]) as mctx:
        slot = mctx.get_by_name("주문")

    assert [(row.row_number, row.place) for row in slot.misaligned_rows] == [(row_number, "7")]
    assert list(islice(slot.source_row_numbers(), 6)) == loaded


def _saved_by_excel(count: int, *, noted: Sequence[int]) -> list[str]:
    """엑셀처럼 시트 16줄마다, 끝 열이 모두 빈 묶음에서는 끝 쉼표를 적지 않는다."""
    rows = [_HEADER.split(",")]
    rows += [
        [*_cells(number)[:4], "확인" if number in noted else ""] for number in range(1, count + 1)
    ]
    lines = []
    for start in range(0, len(rows), 16):
        block = rows[start : start + 16]
        width = 5 if any(row[4] for row in block) else 4
        lines += [",".join(row[:width]) for row in block]
    return lines[1:]


def _numbers(rows: list[list[str]]) -> list[int]:
    return [int(row[0]) - 100 for row in rows]


def test_trailing_blanks_left_out_by_excel_are_blank_cells(tmp_path: Path) -> None:
    lines = _saved_by_excel(60, noted=(3, 35))
    assert [line.count(",") for line in lines] == [4] * 15 + [3] * 16 + [4] * 16 + [3] * 13
    _, checked, rows = _aligned(_write(tmp_path, lines))

    assert checked.misaligned == ()
    assert checked.padded == (LineSpan(17, 32), LineSpan(49, 61))
    assert _numbers(rows) == [*range(1, 61)]
    assert [row[4] for row in rows if row[4]] == ["확인", "확인"]


def test_a_few_short_rows_at_the_end_are_not_taken_for_an_excel_block(tmp_path: Path) -> None:
    _, misaligned, _ = _checked(_write(tmp_path, _saved_by_excel(18, noted=(3,))))
    assert [row.row_number for row in misaligned] == [16, 17, 18]

    _, misaligned, rows = _checked(_write(tmp_path, _saved_by_excel(19, noted=(3,))))
    assert (misaligned, len(rows)) == ((), 19)


@pytest.mark.parametrize(
    "line",
    [
        pytest.param("120,강라온,010-5520-7020,급함, 연락", id="as-long-as-the-header"),
        pytest.param("120,강라온,010-5520-7020,급함, 연락, 바람", id="longer"),
        pytest.param("120,강라온,010-5520-7020", id="shorter"),
        pytest.param("", id="blank-line"),
    ],
)
def test_no_short_row_is_padded_when_one_breaks_the_rule_of_excel(
    tmp_path: Path, line: str
) -> None:
    lines = _saved_by_excel(60, noted=(3, 35))
    lines[19] = line
    _, checked, rows = _aligned(_write(tmp_path, lines))

    assert checked.padded == ()
    assert [number for number in _numbers(rows) if number != 20] == [*range(1, 16), *range(32, 48)]


def test_a_longer_row_in_a_full_block_is_set_aside_alone(tmp_path: Path) -> None:
    lines = _saved_by_excel(60, noted=(3, 35))
    lines[39] += "급함, 연락"
    _, checked, rows = _aligned(_write(tmp_path, lines))

    assert [row.row_number for row in checked.misaligned] == [40]
    assert checked.padded == (LineSpan(17, 32), LineSpan(49, 61))
    assert len(rows) == 59


def test_a_blank_line_in_a_full_block_leaves_the_short_blocks_padded(tmp_path: Path) -> None:
    lines = _saved_by_excel(47, noted=(3, 35))
    lines[43] = ""
    _, checked, rows = _aligned(_write(tmp_path, lines))

    assert (checked.misaligned, checked.padded) == ((), (LineSpan(17, 32),))
    assert _numbers(rows) == [number for number in range(1, 48) if number != 44]


def test_blank_lines_at_the_end_do_not_break_the_rule_of_excel(tmp_path: Path) -> None:
    lines = [*_saved_by_excel(60, noted=(3, 35)), "", ""]
    _, checked, rows = _aligned(_write(tmp_path, lines))

    assert (checked.misaligned, len(rows)) == ((), 60)


def test_blank_rows_among_rows_of_one_cell_follow_the_rule_of_excel(tmp_path: Path) -> None:
    """한 칸만 쓴 묶음에서는 엑셀이 빈 행을 쉼표 없는 빈 줄로 적는다."""
    lines = _saved_by_excel(47, noted=(3, 35))
    remarks = ["", "117", "118", "", "119", "120"]
    _, checked, rows = _aligned(_write(tmp_path, [*lines, *remarks]))

    assert checked.misaligned == ()
    assert checked.padded == (LineSpan(17, 32), LineSpan(50, 51), LineSpan(53, 54))
    assert rows[-1] == ["120", "", "", "", ""]


def test_a_block_of_blank_lines_is_no_sign_of_excel(tmp_path: Path) -> None:
    lines = [*_lines(count=15), *[""] * 16, "116,강라온,010-5516-7016,메모16"]
    _, checked, _ = _aligned(_write(tmp_path, lines))

    assert checked.padded == ()
    assert [row.first_line for row in checked.misaligned] == [33]


def _joined(count: int, *, more: int) -> list[str]:
    """`count`행 뒤에 메모 열이 없는 표 `more`행을 이어 붙인다."""
    short = [_cells(number) for number in range(count + 1, count + more + 1)]
    return [*_lines(count=count), *(",".join([*row[:3], row[4]]) for row in short)]


@pytest.mark.parametrize("count", [20, 40, 46, 48])
def test_rows_of_a_joined_table_with_fewer_columns_are_all_set_aside(
    tmp_path: Path, count: int
) -> None:
    spec, checked, rows = _aligned(_write(tmp_path, _joined(count, more=20)))

    assert checked.padded == ()
    assert rows == _others(count=count)
    assert misaligned_summary(checked.misaligned, spec) == (
        f"제목 줄과 칸 수가 맞지 않는 20행(파일의 {count + 2}~{count + 21}번째 줄)"
    )


@pytest.mark.parametrize(
    ("write_cell", "note"),
    [
        pytest.param(lambda text: f' "{text}"', "급함, 연락", id="space-before-the-quote"),
        pytest.param(lambda text: f'"{text}"', r"3\" 나사, 볼트", id="backslash-before-a-quote"),
        pytest.param(lambda text: f"'{text}'", "급함, 연락", id="single-quotes"),
    ],
)
def test_other_ways_to_quote_a_cell_are_understood(
    tmp_path: Path, write_cell: object, note: str
) -> None:
    assert callable(write_cell)
    lines = [
        ",".join([number, name, phone, write_cell(note if number in ("103", "108") else memo), end])
        for number, name, phone, memo, end in _others()
    ]
    spec, misaligned, rows = _checked(_write(tmp_path, lines))

    assert (spec.uneven, misaligned) == (True, ())
    expected = note.replace('\\"', '"')
    assert [row[3] for row in rows] == [
        expected if number in (3, 8) else f"메모{number}" for number in range(1, 13)
    ]


def test_backslash_before_a_quote_is_dropped_only_inside_a_quoted_cell(tmp_path: Path) -> None:
    lines = _lines(r'105,강라온,010-5505-7005,"3\" 나사, 볼트",비고5')
    lines[7] = r"108,이서준,010-5508-7008,C:\"자료,비고8"
    lines[8] = '"109",박하린,010-5509-7009,"첫 줄\n\\"둘째\\", ""줄""",""'
    spec, misaligned, rows = _checked(_write(tmp_path, lines))

    assert (spec.uneven, misaligned) == (True, ())
    assert [rows[index][3] for index in (4, 7, 8)] == [
        '3" 나사, 볼트',
        r"C:\"자료",
        '첫 줄\n"둘째", "줄"',
    ]
    assert (rows[8][0], rows[8][4]) == ("109", "")


def test_double_quoted_file_is_never_read_as_single_quoted(tmp_path: Path) -> None:
    """큰따옴표를 보통 글자로 읽으면 쉼표가 든 칸이 나뉘어, 모자란 줄의 칸 수가 맞아 보인다."""
    lines = [",".join(f'"{cell}"' for cell in _cells(number)) for number in range(1, 13)]
    lines[_AT - 1] = '"105","강라온","010-5505-7005","급함, 연락"'
    _, misaligned, rows = _checked(_write(tmp_path, lines))

    assert misaligned == (MisalignedRow(_AT, first_line=6, last_line=6, cell_count=4),)
    assert rows == _others(_AT)


@pytest.mark.parametrize("line_break", ["\n", "\r\n", "\r"], ids=["lf", "crlf", "cr"])
def test_text_with_line_breaks_is_loaded_unchanged(tmp_path: Path, line_break: str) -> None:
    lines = _lines(_SHIFTED)
    text = f'첫 줄{line_break}"둘째", 줄'
    quoted = text.replace('"', '""')
    lines[7] = f'108,이서준,010-5508-7008,"{quoted}",'
    with MultiTableContext([_write(tmp_path, lines)]) as mctx:
        slot = mctx.get_by_name("주문")
        assert mctx.connection is not None
        loaded = mctx.connection.execute(
            f"SELECT * FROM {slot.table_info.table_id}.{RAW_TABLE}"
        ).fetchall()

    assert loaded[6] == ("108", "이서준", "010-5508-7008", text, None)


@pytest.mark.parametrize(
    "line",
    [
        pytest.param(_SHIFTED, id="comma-in-the-middle"),
        pytest.param('105,강라온,010-5505-7005,"급함, 연락"', id="quoted-comma-and-missing"),
    ],
)
def test_table_reports_the_rows_it_left_out(tmp_path: Path, line: str) -> None:
    path = _write(tmp_path, _lines(line))
    with MultiTableContext([path]) as mctx:
        slot = mctx.get_by_name("주문")
        warnings = list(mctx.warnings)

    assert (slot.row_count, slot.spec.row_count, slot.table_info.row_count) == (11, 11, 11)
    assert [row.row_number for row in slot.misaligned_rows] == [_AT]
    assert list(islice(slot.source_row_numbers(), 6)) == [1, 2, 3, 4, 6, 7]
    assert warnings[-1] == slot.spec.warnings[-1]
    assert "제목 줄과 칸 수가 맞지 않는 1행(파일의 6번째 줄)" in warnings[-1]
    assert warnings[-1].endswith(_CAUTION)
    assert not any("강라온" in warning or "급함" in warning for warning in warnings)


@pytest.mark.parametrize("text", ["급함\n연락", "1,2,3,4,5\n6,7,8,9,10"], ids=["words", "commas"])
def test_matching_rows_that_duckdb_cannot_read_are_still_loaded(tmp_path: Path, text: str) -> None:
    path = _write(tmp_path, _lines(f'105,강라온,010-5505-7005,"{text}" 바람,비고5'))
    with MultiTableContext([path]) as mctx:
        slot = mctx.get_by_name("주문")

    assert not probe_source(path).uneven
    assert (slot.row_count, slot.misaligned_rows) == (12, ())
    assert any("행마다 확인하며 12행을 읽었다" in warning for warning in mctx.warnings)


@pytest.fixture(params=ENGINES)
def db(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[AppendDb]:
    with open_append_db(request.param, tmp_path) as opened:
        yield opened


def _everything(db: AppendDb, *tables: str) -> str:
    return "\n".join(str(db.rows(f'SELECT * FROM "{table}"')) for table in tables)


_CUT = "109,박하린,010-5509-7009"


@pytest.mark.parametrize("mask", [True, False], ids=["masked", "unmasked"])
def test_misaligned_rows_leave_only_their_place_behind(db: AppendDb, mask: bool) -> None:
    lines = _lines(_SHIFTED)
    lines[8] = _CUT
    path = db.write(lines, header=_HEADER)
    result = db.load(path, auto_mask_pii=mask)

    assert result.status == "partial"
    assert (result.total_rows_read, result.total_rows_loaded) == (12, 10)
    assert result.total_rows_quarantined == 2
    assert db.rows(
        'SELECT "source_row_number", "error_category", "error_column", "error_detail", '
        '"raw_row_json" FROM "_etl_quarantine_rows" ORDER BY "source_row_number"'
    ) == [
        (5, "misaligned_row", "", "파일의 6번째 줄은 칸이 6개(제목 줄은 5개)", "{}"),
        (
            9,
            "misaligned_row",
            "",
            "파일의 10번째 줄은 칸이 3개(제목 줄은 5개), 9번째 줄에서 끊긴 글일 수 있음",
            "{}",
        ),
    ]
    assert db.rows(
        'SELECT "rows_read", "rows_loaded", "rows_quarantined" FROM "_etl_datasets"'
    ) == [(12, 10, 2)]
    stored = _everything(db, "주문", "_etl_quarantine_rows", "_etl_load_batches", "_etl_datasets")
    for value in ("급함", _phone(5), _phone(9)):
        assert value not in stored
    assert (_phone(1) in stored) is not mask


def _notices(result: DbLoadResult) -> list[str]:
    return [warning for warning in result.warnings if "칸 수" in warning or "오류 행" in warning]


def test_notice_names_the_lines_and_what_to_do(db: AppendDb) -> None:
    lines = _lines(_SHIFTED)
    lines[8] = _CUT
    result = db.load(db.write(lines, header=_HEADER))

    assert _notices(result) == [
        "`주문` (주문.csv): 제목 줄과 칸 수가 맞지 않는 2행(파일의 6, 10번째 줄)은 값이 옆 열로 "
        "밀렸을 수 있어 저장하지 않았습니다. `_etl_quarantine_rows` 격리함에는 줄 번호와 칸 수만 "
        "남겼습니다. 쉼표나 줄바꿈이 든 칸은 메모장 같은 글 편집기에서 큰따옴표로 묶어 주세요. "
        "칸이 모자란 줄은 앞줄에서 끊긴 글일 수 있으니 앞줄도 함께 확인해 주세요. 엑셀 같은 "
        "프로그램에서 열어 그대로 다시 저장하면 어긋난 자리를 찾을 수 없게 됩니다."
    ]
    ((notes,),) = db.rows('SELECT "notes" FROM "_etl_load_batches"')
    assert _notices(result)[0] in notes


def test_rows_set_aside_for_other_reasons_keep_their_place(db: AppendDb) -> None:
    assert db.load(db.write(_lines(), header=_HEADER)).status == "succeeded"

    lines = _lines(_SHIFTED, count=14)
    lines[9] = ",최도별,010-5510-7010,메모10,비고10"
    result = db.load(db.write(lines, header=_HEADER))

    assert (result.total_rows_read, result.total_rows_quarantined) == (14, 2)
    assert db.rows(
        'SELECT "source_row_number", "error_category" FROM "_etl_quarantine_rows" '
        'ORDER BY "quarantine_id"'
    ) == [(5, "misaligned_row"), (10, "not_null_violation")]
    assert _notices(result)[1] == (
        "변환·제약 오류 행 1건을 `_etl_quarantine_rows` 격리함에 분리 저장했습니다."
    )


def test_notice_without_management_tables(db: AppendDb) -> None:
    result = db.load(
        db.write(_lines(_SHIFTED), header=_HEADER),
        overrides=SchemaOverrideSpec(include_management_tables=False),
    )

    assert (result.status, result.total_rows_quarantined) == ("partial", 1)
    assert _notices(result) == [
        "`주문` (주문.csv): 제목 줄과 칸 수가 맞지 않는 1행(파일의 6번째 줄)은 값이 옆 열로 "
        "밀렸을 수 있어 저장하지 않았습니다. 쉼표나 줄바꿈이 든 칸은 메모장 같은 글 편집기에서 "
        "큰따옴표로 묶어 주세요. 엑셀 같은 프로그램에서 열어 그대로 다시 저장하면 어긋난 자리를 "
        "찾을 수 없게 됩니다."
    ]


def test_notice_names_the_lines_that_were_padded(db: AppendDb) -> None:
    lines = _saved_by_excel(60, noted=(3, 35))
    with MultiTableContext([_write(db.folder, lines)]) as mctx:
        planned = list(mctx.warnings)
    result = db.load(db.write(lines, header=_HEADER))

    assert (result.status, result.total_rows_loaded) == ("succeeded", 60)
    assert planned == [
        "주문.csv: 파일의 17~32, 49~61번째 줄은 끝 칸이 모자라 빈 칸으로 채운다. 엑셀은 끝 열이 빈 "
        "곳의 쉼표를 빼고 저장하므로 보통은 맞다. 열이 다른 표를 이어 붙인 파일이면 값이 옆 열로 "
        "밀렸을 수 있으니 그 줄을 확인해야 한다."
    ]
    assert [warning for warning in result.warnings if "빈 칸으로" in warning] == [
        "`주문` (주문.csv): 파일의 17~32, 49~61번째 줄은 끝 칸이 모자라 빈 칸으로 채워 "
        "저장했습니다. 엑셀은 끝 열이 빈 곳의 쉼표를 빼고 저장하므로 보통은 맞습니다. 열이 다른 "
        "표를 이어 붙인 파일이면 값이 옆 열로 밀렸을 수 있으니 그 줄을 확인해 주세요."
    ]


def test_padded_and_misaligned_lines_are_told_apart(db: AppendDb) -> None:
    lines = _saved_by_excel(60, noted=(3, 35))
    lines[39] += "급함, 연락"
    path = db.write(lines, header=_HEADER)
    with MultiTableContext([path]) as mctx:
        planned = list(mctx.warnings)
    result = db.load(path)

    assert (result.status, result.total_rows_loaded) == ("partial", 59)
    for warnings in (planned, result.warnings):
        assert ["17~32, 49~61번째 줄" in warning for warning in warnings] == [True, False]
        assert ["1행(파일의 41번째 줄)" in warning for warning in warnings] == [False, True]


def test_all_or_nothing_load_stops_at_a_misaligned_row(db: AppendDb) -> None:
    path = db.write(_lines(_SHIFTED), header=_HEADER)
    result = db.load(path, overrides=SchemaOverrideSpec(orphan_policy=OrphanPolicy.REJECT_ALL))

    assert (result.status, result.total_rows_loaded) == ("failed", 0)
    assert result.warnings[-1] == (
        "적재 중단(reject_all): `주문` 파일의 6번째 줄은 칸이 6개(제목 줄은 5개)"
    )
    assert db.rows('SELECT "status" FROM "_etl_load_batches"') == [("failed",)]


def test_file_loaded_before_is_skipped_without_the_notice(db: AppendDb) -> None:
    path = db.write(_lines(_SHIFTED), header=_HEADER)
    assert db.load(path).status == "partial"
    again = db.load(path)

    assert (again.status, _notices(again)) == ("skipped_duplicate", [])
    assert db.count("_etl_quarantine_rows") == 1


def test_masked_file_keeps_no_shifted_value_when_every_shape_is_mixed(tmp_path: Path) -> None:
    lines = [
        *_lines(count=30),
        "131,강라온,010-5531-7031,나사, 10개,",
        "132,강라온,010-5532-7032,나사",
        "10개,비고32",
        '133,강라온,010-5533-7033,"나사, 10개"',
        "134,강라온,나사, 10개,010-5534-7034,비고34",
    ]
    db_path = tmp_path / "주문.duckdb"
    _, result = load_tables(
        [_write(tmp_path, lines)], db_path=str(db_path), engine="duckdb", auto_mask_pii=True
    )

    assert (result.total_rows_loaded, result.total_rows_quarantined) == (30, 5)
    stored = _everything(AppendDb("duckdb", str(db_path), tmp_path), "주문", "_etl_quarantine_rows")
    assert "강라온" not in stored
    assert "10개" not in stored
    for number in range(1, 35):
        assert _phone(number) not in stored
