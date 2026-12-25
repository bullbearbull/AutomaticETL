"""원본 테이블·칼럼 이름을 PostgreSQL 안전 식별자("원본 이름")로 결정론적 변환한다.

PostgreSQL 식별자는 UTF-8 기준 63바이트까지만 보존되므로(`NAMEDATALEN`), 한글 이름은
글자 수가 아니라 바이트 수로 잘라야 한다. 이 모듈은 다음 규칙으로 이름을 만든다.

- 유니코드 문자(한글·라틴 문자 포함)와 ASCII 숫자만 남기고 공백과 기호는 ``_``로
  바꾼다.
- 연속된 ``_``는 하나로 합치고 앞뒤 ``_``는 지운다.
- 라틴 문자는 대소문자 경계에서 나눠 소문자 snake_case로 만든다(예: ``CustomerName``
  → ``customer_name``). 한글은 그대로 둔다.
- 결과가 비면 ``table_N``/``c{N}_{6 hex}`` 형식의 대체 이름을 쓴다.
- 숫자로 시작하면 ``t_``(테이블)·``c_``(칼럼)를 붙인다.
- UTF-8 63바이트를 넘으면 글자 경계에서 자른다.
- 이미 쓰인 이름과 ASCII 대문자만 소문자로 바꾼 뒤 같으면 ``_2``, ``_3``, ...
  접미사를 붙인다. (SQLite·DuckDB는 큰따옴표 식별자도 ASCII 문자만 대소문자를
  구분하지 않으므로 ``Å``와 ``å``는 서로 다른 이름이다.)

이 모듈은 식별자를 만들기만 한다. 실제 배선은 단일 표 파이프라인(S8~S13)과
다중 표 적재 경로가 이 함수를 호출해 맡는다.
"""

from __future__ import annotations

import hashlib
import unicodedata
from typing import Literal

from autoetl.core.hangul import compose_hangul

__all__ = ["MAX_IDENT_BYTES", "ascii_lower", "original_ident", "shorten_identifier"]

#: PostgreSQL 식별자 최대 바이트 수(`NAMEDATALEN - 1`).
MAX_IDENT_BYTES = 63

#: 테이블 대체 이름 접두(`table_*`). `original_ident`는 상태가 없으므로 다른 번호가
#: 필요하면 호출자가 `used`로 충돌을 확정한다.
_TABLE_FALLBACK_PREFIX = "table"
_SEPARATOR = "_"

#: ASCII 대문자(A-Z)만 소문자로 바꾸는 표. `str.lower()`는 유니코드 전체를
#: 바꾸므로 쓰지 않는다.
_ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


def ascii_lower(name: str) -> str:
    """``name``에서 ASCII 대문자(A-Z)만 소문자로 바꾼다.

    SQLite·DuckDB는 큰따옴표 식별자도 ASCII 문자에 대해서만 대소문자를 구분하지
    않으므로 이름 충돌 비교 키로 쓴다. ``Å``/``å``처럼 ASCII가 아닌 글자는
    ``str.lower()``와 달리 그대로 둔다.
    """
    return name.translate(_ASCII_LOWER)


def _is_ascii_upper(ch: str) -> bool:
    return "A" <= ch <= "Z"


def _is_ascii_lower(ch: str) -> bool:
    return "a" <= ch <= "z"


def _is_ascii_digit(ch: str) -> bool:
    return "0" <= ch <= "9"


def _is_kept_char(ch: str) -> bool:
    """이름에 그대로 남길 글자인지 확인한다(유니코드 문자·ASCII 숫자).

    한글뿐 아니라 ``Å``·``é`` 같은 라틴 문자도 원본 이름으로 남긴다. 기호·
    이모지·공백은 ``_``로 바꾼다. 대소문자 구분은 ``ascii_lower``가 ASCII
    문자에만 적용하므로 ``Å``와 ``å``는 서로 다른 이름으로 유지된다.
    ``\\p{L}`` 계약과 같게 유니코드 문자 범주 ``L*``만 남긴다(``Ⅷ`` 같은
    숫자 문자 범주 ``Nl``은 제외).
    """
    return unicodedata.category(ch).startswith("L") or _is_ascii_digit(ch)


def _split_case_boundaries(text: str) -> str:
    """라틴 문자 대소문자 경계에 `_`를 넣는다(약어는 한 덩어리로 유지)."""
    out: list[str] = []
    length = len(text)
    for index, ch in enumerate(text):
        if _is_ascii_upper(ch):
            prev = text[index - 1] if index > 0 else ""
            nxt = text[index + 1] if index + 1 < length else ""
            # 소문자·숫자 뒤 대문자는 새 단어의 시작이고, 약어(`HTTP`) 뒤에 소문자가
            # 이어지는 경우(`HTTPServer`)도 새 단어의 시작이다.
            starts_word = (
                _is_ascii_lower(prev)
                or _is_ascii_digit(prev)
                or (_is_ascii_upper(prev) and _is_ascii_lower(nxt))
            )
            if starts_word:
                out.append(_SEPARATOR)
            out.append(ch.lower())
            continue
        out.append(ch)
    return "".join(out)


def _truncate_utf8(text: str, limit: int) -> str:
    """`text`를 UTF-8 바이트 기준 `limit` 이하가 되도록 글자 경계에서 자른다."""
    if len(text.encode("utf-8")) <= limit:
        return text
    budget = limit
    kept: list[str] = []
    for ch in text:
        size = len(ch.encode("utf-8"))
        if size > budget:
            break
        kept.append(ch)
        budget -= size
    return "".join(kept)


def _truncate_base(base: str, limit: int) -> str:
    """접미사를 붙일 수 있도록 앞뒤 `_`를 지우며 자른다."""
    return _truncate_utf8(base, limit).rstrip(_SEPARATOR)


def shorten_identifier(
    name: str,
    *,
    max_bytes: int = MAX_IDENT_BYTES,
    hash_chars: int = 12,
    hash_source: str | None = None,
) -> str:
    """`name`이 `max_bytes`를 넘으면 글자 경계에서 자르고 해시 접미사를 붙인다.

    서로 다른 긴 이름이 같은 앞부분을 가져도 해시 접미사가 달라지므로 잘린
    결과가 겹치지 않는다. ``hash_source``를 주면 표시 이름 대신 그 값으로 해시를
    계산한다. ``\x00`` 같은 구분자로 조각을 이어 붙인 값처럼 표시 이름만으로는
    구분되지 않는 입력도 충돌 없이 유일한 접미사를 얻는다.
    """
    if len(name.encode("utf-8")) <= max_bytes:
        return name
    payload = name if hash_source is None else hash_source
    suffix = f"_{hashlib.sha256(payload.encode('utf-8')).hexdigest()[:hash_chars]}"
    budget = max(max_bytes - len(suffix), 0)
    return f"{_truncate_utf8(name, budget)}{suffix}"


def _clean(raw: str) -> str:
    """한글·ASCII 글자·숫자만 남기고 나머지는 `_`로 바꾼 뒤 정리한다.

    앞뒤 공백은 `_`가 되었다가 앞뒤 `_` 제거 단계에서 사라지므로 따로 자르지 않는다.
    """
    split = _split_case_boundaries(raw)
    replaced = "".join(ch if _is_kept_char(ch) else _SEPARATOR for ch in split)
    parts = [part for part in replaced.split(_SEPARATOR) if part]
    return _SEPARATOR.join(parts)


def _fallback(raw: str, *, kind: Literal["table", "column"]) -> str:
    """글자·숫자가 하나도 남지 않았을 때 쓰는 대체 이름을 만든다."""
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:6]
    if kind == "table":
        return f"{_TABLE_FALLBACK_PREFIX}_{digest}"
    return f"c{digest}"


def original_ident(raw: str, *, kind: Literal["table", "column"], used: set[str]) -> str:
    """원본 이름 `raw`를 PostgreSQL 안전 식별자로 바꾸고 고유하게 만든다.

    ``kind``가 ``"table"``이면 테이블, ``"column"``이면 칼럼 기준 규칙(숫자 시작 시
    ``t_``/``c_`` 접두, 대체 이름 형식)을 적용한다.

    ``used``에는 이미 배정된 이름이 들어 있다. SQLite·DuckDB와 호환되도록 ASCII
    대문자만 소문자로 바꾼 뒤 이름이 같으면 ``_2``, ``_3``, ... 접미사를 붙인다.
    접미사를 붙일 때는 전체가 UTF-8 63바이트를 넘지 않도록 기본 이름을 먼저
    자른다(글자 경계 유지).

    함수는 이름을 만들기만 하고 ``used``를 바꾸지 않는다. 호출한 쪽이 반환값을
    직접 추가해야 하며, 같은 ``used``에 대해 항상 같은 결과를 낸다.
    """
    raw = compose_hangul(raw)
    cleaned = _clean(raw)
    if not cleaned:
        cleaned = _fallback(raw, kind=kind)
    elif not cleaned[0].isalpha():
        prefix = "t" if kind == "table" else "c"
        cleaned = f"{prefix}_{cleaned}"

    base = _truncate_base(cleaned, MAX_IDENT_BYTES)

    taken = {ascii_lower(name) for name in used}
    candidate = base
    suffix = 2
    while ascii_lower(candidate) in taken:
        tail = f"{_SEPARATOR}{suffix}"
        trimmed = _truncate_base(base, MAX_IDENT_BYTES - len(tail))
        if not trimmed:
            trimmed = _truncate_utf8(_fallback(raw, kind=kind), MAX_IDENT_BYTES - len(tail))
        candidate = f"{trimmed}{tail}"
        suffix += 1
    return candidate
