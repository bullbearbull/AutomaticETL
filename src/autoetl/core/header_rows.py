"""표의 위쪽 줄이 제목인지 자료인지 가리는 근거.

자료를 제목으로 보면 그 행이 사라지고 셀 값이 컬럼 이름이 된다. 세 경우를 가려낸다.

- 제목 줄이 없는 표: 첫 줄에 아래 자료와 모양이 같은 전화번호·이메일·날짜·코드가 있다.
- 첫 자료 줄의 날짜·숫자 칸에 '미정' 같은 글이 있는 CSV: 여러 줄 제목과 모양이 비슷하다. 여러 줄
  제목은 윗줄이 여러 열을 묶고('1분기') 아랫줄이 그 열들을 나눈다('매출', '이익'). 제목을 자료로
  보면 한 행이 더 저장될 뿐이므로, 둘째 줄부터는 제목이라는 근거가 있을 때만 제목으로 본다.
- 제목 칸을 합친 엑셀 표: 합친 칸 아랫줄은 흔히 제목이므로, 자료라는 근거가 있을 때만 자료로 본다.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping, Sequence

_UNDECIDED_WORDS = frozenset(
    {
        *("미정", "미확인", "미입력", "미기재", "미지정", "미배정", "모름", "확인중"),
        *("협의", "협의중", "별도", "별도문의", "별도협의", "해당사항없음"),
        *("추후", "추후공지", "추후결정", "추후협의"),
        *("tbd", "tba", "tbc", "unknown", "pending"),
    }
)
_MEASURE_TITLE_ENDINGS = (
    *("날짜", "일자", "일시", "시각", "시간", "기간", "생일", "연도", "년도", "연월", "년월"),
    *("금액", "총액", "잔액", "세액", "가액", "매출액", "가격", "단가", "원가", "정가", "판매가"),
    *("공급가", "비용", "요금", "수수료", "급여", "연봉", "월급", "시급", "매출", "매입", "이익"),
    *("수량", "용량", "중량", "사용량", "생산량", "판매량", "재고량", "거래량", "강수량"),
    *("개수", "건수", "횟수", "점수", "일수", "층수", "인원", "인원수", "인구", "인구수"),
    *("가구수", "세대수", "합계", "총계", "소계", "누계", "평균", "비율", "세율", "할인율"),
    *("증감", "증감률", "증가율", "나이", "연령", "번호", "순번", "순위", "코드", "위도", "경도"),
    *("좌표", "면적", "무게", "체중", "신장", "길이", "높이", "기온", "온도", "습도"),
)
_MEASURE_TITLE_TOKENS = frozenset(
    {
        *("date", "dt", "day", "month", "year", "time", "datetime", "timestamp", "hours"),
        *("duration", "id", "no", "number", "num", "seq", "code", "cd", "rank", "age"),
        *("amount", "amt", "price", "cost", "fee", "pay", "salary", "wage", "tax", "balance"),
        *("sales", "revenue", "profit", "qty", "quantity", "count", "cnt", "total", "subtotal"),
        *("sum", "rate", "ratio", "percent", "percentage", "average", "avg", "score"),
        *("weight", "height", "length", "width", "area", "volume"),
        *("lat", "lon", "lng", "latitude", "longitude"),
    }
)
_UNITS = frozenset(
    {
        *("원", "천원", "만원", "백만원", "억원", "달러", "%"),
        *("명", "세", "가구", "개", "건", "회", "점"),
        *("kg", "톤", "mm", "cm", "km", "㎡", "㎢", "㎥", "ha", "℃", "°c"),
    }
)
# 'no date'나 'call for price'는 값이 없다는 말이다.
_NOT_TITLE_TOKENS = frozenset({"no", "not", "for", "on", "to", "without", "call", "ask"})
_DATE_TITLE_RE = re.compile(r"[가-힣]{2,}일")  # 납기일, 입사일, 생년월일
_DATE_VALUE_ENDINGS = ("요일", "휴일", "휴무일", "말일", "종일", "당일", "익일", "내일", "영업일")

_IN_PARENTHESES_RE = re.compile(r"\([^()]*\)")
_ENGLISH_WORD_RE = re.compile(r"[A-Z]?[a-z]+|[A-Z]+")
_DIGITS_RE = re.compile(r"\d+")
_LONGEST_NUMBER_TITLE = 8
"""숫자만 적은 칸은 이보다 길어야 번호로 본다. '20250101'까지는 제목으로도 쓴다."""
_MIN_CODE_DIGITS = 7
"""글자 없이 숫자와 기호만 적은 칸을 번호로 볼 자릿수. '09:00'은 제목으로도 쓴다."""
_COMPARED_ROWS = 200


def _bare(text: str) -> str:
    """띄어쓰기와 바깥 괄호를 빼고 소문자로 바꾼 글."""
    return "".join(text.split()).strip("()[]").lower()


def is_undecided(cell: str) -> bool:
    """날짜나 숫자가 아직 없다는 말인가."""
    return _bare(cell) in _UNDECIDED_WORDS


def _cell(row: Sequence[str], index: int) -> str:
    return row[index].strip() if index < len(row) else ""


def _code_shape(text: str) -> str:
    """이메일·번호·날짜·코드의 모양('010-1234-5678' → '0-0-0', 'A-1000' → 'A-0'). 아니면 빈 글자."""
    name, _, domain = text.partition("@")
    if name and "." in domain and len(text.split()) == 1:
        return "@"
    if text.isdecimal():
        return "0" * len(text) if len(text) > _LONGEST_NUMBER_TITLE else ""
    digits = sum(map(len, _DIGITS_RE.findall(text)))
    enough = 1 if any(map(str.isalpha, text)) else _MIN_CODE_DIGITS
    return _DIGITS_RE.sub("0", text) if digits >= enough else ""


def holds_codes(cells: Mapping[int, str], data_rows: Sequence[Sequence[str]]) -> bool:
    """`cells`(열 번호 → 글)에 아래 자료의 절반 이상과 모양이 같은 번호나 이메일이 있는가."""
    compared = data_rows[:_COMPARED_ROWS]
    for index, text in cells.items():
        if shape := _code_shape(text.strip()):
            below = [_code_shape(value) for row in compared if (value := _cell(row, index))]
            if below and 2 * below.count(shape) >= len(below):
                return True
    return False


def resembles_data(cells: Mapping[int, str], data_rows: Sequence[Sequence[str]]) -> bool:
    """자료라는 근거가 있는가. 아래 자료의 같은 열에 또 나오는 글도 제목이 아니라 값이다."""
    return holds_codes(cells, data_rows) or any(
        text.strip() and _cell(row, index) == text.strip()
        for row in data_rows[:_COMPARED_ROWS]
        for index, text in cells.items()
    )


def _names_measure(text: str) -> bool:
    """날짜·숫자 열의 제목으로 쓰는 말('납기일', '판매 금액(원)', 'ORDER_DT')이나 단위인가."""
    if _bare(text) in _UNITS:
        return True
    if _DIGITS_RE.search(text):
        return False  # '24시간'은 값이다.
    title = _IN_PARENTHESES_RE.sub("", text)
    compact = "".join(title.split())
    if compact.endswith(_MEASURE_TITLE_ENDINGS):
        return True
    if _DATE_TITLE_RE.fullmatch(compact):
        return not compact.endswith(_DATE_VALUE_ENDINGS)
    *before, last = [word.lower() for word in _ENGLISH_WORD_RE.findall(title)] or [""]
    if last == "no" and not before:
        return False
    return last in _MEASURE_TITLE_TOKENS and _NOT_TITLE_TOKENS.isdisjoint(before)


def _lacks_labels(
    cells: Mapping[int, str], measures: Collection[int], data_rows: Sequence[Sequence[str]]
) -> bool:
    """날짜·숫자 열에만 글이 있는가. 자료 행이면 이름이나 번호를 적은 칸이 있다."""
    if any(index not in measures for index in cells):
        return False
    labelled = sum(
        any(cell.strip() and index not in measures for index, cell in enumerate(row))
        for row in data_rows
    )
    return 2 * labelled > len(data_rows)


def _title_over(row: Sequence[str], index: int) -> str:
    """`index` 열을 묶는 제목. 합친 칸은 맨 왼쪽 열에만 글이 남는다."""
    return next((text for cell in reversed(row[: index + 1]) if (text := cell.strip())), "")


def _splits_groups(above: Sequence[Sequence[str]], words: Mapping[int, str]) -> bool:
    """윗줄이 한 이름으로 묶은 열들에만 글이 있고, 그 글로 묶인 열이 나뉘는가."""
    groups: dict[tuple[str, ...], set[str]] = {}
    for index, text in words.items():
        groups.setdefault(tuple(_title_over(row, index) for row in above), set()).add(text)
    return all(len(names) > 1 for names in groups.values())


def continues_titles(
    above: Sequence[Sequence[str]],
    cells: Mapping[int, str],
    measures: Collection[int],
    data_rows: Sequence[Sequence[str]],
) -> bool:
    """제목 줄 `above` 다음 줄도 제목인가.

    `cells`는 그 줄의 글(열 번호 → 글), `measures`는 날짜·숫자 열의 번호, `data_rows`는 자료가
    확실한 아래쪽 행이다. 날짜·숫자 열에 글이 있는 줄만 물어야 한다.
    """
    if resembles_data(cells, data_rows):
        return False
    first = min(cells)
    if cells[first] == next((title for row in reversed(above) if (title := _cell(row, first))), ""):
        return True  # 세로로 합친 제목을 줄마다 되풀이해 적은 파일이다.
    if _lacks_labels(cells, measures, data_rows):
        return True
    words = {index: text for index, text in cells.items() if index in measures}
    if 2 * sum(map(_names_measure, words.values())) > len(words):
        return True
    return _splits_groups(above, words)


__all__ = ["continues_titles", "holds_codes", "is_undecided", "resembles_data"]
