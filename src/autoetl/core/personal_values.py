"""값의 모양으로 사람 이름과 한국 주소를 알아본다.

제목이 `고객`·`담당`·`배송지`여도 이름이나 주소가 들었는지는 값을 봐야 안다. `고객`에는
회사 이름이, `담당`에는 부서가 들기도 한다. 낱말 하나만 보면 `이용자`나 `소나무`도 이름처럼
보이므로 열 전체의 비율로 판단한다.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Iterable, Sequence

from autoetl.core.english_names import english_name_in
from autoetl.core.header_rows import names_personal_data

MOSTLY = 0.6
"""서로 다른 값 가운데 이만큼이 이름이나 주소로 보이면 그 열로 본다."""

PARTLY = 0.2
"""제목이 사람을 가리키는 열에는 회사 이름도 섞이므로, 이름이 여럿이면 이만큼이어도 된다."""

SEVERAL = 3
"""우연히 이름처럼 보이는 낱말 한두 개로 판단하지 않게 하는 값의 수."""

FEW_WORDS = 6
"""한글 낱말이 이보다 많은 칸은 문장으로 본다. 문장에는 이름처럼 보이는 낱말이 흔하다."""

# 많이 쓰는 성씨. 기·제·은처럼 드물면서 다른 낱말의 첫 글자로 흔한 성은 뺐다.
_SURNAMES = frozenset(
    "김이박최정강조윤장임한오서신권황안송류유전홍고문양손배백허남심노하곽성차주우구민나진지엄채원천"
    "방공현함변염여추도소석선설마길연위표명"
)
_LONG_SURNAMES = ("남궁", "황보", "제갈", "선우", "독고", "사공", "서문")
# 이름의 가운데 글자와 끝 글자로 쓰는 글자
_MIDDLE_LETTERS = frozenset(
    "가갑강건겨경계고관광교구국권귀규균근금기길끝나난남노누다단달담대덕도동두득라래련로록루륜리린마"
    "막만말맹명모몽묘무문미민바방배백범벼별병보복봄봉부분비빈빛사삼상새샛생서석선설섭성세소솔송수숙"
    "순슬승시신쌍아안애양억언엄여연영예오옥온완왕외요용우운웅원월유윤율은을응의이익인일임자잔장재점"
    "정제조종주준중지진차찬창채천철청초춘충치칠태택판평푸필하학한해행향헌혁현형혜호홍화환효후훈휘흥"
    "희힘"
)
_LAST_LETTERS = frozenset(
    "갑강건걸결겸경곤관광교구국권규균근금기길나남내녀늘다단달담대덕도돈돌동두득든들디라락란람랑래련"
    "렬령례로록롬롱룡루룬률름리린림립마만망매명모목무묵문미민배백범벽별병복봄봉분비빈빛삼상새서석선"
    "설섭성세셉소솔솜송수숙순슬승식신실심아안애양언업엘연열엽영예오옥온완용우욱운울웅원월유윤율융은"
    "을음의이익인일임자재전정제조종주준중지진찬창채천철춘출탁태택팔표필하학한해향헌혁현협형혜호홍화"
    "환효후훈휘흠희"
)
# 이름과 모양이 같은 낱말에 많은 끝 글자. `연희동`·`송정리`·`강남로`와 `이용자`·`공무원`·`신청인`
_WORD_ENDINGS = ("동리구도로길", "자원인")
_RANK = (
    "(?:사원|주임|대리|[과차부팀실점소사원회]장|본부장|지점장|센터장"
    "|이사|상무|전무|대표|교수|강사|기사|선생|매니저)님?"
)
_RANK_RE = re.compile(_RANK)
# 이름에 붙여 적은 직급: `홍길동과장`, `홍길동선생님`
_NAME_WITH_RANK_RE = re.compile(f"([가-힣]{{2,}}?){_RANK}")
# 이름에 붙이거나 띄어 적는 말: `홍길동님`, `홍길동 씨`, `홍길동외 2명`
_AFTER_NAME = ("님", "씨", "외")
# 이름과 함께 적는 소속과 사람 수: `영업1팀 홍길동`, `홍길동 외 2명`
_UNITS = ("팀", "부", "과", "실", "센터", "본부", "지점", "명")
# 이름의 끝 글자로는 흔하지만 `이용자`·`연구원`·`신청서` 같은 낱말의 끝에는 드문 글자. 줄이 적은
# 표에서는 이름 서너 개의 끝 글자가 우연히 같기도 하다.
_GIVEN_NAME_ENDINGS = frozenset("준윤현훈희영은연진우빈혁욱숙순철환섭경호석아린")
# 이름과 모양이 같은 열 제목의 끝 글자: `신청자`·`임직원`·`신청인`, `배우명`, `주치의`
_TITLE_ENDINGS = ("자", "원", "인", "명", "의")
# 끝 글자가 이름에도 흔한 열 제목. `지점장`·`조교수`처럼 직급으로 끝나는 것은 모양으로 안다.
_ROLE_TITLES = frozenset({"강사진", "강의진", "공연진", "임원진", "심사관", "조사관", "지휘관"})
_BETWEEN_PEOPLE_RE = re.compile("[,/·&;|]")
_WORD_RE = re.compile("[가-힣]+")

# 아직 정하지 않았거나 해당하지 않는다는 표시. 비율을 셀 때 뺀다.
_NOT_FILLED = frozenset(
    {
        "n/a",
        "na",
        "null",
        "none",
        "nan",
        "없음",
        "해당 없음",
        "해당없음",
        "미상",
        "미정",
        "미지정",
        "미배정",
        "공석",
        "기타",
        "본인",
    }
)

_PROVINCES = frozenset(
    {
        "서울",
        "부산",
        "대구",
        "인천",
        "광주",
        "대전",
        "울산",
        "세종",
        "경기",
        "강원",
        "충북",
        "충남",
        "전북",
        "전남",
        "경북",
        "경남",
        "제주",
    }
)
_LOT_NUMBER_RE = re.compile(r"산?\d+(?:-\d+)?(?:번지)?")
# 길 이름과 띄어 적은 갈래 길: `가상로 3길 12`, `가상로 12번길 3`, `가상로 3가길 5`
_BRANCH_ROAD_RE = re.compile(r"\d+[가-힣]?길[\d-]*")
# 번지 앞에 띄어 적는 말: `예시리 산 1-2`, `가상대로 지하 12`
_BEFORE_NUMBER = frozenset({"산", "지하"})
_ROOM_RE = re.compile(r"\d(?:호|층|번지)(?![가-힣])")


def _without_rank(word: str) -> str:
    """`홍길동과장`, `홍길동님`처럼 이름에 붙인 직급과 높임말을 뗀다."""
    ranked = _NAME_WITH_RANK_RE.fullmatch(word)
    if ranked is not None and len(ranked[1]) > 2:
        return ranked[1]
    return word[:-1] if len(word) >= 4 and word.endswith(_AFTER_NAME) else word


def _is_name(word: str) -> bool:
    """`홍길동`, `남궁길동`, `홍길동님`, `홍과장`처럼 한 사람을 적은 낱말인지 본다."""
    if word[0] in _SURNAMES and _RANK_RE.fullmatch(word[1:]) is not None:
        return True
    word = _without_rank(word)
    if len(word) == 3:
        has_surname = word[0] in _SURNAMES
    else:
        has_surname = len(word) == 4 and word.startswith(_LONG_SURNAMES)
    return has_surname and word[-2] in _MIDDLE_LETTERS and word[-1] in _LAST_LETTERS


def _name_in(person: str) -> str | None:
    """글에서 첫 이름을 찾는다. 이름과 직급·소속 말고 다른 말이 있으면 없는 것이다."""
    words = person.split()
    # `홍 길동`, `홍 길 동`, `홍 과장님`
    while len(words) > 1 and len(words[0]) < 3 and 1 in {len(words[0]), len(words[1])}:
        words[:2] = [words[0] + words[1]]
    name = None
    for word in words:
        if _is_name(word):
            name = name or word
        elif _RANK_RE.fullmatch(word) is None and not word.endswith(_UNITS + _AFTER_NAME):
            return None
    return name


def korean_name_in(value: str) -> str | None:
    """`홍길동`, `홍 길동`, `영업팀 홍길동 과장(휴직)`, `홍길동, 김길동`에서 첫 이름을 찾는다."""
    first = None
    for person in _BETWEEN_PEOPLE_RE.split(value.partition("(")[0]):
        name = _name_in(person)
        if name is None and person.strip():
            return None
        first = first or name
    return first


def _name_anywhere_in(value: str) -> str | None:
    """`한빛상사 홍길동`, `영업1팀(홍길동)`처럼 회사나 부서 옆에 적은 이름과 영어 이름도 찾는다."""
    words = _WORD_RE.findall(value)
    name = next(filter(_is_name, words), None) if len(words) <= FEW_WORDS else None
    return korean_name_in(value) or name or english_name_in(value)


def _person_in(value: str) -> str | None:
    """한글 이름이나, 두 낱말 이상의 영어 이름만 적은 칸에서 이름을 찾는다."""
    if (name := korean_name_in(value)) is not None or " " not in value.strip():
        return name
    return english_name_in(value, about_people=False)


def _has_street_number(words: Sequence[str]) -> bool:
    """`가상로 12`, `가상로 12길 3`, `우동 123-4`처럼 길이나 동네에 번호가 있는지 본다."""
    for word, following, third in zip(words, [*words[1:], ""], [*words[2:], "", ""], strict=False):
        street = word.rstrip("0123456789-")
        if len(street) < 2 or street[0].isdecimal() or street[-1] not in "로길동리가":
            continue
        # 길 이름에는 번호를 붙여 적기도 한다: `가상로12`
        if word != street and street[-1] in "로길":
            return True
        if street[-1] == "로" and _BRANCH_ROAD_RE.fullmatch(following):
            return True
        if _LOT_NUMBER_RE.fullmatch(third if following in _BEFORE_NUMBER else following):
            return True
    return False


def is_korean_address(value: str) -> bool:
    """`서울시 강남구 가상로 12`, `부산 우동 123-4`처럼 지역과 번지를 함께 적은 주소인지 본다."""
    words = value.replace(",", " ").split()
    for index, word in enumerate(words):
        if word in _PROVINCES or (len(word) > 1 and word[-1] in "시도군구"):
            return _has_street_number(words[index + 1 :])
    return False


def is_part_of_address(value: str) -> bool:
    """지역 이름 없이 `가상로 12`나 `가상아파트 101동 1203호`만 적은 것도 주소로 본다."""
    return _has_street_number(value.replace(",", " ").split()) or _ROOM_RE.search(value) is not None


def _ending(name: str) -> str:
    """이름이 아닌 낱말은 이 글자로 몰린다. 영어는 성을 뺀 이름이 같은지를 본다."""
    if name.isascii():
        return name
    person = _without_rank(name)
    letters = next((letters for letters in _WORD_ENDINGS if person[-1] in letters), person[-1])
    # `김지원님`·`이정원씨`는 높임말이 사람이라는 근거다. `역삼동지점장`은 동네 이름이다.
    return name if person != name and letters != _WORD_ENDINGS[0] else letters


def is_filled(cell: str) -> bool:
    """값을 적은 칸인가. `-`, `없음`, `미정`처럼 비어 있다는 표시는 값이 아니다."""
    return any(map(str.isalnum, cell)) and cell.lower() not in _NOT_FILLED


def _different(values: Iterable[str]) -> set[str]:
    return set(filter(is_filled, (" ".join(value.split()) for value in values)))


def name_share(values: Iterable[str], *, about_people: bool) -> float:
    """이름이 든 열이면 서로 다른 값 가운데 이름의 비율, 아니면 0.

    `about_people`은 제목이 사람을 가리킨다는 뜻이다. 다른 제목이면 이름만 적은 칸이 여럿이어야
    한다. `이용자`·`소유자`·`공무원`이나 `방배동`·`송정리`처럼 끝 글자가 몰리면 이름이 아니다.
    `김하준`·`이민준`·`박예준`처럼 이름에 흔한 글자로 몰린 것은 이름으로 본다.
    """
    find_name = _name_anywhere_in if about_people else _person_in
    cells = _different(values)
    names = [name for name in map(find_name, cells) if name is not None]
    if not names:
        return 0.0
    share = len(names) / len(cells)
    if about_people and share >= MOSTLY:
        return share
    ((ending, same_ending),) = Counter(map(_ending, names)).most_common(1)
    spread = same_ending < SEVERAL or same_ending * 2 <= len(names)
    several = len(names) >= SEVERAL and (spread or ending in _GIVEN_NAME_ENDINGS)
    least = PARTLY if about_people else MOSTLY
    return share if several and share >= least else 0.0


def continues_names(first: str, below: Iterable[str]) -> bool:
    """첫 칸이 열 제목이 아니라, 아래 칸들처럼 사람 이름을 적은 자료인지 본다."""
    name = _person_in(first)
    if name is None or name.endswith(_TITLE_ENDINGS) or name in _ROLE_TITLES:
        return False
    if _RANK_RE.fullmatch(name[1:]) is not None:
        return False  # `지점장`·`위원장`은 `홍과장`과 모양이 같은 제목이다.
    return name_share([first, *below], about_people=False) > 0


def starts_with_a_person(first: Sequence[str], rows: Sequence[Sequence[str]]) -> bool:
    """이름만 적은 열이 있고, 첫 행의 그 칸도 제목이 아니라 이름인가. `rows`는 아래 행이다.

    첫 행에 `생년월일`이나 `전화번호`가 있으면 제목 줄이다. 그 제목을 잃으면 열을 가리지 못한다.
    """
    return not any(map(names_personal_data, first)) and any(
        continues_names(cell, (row[index] for row in rows if index < len(row)))
        for index, cell in enumerate(first)
    )


def address_share(values: Iterable[str], *, about_places: bool) -> float:
    """주소가 든 열이면 서로 다른 값 가운데 주소의 비율, 아니면 0.

    `about_places`는 제목이 배송지처럼 받는 곳을 가리킨다는 뜻이다.
    """
    is_address: Callable[[str], bool] = is_part_of_address if about_places else is_korean_address
    cells = _different(values)
    share = sum(map(is_address, cells)) / len(cells) if cells else 0.0
    return share if share >= MOSTLY else 0.0


__all__ = [
    "address_share",
    "continues_names",
    "is_filled",
    "is_korean_address",
    "is_part_of_address",
    "korean_name_in",
    "name_share",
    "starts_with_a_person",
]
