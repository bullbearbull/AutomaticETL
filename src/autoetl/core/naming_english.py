"""한글 테이블·칼럼 이름을 영어 식별자로 바꾼다.

이 모듈은 인터넷·AI·추가 의존성 없이 완전히 결정론적으로 동작한다. 같은 입력에는
항상 같은 결과가 나온다. 규칙은 다음과 같다.

- 사업 용어 사전(``SINO_WORDS``)으로 한글 음절열을 뜻이 통하는 영어 단어로 바꾼다.
  사전은 긴 단어부터 우선하므로 ``일자``·``날짜``·``일``은 모두 ``date``가 된다.
- 사전에 없는 한글 음절열은 국어의 로마자 표기법(개정) 규칙으로 옮긴다. 이때 음절을
  초성·중성·종성으로 분해해 표로 만들고, ``(앞 음절 받침, 뒷 음절 첫소리)`` 쌍에 따라
  음절 경계 음운 규칙을 적용한다.
  - 연음: 받침이 다음 음절 첫소리 ``ㅇ`` 앞에서 뒤 음절 첫소리로 넘어간다. 겹받침은
    앞 자음이 남고 뒤 자음만 넘어간다(``읽어`` → ``ilgeo``, ``싫어`` → ``sireo``).
    홑받침 ``ㄹ``은 넘어갈 때 ``r``이 된다(``물이`` → ``muri``, ``해오름`` →
    ``haeoreum``). 넘어가는 소리는 앞 음절 받침 쪽에서만 내고 뒤 음절 첫소리 ``ㅇ``는
    그 소리를 다시 만들지 않는다.
  - 비음화·유음화: ``백마`` → ``baengma``, ``독립`` → ``dongnip``, ``신라`` → ``silla``,
    ``종로`` → ``jongno``.
  - 구개음화: 받침 ``ㄷ``·``ㅌ`` 뒤에 ``이``가 오면 ``ji``·``chi``가 된다(``같이`` →
    ``gachi``, ``굳이`` → ``guji``).
  - ``ㅎ`` 받침: ``ㄱ``·``ㄷ``·``ㅈ`` 앞에서 ``k``·``t``·``ch``가 되고(``좋고`` →
    ``joko``, ``놓다`` → ``nota``), ``ㅇ`` 앞에서는 ``ㅎ``이 사라진다(``좋아`` → ``joa``).
  - 사전에 들어가는 말은 대부분 명사이므로, 받침 ``ㄱ``·``ㄷ``·``ㅂ`` 뒤에 ``ㅎ``이
    오는 경우의 격음화는 표기에 반영하지 않는다(``묵호`` → ``Mukho``).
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
from typing import Literal, NamedTuple

from autoetl.core.hangul import compose_hangul
from autoetl.core.naming import ascii_lower

__all__ = ["SINO_WORDS", "english_ident"]

#: PostgreSQL 식별자 최대 바이트 수(`NAMEDATALEN - 1`).
MAX_IDENT_BYTES = 63

_SEPARATOR = "_"

#: 사업 용어 사전. 글자 단위가 아니라 긴 단어부터 매칭하는 단어 단위 사전이라서,
#: 같은 한글 1글자("일")가 다른 단어("일자", "시작일") 안에서는 다른 뜻("date")이 된다.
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

#: 첫소리 인덱스(초성 표 순서).
_INITIAL_IEUNG = 11
_INITIAL_RIEUL = 5
_INITIAL_NIEUN = 2
_INITIAL_MIEUM = 6
#: 중성 인덱스(중성 표 순서).
_MEDIAL_I = 20

#: 받침 ``ㄱ``/``ㄷ``/``ㅂ`` 뒤에 오면 비음화되는 첫소리(``ㄴ``, ``ㅁ``).
_NASAL_INITIALS = frozenset({_INITIAL_NIEUN, _INITIAL_MIEUM})

#: 비음화했을 때의 받침 소리(``ㄱ``→``ng``, ``ㄷ``→``n``, ``ㅂ``→``m``).
_NASALIZED_FINAL: dict[int, str] = {1: "ng", 7: "n", 17: "m"}

#: ``ㅎ`` 받침 뒤 첫소리별 소리. 나머지는 ``t``([tʰ])로 적는다.
_HIEUH_NEXT: dict[int, str] = {0: "k", 3: "t", 12: "ch"}

#: 앞 음절 받침 ``ㅎ``에 합쳐져 첫소리를 내지 않는 첫소리(``ㄱ``/``ㄷ``/``ㅈ``).
_HIEUH_ABSORBED_INITIALS = frozenset({0, 3, 12})

#: 종성 28개. 인덱스는 유니코드 음절 분해 결과(``0..27``)와 같고, 처음(0)은 받침 없음이다.
_FINAL: tuple[str, ...] = (
    "",
    "k",
    "k",
    "k",
    "n",
    "n",
    "n",
    "t",
    "l",
    "k",
    "m",
    "l",
    "l",
    "l",
    "p",
    "l",
    "m",
    "p",
    "p",
    "t",
    "t",
    "ng",
    "t",
    "t",
    "k",
    "t",
    "p",
    "t",
)


#: 받침 자음 하나. 경계에서 소리를 한 번만 내도록, 모음 앞에서 넘어가는 소리(``linked``)와
#: 첫소리 앞에서 남는 소리(``stays``)를 한 자리에서 정한다. ``silent``는 모음 앞에서
#: 넘어가지도 남지도 않고 사라지는 받침(``ㅎ``)을 표시한다(``좋아`` → ``joa``).
class _FinalConsonant(NamedTuple):
    linked: str
    stays: str
    silent: bool = False


#: 받침 자음별 소리. 홑받침은 모음 앞에서 ``linked``를, 첫소리 앞에서 ``stays``를 낸다.
#: ``ㅁ``·``ㅇ``처럼 넘어갈 때 소리가 바뀌지 않는 자음은 ``linked``가 비어 있으니
#: 넘어가는 자리를 계산할 때는 ``stays``로 대신한다.
_CODA: dict[str, _FinalConsonant] = {
    "ㄱ": _FinalConsonant("g", "k"),
    "ㄴ": _FinalConsonant("n", "n"),
    "ㄷ": _FinalConsonant("d", "t"),
    "ㄹ": _FinalConsonant("r", "l"),
    "ㅁ": _FinalConsonant("", "m"),
    "ㅂ": _FinalConsonant("b", "p"),
    "ㅅ": _FinalConsonant("s", "t"),
    "ㅇ": _FinalConsonant("", "ng"),
    "ㅈ": _FinalConsonant("j", "t"),
    "ㅊ": _FinalConsonant("ch", "t"),
    "ㅋ": _FinalConsonant("k", "k"),
    "ㅌ": _FinalConsonant("t", "t"),
    "ㅍ": _FinalConsonant("p", "p"),
    "ㅎ": _FinalConsonant("", "t", silent=True),
    "ㄲ": _FinalConsonant("kk", "k"),
    "ㅆ": _FinalConsonant("ss", "t"),
}

#: 겹받침(받침 인덱스별 자음 두 개). 연음하면 뒤 자음만 다음 음절로 넘어가고 앞 자음은
#: 받침으로 남는다(``읽어`` → ``ilgeo``). 받침 인덱스는 유니코드 음절 분해 결과다.
_DOUBLE_FINALS: dict[int, tuple[str, str]] = {
    3: ("ㄱ", "ㅅ"),
    5: ("ㄴ", "ㅈ"),
    6: ("ㄴ", "ㅎ"),
    9: ("ㄹ", "ㄱ"),
    10: ("ㄹ", "ㅁ"),
    11: ("ㄹ", "ㅂ"),
    12: ("ㄹ", "ㅅ"),
    13: ("ㄹ", "ㅌ"),
    14: ("ㄹ", "ㅍ"),
    15: ("ㄹ", "ㅎ"),
    18: ("ㅂ", "ㅅ"),
}

#: 뒤 자음이 ``ㅎ``인 겹받침(``ㄶ``, ``ㅀ``). 모음 앞에서 ``ㅎ``은 사라지고 앞 자음만
#: 넘어간다(``많이`` → ``mani``, ``싫어`` → ``sireo``).
_HIEUH_SECOND_FINALS = frozenset({6, 15})

#: 받침 인덱스별 자음. 유니코드 종성 순서(``_FINAL``의 인덱스)와 같고 비어 있으면 받침이 없다.
_CODA_BY_INDEX: tuple[tuple[str, ...], ...] = (
    (),
    ("ㄱ",),
    ("ㄲ",),
    ("ㄳ",),
    ("ㄴ",),
    ("ㄵ",),
    ("ㄶ",),
    ("ㄷ",),
    ("ㄹ",),
    ("ㄺ",),
    ("ㄻ",),
    ("ㄼ",),
    ("ㄽ",),
    ("ㄾ",),
    ("ㄿ",),
    ("ㅀ",),
    ("ㅁ",),
    ("ㅂ",),
    ("ㅄ",),
    ("ㅅ",),
    ("ㅆ",),
    ("ㅇ",),
    ("ㅈ",),
    ("ㅊ",),
    ("ㅋ",),
    ("ㅌ",),
    ("ㅍ",),
    ("ㅎ",),
)

#: 유음화: 받침 ``ㄴ``/``ㄹ``/``ㅀ`` 뒤에 ``ㄹ``/``ㄴ``이 오면 ``ㄹ``이 된다.
_LIQUIDIZED_FINALS = frozenset({4, 8, 15})

#: 유음화로 ``ㄹ``이 되는 첫소리(``ㄴ``, ``ㄹ``).
_LIQUID_INITIALS = frozenset({_INITIAL_NIEUN, _INITIAL_RIEUL})

#: 뒤 음절 첫소리 ``ㄹ`` 앞에서 비음화되는 받침(``ㄱ``, ``ㅂ``, ``ㅇ``). 받침 ``ㅇ``은
#: 그대로 ``ng``이고, ``ㄱ``/``ㅂ``은 ``ng``/``m``이 된다. 뒤 음절 ``ㄹ``은 ``n``이 된다.
_TO_NASAL_BEFORE_RIEUL = frozenset({1, 17, 21})

#: 음절 영역 경계(`Hangul Syllables` 블록의 시작과 끝).
_SYLLABLE_FIRST = 0xAC00
_SYLLABLE_LAST = 0xD7A3
_SYLLABLE_COUNT = 11172  # 19 * 21 * 28


def _liquidizes(final: int, next_initial: int) -> bool:
    """받침 ``ㄴ``/``ㄹ`` 뒤에 첫소리 ``ㄹ``/``ㄴ``이 와서 유음화하는지 확인한다.

    유음화는 ``ㄴ``+``ㄹ``, ``ㄹ``+``ㄴ``, ``ㄹ``+``ㄹ``에만 적용한다. ``ㄴ``+``ㄴ``은
    유음화하지 않으므로 ``안내`` → ``annae``처럼 ``n``을 그대로 적는다.
    """
    if final == 4 and next_initial == _INITIAL_NIEUN:
        return False
    return final in _LIQUIDIZED_FINALS and next_initial in _LIQUID_INITIALS


def _nasalizes(final: int, next_initial: int) -> bool:
    """받침 ``ㄱ``/``ㄷ``/``ㅂ`` 뒤에 첫소리 ``ㄴ``/``ㅁ``이 와서 비음화하는지 확인한다."""
    return final in (1, 7, 17) and next_initial in _NASAL_INITIALS


def _vowel_final_sound(final: int) -> str:
    """받침이 다음 음절 첫소리 ``ㅇ``(모음) 앞에 올 때 앞 음절이 내는 받침 소리.

    넘어가는 자음은 모음 앞에 붙고(``물이`` → ``muri``의 ``r``), 넘어가지 않는 자음은
    받침으로 남는다. 겹받침은 앞 자음이 남고 뒤 자음만 넘어간다(``읽어`` → ``ilgeo``의
    ``l``+``g``). 받침 ``ㅎ``은 ``많이`` → ``mani``처럼 뒤 자음이 넘어오면 ``ㅎ``이
    사라지고(``ㅀ`` → ``r``), 홑받침이면 소리가 나지 않는다(``좋아`` → ``joa``).

    받침 이쪽 소리를 여기서만 내고, 뒤 음절 첫소리 ``ㅇ``는 넘어온 소리를 다시 만들지
    않는다. 그래서 연음 소리는 경계에서 정확히 한 번만 나온다.
    """
    letters = _CODA_BY_INDEX[final]
    if not letters:
        return ""
    double = _DOUBLE_FINALS.get(final)
    if double is not None:
        if final in _HIEUH_SECOND_FINALS:
            # ``ㄶ``/``ㅀ``: ``ㅎ``은 사라지고 앞 자음이 혼자 모음 앞으로 넘어간다. 앞 자음이
            # ``ㄹ``이면 넘어갈 때 ``r``이 되고 남기는 소리는 없다(``싫어`` → ``sireo``,
            # ``많이`` → ``mani``).
            return _CODA[double[0]].linked
        first = _CODA[double[0]]
        # 뒤 자음은 모음 앞으로 넘어가므로 ``linked``를 쓴다. ``ㅁ``처럼 넘어갈 때 소리가
        # 바뀌지 않는 자음은 ``linked``가 비어 있으므로 ``stays``로 대신한다(``젊음`` →
        # ``jeolmeum``).
        second = _CODA[double[1]]
        returning = second.linked or second.stays
        return f"{first.stays}{returning}"
    coda = _CODA[letters[0]]
    if coda.silent:
        return ""
    # ``ㅁ``·``ㅇ``은 넘어갈 때 소리가 바뀌지 않아 ``linked``가 비어 있다. 그래도 소리는
    # 나야 하므로 ``stays``로 대신한다(``감아`` → ``gama``, ``강아`` → ``ganga``).
    return coda.linked or coda.stays


def _linked_initial(prev_final: int, medial: int) -> str:
    """뒤 음절 첫소리 ``ㅇ``이 내는 소리.

    연음으로 넘어온 받침 소리는 앞 음절이 ``_vowel_final_sound``에서 이미 냈으므로 여기서
    다시 만들지 않는다(``물이`` → ``muri``, ``해오름`` → ``haeoreum``). 첫소리 ``ㅇ`` 쪽이
    맡는 규칙은 받침 ``ㄷ``/``ㅌ`` + ``이``의 구개음화뿐이다. 구개음화는 받침 ``t``와
    ``ㅇ``이 하나의 첫소리 ``ji``/``chi``로 합쳐지는 규칙이라, 앞 음절도 받침 소리를 내지
    않는다(``같이`` → ``gachi``, ``굳이`` → ``guji``). 그 밖에는 ``""``을 돌려준다.
    """
    if prev_final in (7, 25) and medial == _MEDIAL_I:
        return "ch" if prev_final == 25 else "j"
    return ""


def _decompose(syllable: str) -> tuple[int, int, int]:
    """한글 음절 하나를 (초성, 중성, 종성) 인덱스로 나눈다."""
    code = ord(syllable) - _SYLLABLE_FIRST
    return code // 588, (code % 588) // 28, code % 28


def _romanize_syllable(syllable: str, following: str, prev_final: int) -> str:
    """한글 음절 하나를 로마자로 옮긴다.

    ``following``은 바로 뒤 음절이다(음절이 아니거나 없으면 빈 문자열). ``prev_final``은
    앞 음절의 받침 인덱스다. 첫소리는 앞 음절과의 경계에서만, 받침은 뒤 음절과의 경계에서만
    소리가 달라지므로 규칙이 두 번 적용되지 않는다. 연음으로 넘어가는 소리는 앞 음절이
    받침 쪽에서만 내고, 뒤 음절은 첫소리 ``ㅇ``에서 그 소리를 다시 만들지 않는다
    (``물이`` → ``muri``). 고유어에서 ``ㄴ``이 덧나는 경우(``한글`` → ``hangeul``)는
    표기에 반영하지 않는다.
    """
    initial, medial, final = _decompose(syllable)
    # 첫소리: 앞 음절 받침과 합쳐지면 첫소리를 내지 않는다. 그 소리는 앞 음절이 낸다.
    lead = _INITIAL[initial]
    absorbed = prev_final == 27 and initial in _HIEUH_ABSORBED_INITIALS
    if absorbed:
        lead = ""
    elif initial == _INITIAL_IEUNG:
        # 연음으로 넘어온 소리는 앞 음절 받침 쪽(`_vowel_final_sound`)이 이미 냈다.
        lead = _linked_initial(prev_final, medial)
    elif _liquidizes(prev_final, initial):
        # 유음화: 첫소리 ``ㄹ``은 앞 받침 ``ㄹ``과 합쳐지지 않고 ``l`` 하나로 적는다.
        lead = "l"
    elif _nasalizes(prev_final, initial):
        lead = "n" if initial == _INITIAL_NIEUN else "m"
    elif initial == _INITIAL_RIEUL and prev_final in _TO_NASAL_BEFORE_RIEUL:
        # ``ㄱ``/``ㅂ``/``ㅇ`` + ``ㄹ`` → 비음 + ``ㄴ``(``독립`` → ``dongnip``,
        # ``종로`` → ``jongno``). 받침 쪽 소리는 앞 음절이 낸다.
        lead = "n"

    head = f"{lead}{_MEDIAL[medial]}"
    tail = _FINAL[final]
    if not following:
        return f"{head}{tail}"
    next_initial, next_medial, _ = _decompose(following)

    # 받침: 뒤 음절 첫소리와의 경계 규칙만 적용한다. 첫소리 쪽은 뒤 음절이 처리한다.
    if next_initial == _INITIAL_IEUNG:
        # 구개음화: 받침 ``ㄷ``/``ㅌ`` + ``이``는 ``ji``/``chi`` 하나로 합쳐져 받침 소리를
        # 내지 않는다. 합친 소리는 다음 음절이 첫소리 쪽에서 낸다(``같이`` → ``gachi``).
        if final in (7, 25) and next_medial == _MEDIAL_I:
            return head
        # 모음 앞에서는 넘어가는 자음만 앞 음절이 내고, 넘어가지 않는 받침 자음은 소리를
        # 내지 않는다(``좋아`` → ``joa``, ``값이`` → ``gapsi``). 넘어가는 소리는 여기서만
        # 내므로 뒤 음절 첫소리와 겹치지 않는다(``물이`` → ``muri``, ``해오름`` → ``haeoreum``).
        return f"{head}{_vowel_final_sound(final)}"

    if _liquidizes(final, next_initial):
        # 유음화: ``신라`` → ``silla``, ``종로`` → ``jongno``. 받침 ``ㄴ`` 뒤 ``ㄹ``은
        # ``l``이 되지만, 받침 ``ㄹ`` 뒤 ``ㄴ``도 ``l``로 적어 겹자음을 만들지 않는다.
        return f"{head}l"

    if next_initial == _INITIAL_RIEUL and final in _TO_NASAL_BEFORE_RIEUL:
        # ``ㄱ``/``ㅂ``/``ㅇ`` + ``ㄹ`` → 비음 + ``ㄴ``(``독립`` → ``dongnip``).
        if final == 17:
            return f"{head}m"
        return f"{head}ng"

    if final == 27:
        # ``ㅎ`` + ``ㄱ``/``ㄷ``/``ㅈ`` → ``k``/``t``/``ch``(``좋고`` → ``joko``,
        # ``놓다`` → ``nota``). ``ㅎ`` + ``ㄴ`` → ``n``(``않다`` → ``anta``). 그 밖의
        # 첫소리 앞에서는 받침 ``ㅎ``을 ``t``로 적는다. 합쳐진 소리는 다음 음절이
        # 첫소리를 내지 않도록 그쪽에서 처리한다.
        if next_initial == _INITIAL_NIEUN:
            return f"{head}n"
        return f"{head}{_HIEUH_NEXT.get(next_initial, 't')}"

    if _nasalizes(final, next_initial):
        # 비음화: 받침 ``ㄱ``→``ng``, ``ㄷ``→``n``, ``ㅂ``→``m``(``백마`` → ``baengma``).
        # 받침 ``ㄱ`` + ``ㅎ``의 격음화는 표기에 반영하지 않는다(``묵호`` → ``Mukho``).
        return f"{head}{_NASALIZED_FINAL[final]}"

    return f"{head}{tail}"


def _is_syllable(ch: str) -> bool:
    return len(ch) == 1 and _SYLLABLE_FIRST <= ord(ch) <= _SYLLABLE_LAST


def _romanize(text: str) -> str:
    """한글 음절열 전체를 로마자로 옮긴다.

    받침이 다음 음절 첫소리 ``ㅇ`` 앞에서 넘어가는 연음 규칙을 비롯한 음절 경계 음운
    규칙을 적용한다. 한글 음절이 아닌 글자는 건너뛴다(호출자는 음절 덩어리 단위로 넘긴다).
    """
    pieces: list[str] = []
    length = len(text)
    prev_final = 0
    for index, ch in enumerate(text):
        if not _is_syllable(ch):
            continue
        nxt = text[index + 1] if index + 1 < length else ""
        following = nxt if _is_syllable(nxt) else ""
        pieces.append(_romanize_syllable(ch, following, prev_final))
        _, _, prev_final = _decompose(ch)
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
    raw = compose_hangul(raw)
    cleaned = _clean(raw)
    if not cleaned:
        cleaned = _fallback(raw, kind=kind)
    elif not cleaned[0].isalpha():
        prefix = "t" if kind == "table" else "c"
        cleaned = f"{prefix}_{cleaned}"

    base = _truncate_base(cleaned, MAX_IDENT_BYTES)

    # SQLite·DuckDB와 같게 ASCII 대문자만 소문자로 접어 충돌을 비교한다(`Email`/`email`).
    taken = {ascii_lower(name) for name in used}
    candidate = base
    suffix = 2
    while ascii_lower(candidate) in taken:
        tail = f"{_SEPARATOR}{suffix}"
        trimmed = _truncate_base(base, MAX_IDENT_BYTES - len(tail))
        if not trimmed:
            fallback = _fallback(raw, kind=kind)
            trimmed = _truncate_base(fallback, MAX_IDENT_BYTES - len(tail))
        candidate = f"{trimmed}{tail}"
        suffix += 1
    used.add(candidate)
    return candidate
