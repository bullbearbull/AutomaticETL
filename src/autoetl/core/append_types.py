"""이어서 저장할 때 파일의 값을 앞서 만든 열의 형식에 맞춘다.

열의 형식은 파일마다 값의 모양을 보고 정한다. 그래서 앞 파일에서 정수였던 열이 이번 파일에서는
글자나 소수로 정해질 수 있다. 그대로 저장하면 DB가 파일을 통째로 거절하거나 값을 말없이 바꾼다.
여기서는 이미 있는 열의 형식으로 값을 바꾸고, 바꿀 수 없는 값은 까닭과 함께 가려낸다.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Context, Decimal
from typing import Any

from autoetl.contracts import (
    ColumnMapping,
    MaskingPolicy,
    PhysicalType,
    TableLoadStrategy,
    TargetColumn,
    TargetTable,
)
from autoetl.core.errors import InputError
from autoetl.core.load_planner import (
    canonical_key_value,
    parse_temporal_date,
    parse_temporal_time,
    parse_temporal_timestamp,
)
from autoetl.core.split_rules import is_split_rule
from autoetl.core.stored_tables import ColumnType, StoredTable, parse_column_type

# 저장할 수 있는지, 넣을 값, 거절한 까닭이나 알릴 말.
_Cell = tuple[bool, Any, str]

_NUMBERS = frozenset({PhysicalType.INTEGER, PhysicalType.DECIMAL, PhysicalType.FLOAT})
_MOMENTS = frozenset(
    {PhysicalType.DATE, PhysicalType.TIME, PhysicalType.TIMESTAMP, PhysicalType.TIMESTAMPTZ}
)
# 쉼표나 통화 표시로는 읽을 수 없는 숫자: 예/아니오와 지수로 적은 수.
_SPECIAL_NUMBERS = (PhysicalType.BOOLEAN, PhysicalType.FLOAT)
_ANSWERS = {"true": True, "1": True, "false": False, "0": False}
_ONE_OR_ZERO = {"true": "1", "false": "0"}
_TRANSFORMS = {
    PhysicalType.STRING: "identity",
    PhysicalType.INTEGER: "strip_currency_and_comma",
    PhysicalType.DECIMAL: "strip_currency_and_comma",
    PhysicalType.FLOAT: "strip_currency_and_comma",
    PhysicalType.BOOLEAN: "normalize_boolean",
    PhysicalType.DATE: "parse_korean_date",
    PhysicalType.TIME: "parse_iso_temporal",
    PhysicalType.TIMESTAMP: "parse_iso_temporal",
    PhysicalType.TIMESTAMPTZ: "parse_iso_temporal",
}
_FORMS = {
    PhysicalType.STRING: "글자",
    PhysicalType.INTEGER: "정수",
    PhysicalType.DECIMAL: "숫자",
    PhysicalType.FLOAT: "숫자",
    PhysicalType.BOOLEAN: "예/아니오",
    PhysicalType.DATE: "날짜",
    PhysicalType.TIME: "시각",
    PhysicalType.TIMESTAMP: "날짜와 시각",
    PhysicalType.TIMESTAMPTZ: "날짜와 시각",
}

_LEADING_ZERO_RE = re.compile(r"[+-]?0\d")
# 마이크로초보다 잘게 적은 소수 초.
_FRACTION_RE = re.compile(r"\.(\d{7,})(?!\d)")
# 전각 기호와 통화 표시를 반각으로 접는 표.
_FULL_WIDTH = {chr(code): chr(code - 0xFEE0) for code in range(0xFF01, 0xFF5F)}
_FULL_WIDTH["￦"] = "₩"
# SQLite가 숫자 열에 넣으면서 다른 모양으로 바꾸는 글자: 0으로 시작하는 수, 지수로 적은 수,
# 64비트를 넘는 정수.
_RESHAPED_RES = (
    re.compile(r"[+-]?0\d+(?:\.\d*)?"),
    re.compile(r"[+-]?\d+(?:\.\d*)?e[+-]?\d+", re.IGNORECASE),
    re.compile(r"[+-]?\d{19,}"),
)

_KEPT = "에 맞지 않는 값 {count:,}개를 파일에 적힌 그대로 저장했습니다."
_LEFT_BLANK = "에 맞지 않는 값 {count:,}개를 비워 두었습니다."
_TIME_CUT = "에는 값 {count:,}개를 시각을 빼고 저장했습니다."
_ROUNDED = "에는 값 {count:,}개를 반올림해 저장했습니다."
REFUSED = (
    "에 맞지 않는 값이 든 {count:,}행은 저장하지 않았습니다. 이 파일의 값을 모두 저장하려면 새 "
    "DB에 이 파일부터 저장해 보세요."
)


@dataclass(frozen=True)
class Fit:
    """파일의 값을 이미 있는 열의 형식으로 바꾼다."""

    stored: ColumnType
    # 파일만 보고 정한 형식.
    source: PhysicalType
    # 다른 열의 글에서 떼어 낸 조각인지. 원래 값이 따로 남으므로 맞지 않으면 비워 둔다.
    piece: bool = False

    @property
    def form(self) -> str:
        """사용자에게 보일 형식 이름과 한도."""
        name, size = _FORMS[self.stored.kind], self.stored.size
        if self.stored.kind is PhysicalType.STRING and size:
            return f"{name}, {size[0]:,}자까지"
        if self.stored.kind is PhysicalType.DECIMAL and size:
            fraction = f"와 소수 {size[1]}자리" if size[1] else ""
            return f"{name}, 정수 {size[0] - size[1]}자리{fraction}까지"
        if self.stored.kind is PhysicalType.INTEGER and size[0] < 63:
            return f"{name}, {(1 << size[0]) - 1:,}까지"
        return name

    def value(self, text: str) -> _Cell:
        """파일의 글자를 이미 있는 열에 넣을 값으로 바꾼다."""
        found = self._converted(text)
        if found is not None:
            return found
        reshaped = self.stored.kind in {*_NUMBERS, PhysicalType.BOOLEAN} and any(
            shape.fullmatch(_fold(text.strip())) for shape in _RESHAPED_RES
        )
        if self.stored.flexible and not reshaped:
            return True, text, _KEPT
        if self.piece:
            return True, None, _LEFT_BLANK
        return False, None, f"이미 있는 열의 형식({self.form})에 맞지 않는 값"

    def _converted(self, text: str) -> _Cell | None:
        kind = self.stored.kind
        if kind is PhysicalType.STRING:
            # 숫자나 날짜로 읽은 값의 앞뒤 공백은 값이 아니다.
            kept = text if self.source is PhysicalType.STRING else text.strip()
            return None if any(len(kept) > limit for limit in self.stored.size) else _fits(kept)
        # 글자가 아닌 열에서는 전각으로 적은 값도 반각과 같은 값으로 읽는다.
        text = _fold(text)
        if kind is PhysicalType.BOOLEAN:
            word = canonical_key_value(text, kind.value, False) or text.strip()
            answer = _ANSWERS.get(word)
            if answer is None:
                return None
            return _fits(int(answer) if self.stored.flexible else answer)
        return self._moment(text) if kind in _MOMENTS else self._number(text)

    def _number(self, text: str) -> _Cell | None:
        number = self._read_number(text)
        if number is None:
            return None
        stored = self.stored
        if stored.kind is PhysicalType.INTEGER and number == number.to_integral_value():
            limit = 1 << stored.size[0]
            return _fits(int(number)) if -limit <= number < limit else None
        if stored.flexible or stored.kind is PhysicalType.FLOAT:
            return _fits(float(number)) if math.isfinite(float(number)) else None
        return None if stored.kind is PhysicalType.INTEGER else self._decimal(number)

    def _read_number(self, text: str) -> Decimal | None:
        # `007` 같은 코드는 숫자로 바꾸면 다른 값이 된다.
        code = self.source is PhysicalType.STRING and _LEADING_ZERO_RE.match(text.strip())
        if code and not self.piece:
            return None
        plain = canonical_key_value(text, PhysicalType.DECIMAL.value, False)
        for kind in _SPECIAL_NUMBERS:
            if plain is None and kind in {self.source, self.stored.kind}:
                plain = canonical_key_value(text, kind.value, False)
        return None if plain is None else Decimal(_ONE_OR_ZERO.get(plain, plain))

    def _decimal(self, number: Decimal) -> _Cell | None:
        if not self.stored.size:
            return _fits(number)
        precision, scale = self.stored.size
        # 소수부를 반올림한 뒤에 정수부가 자릿수를 넘는지 본다.
        if number.copy_abs() >= Decimal((0, (9,) * precision + (5,), -scale - 1)):
            return None
        rounded = number.quantize(
            Decimal((0, (1,), -scale)), context=Context(prec=precision, rounding=ROUND_HALF_UP)
        )
        if rounded.is_zero():
            rounded = rounded.copy_abs()
        return True, rounded, "" if rounded == number else _ROUNDED

    def _moment(self, text: str) -> _Cell | None:
        kind, note = self.stored.kind, ""
        found: date | time | None
        # Python 3.10은 소수 초가 여섯 자리를 넘으면 읽지 못해, 잘라서 읽고 원문으로 반올림한다.
        clipped = _FRACTION_RE.sub(lambda match: match[0][:7], text)
        if kind is PhysicalType.TIME:
            found = parse_temporal_time(clipped) if ":" in clipped else None
        else:
            found, note = self._read_date(clipped)
        # 시간대를 담지 않는 열에 시간대가 붙은 값을 넣으면 DB가 다른 시각으로 바꿀 수 있다.
        zoned = getattr(found, "tzinfo", None) is not None
        if found is None or (zoned and kind is not PhysicalType.TIMESTAMPTZ):
            return None
        found, note = _rounded_moment(text, found, note)
        if found is None:
            return None
        return True, found.isoformat() if self.stored.flexible else found, note

    def _read_date(self, text: str) -> tuple[date | None, str]:
        day = self._read_day(text)
        # 숫자만 이어 적은 값은 날짜 말고 시각까지 읽을 수 있는 모양이 아니다.
        moment = None if text.strip().isdecimal() else parse_temporal_timestamp(text)
        if self.stored.kind is not PhysicalType.DATE:
            return moment or (datetime.combine(day, time()) if day is not None else None), ""
        if day is None and moment is not None and not self.stored.flexible:
            return moment.date(), "" if moment.time() == time() else _TIME_CUT
        return day, ""

    def _read_day(self, text: str) -> date | None:
        day = parse_temporal_date(text, korean=True)
        if day is None and self.source is PhysicalType.DATE:
            # 엑셀의 날짜 일련번호는 파일에서 날짜로 읽은 열에서만 날짜로 본다.
            day = parse_temporal_date(text, korean=False)
        return day


def _fits(value: Any) -> _Cell:
    return True, value, ""


def _fold(text: str) -> str:
    """전각 글자와 다른 숫자를 반각으로 접는다."""
    folded = []
    for char in text:
        digit = unicodedata.decimal(char, None)
        folded.append(str(digit) if digit is not None else _FULL_WIDTH.get(char, char))
    return "".join(folded)


def _rounded_moment(text: str, found: date | time, note: str) -> tuple[date | time | None, str]:
    """마이크로초보다 잘게 적은 소수 초를 반올림하고 그 사실을 알린다."""
    fraction = _FRACTION_RE.search(text)
    if fraction is None or not isinstance(found, (datetime, time)):
        return found, note
    tail = fraction.group(1)[6:]
    if not tail.strip("0"):
        return found, note
    if tail[0] < "5":
        return found, _ROUNDED
    if isinstance(found, datetime):
        # 마지막 날의 마지막 시각은 더 올릴 수 없다.
        last = found.replace(tzinfo=None) == datetime.max
        return (None if last else found + timedelta(microseconds=1)), _ROUNDED
    moment = datetime.combine(date.min, found) + timedelta(microseconds=1)
    # 자정을 넘겨 반올림되는 시각은 시각 열에 담을 수 없다.
    return (moment.time() if moment.date() == date.min else None), _ROUNDED


@dataclass(frozen=True)
class FittedTable:
    """이미 있는 열의 형식을 따르도록 고친 저장 계획."""

    table: TargetTable
    plan: TableLoadStrategy
    # 값을 따로 맞춰야 하는 열.
    fits: Mapping[str, Fit]


def follow_stored_types(
    stored: Mapping[str, StoredTable],
    table: TargetTable,
    plan: TableLoadStrategy,
    policies: Mapping[str, MaskingPolicy],
) -> FittedTable:
    """이미 있는 열에는 그 열의 형식으로 저장하도록 표 하나의 계획을 고친다."""
    mappings = {mapping.target_column: mapping for mapping in plan.column_mappings}
    columns: list[TargetColumn] = []
    fits: dict[str, Fit] = {}
    for column in table.columns:
        mapping = mappings[column.name]
        piece = is_split_rule(mapping.transform)
        before = _type_to_follow(stored, table, column)
        if before is not None and policies[column.name] is not MaskingPolicy.NONE:
            _reject_masked(table.name, column.name, before)
        elif before is not None and (
            (piece and table.name in stored) or _needs_fit(column, mapping, before)
        ):
            fits[column.name] = Fit(before, column.physical_type, piece)
            transform = mapping.transform if piece else _TRANSFORMS[before.kind]
            mappings[column.name] = mapping.model_copy(
                update={"type_cast": before.label, "transform": transform}
            )
            column = column.model_copy(update={"physical_type": before.kind})
        columns.append(column)
    return FittedTable(
        table=table.model_copy(update={"columns": columns}),
        plan=plan.model_copy(
            update={"column_mappings": [mappings[m.target_column] for m in plan.column_mappings]}
        ),
        fits=fits,
    )


def fit_notices(
    table: str, fits: Mapping[str, Fit], counts: Mapping[tuple[str, str], int]
) -> list[str]:
    """맞추면서 바뀌거나 격리한 값을 `{(열, 알릴 말): 수}`로 받아 사용자에게 알릴 문장을 만든다."""
    return [
        f"`{table}` 표의 `{column}` 열({fits[column].form}){note.format(count=count)}"
        for (column, note), count in counts.items()
    ]


def _type_to_follow(
    stored: Mapping[str, StoredTable], table: TargetTable, column: TargetColumn
) -> ColumnType | None:
    """열이 따라야 할 형식을 찾는다. 새 표에서는 이미 있는 표를 가리키는 열만 그 열을 따른다."""
    if column.is_identity:
        return None
    owner, name = table.name, column.name
    if owner not in stored and column.foreign_key is not None:
        owner, _, target = column.foreign_key.partition("(")
        name = target.rstrip(")")
    return stored[owner].column_types.get(name) if owner in stored else None


def _reject_masked(table: str, column: str, stored: ColumnType) -> None:
    """가린 값은 글자라서 다른 형식의 열에는 넣을 수 없으므로 저장하기 전에 멈춘다."""
    if stored.flexible or stored.kind is PhysicalType.STRING:
        return
    raise InputError(
        f"`{table}` 표에 이어서 저장할 수 없습니다. `{column}` 열은 앞서 {_FORMS[stored.kind]} "
        "형식으로 저장해서 가린 값을 넣을 수 없습니다. 앞서 저장할 때와 같은 보호 설정을 고르거나 "
        "새 DB에 저장해 주세요."
    )


def _needs_fit(column: TargetColumn, mapping: ColumnMapping, stored: ColumnType) -> bool:
    """파일만 보고 정한 형식대로 저장하면 값이 맞지 않거나 달라질 수 있는지 본다."""
    source = column.physical_type
    if stored.flexible:
        # SQLite는 정수 열에 소수를, 날짜 열에 시각까지 든 값을 모양 그대로 담는다.
        alike = any({source, stored.kind} <= group for group in (_NUMBERS, _MOMENTS))
        return source is not stored.kind and not alike
    planned = parse_column_type(mapping.type_cast)
    return source is not stored.kind or (
        bool(stored.size) and (planned is None or planned.size != stored.size)
    )
