"""에이전트에게 넘기는 글에서 전화번호, 주민등록번호, 이메일을 가린다.

번호의 모양만 보므로 이름이나 주소는 남는다. 모양이 같은 다른 번호가 가려지는 일은 있어도,
가려야 할 번호가 남는 일은 줄이는 쪽으로 정했다.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date

from autoetl.contracts import MaskingPolicy, SensitiveType
from autoetl.core.db_loader import mask_value

# 전각 글자와 여러 줄표, 빈칸을 한 가지로 본다. 글자 수가 그대로라 찾은 자리도 그대로다.
_ALIKE = {code: code - 0xFEE0 for code in range(0xFF01, 0xFF5F)}
_DASHES = "\u00ad\u2010\u2011\u2012\u2013\u2014\u2015\u2212\u2796"
_SPACES = "\u00a0\u2007\u2009\u202f\u3000"
_ALIKE.update(dict.fromkeys(map(ord, _DASHES), ord("-")))
_ALIKE.update(dict.fromkeys(map(ord, _SPACES), ord(" ")))

_WORTH_LOOKING = re.compile(r"@|\d{3}")
_GAP = r"[\s.)(·-]{0,3}"
_AREA = r"(?:1[016789]|2|[3-6][1-5]|70|50\d|80)"
_EMAIL = re.compile(r"[\w.%+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63}){1,5}")
_RESIDENT = re.compile(r"(?<!\d)(\d{6})(\s?-\s?|\s?)([1-8])(\d{6})(?!\d)")
_PHONE = re.compile(
    rf"((?:\+82|(?<!\d)(?:0082|82(?=[\s.-]))){_GAP}0?|(?<!\d)0)"
    rf"({_AREA})({_GAP})(\d{{3,4}})({_GAP})(\d{{4}})(?!\d)"
)
_FOREIGN_PHONE = re.compile(r"\+\d{1,3}(?:[\s.-]?\(?\d{1,4}\)?){2,5}(?!\d)")

_KEPT_DIGITS = 4
_LEAST_PHONE_DIGITS = 9
_RESIDENT_WEIGHTS = (2, 3, 4, 5, 6, 7, 8, 9, 2, 3, 4, 5)
# 이 날부터 태어난 사람의 번호는 끝자리로 맞는지 볼 수 없다.
_LAST_CHECKED_BIRTH = date(2020, 10, 1)


def _hide_email(found: re.Match[str]) -> str:
    return mask_value(found.group(), SensitiveType.EMAIL, MaskingPolicy.MASK)


def _birth(digits: str) -> date | None:
    """주민등록번호라면 태어난 날. 그런 날이 없거나 아직 오지 않았으면 ``None``."""
    century = 1900 if digits[6] in "1256" else 2000
    try:
        birth = date(century + int(digits[:2]), int(digits[2:4]), int(digits[4:6]))
    except ValueError:
        return None
    return birth if birth <= date.today() else None


def _is_valid_resident(digits: str) -> bool:
    numbers = [int(digit) for digit in digits]
    total = sum(n * weight for n, weight in zip(numbers, _RESIDENT_WEIGHTS, strict=False))
    return (11 - total % 11) % 10 == numbers[-1]


def _is_business_number(digits: str) -> bool:
    """법인등록번호나 상품의 바코드(EAN-13)인가. 둘은 끝자리를 정하는 방법이 같다."""
    numbers = [int(digit) for digit in digits]
    weights = (1, 3) if digits.startswith("880") else (1, 2)
    total = sum(n * weights[place % 2] for place, n in enumerate(numbers[:-1]))
    return (10 - total % 10) % 10 == numbers[-1]


def _hide_resident(found: re.Match[str]) -> str:
    front, gap, kind, back = found.groups()
    digits = f"{front}{kind}{back}"
    birth = _birth(digits)
    if birth is None and "-" not in gap:
        return found.group()
    may_skip_check = birth is not None and birth >= _LAST_CHECKED_BIRTH
    if not may_skip_check and not _is_valid_resident(digits) and _is_business_number(digits):
        return found.group()
    return f"{front}{gap}{kind}{'*' * len(back)}"


def _hide_phone(found: re.Match[str]) -> str:
    head, area, gap, middle, second_gap, last = found.groups()
    before = found.string[max(0, found.start() - 2) : found.start()]
    if not gap and not second_gap and re.fullmatch(r"\d\.", before):
        # `0.0212345678` 같은 소수.
        return found.group()
    return f"{head}{area}{gap}{'*' * len(middle)}{second_gap}{last}"


def _hide_foreign_phone(found: re.Match[str]) -> str:
    text = found.group()
    digits = sum(char.isdigit() for char in text)
    if digits < _LEAST_PHONE_DIGITS:
        return text
    hidden: list[str] = []
    for char in text:
        if char.isdigit():
            hidden.append("*" if digits > _KEPT_DIGITS else char)
            digits -= 1
        else:
            hidden.append(char)
    return "".join(hidden)


_RULES: tuple[tuple[re.Pattern[str], Callable[[re.Match[str]], str]], ...] = (
    (_RESIDENT, _hide_resident),
    (_EMAIL, _hide_email),
    (_PHONE, _hide_phone),
    (_FOREIGN_PHONE, _hide_foreign_phone),
)


def hide_personal(text: str) -> str:
    """글 속의 전화번호, 주민등록번호, 이메일을 가린다. 그 밖의 글자는 그대로 둔다."""
    plain = text.translate(_ALIKE)
    if _WORTH_LOOKING.search(plain) is None:
        return text
    for pattern, hide in _RULES:
        # 찾는 글과 보여 줄 글을 같은 자리에서 함께 바꾼다.
        seen: list[str] = []
        shown: list[str] = []
        end = 0
        for found in pattern.finditer(plain):
            hidden = hide(found)
            if hidden == found.group():
                continue
            seen += (plain[end : found.start()], hidden)
            shown += (text[end : found.start()], hidden)
            end = found.end()
        plain = "".join((*seen, plain[end:]))
        text = "".join((*shown, text[end:]))
    return text


__all__ = ["hide_personal"]
