"""본문(HTML)에 사람이 읽게 적힌 글자를 XBRL 값으로 바꾸는 규칙.

본문에는 `1,234`나 `September 30, 2099`처럼 적혀 있고, 어떤 규칙으로 바꿀지는 `format`에
이름으로 적혀 있다. 규칙은 XBRL 규격의 목록과 SEC가 따로 정한 목록에 있다. 여기에는 미국
공시에 쓰는 숫자, 영어 날짜, 기간, 참과 거짓만 둔다. 모르는 규칙이나 규칙에 맞지 않는 글자는
짐작하지 않고 None으로 돌려준다.
"""

from __future__ import annotations

import re
from calendar import monthrange
from collections.abc import Callable
from datetime import date
from decimal import Decimal

from autoetl.xbrl.xml_stream import QName

#: 규칙 목록의 이름 공간. XBRL 규격의 목록은 이 뒤에 판의 날짜가 붙는다.
_STANDARD_FORMATS = "http://www.xbrl.org/inlineXBRL/transformation/"  # NOSONAR(S5332)
_SEC_FORMATS = "http://www.sec.gov/inlineXBRL/transformation/2015-08-31"  # NOSONAR(S5332)

#: 바꿀 글자의 최대 길이. 숫자나 날짜가 이보다 길 수는 없다.
_MAX_LENGTH = 1_000

_APOSTROPHES = "'`\u00b4\u2019\u2032"
#: 낱말을 잇는 여러 가지 붙임표.
_HYPHENS = "\u058a\u05be\u2010\u2011\u2012\u2013\u2014\u2015\ufe58\ufe63\uff0d-"

_WORD = re.compile(r"\d+|[A-Za-z]+", re.ASCII)
_ONLY_WORDS = re.compile(rf"[0-9A-Za-z\s,{_HYPHENS}]*")
_SIGNED_NUMBER = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)", re.ASCII)

_MONTHS = (
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
)
_QUARTERS = {"first": 1, "second": 2, "third": 3, "fourth": 4, "last": 4}

_SMALL = [
    *("zero", "one", "two", "three", "four"),
    *("five", "six", "seven", "eight", "nine"),
    *("ten", "eleven", "twelve", "thirteen", "fourteen"),
    *("fifteen", "sixteen", "seventeen", "eighteen", "nineteen"),
]
_TENS = ["twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
_SCALES = ["thousand", "million", "billion", "trillion", "quadrillion", "quintillion"]
_NOTHING = frozenset({"no", "none", "nil", "zero"})
_DURATION_UNITS = {"year": "Y", "month": "M", "day": "D"}

#: 하루보다 긴 나머지를 날로 바꿀 때 쓰는 한 달의 길이. SEC가 쓰는 값이다.
_DAYS_IN_MONTH = Decimal("30.4375")


def read_value(rule: QName, text: str) -> str | None:
    """`rule`에 따라 글자를 값으로 바꾼다. 읽을 수 없으면 None."""
    convert: Callable[[str], str | None] | None = None
    if rule.namespace == _SEC_FORMATS:
        convert = _SEC_RULES.get(rule.local)
    elif rule.namespace.startswith(_STANDARD_FORMATS):
        # 옛 판의 이름에는 붙임표가 없고 날짜의 `monthname`을 `month`로 적는다.
        convert = _STANDARD_RULES.get(rule.local.replace("-", "").replace("monthname", "month"))
    if convert is None or len(text) > _MAX_LENGTH:
        return None
    return convert(text)


def _always(value: str) -> Callable[[str], str]:
    return lambda _text: value


# 숫자 -------------------------------------------------------------------------


def _number(point: str, separators: str) -> Callable[[str], str | None]:
    """`point`가 소수점이고 `separators`로 자리를 나눈 숫자."""
    shape = re.compile(rf"([0-9{re.escape(separators)}]*)(?:{re.escape(point)}([0-9]+))?")

    def convert(text: str) -> str | None:
        match = shape.fullmatch("".join(text.split()))
        if match is None:
            return None
        whole = "".join(character for character in match.group(1) if character.isdigit())
        if not whole and match.group(2) is None:
            return None
        return f"{whole or '0'}.{match.group(2)}" if match.group(2) else whole

    return convert


def _number_words(text: str) -> str | None:
    """`seventy thousand and one`."""
    if _ONLY_WORDS.fullmatch(text) is None:
        return None
    number = _count(_WORD.findall(text.lower()))
    return None if number is None else str(number)


def _count(words: list[str]) -> int | None:
    """영어로 적은 수. `no`와 `none`은 0이다."""
    if len(words) == 1 and words[0] in _NOTHING:
        return 0
    total = group = 0
    last_scale = len(_SCALES)
    for word in words:
        if word == "and":
            continue
        if word in _SCALES:
            scale = _SCALES.index(word)
            if not group or scale >= last_scale:
                return None
            total += group * 1000 ** (scale + 1)
            group, last_scale = 0, scale
            continue
        grown = _grow(group, word)
        if grown is None:
            return None
        group = grown
    return total + group or None


def _grow(group: int, word: str) -> int | None:
    """천보다 작은 묶음에 낱말 하나를 더한다. 말이 되지 않는 차례면 None."""
    rest = group % 100
    if word == "hundred":
        return group * 100 if 0 < group < 20 else None
    if word in _TENS:
        return None if rest else group + 20 + 10 * _TENS.index(word)
    if word not in _SMALL[1:]:
        return None
    value = _SMALL.index(word)
    follows_tens = rest >= 20 and rest % 10 == 0 and value < 10
    return group + value if not rest or follows_tens else None


# 날짜 -------------------------------------------------------------------------


def _date(order: str) -> Callable[[str], str | None]:
    """`order`의 차례로 적은 날짜. Y는 해, M은 달의 번호, N은 달의 영어 이름, D는 날이다."""

    def convert(text: str) -> str | None:
        words = [word for word in _WORD.findall(text) if word.isdigit() or _month(word)]
        if len(words) != len(order):
            return None
        parts: dict[str, int] = {}
        for kind, word in zip(order, words, strict=True):
            number = _date_part(kind, word)
            if number is None:
                return None
            parts["M" if kind == "N" else kind] = number
        return _iso_date(parts.get("Y"), parts["M"], parts.get("D"))

    return convert


def _date_part(kind: str, word: str) -> int | None:
    if kind == "N":
        return _month(word)
    if not word.isdigit() or len(word) not in ((1, 2, 4) if kind == "Y" else (1, 2)):
        return None
    # 한두 자리로 적은 해는 2000년대다.
    return int(word) + 2000 if kind == "Y" and len(word) < 4 else int(word)


def _month(word: str) -> int | None:
    """`Sep`, `Sept`, `September` 같은 달의 영어 이름."""
    lowered = word.lower()
    if len(lowered) < 3:
        return None
    return next(
        (number for number, name in enumerate(_MONTHS, 1) if name.startswith(lowered)), None
    )


def _iso_date(year: int | None, month: int, day: int | None) -> str | None:
    """`2099-12-31`, `2099-12`, `--12-31`. 달력에 없는 날이면 None."""
    try:
        # 해가 없으면 2월 29일도 있을 수 있으므로 윤년으로 본다.
        known = date(2000 if year is None else year, month, 1 if day is None else day)
    except ValueError:
        return None
    if day is None:
        return known.isoformat()[:7]
    return f"-{known.isoformat()[4:]}" if year is None else known.isoformat()


def _quarter_end(text: str) -> str | None:
    """`3rd quarter, 1999`의 마지막 날."""
    words = _WORD.findall(text.lower())
    years = [int(word) for word in words if word.isdigit() and len(word) == 4]
    quarters = [int(word) for word in words if word in {"1", "2", "3", "4"}]
    quarters += [_QUARTERS[word] for word in words if word in _QUARTERS]
    numbers = [word for word in words if word.isdigit()]
    if len(years) != 1 or len(quarters) != 1 or len(numbers) > 2 or not years[0]:
        return None
    month = quarters[0] * 3
    return date(years[0], month, monthrange(years[0], month)[1]).isoformat()


# 기간 -------------------------------------------------------------------------


def _duration(unit: str) -> Callable[[str], str | None]:
    """숫자로 적은 기간. 나머지는 더 작은 단위로 바꾼다. `2.5`년은 `P2Y6M`이다."""

    def convert(text: str) -> str | None:
        text = text.strip()
        if _SIGNED_NUMBER.fullmatch(text) is None:
            return None
        number = Decimal(text)
        parts = _split_duration(unit, number.copy_abs())
        # 맨 앞 단위는 0이어도 적는다. 모두 0이면 부호를 붙이지 않는다.
        written = "".join(
            f"{'T' if name == 'H' else ''}{count}{name}"
            for index, (name, count) in enumerate(parts)
            if count or not index
        )
        sign = "-" if number < 0 and any(count for _, count in parts) else ""
        return f"{sign}P{written}"

    return convert


def _split_duration(unit: str, number: Decimal) -> list[tuple[str, int]]:
    whole = int(number)
    rest = number - whole
    if unit == "year":
        months = rest * 12
        return [("Y", whole), ("M", int(months)), ("D", int((months % 1) * _DAYS_IN_MONTH))]
    if unit == "month":
        return [("M", whole), ("D", int(rest * _DAYS_IN_MONTH))]
    if unit == "week":
        return [("D", int(number * 7))]
    if unit == "day":
        return [("D", whole), ("H", int(rest * 24))]
    return [("H", whole)]


def _duration_words(text: str) -> str | None:
    """`five years, two months`나 `18 months`."""
    if _ONLY_WORDS.fullmatch(text) is None:
        return None
    written = ""
    left = list(_DURATION_UNITS)
    words: list[str] = []
    for word in _WORD.findall(text.lower()):
        unit = word.removesuffix("s")
        if unit not in _DURATION_UNITS:
            words.append(word)
            continue
        # 큰 단위부터 한 번씩만 적을 수 있다.
        count = _duration_count(words)
        if count is None or unit not in left:
            return None
        written += f"{count}{_DURATION_UNITS[unit]}" if count else ""
        left = left[left.index(unit) + 1 :]
        words = []
    if words or len(left) == len(_DURATION_UNITS):
        return None
    return f"P{written or '0D'}"


def _duration_count(words: list[str]) -> int | None:
    if len(words) > 1 and words[0] == "and":
        words = words[1:]
    if len(words) == 1 and words[0].isdigit():
        return int(words[0]) if len(words[0]) <= 4 else None
    return _count(words)


# 참과 거짓 --------------------------------------------------------------------


def _ballot_box(yes: str, no: str) -> Callable[[str], str | None]:
    """표시한 칸(☑, ☒)인지 빈 칸(☐)인지."""
    boxes = {"\u2610": no, "\u2611": yes, "\u2612": yes}
    return lambda text: boxes.get(text.strip())


_STANDARD_RULES: dict[str, Callable[[str], str | None]] = {
    "fixedempty": _always(""),
    "nocontent": _always(""),
    "fixedfalse": _always("false"),
    "booleanfalse": _always("false"),
    "fixedtrue": _always("true"),
    "booleantrue": _always("true"),
    "fixedzero": _always("0"),
    "zerodash": _always("0"),
    "numdotdecimal": _number(".", ","),
    "numdotdecimalapos": _number(".", "," + _APOSTROPHES),
    "numcommadecimal": _number(",", "."),
    "numcommadecimalapos": _number(",", "." + _APOSTROPHES),
    "datemonthdayyearen": _date("NDY"),
    "datedaymonthyearen": _date("DNY"),
    "datemonthdayen": _date("ND"),
    "datedaymonthen": _date("DN"),
    "datemonthyearen": _date("NY"),
    "dateyearmonthen": _date("YN"),
    "datemonthdayyear": _date("MDY"),
    "datedaymonthyear": _date("DMY"),
    "dateyearmonthday": _date("YMD"),
    "datemonthday": _date("MD"),
    "datedaymonth": _date("DM"),
    "datemonthyear": _date("MY"),
    "dateyearmonth": _date("YM"),
}

_SEC_RULES: dict[str, Callable[[str], str | None]] = {
    "duryear": _duration("year"),
    "durmonth": _duration("month"),
    "durweek": _duration("week"),
    "durday": _duration("day"),
    "durhour": _duration("hour"),
    "durwordsen": _duration_words,
    "numwordsen": _number_words,
    "numinf": _always("INF"),
    "numneginf": _always("-INF"),
    "numnan": _always("NaN"),
    "datequarterend": _quarter_end,
    "boolballotbox": _ballot_box("true", "false"),
    "yesnoballotbox": _ballot_box("Yes", "No"),
}
