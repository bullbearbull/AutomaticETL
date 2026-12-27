"""CSV에서 제목 줄과 칸 수가 다른 행을 가려낸다.

쉼표나 줄바꿈이 든 칸을 큰따옴표로 묶지 않은 줄은 칸 수가 달라지고, 그 뒤의 값이 옆 열로 밀린다.
밀린 이름이나 전화번호는 가리지 않는 열에 들어갈 수 있다. 그래서 칸 수가 다른 행은 값을 짐작해
맞추지 않고 줄 번호와 칸 수만 남긴 채 따로 둔다. 넘친 칸이 비어 있는 행과 칸이 모자라기만 한 행도
밀린 행과 모양이 같아 함께 둔다.

칸 수가 맞는 행은 표준 CSV로 다시 적는다. 여기서 나눈 칸 그대로 적재하게 하기 위해서다.
"""

from __future__ import annotations

import csv
import itertools
import re
from collections import Counter
from collections.abc import Collection, Generator, Iterator, Sequence
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from autoetl.core.errors import InputError

if TYPE_CHECKING:
    from autoetl.core.stages.s00_ingest import SourceSpec

EXCEL_BLOCK_ROWS = 16
"""엑셀이 CSV로 적을 때 끝 열이 비었는지 한 번에 살피는 줄 수."""

MIN_TRIMMED_ROWS = 4
"""엑셀이 끝 쉼표를 뺀 묶음으로 볼 때 필요한 가장 적은 줄 수."""

LISTED_PLACES = 5
"""알림에 줄 번호를 적는 곳의 수. 저장하지 않은 행의 나머지 번호는 격리함에서 볼 수 있다."""

# 멈출 때의 글은 새 화면이 줄 번호와 칸 수를 읽어 쉬운 말로 바꿔 보여 준다. 글을 고치면
# frontend/src/features/database/api.ts의 `unevenCsvCopy`도 함께 고친다.
RESAVE_CAUTION = "엑셀 같은 프로그램에서 열어 그대로 다시 저장하면 어긋난 자리를 찾을 수 없게"
"""뒤에 `된다.`나 `됩니다.`를 붙여 쓴다. 표 계산 프로그램은 줄마다 칸 수를 맞춰 다시 적으므로,
밀린 값은 그대로 남고 칸 수가 다르다는 표시만 사라진다."""


class LineSpan(NamedTuple):
    """원본 파일의 잇닿은 줄. 번호는 편집기에 보이는 것과 같다."""

    first: int
    last: int

    @property
    def place(self) -> str:
        """`6` 또는 `6~8`처럼 적은 줄 번호."""
        return str(self.first) if self.first == self.last else f"{self.first}~{self.last}"


@dataclass(frozen=True)
class MisalignedRow:
    """제목 줄과 칸 수가 달라 따로 둔 행. 행의 글자는 담지 않는다."""

    row_number: int
    """데이터 행 번호(제목 줄 다음 행이 1). 빈 줄은 세지 않는다."""

    first_line: int
    """원본 파일의 줄 번호(편집기에 보이는 번호와 같다)."""

    last_line: int
    """끝 줄 번호. 칸 안에 줄바꿈이 든 행이면 `first_line`보다 크다."""

    cell_count: int

    @property
    def place(self) -> str:
        """`6` 또는 `6~8`처럼 적은 줄 번호."""
        return LineSpan(self.first_line, self.last_line).place


@dataclass(frozen=True)
class CheckedRows:
    """칸 수를 확인한 결과."""

    kept: int
    misaligned: tuple[MisalignedRow, ...]
    skipped: frozenset[int]
    """저장하지 않는 데이터 행의 번호. 따로 둔 행과, 칸 수가 다르고 빈칸만 든 행이다."""

    padded: tuple[LineSpan, ...]
    """엑셀이 끝 쉼표를 뺀 것으로 보고 모자란 끝 칸을 빈 칸으로 채운 줄."""


_QUOTE_IN_CELL_RE = re.compile(r'\\\\|\\"|""|"')


def _starts_with_double_quoted_field(lines: Sequence[str], delimiter: str) -> bool:
    """작은따옴표 바깥에서 칸이 큰따옴표로 시작하는지 본다."""
    field_start = rf"(?:^|(?<=[{re.escape(delimiter)}\r\n]))[ \t]*"
    # 작은따옴표 칸은 통째로 건너뛰고(닫히지 않았으면 끝까지), 큰따옴표만 묶음으로 잡는다.
    opening = re.compile(rf"""{field_start}(?:'(?:[^']|'')*'?|("))""")
    return any(found.group(1) for found in opening.finditer("".join(lines)))


def _with_doubled_quotes(
    lines: Iterator[str], delimiter: str, *, spaced: bool = False
) -> Iterator[str]:
    r"""큰따옴표로 묶은 칸 안의 `\"`를 표준 CSV의 `""`로 바꾼다. 묶지 않은 칸은 그대로 둔다."""
    gap = "[ \t]*" if spaced else ""
    opening = re.compile(f'(?:^|{re.escape(delimiter)}){gap}"')
    quoted = False
    for line in lines:
        parts: list[str] = []
        start = 0
        while mark := (_QUOTE_IN_CELL_RE if quoted else opening).search(line, start):
            parts += (line[start : mark.start()], '""' if mark[0] == '\\"' else mark[0])
            start = mark.end()
            # 칸 안에서 두 글자(`\"`나 `""`)로 적은 따옴표는 칸을 닫지 않는다.
            if not (quoted and len(mark[0]) == 2):
                quoted = not quoted
        yield "".join([*parts, line[start:]])


@dataclass(frozen=True)
class _Reading:
    """줄을 칸으로 나누는 방법 하나."""

    quotechar: str = '"'
    skipinitialspace: bool = False
    backslash_quotes: bool = False

    def rows(
        self, lines: Iterator[str], delimiter: str, *, strict: bool = False
    ) -> Iterator[list[str]]:
        """`strict`면 닫는 따옴표 바로 뒤에 다른 글자가 붙은 행에서 csv.Error를 낸다."""
        return csv.reader(
            _with_doubled_quotes(lines, delimiter, spaced=self.skipinitialspace)
            if self.backslash_quotes
            else lines,
            delimiter=delimiter,
            quotechar=self.quotechar,
            skipinitialspace=self.skipinitialspace,
            strict=strict,
        )


_STANDARD = _Reading()
_OTHER_READINGS = (
    _Reading(skipinitialspace=True),  # 쉼표와 큰따옴표 사이에 빈칸을 둔 파일
    _Reading(backslash_quotes=True),  # 칸 안의 따옴표를 \"로 적은 파일
    _Reading(quotechar="'"),  # 작은따옴표로 묶은 파일
    _Reading(skipinitialspace=True, backslash_quotes=True),  # 빈칸과 역슬래시를 함께 쓴 파일
    _Reading(quotechar="'", skipinitialspace=True),  # 빈칸과 작은따옴표를 함께 쓴 파일
)


class _Record(NamedTuple):
    """파일에서 읽은 행 하나와 그 행이 차지한 줄."""

    cells: list[str]
    first_line: int
    lines: list[str]
    closed: bool
    """따옴표가 닫히지 않은 채 파일이 끝났으면 False."""

    @property
    def span(self) -> LineSpan:
        return LineSpan(self.first_line, self.first_line + len(self.lines) - 1)


def _records(spec: SourceSpec, reading: _Reading) -> Generator[_Record, None, None]:
    """제목 줄 다음부터 행을 하나씩 읽는다. 빈 줄도 칸이 없는 행으로 돌려준다.

    파일 끝에 빈 글자를 한 줄로 더 넘긴다. 온전한 행 뒤에서는 줄이 없는 행이 되어 버려지고, 열린
    따옴표 안에서는 그 행에 붙으므로 따옴표가 끝내 닫히지 않았다는 것을 알 수 있다.
    """
    taken: list[str] = []
    first_line = spec.skip_lines + 1
    with open(spec.load_path, encoding="utf-8-sig", newline="") as source:

        def lines() -> Iterator[str]:
            for line in itertools.chain(itertools.islice(source, spec.skip_lines, None), ("",)):
                taken.append(line)
                yield line

        for cells in reading.rows(lines(), spec.delimiter):
            closed = taken[-1] != ""
            own_lines = [line for line in taken if line]
            taken.clear()
            if own_lines:
                yield _Record(cells, first_line, own_lines, closed)
                first_line += len(own_lines)


def _cell_counts(spec: SourceSpec, reading: _Reading) -> list[int]:
    """행마다 칸이 몇 개인지 센다. 이 방법으로 읽을 파일이 아니면 빈 목록을 돌려준다.

    작은따옴표로 묶은 파일로 읽으면 큰따옴표는 보통 글자가 된다. 그러면 큰따옴표로 바르게 묶은
    칸이 쉼표에서 나뉘고, 칸이 하나 모자란 줄은 그 때문에 칸 수가 맞아 보인다. 그래서 큰따옴표로
    시작하는 칸이 하나라도 있는 파일은 작은따옴표로 읽지 않는다.
    """
    counts: list[int] = []
    try:
        with closing(_records(spec, reading)) as records:
            for record in records:
                if reading.quotechar == "'" and _starts_with_double_quoted_field(
                    record.lines, spec.delimiter
                ):
                    return []
                counts.append(len(record.cells))
    except csv.Error:
        return []
    return counts


def _best_reading(spec: SourceSpec) -> tuple[_Reading, list[int]]:
    """제목 줄과 칸 수가 맞는 행이 가장 많은 방법을 고른다. 수가 같으면 표준 CSV로 읽는다."""
    width = len(spec.header)
    best, counts = _STANDARD, _cell_counts(spec, _STANDARD)
    for reading in _OTHER_READINGS:
        if all(count in (0, width) for count in counts):
            break
        others = _cell_counts(spec, reading)
        if others.count(width) > counts.count(width):
            best, counts = reading, others
    return best, counts


def _rows_before_data(spec: SourceSpec) -> int:
    """제목 줄까지의 시트 행 수(빈 줄 포함)."""
    with open(spec.load_path, encoding="utf-8-sig", newline="") as source:
        head = itertools.islice(source, spec.skip_lines)
        return sum(1 for _ in csv.reader(head, delimiter=spec.delimiter))


def _trimmed_blocks(counts: Sequence[int], *, width: int, rows_before: int) -> frozenset[int]:
    """엑셀이 끝 쉼표를 빼고 적은 묶음의 번호. 엑셀이 적은 모양이 아니면 비어 있다.

    엑셀은 시트를 16줄씩 끊어 적으면서, 끝 열이 모두 빈 묶음에서는 끝 열의 쉼표를 적지 않는다
    (Microsoft KB 77295). 그래서 제목이 든 첫 묶음은 칸 수가 모두 맞고, 한 묶음의 줄은 쉼표 수가
    모두 같다. 짧은 줄이 이 규칙에 하나라도 어긋나면 엑셀이 적은 그대로의 파일이 아니다. 그때는
    짧은 까닭을 알 수 없으므로 어느 묶음도 채우지 않는다.
    """
    end = len(counts)
    while end and not counts[end - 1]:  # 파일 끝의 빈 줄은 묶음에 넣지 않는다.
        end -= 1
    blocks: dict[int, list[int]] = {}
    for sheet_row, count in enumerate(counts[:end], start=rows_before):
        blocks.setdefault(sheet_row // EXCEL_BLOCK_ROWS, []).append(count)
    if set(blocks.get(0, ())) != {width}:
        return frozenset()
    short = {
        block: found for block, found in blocks.items() if any(0 < count < width for count in found)
    }
    # 빈 줄과 한 칸짜리 줄은 둘 다 쉼표가 없다.
    if any(len({max(count, 1) for count in found}) > 1 for found in short.values()):
        return frozenset()
    if max(map(len, short.values()), default=0) < MIN_TRIMMED_ROWS:
        return frozenset()
    return frozenset(short)


def _closing_quotes(
    lines: Sequence[str], *, quote: str, delimiter: str, spaced: bool
) -> Iterator[tuple[int, str, int]]:
    """칸을 닫는 따옴표의 (줄 번호, 줄, 자리)를 차례로 낸다."""
    quoted = False
    field_start = True
    for number, line in enumerate(lines):
        index = 0
        while index < len(line):
            char = line[index]
            if quoted and char == quote and line[index + 1 : index + 2] == quote:
                index += 1
            elif quoted and char == quote:
                quoted = False
                yield number, line, index
            elif not quoted and char == quote and field_start:
                quoted, field_start = True, False
            elif not quoted:
                # 칸 구분자 뒤와, 그 뒤에 이어진 빈칸까지가 칸을 여는 자리다.
                field_start = char == delimiter or (field_start and spaced and char in " \t")
            index += 1


def _opened_a_field(line: str, index: int, *, delimiter: str) -> bool:
    """`index`의 따옴표가 칸을 여는 자리에 있고 그 뒤에 글자가 이어지는가."""
    before = line[:index].rstrip(" \t")
    rest = line[index + 1 :]
    # 닫는 따옴표 뒤의 빈칸만 있는 것은 글이 이어진 것이 아니다. 구분자인 탭은 남긴다.
    after = rest.lstrip(" \t".replace(delimiter, ""))
    opens_a_field = not before or before[-1] == delimiter
    return opens_a_field and bool(after) and after[0] not in (delimiter, "\r", "\n")


def _closes_at_a_field_start(record: _Record, reading: _Reading, *, delimiter: str) -> bool:
    """뒤의 줄에서 칸을 여는 자리의 따옴표에 닫히고 그 뒤에 글자가 이어지는가.

    칸 수가 맞아 보여도, 뒤의 행에서 칸을 여는 따옴표가 앞 행의 열린 따옴표를 닫았다면
    그 행까지 한 칸으로 삼킨 것이다. 닫는 따옴표 뒤에 말이 붙은 두 줄 글은 그렇지 않다.
    """
    lines = (
        list(_with_doubled_quotes(iter(record.lines), delimiter, spaced=reading.skipinitialspace))
        if reading.backslash_quotes
        else record.lines
    )
    spaced = reading.skipinitialspace
    closings = _closing_quotes(lines, quote=reading.quotechar, delimiter=delimiter, spaced=spaced)
    return any(
        number > 0 and _opened_a_field(line, index, delimiter=delimiter)
        for number, line, index in closings
    )


def _swallows_rows(record: _Record, reading: _Reading, *, delimiter: str, width: int) -> bool:
    """닫히지 않은 따옴표 때문에 뒤의 행까지 한 칸으로 읽혔는가."""
    if len(record.lines) == 1:
        return False
    if not record.closed:
        return True
    if width == 1:
        return False
    if _closes_at_a_field_start(record, reading, delimiter=delimiter):
        return True
    # 칸 수가 어긋난 채 사이에 온전한 행이 끼어 있고 따옴표도 깨졌으면 행을 삼킨 것이다.
    inner = record.lines[1:-1]
    if len(record.cells) == width or not any(
        line.count(delimiter) == width - 1 and reading.quotechar not in line for line in inner
    ):
        return False
    try:
        next(reading.rows(iter(record.lines), delimiter, strict=True))
    except csv.Error:
        return True
    return False


def _basis(spec: SourceSpec) -> str:
    """칸 수를 무엇과 견주는지."""
    return "제목 줄" if spec.header_row_count else "다른 줄"


def _mismatch_error(spec: SourceSpec, misaligned: Sequence[MisalignedRow], name: str) -> InputError:
    width = len(spec.header)
    common = Counter(row.cell_count for row in misaligned).most_common(1)[0][0]
    checks = ["쉼표나 줄바꿈이 든 칸을 큰따옴표로 묶었는지"]
    if spec.header_row_count:
        checks.insert(0, "제목 줄 위에 다른 글이 없는지")
        checks.insert(0, "제목 줄에 빠진 이름이 없는지")
    checks.append(
        "줄 끝에 쉼표가 하나씩 더 있지 않은지" if common > width else "빈 칸 자리에도 쉼표가 있는지"
    )
    return InputError(
        f"{_basis(spec)}은 {width}칸인데 자료는 대부분 {common}칸이라 값이 어느 열의 것인지 알 수 "
        f"없다({name}). {', '.join(checks)} 메모장 같은 글 편집기에서 확인해야 한다. "
        f"{RESAVE_CAUTION} 된다."
    )


def _add_lines(spans: list[LineSpan], added: LineSpan) -> None:
    """줄을 차례로 더한다. 앞 구간과 잇닿으면 그 구간을 늘린다."""
    if spans and spans[-1].last + 1 == added.first:
        added = LineSpan(spans.pop().first, added.last)
    spans.append(added)


def write_aligned_rows(spec: SourceSpec, target: Path, *, name: str) -> CheckedRows:
    """칸 수가 맞는 행만 `target`에 제목 없는 표준 CSV로 적고, 나머지의 줄 번호를 돌려준다.

    어디까지가 한 행인지 알 수 없는 파일과 절반이 넘는 행의 칸 수가 다른 파일은 InputError로
    멈춘다. 남은 행이 맞는 자리에 있다고 볼 근거가 없기 때문이다.
    """
    width = len(spec.header)
    reading, counts = _best_reading(spec)
    rows_before = _rows_before_data(spec)
    trimmed = _trimmed_blocks(counts, width=width, rows_before=rows_before)
    kept = 0
    misaligned: list[MisalignedRow] = []
    skipped: set[int] = set()
    padded: list[LineSpan] = []
    row_numbers = itertools.count(1)
    with (
        closing(_records(spec, reading)) as records,
        target.open("w", encoding="utf-8", newline="") as out,
    ):
        writer = csv.writer(out)
        for sheet_row, record in enumerate(records, start=rows_before):
            cells = record.cells
            if not cells:
                continue
            row_number = next(row_numbers)
            if _swallows_rows(record, reading, delimiter=spec.delimiter, width=width):
                raise InputError(
                    f"파일의 {record.first_line}번째 줄에서 연 따옴표가 제자리에서 닫히지 않아 "
                    f"뒤의 줄까지 한 칸으로 읽힌다({name}). 메모장 같은 글 편집기에서 그 줄의 "
                    f"따옴표를 고쳐야 한다. {RESAVE_CAUTION} 된다."
                )
            if len(cells) != width and sheet_row // EXCEL_BLOCK_ROWS in trimmed:
                cells = [*cells, *[""] * (width - len(cells))]
                _add_lines(padded, record.span)
            if len(cells) == width:
                writer.writerow(cells)
                kept += 1
                continue
            skipped.add(row_number)
            if any(cell.strip() for cell in cells):
                misaligned.append(
                    MisalignedRow(
                        row_number=row_number,
                        first_line=record.span.first,
                        last_line=record.span.last,
                        cell_count=len(cells),
                    )
                )
    if len(misaligned) > kept:
        raise _mismatch_error(spec, misaligned, name)
    if kept == 0:
        raise InputError(f"빈칸만 든 줄뿐이라 저장할 행이 없다({name}).")
    return CheckedRows(
        kept=kept,
        misaligned=tuple(misaligned),
        skipped=frozenset(skipped),
        padded=tuple(padded),
    )


def aligned_row_numbers(skipped: Collection[int]) -> Iterator[int]:
    """저장하는 행의 데이터 행 번호. 저장하지 않는 행의 번호는 건너뛴다."""
    return (number for number in itertools.count(1) if number not in skipped)


def misaligned_reason(row: MisalignedRow, spec: SourceSpec) -> str:
    """따로 둔 행 하나의 까닭. 줄 번호와 칸 수만 적고 행의 글자는 적지 않는다."""
    width = len(spec.header)
    reason = f"파일의 {row.place}번째 줄은 칸이 {row.cell_count}개({_basis(spec)}은 {width}개)"
    if row.cell_count < width and row.row_number > 1:
        reason += f", {row.first_line - 1}번째 줄에서 끊긴 글일 수 있음"
    return reason


def listed_lines(spans: Sequence[LineSpan]) -> str:
    """`파일의 6, 9~11번째 줄`처럼 적은 말. 많으면 앞의 몇 곳만 적는다."""
    places = ", ".join(span.place for span in spans[:LISTED_PLACES])
    more = " 등" if len(spans) > LISTED_PLACES else ""
    return f"파일의 {places}번째 줄{more}"


def misaligned_summary(misaligned: Sequence[MisalignedRow], spec: SourceSpec) -> str:
    """`제목 줄과 칸 수가 맞지 않는 2행(파일의 6, 9번째 줄)`처럼 묶어 적은 말."""
    spans: list[LineSpan] = []
    for row in misaligned:
        _add_lines(spans, LineSpan(row.first_line, row.last_line))
    return f"{_basis(spec)}과 칸 수가 맞지 않는 {len(misaligned):,}행({listed_lines(spans)})"


__all__ = [
    "RESAVE_CAUTION",
    "CheckedRows",
    "LineSpan",
    "MisalignedRow",
    "aligned_row_numbers",
    "listed_lines",
    "misaligned_reason",
    "misaligned_summary",
    "write_aligned_rows",
]
