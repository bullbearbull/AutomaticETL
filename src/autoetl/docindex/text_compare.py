"""두 버전의 글에서 바뀐 말과 뜻을 바꾸는 부분을 찾는다."""

from __future__ import annotations

import difflib
import html
import re
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Literal

_TextKind = Literal["same", "deleted", "added"]
_ImportantKind = Literal["date", "amount", "number", "unit", "bound", "modality", "negation"]

_UNITS = (
    "억원|만원|원|달러|엔|유로|퍼센트|%|제곱미터|㎡|개월|시간|분|초|년|월|일|"
    "명|건|회|개|주|평|km|kg|GB|TB|MB|KB|ml|mL|L|t|m"
)
_DATE_PATTERN = (
    r"(?:[0-9\uff10-\uff19]{4}\s*[년./-]\s*[0-9\uff10-\uff19]{1,2}\s*[월./-]\s*[0-9\uff10-\uff19]{1,2}\s*일?"
    r"|[0-9\uff10-\uff19]{1,2}\s*[./-]\s*[0-9\uff10-\uff19]{1,2}\s*[./-]\s*[0-9\uff10-\uff19]{2,4})"
)
_PHRASE_PATTERN = r"하여야\s*한다|할\s*수\s*있다|지\s*아니\s*한다|아니\s*한다|아니하다|없다|제외"
_TOKEN_RE = re.compile(
    r"(?P<space>\s+)"
    rf"|(?P<date>{_DATE_PATTERN})"
    r"|(?P<article>제\s*[0-9\uff10-\uff19]+\s*조(?:\s*제\s*[0-9\uff10-\uff19]+\s*항)?(?:\s*제\s*[0-9\uff10-\uff19]+\s*호)?)"
    rf"|(?P<number>[+-]?[0-9\uff10-\uff19]+(?:,[0-9\uff10-\uff19]{{3}})*(?:\.[0-9\uff10-\uff19]+)?(?:\s*(?:{_UNITS}))?"
    r"(?:\s*(?:이상|이하|초과|미만))?)"
    rf"|(?P<phrase>{_PHRASE_PATTERN})"
    rf"|(?P<latin>[A-Za-z\uff21-\uff3a\uff41-\uff5a][A-Za-z0-9\uff21-\uff3a\uff41-\uff5a\uff10-\uff19_]*(?:[-./][A-Za-z0-9\uff21-\uff3a\uff41-\uff5a\uff10-\uff19_]+)*)"
    rf"|(?P<hangul>(?:(?!{_PHRASE_PATTERN})[가-힣])+)"
    r"|(?P<other>.)",
    re.DOTALL,
)
_PARTICLE_RE = re.compile(
    r"^(?P<stem>[가-힣]+?)(?P<particle>"
    r"에서는|으로부터|에게서|한테서|으로|에서|부터|까지|보다|처럼|은|는|이|가|을|를|"
    r"의|에|도|만|와|과|로|이나|라도|조차|마저|밖에)$"
)
_DATE_RE = re.compile(_DATE_PATTERN)
_AMOUNT_RE = re.compile(rf"[+-]?[0-9\uff10-\uff19][0-9\uff10-\uff19,.]*\s*(?:{_UNITS})")
_NUMBER_RE = re.compile(r"[+-]?[0-9\uff10-\uff19][0-9\uff10-\uff19,.]*")
# 낱말 속 글자(there의 t, 명확의 명)는 단위로 보지 않는다. 한글 수(삼천만원)는 자릿수 말까지 본다.
_UNIT_RE = re.compile(
    rf"(?<![A-Za-z가-힣])(?:[일이삼사오육칠팔구]?[십백천만억조])*(?:{_UNITS})(?![A-Za-z가-힣])"
)
_BOUND_RE = re.compile(r"이상|이하|초과|미만")
_MODALITY_RE = re.compile(r"하여야\s*한다|해야\s*한다|할\s*수\s*있다|하여야|해야|할\s*수")
_NEGATION_RE = re.compile(r"지\s*아니\s*한다|아니\s*한다|아니하다|않|없다|제외")
_HARD_SAME_RE = re.compile(r"[\r\n.!?。\uff01\uff1f;]")


@dataclass(frozen=True)
class TextPart:
    """same은 양쪽 위치를, deleted는 old 위치와 new 삽입 위치를 담는 작은 조각."""

    kind: _TextKind
    text: str
    old_start: int
    new_start: int


@dataclass(frozen=True)
class ImportantChange:
    """뜻을 바꿀 수 있는 한 덩어리의 종류와 양쪽 글, 주변 문장."""

    kind: _ImportantKind
    old_text: str
    new_text: str
    context: str


@dataclass(frozen=True)
class _Token:
    text: str
    key: str
    start: int
    end: int


def _normalized_with_map(text: str) -> tuple[str, list[int], list[int]]:
    """NFC로 합친 글과 글자마다 원래 위치를 돌려준다.

    자모로 풀어 쓴 한글(NFD)도 완성형과 같은 토큰이 되게, 결합되는
    글자끼리는 한 덩어리로 묶어 합친다.
    """
    chunks: list[tuple[int, int]] = []
    for index, char in enumerate(text):
        attach = bool(chunks) and (
            unicodedata.combining(char)
            or unicodedata.category(char).startswith("M")
            or (
                0x1160 <= ord(char) <= 0x11FF
                and (
                    0x1100 <= ord(text[index - 1]) <= 0x11FF
                    or (0xAC00 <= ord(text[index - 1]) <= 0xD7A3)
                )
            )
        )
        if attach:
            chunks[-1] = (chunks[-1][0], index + 1)
        else:
            chunks.append((index, index + 1))
    normalized: list[str] = []
    starts: list[int] = []
    ends: list[int] = []
    for start, end in chunks:
        piece = unicodedata.normalize("NFC", text[start:end])
        if len(piece) == 1:
            starts.append(start)
            ends.append(end)
        else:
            # 한 글자로 합쳐지지 않으면 그대로 둔다. 여러 토큰이 같은 자리를 가리키면 글이 겹친다.
            piece = text[start:end]
            starts.extend(range(start, end))
            ends.extend(range(start + 1, end + 1))
        normalized.append(piece)
    return "".join(normalized), starts, ends


def _tokenize(text: str) -> list[_Token]:
    normalized, starts, ends = _normalized_with_map(text)
    tokens: list[_Token] = []
    for match in _TOKEN_RE.finditer(normalized):
        raw = match.group(0)
        norm_start, norm_end = match.span()
        start, end = starts[norm_start], ends[norm_end - 1]
        if match.lastgroup == "hangul":
            particle = _PARTICLE_RE.fullmatch(raw)
            if particle is not None and len(particle.group("stem")) >= 1:
                stem = particle.group("stem")
                suffix = particle.group("particle")
                cut = ends[norm_start + len(stem) - 1]
                tokens.append(_Token(text[start:cut], stem, start, cut))
                tokens.append(_Token(text[cut:end], suffix, cut, end))
                continue
        key = text[start:end] if match.lastgroup == "space" else unicodedata.normalize("NFKC", raw)
        tokens.append(_Token(text[start:end], key, start, end))
    return tokens


def _whole_change(old: str, new: str) -> tuple[TextPart, ...]:
    parts: list[TextPart] = []
    if old:
        parts.append(TextPart("deleted", old, 0, 0))
    if new:
        parts.append(TextPart("added", new, len(old), 0))
    return tuple(parts)


def _span(tokens: list[_Token], start: int, end: int, text_len: int) -> tuple[int, int]:
    if start < end:
        return tokens[start].start, tokens[end - 1].end
    position = tokens[start].start if start < len(tokens) else text_len
    return position, position


def _unaligned_parts(old: str, new: str, *, ignore_layout: bool) -> tuple[TextPart, ...] | None:
    """토큰을 맞춰 보지 않아도 결과가 정해지는 경우. 아니면 `None`."""
    if old == new:
        return (TextPart("same", old, 0, 0),) if old else ()
    if not old:
        return (TextPart("added", new, 0, 0),) if new else ()
    if not new:
        return (TextPart("deleted", old, 0, 0),)
    if ignore_layout:
        old_layout = "".join(unicodedata.normalize("NFKC", old).split())
        new_layout = "".join(unicodedata.normalize("NFKC", new).split())
        if old_layout == new_layout:
            return (TextPart("same", old, 0, 0),)
    return None


def _comparable(tokens: list[_Token], *, ignore_layout: bool) -> tuple[list[_Token], list[str]]:
    if not ignore_layout:
        return tokens, [unicodedata.normalize("NFC", token.text) for token in tokens]
    kept = [token for token in tokens if token.key and not token.key.isspace()]
    return kept, [token.key for token in kept]


def _changed_parts(
    tag: str, deleted: str, added: str, old_start: int, new_start: int
) -> list[TextPart]:
    parts: list[TextPart] = []
    if tag != "insert" and deleted:
        parts.append(TextPart("deleted", deleted, old_start, new_start))
    if tag != "delete" and added:
        parts.append(TextPart("added", added, old_start, new_start))
    return parts


def _append_same(parts: list[TextPart], text: str, old_start: int, new_start: int) -> None:
    if text:
        parts.append(TextPart("same", text, old_start, new_start))


def _raw_parts(
    old: str,
    new: str,
    old_tokens: list[_Token],
    new_tokens: list[_Token],
    *,
    ignore_layout: bool,
) -> tuple[TextPart, ...]:
    fixed = _unaligned_parts(old, new, ignore_layout=ignore_layout)
    if fixed is not None:
        return fixed
    left, left_keys = _comparable(old_tokens, ignore_layout=ignore_layout)
    right, right_keys = _comparable(new_tokens, ignore_layout=ignore_layout)
    if not left_keys and not right_keys:
        return (TextPart("same", old, 0, 0),)
    matcher = difflib.SequenceMatcher(None, left_keys, right_keys, autojunk=len(left_keys) > 5000)
    if not set(left_keys).intersection(right_keys) or matcher.ratio() < 0.2:
        return _whole_change(old, new)

    parts: list[TextPart] = []
    old_cursor = new_cursor = 0

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        o1, o2 = _span(left, i1, i2, len(old))
        n1, n2 = _span(right, j1, j2, len(new))
        if old_cursor < o1 or new_cursor < n1:
            _append_same(parts, old[old_cursor:o1], old_cursor, new_cursor)
        old_cursor, new_cursor = o1, n1
        if tag == "equal":
            _append_same(parts, old[o1:o2], o1, n1)
        else:
            parts.extend(_changed_parts(tag, old[o1:o2], new[n1:n2], o1, n1))
        old_cursor, new_cursor = o2, n2
    if old_cursor < len(old) or new_cursor < len(new):
        _append_same(parts, old[old_cursor:], old_cursor, new_cursor)
    return _coalesce(parts)


def _coalesce(parts: list[TextPart]) -> tuple[TextPart, ...]:
    merged: list[TextPart] = []
    for part in parts:
        if merged and merged[-1].kind == part.kind:
            previous = merged[-1]
            merged[-1] = TextPart(
                previous.kind,
                previous.text + part.text,
                previous.old_start,
                previous.new_start,
            )
        else:
            merged.append(part)
    return tuple(merged)


def _keep_same(part: TextPart) -> bool:
    return (
        len(part.text.strip()) > 10
        or _HARD_SAME_RE.search(part.text) is not None
        or bool(_important_kinds(part.text))
    )


def _collapse(parts: list[TextPart]) -> list[TextPart]:
    old_text = "".join(part.text for part in parts if part.kind in ("same", "deleted"))
    new_text = "".join(part.text for part in parts if part.kind in ("same", "added"))
    old_start, new_start = parts[0].old_start, parts[0].new_start
    collapsed: list[TextPart] = []
    if old_text:
        collapsed.append(TextPart("deleted", old_text, old_start, new_start))
    if new_text:
        collapsed.append(TextPart("added", new_text, old_start + len(old_text), new_start))
    return collapsed


def _join_short_same(parts: tuple[TextPart, ...]) -> tuple[TextPart, ...]:
    result: list[TextPart] = []
    index = 0
    while index < len(parts):
        if parts[index].kind == "same":
            result.append(parts[index])
            index += 1
            continue
        end = index
        while end < len(parts):
            if parts[end].kind == "same" and _keep_same(parts[end]):
                break
            end += 1
        trim = end
        while trim > index and parts[trim - 1].kind == "same":
            trim -= 1
        result.extend(_collapse(list(parts[index:trim])))
        index = trim
    return _coalesce(result)


def compare_text(
    old: str,
    new: str,
    *,
    ignore_layout: bool = False,
) -> tuple[TextPart, ...]:
    """글자를 잃지 않는 말 단위 차이를 돌려준다.

    ignore_layout=True면 공백·줄바꿈·전각 문자만 다른 곳을 same으로 본다. 이때도
    parts에서 same·deleted를 이으면 old는 정확히 복원된다. new는 그 전각 문자와
    공백·줄바꿈만 old를 따라갈 수 있고, 그 밖의 글자는 빠짐없이 복원된다.
    """
    old_tokens, new_tokens = _tokenize(old), _tokenize(new)
    return _join_short_same(
        _raw_parts(old, new, old_tokens, new_tokens, ignore_layout=ignore_layout)
    )


def _important_kinds(text: str) -> tuple[_ImportantKind, ...]:
    kinds: list[_ImportantKind] = []
    if _DATE_RE.search(text):
        kinds.append("date")
    if _AMOUNT_RE.search(text):
        kinds.append("amount")
    if _BOUND_RE.search(text):
        kinds.append("bound")
    if _MODALITY_RE.search(text):
        kinds.append("modality")
    if _NEGATION_RE.search(text):
        kinds.append("negation")
    if "amount" not in kinds and "date" not in kinds:
        if _UNIT_RE.search(text):
            kinds.append("unit")
        if _NUMBER_RE.search(text):
            kinds.append("number")
    return tuple(kinds)


def _short_context(text: str, limit: int = 90) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _change_groups(parts: tuple[TextPart, ...]) -> Iterator[tuple[int, int]]:
    """같지 않은 조각이 이어진 구간의 `(시작, 끝)`을 차례로 준다."""
    index = 0
    while index < len(parts):
        if parts[index].kind == "same":
            index += 1
            continue
        end = index + 1
        while end < len(parts) and parts[end].kind != "same":
            end += 1
        yield index, end
        index = end


def important_changes(parts: tuple[TextPart, ...]) -> tuple[ImportantChange, ...]:
    """뜻을 바꿀 수 있는 바뀜만 골라 낸다. 나머지가 안전하다는 뜻은 아니다."""
    changes: list[ImportantChange] = []
    for index, end in _change_groups(parts):
        group = parts[index:end]
        old_text = "".join(part.text for part in group if part.kind == "deleted")
        new_text = "".join(part.text for part in group if part.kind == "added")
        kinds = _important_kinds(old_text + " " + new_text)
        if not kinds:
            continue
        before = parts[index - 1].text if index > 0 else ""
        after = parts[end].text if end < len(parts) else ""
        # 앞의 같은 글이 길어도 바뀐 말이 잘리지 않게 앞뒤를 먼저 줄인다.
        context = _short_context(before[-30:] + (old_text or new_text) + after[:60])
        changes.extend(ImportantChange(kind, old_text, new_text, context) for kind in kinds)
    return tuple(changes)


def _escape_markdown(text: str) -> str:
    text = html.escape(text, quote=False)
    return re.sub(r"([\\`*_{}\[\]()#+\-.!|~])", r"\\\1", text)


def _marked(kind: _TextKind, text: str) -> str:
    if not text:
        return ""
    leading = text[: len(text) - len(text.lstrip())]
    trailing = text[len(text.rstrip()) :]
    core = text.strip()
    if not core:
        return _escape_markdown(text)
    escaped = _escape_markdown(core)
    if kind == "deleted":
        escaped = f"~~{escaped}~~"
    elif kind == "added":
        escaped = f"**{escaped}**"
    return _escape_markdown(leading) + escaped + _escape_markdown(trailing)


def render_side_by_side(old: str, new: str) -> tuple[str, str]:
    """왼쪽은 삭제를 ~~로, 오른쪽은 추가를 **로 표시한 안전한 Markdown를 돌려준다."""
    parts = compare_text(old, new)
    left = "".join(_marked(part.kind, part.text) for part in parts if part.kind != "added")
    right = "".join(_marked(part.kind, part.text) for part in parts if part.kind != "deleted")
    return left, right


__all__ = [
    "ImportantChange",
    "TextPart",
    "compare_text",
    "important_changes",
    "render_side_by_side",
]
