"""한글 테이블·칼럼 이름을 영어 식별자로 바꾼다.

이 모듈은 인터넷·AI·추가 의존성 없이 완전히 결정론적으로 동작한다. 같은 입력에는
항상 같은 결과가 나온다. 규칙은 다음과 같다.

- 사업 용어 사전(``SINO_WORDS``)으로 한글 음절열을 뜻이 통하는 영어 단어로 바꾼다.
  사전은 긴 단어부터 우선하므로 ``일자``는 ``day``, ``날짜``·``일``은 ``date``가 된다.
- 사전에 없는 음절열은 국어의 로마자 표기법(개정) 규칙으로 옮긴다. 이때 음절을
  초성·중성·종성으로 분해해 표로 만든다(예: ``해오름`` → ``haeoreum``).
- ``CustomerName`` 같은 라틴 문자는 대소문자 경계에서 나눠 snake_case로 만든다.
- 영문·숫자만 남기고 나머지 글자는 밑줄로 바꾼 뒤 연속 밑줄과 앞뒤 밑줄을 정리한다.
- 숫자로 시작하면 ``t_``(테이블)·``c_``(칼럼)를 붙인다.
- 결과가 비면 ``table_``/``c`` 형식의 대체 이름을 쓴다.
- UTF-8 63바이트를 넘으면 글자 경계에서 자른다.
- 이미 쓰인 이름과 겹치면 ``_2``, ``_3``, ... 접미사를 붙이고 결과를 ``used``에 넣는다.

이 모듈은 이름을 만들기만 하며 다른 모듈을 바꾸지 않는다. 실제 배선은 후속 작업이다.
"""

from __future__ import annotations

import hashlib
from typing import Literal

__all__ = ["SINO_WORDS", "english_ident"]

#: PostgreSQL 식별자 최대 바이트 수(`NAMEDATALEN - 1`).
MAX_IDENT_BYTES = 63

_SEPARATOR = "_"

#: 사업 용어 사전. 글자 단위가 아니라 긴 단어부터 매칭하는 단어 단위 사전이라서,
#: 같은 한글 1글자("일")가 다른 단어("일자") 안에서는 다른 뜻("day")이 된다.
SINO_WORDS: dict[str, str] = {
    # 고객·거래처
    "고객": "customer",
    "거래처": "client",
    "회원": "member",
    "직원": "employee",
    "사원": "employee",
    "사용자": "user",
    "관리자": "manager",
    "보험": "insurance",
    # 이름·식별
    "성명": "full_name",
    "이름": "name",
    "회사명": "company_name",
    "상품명": "product_name",
    "제품명": "product_name",
    "사업자등록번호": "business_no",
    "사업자번호": "business_no",
    "주민등록번호": "resident_no",
    "번호": "no",
    "코드": "code",
    "분류": "category",
    # 주문·매출
    "주문": "order",
    "거래": "transaction",
    "매출": "sales",
    "구매": "purchase",
    "판매": "sale",
    "수량": "quantity",
    "단가": "unit_price",
    "금액": "amount",
    "가격": "price",
    "합계": "total",
    "잔액": "balance",
    "비율": "rate",
    "이자": "interest",
    # 시간
    "일자": "date",
    "날짜": "date",
    "일시": "datetime",
    "시간": "time",
    "년도": "year",
    "연도": "year",
    "연월": "yearmonth",
    "기간": "period",
    "시작일": "start_date",
    "종료일": "end_date",
    "만기일": "maturity_date",
    # 연락·위치
    "전화": "phone",
    "연락처": "contact",
    "휴대폰": "mobile",
    "이메일": "email",
    "주소": "address",
    "우편번호": "zip_code",
    "지역": "region",
    # 제품·조직
    "제품": "product",
    "상품": "product",
    "품목": "item",
    "품명": "item_name",
    "지점": "branch",
    "부서": "department",
    "부점": "branch",
    "창고": "warehouse",
    "목록": "list",
    "내역": "details",
    "상태": "status",
    "여부": "flag",
    "비고": "note",
    "설명": "description",
    # 한 글자 접미(사전에 더 긴 단어가 없을 때 이 단어로 끝나는 이름을 처리한다)
    "명": "name",
    "액": "amount",
    "록": "list",
    "원": "won",
    "일": "date",
}

#: 초성 19개. 인덱스는 유니코드 음절 분해 결과(``0..18``)와 같다.
_INITIAL: tuple[str, ...] = (
    "g",
    "kk",
    "n",
    "d",
    "tt",
    "r",
    "m",
    "b",
    "pp",
    "s",
    "ss",
    "",
    "j",
    "jj",
    "ch",
    "k",
    "t",
    "p",
    "h",
)

#: 중성 21개. 인덱스는 유니코드 음절 분해 결과(``0..20``)와 같다.
_MEDIAL: tuple[str, ...] = (
    "a",
    "ae",
    "ya",
    "yae",
    "eo",
    "e",
    "yeo",
    "ye",
    "o",
    "wa",
    "wae",
    "oe",
    "yo",
    "u",
    "wo",
    "we",
    "wi",
    "yu",
    "eu",
    "ui",
    "i",
)

#: 종성 28개. 인덱스는 유니코드 음절 분해 결과(``0..27``)와 같고, 처음(0)은 받침 없음이다.
#: 값은 (받침 로마자, 다음 음절 첫소리가 ``ㅇ``일 때 넘어가는 로마자) 쌍이다. 둘째 값이
#: 비어 있으면 받침을 그대로 쓴다.
_FINAL: tuple[tuple[str, str], ...] = (
    ("", ""),
    ("k", "g"),
    ("k", "kk"),
    ("k", "gs"),
    ("n", "n"),
    ("n", "nj"),
    ("n", "nh"),
    ("t", "d"),
    ("l", "r"),
    ("l", "rg"),
    ("l", "rm"),
    ("l", "rb"),
    ("l", "rs"),
    ("l", "rt"),
    ("l", "rp"),
    ("l", "rh"),
    ("m", "m"),
    ("p", "b"),
    ("p", "bs"),
    ("t", "s"),
    ("t", "ss"),
    ("ng", "ng"),
    ("t", "j"),
    ("t", "ch"),
    ("k", "k"),
    ("t", "t"),
    ("p", "p"),
    ("t", "h"),
)

#: 음절 영역 경계(`Hangul Syllables` 블록의 시작과 끝).
_SYLLABLE_FIRST = 0xAC00
_SYLLABLE_LAST = 0xD7A3
_SYLLABLE_COUNT = 11172  # 19 * 21 * 28


def _romanize_syllable(syllable: str, following: str) -> str:
    """한글 음절 하나를 로마자로 옮긴다. ``following``은 바로 뒤 글자(음절이 아니면 빈 문자열)."""
    code = ord(syllable) - _SYLLABLE_FIRST
    initial = code // 588
    medial = (code % 588) // 28
    final = code % 28
    final_part, joined = _FINAL[final]
    if final and following:
        next_indices = ord(following) - _SYLLABLE_FIRST
        if 0 <= next_indices < _SYLLABLE_COUNT and next_indices // 588 == 11:
            final_part = joined
    return f"{_INITIAL[initial]}{_MEDIAL[medial]}{final_part}"


def _is_syllable(ch: str) -> bool:
    return len(ch) == 1 and _SYLLABLE_FIRST <= ord(ch) <= _SYLLABLE_LAST


def _romanize(text: str) -> str:
    """한글 음절열 전체를 로마자로 옮긴다.

    받침이 다음 음절 첫소리 ``ㅇ``/``ㅎ`` 앞에서 넘어가는 연음 규칙을 적용한다.
    한글 음절이 아닌 글자는 건너뛴다(호출자는 음절 덩어리 단위로 넘긴다).
    """
    pieces: list[str] = []
    length = len(text)
    for index, ch in enumerate(text):
        if not _is_syllable(ch):
            continue
        nxt = text[index + 1] if index + 1 < length else ""
        pieces.append(_romanize_syllable(ch, nxt if _is_syllable(nxt) else ""))
    return "".join(pieces)


def _is_ascii_upper(ch: str) -> bool:
    return "A" <= ch <= "Z"


def _is_ascii_lower(ch: str) -> bool:
    return "a" <= ch <= "z"


def _is_ascii_digit(ch: str) -> bool:
    return "0" <= ch <= "9"


def _is_latin_word_char(ch: str) -> bool:
    """ASCII 라틴 글자나 숫자인지 확인한다."""
    return ch.isascii() and (ch.isalpha() or ch.isdigit())


def _split_case_boundaries(text: str) -> str:
    """라틴 문자 대소문자 경계에 밑줄을 넣는다(약어는 한 덩어리로 유지)."""
    out: list[str] = []
    length = len(text)
    for index, ch in enumerate(text):
        if _is_ascii_upper(ch):
            prev = text[index - 1] if index > 0 else ""
            nxt = text[index + 1] if index + 1 < length else ""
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


def _translate_chunks(text: str) -> list[str]:
    """``text``를 사전·로마자로 옮긴 영어 조각과 라틴 조각의 목록으로 만든다."""
    chunks: list[str] = []
    hangul: list[str] = []
    latin: list[str] = []

    def flush_hangul() -> None:
        if hangul:
            chunks.append(_translate_hangul("".join(hangul)))
            hangul.clear()

    def flush_latin() -> None:
        if latin:
            # 라틴 글자는 덩어리 단위로 대소문자 경계를 나눈다. 한 글자씩 나누면 앞
            # 글자 정보가 사라져 ``CustomerName``이 ``customer_name``으로 갈라지지 않는다.
            chunks.append(_split_case_boundaries("".join(latin)))
            latin.clear()

    for ch in text:
        if _is_syllable(ch):
            flush_latin()
            hangul.append(ch)
        elif _is_latin_word_char(ch):
            flush_hangul()
            latin.append(ch)
        else:
            flush_hangul()
            flush_latin()
    flush_hangul()
    flush_latin()
    return chunks


def _translate_hangul(text: str) -> str:
    """한글 음절열을 사전(긴 단어 우선)으로, 없으면 로마자로 옮긴다."""
    words = sorted(SINO_WORDS, key=len, reverse=True)
    pieces: list[str] = []
    index = 0
    pending = ""

    def flush_pending() -> None:
        nonlocal pending
        romanized = _romanize(pending)
        if romanized:
            pieces.append(romanized)
        pending = ""

    while index < len(text):
        for word in words:
            if text.startswith(word, index):
                flush_pending()
                pieces.append(SINO_WORDS[word])
                index += len(word)
                break
        else:
            pending += text[index]
            index += 1
    flush_pending()
    return _SEPARATOR.join(pieces)


def _fallback(raw: str, *, kind: Literal["table", "column"]) -> str:
    """글자·숫자가 하나도 남지 않았을 때 쓰는 대체 이름을 만든다."""
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:6]
    if kind == "table":
        return f"table_{digest}"
    return f"c{digest}"


def _is_kept_char(ch: str) -> bool:
    return _is_ascii_lower(ch) or _is_ascii_upper(ch) or _is_ascii_digit(ch)


def _clean(raw: str) -> str:
    """영문·숫자만 남기고 연속 밑줄과 앞뒤 밑줄을 정리한다."""
    chunks = _translate_chunks(raw)
    # 조각 경계(한글↔라틴, 띄어쓰기·기호)는 단어 경계로 본다.
    joined = _SEPARATOR.join(chunks)
    replaced = "".join(ch if _is_kept_char(ch) else _SEPARATOR for ch in joined)
    parts = [part for part in replaced.split(_SEPARATOR) if part]
    return _SEPARATOR.join(parts).lower()


def _truncate_utf8(text: str, limit: int) -> str:
    """``text``를 UTF-8 바이트 기준 ``limit`` 이하가 되도록 글자 경계에서 자른다."""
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
    """접미사를 붙일 수 있도록 앞뒤 밑줄을 지우며 자른다."""
    return _truncate_utf8(base, limit).rstrip(_SEPARATOR)


def english_ident(raw: str, *, kind: Literal["table", "column"], used: set[str]) -> str:
    """``raw``를 영어 식별자로 바꾸고 ``used``와 겹치지 않게 만든 결과를 돌려준다.

    ``kind``가 ``"table"``이면 테이블, ``"column"``이면 칼럼 기준 규칙(숫자 시작 시
    ``t_``/``c_`` 접두, 대체 이름 형식)을 적용한다. 결과는 ``^[a-z][a-z0-9_]*$``를
    만족하고 UTF-8 63바이트를 넘지 않는다.

    ``used``에는 이미 배정된 이름이 들어 있다. 겹치면 ``_2``, ``_3``, ... 접미사를 붙이고
    그 결과를 ``used``에 넣는다. 접미사를 붙일 때는 전체가 63바이트를 넘지 않도록 기본
    이름을 먼저 자른다(글자 경계 유지). 빈 ``used``에 대해서는 항상 같은 결과를 낸다.
    """
    cleaned = _clean(raw)
    if not cleaned:
        cleaned = _fallback(raw, kind=kind)
    elif not cleaned[0].isalpha():
        prefix = "t" if kind == "table" else "c"
        cleaned = f"{prefix}_{cleaned}"

    base = _truncate_base(cleaned, MAX_IDENT_BYTES)

    taken = {name.casefold() for name in used}
    candidate = base
    suffix = 2
    while candidate.casefold() in taken:
        tail = f"{_SEPARATOR}{suffix}"
        trimmed = _truncate_base(base, MAX_IDENT_BYTES - len(tail))
        if not trimmed:
            fallback = _fallback(raw, kind=kind)
            trimmed = _truncate_base(fallback, MAX_IDENT_BYTES - len(tail))
        candidate = f"{trimmed}{tail}"
        suffix += 1
    used.add(candidate)
    return candidate
