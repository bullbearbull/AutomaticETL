"""글에서 조각을 떼어 내는 규칙을 적고, 앞서 적어 둔 규칙을 다시 읽는다.

`ORD-2026-SEL-001` 같은 글에서는 일부(`SEL`)를 떼어 따로 저장한다. 어느 자리를 뗄지는 파일마다
값의 모양을 보고 정하므로, 앞서 만든 표에 이어서 저장할 때는 앞서 적어 둔 규칙을 읽어서 쓴다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace

_HEAD = "NULLIF(regexp_extract("
_OPEN = f"{_HEAD}col, '"
_CLOSE = "), '')"

# 규칙에 쓰는 글자 묶음과 거기에 드는 글자의 종류. 앞의 넷은 한 종류의 글자만 담는다.
_DIGITS, _UPPER, _LOWER, _HANGUL = "[0-9]", "[A-Z]", "[a-z]", "[가-힣ㄱ-ㅎㅏ-ㅣ]"
_SINGLE = (_DIGITS, _UPPER, _LOWER, _HANGUL)
_ANY = "[^-_/:.| ]"
_KINDS = {
    **{letters: frozenset({letters}) for letters in _SINGLE},
    "[A-Za-z]": frozenset({_UPPER, _LOWER}),
    "[A-Za-z0-9]": frozenset({_DIGITS, _UPPER, _LOWER}),
    _ANY: frozenset({*_SINGLE, _ANY}),
}
_DELIMITERS = "-_/:.| "

_SLOT_RE = re.compile(r"(\()?(\[[^]]+\])(\+|\{[1-9]\d{0,2}(?:,\d{1,3})?\})(\))?", re.ASCII)
_RUNS = {letters: re.compile(f"{letters}+") for letters in _SINGLE}
_MARK_RE = re.compile(r"\\[^0-9A-Za-z]|[^\\()\[\]{}?*+|^$.]", re.DOTALL)
_GROUP_RE = re.compile(r"\d{1,2}", re.ASCII)


def is_split_rule(transform: str) -> bool:
    """저장 계획이나 열 사전에 적힌 변환이 조각을 떼는 규칙인지 본다."""
    return transform.startswith(_HEAD)


def read_rule(transform: str) -> SplitRule | None:
    """`SplitRule.text`가 적은 글을 다시 읽는다. 다른 변환이면 None이다."""
    if not transform.startswith(_OPEN) or not transform.endswith(_CLOSE):
        return None
    regex, _, group = transform[len(_OPEN) : -len(_CLOSE)].rpartition("', ")
    if not _GROUP_RE.fullmatch(group):
        return None
    return SplitRule(regex.replace("''", "'"), int(group))


@dataclass(frozen=True)
class SplitRule:
    """글 전체의 모양을 적은 정규식과, 그 가운데 떼어 낼 자리의 번호."""

    regex: str
    group: int

    @property
    def text(self) -> str:
        """저장 계획과 열 사전에 적는 글."""
        regex = self.regex.replace("'", "''")
        return f"{_OPEN}{regex}', {self.group}{_CLOSE}"

    @property
    def place(self) -> tuple[str, int, int] | None:
        """떼는 자리: 글에 든 구분자들, 구분자로 나눈 몇 번째 칸인지, 그 칸의 몇 번째 자리인지.

        글자 수가 달라도 자리는 같다. 읽을 수 없는 규칙이면 None이다.
        """
        parts = _read_parts(self.regex)
        index = self._index(parts)
        if index is None:
            return None
        marks = [position for position, part in enumerate(parts) if not part.kinds]
        before = [position for position in marks if position < index]
        start = before[-1] + 1 if before else 0
        return "".join(parts[position].letters for position in marks), len(before), index - start

    def widened(self, *, keep_length: bool) -> SplitRule | None:
        """같은 자리를 떼되, 글자 수가 다른 값과 늘 같던 글자가 바뀐 값도 받는 규칙을 만든다.

        이 규칙으로 떼던 글에서는 넓힌 뒤에도 똑같은 조각을 뗀다. 그래서 옆자리와 글자 종류가 겹쳐
        글자 수로만 나눌 수 있는 자리는 그대로 둔다. ``keep_length``이면 떼는 자리도 글자 수를
        그대로 둔다. 읽을 수 없는 규칙이면 None이다.
        """
        parts = _read_parts(self.regex)
        index = self._index(parts)
        if index is None:
            return None
        texts: list[str] = []
        for position, part in enumerate(parts):
            beside = parts[position + 1].kinds if position + 1 < len(parts) else frozenset()
            shared = not part.kinds.isdisjoint(beside)
            if shared and part.varies:
                # 어디서 끊을지가 글 전체의 길이에 달려 있어, 넓히면 다른 곳에서 끊길 수 있다.
                return self
            stays = shared or not part.count or (keep_length and position == index)
            texts.append((part if stays else replace(part, count="+")).text)
        return SplitRule(f"^{''.join(texts)}$", self.group)

    def _index(self, parts: list[_Part]) -> int | None:
        captured = [position for position, part in enumerate(parts) if part.captured]
        return captured[self.group - 1] if 0 < self.group <= len(captured) else None


@dataclass(frozen=True)
class _Part:
    """규칙의 한 자리: 글자 묶음과 글자 수, 또는 그대로 있어야 하는 기호 하나."""

    letters: str
    # 글자 수를 적은 글(`{3}`, `{2,4}`, `+`). 기호이면 비어 있다.
    count: str = ""
    captured: bool = False

    @property
    def kinds(self) -> frozenset[str]:
        """이 자리에 올 수 있는 글자의 종류. 구분자이면 비어 있다."""
        if self.count:
            return _KINDS[self.letters]
        return frozenset() if self.letters[-1] in _DELIMITERS else frozenset({_ANY})

    @property
    def varies(self) -> bool:
        """값마다 글자 수가 다를 수 있는지."""
        return self.count == "+" or "," in self.count

    @property
    def text(self) -> str:
        text = f"{self.letters}{self.count}"
        return f"({text})" if self.captured else text


def _read_parts(regex: str) -> list[_Part]:
    """정규식을 자리마다 나눈다. 이 모듈이 아는 모양이 아니면 비어 있다."""
    parts: list[_Part] = []
    position, end = 1, len(regex) - 1
    while position < end:
        found = _next_part(regex, position, end)
        if found is None:
            return []
        part, position = found
        parts.append(part)
    return parts if regex.startswith("^") and regex.endswith("$") else []


def _next_part(regex: str, start: int, end: int) -> tuple[_Part, int] | None:
    slot = _SLOT_RE.match(regex, start, end)
    if slot:
        opened, letters, count, closed = slot.groups()
        known = letters in _KINDS and bool(opened) == bool(closed)
        return (_Part(letters, count, bool(opened)), slot.end()) if known else None
    for letters, same_letters in _RUNS.items():
        run = same_letters.match(regex, start, end)
        if run:
            return _Part(letters, f"{{{len(run[0])}}}"), run.end()
    mark = _MARK_RE.match(regex, start, end)
    return (_Part(mark[0]), mark.end()) if mark else None
