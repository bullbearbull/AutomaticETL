"""표의 위쪽 줄이 제목인지 자료인지 가리는 근거.

자료를 제목으로 보면 그 행이 사라지고 셀 값이 컬럼 이름이 된다. 제목을 자료로 보면 제목으로만 알 수
있는 생년월일과 계좌번호를 가리지 못한다. 네 경우를 가려낸다.

- 제목 줄이 없는 표: 첫 줄에 아래 자료와 모양이 같은 전화번호·이메일·날짜·코드가 있다.
- 첫 자료 줄의 날짜·숫자 칸에 '미정' 같은 글이 있는 CSV: 여러 줄 제목과 모양이 비슷하다. 여러 줄
  제목은 윗줄이 여러 열을 묶고('1분기') 아랫줄이 그 열들을 나눈다('매출', '이익'). 제목을 자료로
  보면 한 행이 더 저장될 뿐이므로, 둘째 줄부터는 제목이라는 근거가 있을 때만 제목으로 본다.
- 제목 칸을 합친 엑셀 표: 합친 칸 아랫줄은 흔히 제목이므로, 자료라는 근거가 있을 때만 자료로 본다.
- 열 제목 위에 다른 줄이 있는 표: 맨 윗줄이 문서 이름·작성일·묶음 제목이면 아래에서 제목을 찾는다.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping, Sequence
from datetime import date
from itertools import pairwise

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
_PERSONAL_TITLE_ENDINGS = (
    *("생년월일", "출생일", "생일", "주민번호", "등록번호", "여권번호", "면허번호", "카드번호"),
    *("계좌", "계좌번호", "전화", "전화번호", "휴대전화", "휴대폰", "휴대폰번호", "핸드폰"),
    *("핸드폰번호", "연락처", "이메일", "메일주소", "이메일주소"),
)
_PERSONAL_TITLE_TOKENS = frozenset(
    {
        *("birth", "birthday", "birthdate", "dob", "phone", "mobile", "tel", "telephone"),
        *("email", "account", "acct", "iban", "passport", "ssn", "rrn"),
    }
)
# 'no date'나 'call for price'는 값이 없다는 말이다.
_NOT_TITLE_TOKENS = frozenset({"no", "not", "for", "on", "to", "without", "call", "ask"})
_DATE_TITLE_RE = re.compile(r"[가-힣]{2,}일")  # 납기일, 입사일, 생년월일
_DATE_VALUE_ENDINGS = ("요일", "휴일", "휴무일", "말일", "종일", "당일", "익일", "내일", "영업일")

_IN_PARENTHESES_RE = re.compile(r"\([^()]*\)")
_ENGLISH_WORD_RE = re.compile(r"[A-Z]?[a-z]+|[A-Z]+")
_DIGITS_RE = re.compile(r"\d+")
_NUMBER_OR_AT_RE = re.compile(r"[\d@]")
_YEAR_RE = re.compile(r"(?:19|20)\d{2}")
_YEAR_PREFIX_RE = re.compile(r"^(?:19|20)\d{2}년?\s*")
_FULL_DATE_RE = re.compile(r"(?:19|20)\d{2}\s*[-./]\s*\d{1,2}\s*[-./]\s*\d{1,2}\.?")
_NUMBERED_TITLE_RE = re.compile(r"(?:Unnamed: |Column|Field|col_|열|필드)\d+")
"""다른 프로그램이 제목 없는 열에 붙인 이름."""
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


def _title_parts(text: str) -> tuple[str, list[str], str]:
    """괄호 속 설명을 뺀 제목을 띄어쓰기 없이 이은 글, 마지막을 뺀 영어 낱말들, 마지막 영어 낱말."""
    title = _IN_PARENTHESES_RE.sub("", text)
    *before, last = [word.lower() for word in _ENGLISH_WORD_RE.findall(title)] or [""]
    return "".join(title.split()), before, last


def _names_measure(text: str, *, dated: bool = True) -> bool:
    """날짜·숫자 열의 제목으로 쓰는 말('납기일', '판매 금액(원)', 'ORDER_DT')이나 단위인가."""
    if _bare(text) in _UNITS:
        return True
    measure_text = _YEAR_PREFIX_RE.sub("", text, count=1) if dated else text
    if _DIGITS_RE.search(measure_text):
        return False  # '24시간'은 값이다.
    compact, before, last = _title_parts(measure_text)
    if compact.endswith(_MEASURE_TITLE_ENDINGS):
        return True
    if _DATE_TITLE_RE.fullmatch(compact):
        return not compact.endswith(_DATE_VALUE_ENDINGS)
    if last == "no" and not before:
        return False
    return last in _MEASURE_TITLE_TOKENS and _NOT_TITLE_TOKENS.isdisjoint(before)


def names_personal_data(text: str) -> bool:
    """생년월일이나 전화번호처럼 개인정보 열의 제목으로 쓰는 말인가."""
    compact, before, last = _title_parts(text)
    if compact.rstrip("*0123456789").endswith(_PERSONAL_TITLE_ENDINGS):
        return True  # '생년월일*', '연락처2'
    return not _PERSONAL_TITLE_TOKENS.isdisjoint((*before, last)) and (
        _NOT_TITLE_TOKENS.isdisjoint(before)
    )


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
    *,
    dated: bool = True,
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
    if 2 * sum(_names_measure(text, dated=dated) for text in words.values()) > len(words):
        return True
    return _splits_groups(above, words)


def _is_value(text: str) -> bool:
    """제목으로 쓰지 않는 글인가. 날짜, 금액, 전화번호, 계좌번호는 숫자와 기호뿐이다."""
    return _code_shape(text) == "@" or (
        _DIGITS_RE.search(text) is not None and not any(map(str.isalpha, text))
    )


def _is_code_value(text: str) -> bool:
    """전화번호, 계좌번호, 날짜, 이메일인가. '1'이나 '2025-01'은 제목으로도 쓴다."""
    return _is_value(text) and (_code_shape(text) != "" or len(_DIGITS_RE.findall(text)) > 2)


def _is_year(text: str) -> bool:
    return _YEAR_RE.fullmatch(text) is not None


def is_full_date(text: str) -> bool:
    """연·월·일을 적은 글인가. 달력에 없는 날은 날짜로 보지 않는다."""
    if _FULL_DATE_RE.fullmatch(text) is None:
        return False
    year, month, day = (int(part) for part in re.findall(r"\d+", text))
    try:
        date(year, month, day)
    except ValueError:
        return False
    return True


def _is_year_title(text: str, index: int, data_rows: Sequence[Sequence[str]]) -> bool:
    """연도를 적은 제목인가. 네 자리 숫자가 있는 열의 연도는 값이다."""
    return _is_year(text) and not any(
        len(value) == 4 and value.isdecimal()
        for row in data_rows[:_COMPARED_ROWS]
        if (value := _cell(row, index).replace(",", ""))
    )


def _numbered_columns(data_rows: Sequence[Sequence[str]]) -> list[int]:
    """값에 대개 숫자나 `@`가 든 열. 제목에는 드물어, 이 열에 글만 있는 줄은 제목일 수 있다."""
    compared = data_rows[:_COMPARED_ROWS]
    columns: list[int] = []
    for index in range(max(map(len, compared), default=0)):
        values = [value for row in compared if (value := _cell(row, index))]
        numbered = sum(_NUMBER_OR_AT_RE.search(value) is not None for value in values)
        if 2 * numbered > len(values):
            columns.append(index)
    return columns


def _filled(row: Sequence[str]) -> list[int]:
    """글이 있는 칸. 묶음 제목을 열마다 되풀이해 적었으면 맨 왼쪽 칸만 센다."""
    texts = [cell.strip() for cell in row]
    return [
        index
        for index, text in enumerate(texts)
        if text and (index == 0 or text != texts[index - 1])
    ]


def _is_note(line: Sequence[str], columns: Sequence[int]) -> bool:
    """`columns`의 열마다 제목이나 값을 적은 줄이 아니라, 문서 이름이나 작성일을 적은 줄인가."""
    filled = [index for index in _filled(line) if not _NUMBERED_TITLE_RE.fullmatch(line[index])]
    texts = [line[index] for index in filled if index in columns]
    if len(filled) < 2 or 2 * len(texts) <= len(columns):
        return True
    # '계좌번호, 110-22-333, 예금주, 이름'처럼 표를 설명하는 줄. 자료 행은 `columns`에 숫자가 많다.
    numbered = sum(_NUMBER_OR_AT_RE.search(text) is not None for text in texts)
    return 2 * numbered < len(columns) and any(_is_code_value(cell.strip()) for cell in line)


def _has_title_words(cells: Mapping[int, str], columns: Sequence[int]) -> bool:
    """`columns`에 숫자 없이 적은 글이나 '1월', '2월'처럼 나란히 센 글이 둘 이상인가."""
    shapes = {index: _DIGITS_RE.sub("0", text) for index, text in cells.items()}
    words = [
        index
        for index in columns
        if (shape := shapes.get(index))
        and ("0" not in shape or shape in (shapes.get(index - 1), shapes.get(index + 1)))
    ]
    return len(words) > 1


def _divides_groups(above: Sequence[Sequence[str]], cells: Mapping[int, str]) -> bool:
    """`above`의 제목마다 `cells`의 여러 열을 묶고, 묶인 열의 글이 서로 다른가.

    아래 칸이 비었거나 같은 글이면 세로로 합친 제목이라 괜찮다. 한 칸에만 글이 있는 줄은 문서
    이름이나 단위라서 보지 않는다.
    """
    lines = [line for line in above if len(_filled(line)) > 1]
    texts = [cell.strip() for line in lines for cell in line]
    if any(_is_value(text) and not _is_year(text) for text in texts):
        return False
    groups: dict[tuple[str, ...], list[str]] = {}
    for index, text in cells.items():
        groups.setdefault(tuple(_title_over(line, index) for line in lines), []).append(text)
    return all(
        len(set(names)) == len(names) and (len(names) > 1 or not any(titles) or names[0] in titles)
        for titles, names in groups.items()
    )


def _reads_as_record(line: Sequence[str]) -> bool:
    """글과 값이 섞인 자료 줄인가. '1, 2, 3'처럼 수만 적은 번호 줄은 아니다."""
    texts = [text for cell in line if (text := cell.strip())]
    values = sum(_is_value(text) and not _is_year(text) for text in texts)
    return 0 < values < len(texts)


def _no_values_around(
    values: Sequence[str], others: Sequence[Sequence[str]], data_rows: Sequence[Sequence[str]]
) -> bool:
    """개인정보 이름이 적힌 줄과 그 위 줄에 자료로 볼 값이 없는가."""
    return not any(map(_is_code_value, values)) and not any(
        holds_codes(dict(enumerate(line)), data_rows)
        or (len(others) > 1 and _reads_as_record(line))
        for line in others
    )


def names_columns(
    above: Sequence[Sequence[str]],
    cells: Mapping[int, str],
    data_rows: Sequence[Sequence[str]],
    *,
    dated: bool = True,
) -> bool:
    """열 제목이 아닌 줄 `above` 아래에서 `cells`(열 번호 → 글)가 열 제목을 적은 줄인가.

    잘못 보면 `above`의 진짜 제목과 자료 한 행이 사라진다. 그래서 자료에 숫자가 있는 열의 절반
    이상에 글이 있고, 그 글이 제목에 쓰는 말이거나 `above`가 묶음 제목뿐일 때만 그렇다고 본다.
    `전화번호`와 `생년월일`을 함께 적은 줄은 자료일 리 없으므로, `above`가 `열1`, `열2`처럼 뜻 없는
    제목이어도 그 아래 줄을 제목으로 본다.
    """
    columns = _numbered_columns(data_rows)
    words = [cells[index] for index in columns if index in cells and not is_undecided(cells[index])]
    if not words or 2 * len(words) < len(columns) or resembles_data(cells, data_rows):
        return False
    values = [
        text
        for index, text in cells.items()
        if _is_value(text)
        and not _is_year_title(text, index, data_rows)
        and not (dated and is_full_date(text))
    ]
    others = [line for line in above if not _is_note(line, columns)]
    personal = sum(map(names_personal_data, words))
    if personal > 1 or (personal and not others):
        return _no_values_around(values, others, data_rows)
    if values:
        return False
    if not others and 2 * sum(_names_measure(w, dated=dated) for w in words) > len(words):
        return True
    if not any(map(_filled, above)):
        return True
    # 제목 칸이 하나 빈 두 열짜리 표와 문서 이름이 있는 표는 가릴 수 없다.
    return len(cells) > 2 and _has_title_words(cells, columns) and _divides_groups(above, cells)


def first_title_line(
    above: Sequence[Sequence[str]], cells: Mapping[int, str], *, dated: bool = True
) -> int:
    """`above` 아래의 `cells`가 열 제목일 때 제목이 시작하는 줄의 번호.

    세로로 합친 제목은 묶음 제목 줄에 있으므로 그 줄부터 센다. 바로 윗줄이 다른 말로 적은 열
    제목이면 그 줄도 넣고, 문서 이름이나 작성일은 넣지 않는다. 제목이 빈 열 위의 글은 '작성자' 옆에
    적은 이름일 수 있으므로, 제목에 쓰는 말이 아니면 그 줄을 넣지 않는다.
    """
    lines = [number for number, line in enumerate(above) if len(_filled(line)) > 1]
    if lines and _divides_groups(above, cells):
        return lines[0]
    texts = {index: text for index, cell in enumerate(above[-1]) if (text := cell.strip())}
    untitled = [text for index, text in texts.items() if index not in cells]
    if (
        2 * (len(texts) - len(untitled)) > len(cells)
        and not any(map(_is_value, texts.values()))
        and all(_names_measure(text, dated=dated) or names_personal_data(text) for text in untitled)
    ):
        return len(above) - 1
    return len(above)


def column_titles(rows: Sequence[Sequence[str]]) -> list[list[str]]:
    """제목 줄들에서 열마다 그 열의 제목을 아랫줄부터 모은다. 여러 열을 묶는 윗줄 제목은 뺀다."""
    *upper, last = rows
    titles = [[text] if (text := cell.strip()) else [] for cell in last]
    titled = {index for index, found in enumerate(titles) if found}
    for row in reversed(upper):
        filled = [index for index in _filled(row) if index < len(last)]
        for index, following in pairwise([*filled, len(last)]):
            if titled.isdisjoint(range(index + 1, following)):
                titles[index].append(row[index].strip())
        titled.update(filled)
    return titles


def mostly_untitled(titles: Sequence[Sequence[str]], data_rows: Sequence[Sequence[str]]) -> bool:
    """값이 있는 열의 절반 이상에 제목이 없는가. 진짜 제목을 자료로 읽었을 수 있다."""
    compared = data_rows[:_COMPARED_ROWS]
    used = [index for index in range(len(titles)) if any(_cell(row, index) for row in compared)]
    return 0 < len(used) <= 2 * sum(not titles[index] for index in used)


__all__ = [
    "column_titles",
    "continues_titles",
    "first_title_line",
    "holds_codes",
    "is_full_date",
    "is_undecided",
    "mostly_untitled",
    "names_columns",
    "names_personal_data",
    "resembles_data",
]
