"""문서의 첫 줄과 적힌 말만으로 종류와 날짜를 정하는 규칙. AI 없이도 언제나 같은 답이 나온다.

규칙이 정한 것은 AI에게 묻지 않는다. 조금이라도 모호하면 정하지 않고 비워 둔다.
"""

from __future__ import annotations

import contextlib
import re
import unicodedata
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import date
from types import MappingProxyType

OTHER = "other"


@dataclass(frozen=True)
class DocumentType:
    """문서의 종류 하나. ``endings``는 제목이 이렇게 끝나면 이 종류라는 말이다."""

    label: str
    meaning: str
    endings: tuple[str, ...] = ()


#: 고를 수 있는 문서의 종류.
DOCUMENT_TYPES: Mapping[str, DocumentType] = MappingProxyType(
    {
        "contract": DocumentType(
            "계약서",
            "여러 쪽이 서로 지킬 조건을 정하고 서명하는 문서",
            ("계약서", "약정서", "협약서", "합의서"),
        ),
        "quote": DocumentType(
            "견적서", "물건이나 일의 값을 미리 알려 주는 문서", ("견적서", "quotation")
        ),
        "invoice": DocumentType(
            "세금계산서·영수증",
            "돈을 청구하거나 치른 것을 증명하는 문서",
            ("세금계산서", "영수증", "청구서", "invoice", "receipt"),
        ),
        "minutes": DocumentType(
            "회의록", "회의에서 나눈 이야기와 정한 것을 적은 문서", ("회의록", "meetingminutes")
        ),
        "report": DocumentType(
            "보고서", "조사하거나 한 일의 결과를 정리해 알리는 문서", ("보고서",)
        ),
        "resume": DocumentType(
            "이력서",
            "한 사람의 학력과 경력을 적은 문서",
            ("이력서", "경력기술서", "curriculumvitae"),
        ),
        "official_letter": DocumentType(
            "공문",
            "기관이나 회사가 다른 곳에 보내는 격식을 갖춘 문서. 수신, 제목, 시행 번호가 있음",
        ),
        "policy": DocumentType(
            "사내 규정",
            "회사나 기관의 구성원이 지킬 규칙을 적은 문서",
            ("규정", "내규", "취업규칙", "지침"),
        ),
        "manual": DocumentType(
            "설명서",
            "제품이나 프로그램을 쓰는 방법을 알려 주는 문서",
            ("설명서", "매뉴얼", "usermanual", "userguide"),
        ),
        "letter": DocumentType("편지·메일", "한 사람이 다른 사람에게 쓴 글"),
    }
)
_OTHER_LABEL = "그 밖의 문서"

_LONGEST_TITLE = 40
_LINES_BEFORE_TITLE = 5
_MAIL_LINES = 8
_MARKS_RE = re.compile(r"[\s|#*_<>\[\]()「」『』【】〈〉《》·:\-]+")
_SENDER_RE = re.compile(r"(?:보낸\s?사람|from)\s?:", re.IGNORECASE)
_RECEIVER_RE = re.compile(r"(?:받는\s?사람|to)\s?:", re.IGNORECASE)

# 앞뒤에 숫자가 이어지면 전화번호나 문서 번호의 일부일 수 있다.
_DATE_RE = re.compile(
    r"(?<![\d.\-/])(\d{4})(?:\s?년\s?|\s?[.\-/]\s?)(\d{1,2})(?:\s?월\s?|\s?[.\-/]\s?)(\d{1,2})"
    r"(?![\d\-/])(?:\s?일)?"
)
_DATE_LABEL_RE = re.compile(
    r"(?:(?:작성|견적|발행|발급|시행|계약|체결|보고|거래|점검)\s?)?(?:일자|일시|날짜)"
    r"|(?:작성|견적|발행|발급|시행|계약|체결|보고|거래|점검)\s?일"
    r"|date",
    re.IGNORECASE,
)
_BIRTH_RE = re.compile(r"생년월일|생일|출생|birth", re.IGNORECASE)
# 한 줄에 여러 칸이 있으면 칸마다 본다.
_CELL_RE = re.compile(r"\s\s+|[\t|]|\s/\s")


def type_label(key: str) -> str:
    """사람에게 보일 종류의 이름."""
    return DOCUMENT_TYPES[key].label if key in DOCUMENT_TYPES else _OTHER_LABEL


def type_key(said: str) -> str | None:
    """종류의 이름이나 열쇠를 열쇠로 바꾼다. 없는 종류면 ``None``."""
    wanted = _squeezed(said)
    for key in (*DOCUMENT_TYPES, OTHER):
        if wanted in {_squeezed(key), _squeezed(type_label(key))}:
            return key
    return None


def _squeezed(line: str) -> str:
    """빈칸과 꾸미는 글자를 뺀 줄. `견 적 서`는 `견적서`가 된다."""
    return _MARKS_RE.sub("", unicodedata.normalize("NFKC", line)).casefold()


def text_lines(text: str) -> list[str]:
    """글이 든 줄만."""
    return [line.strip() for line in text.splitlines() if _squeezed(line)]


def _titled(title: str, *, exactly: bool) -> str | None:
    for key, kind in DOCUMENT_TYPES.items():
        for ending in kind.endings:
            if title == ending or (not exactly and title.endswith(ending)):
                return key
    return None


def type_by_rule(text: str) -> str | None:
    """첫 줄의 제목이나 보낸 사람·받는 사람 줄로 정한 종류. 모호하면 ``None``."""
    lines = text_lines(text)
    titles = [_squeezed(line) for line in lines[:_LINES_BEFORE_TITLE]]
    if titles and len(titles[0]) <= _LONGEST_TITLE and (key := _titled(titles[0], exactly=False)):
        return key
    # 회사 이름이 먼저 나오는 문서는 그 아래에 종류만 적은 줄이 있다.
    found = {key for title in titles[1:] if (key := _titled(title, exactly=True))}
    if len(found) == 1:
        return found.pop()
    top = lines[:_MAIL_LINES]
    is_mail = any(map(_SENDER_RE.match, top)) and any(map(_RECEIVER_RE.match, top))
    return "letter" if is_mail else None


@dataclass(frozen=True)
class FoundDate:
    """글에 적힌 날짜 하나. ``line``은 그 날짜가 적힌 줄이다."""

    value: str
    line: str
    # `작성일`처럼 이 문서의 날짜라고 적혀 있는지.
    labelled: bool


def _dates_in(line: str) -> Iterator[FoundDate]:
    for cell in _CELL_RE.split(line):
        for match in _DATE_RE.finditer(cell):
            before = cell[: match.start()].strip(" :*[(-")
            if _BIRTH_RE.search(before):
                continue
            # `2031-02-30`처럼 없는 날은 담지 않는다.
            with contextlib.suppress(ValueError):
                value = date(*map(int, match.groups())).isoformat()
                yield FoundDate(value, line, _DATE_LABEL_RE.fullmatch(before) is not None)


def find_dates(text: str) -> list[FoundDate]:
    """글에 적힌 날짜. 같은 날짜는 한 번만 담고, 생년월일은 담지 않는다."""
    found: dict[str, FoundDate] = {}
    for line in text_lines(unicodedata.normalize("NFKC", text)):
        for one in _dates_in(line):
            if one.value not in found or (one.labelled and not found[one.value].labelled):
                found[one.value] = one
    return list(found.values())


def date_by_rule(dates: list[FoundDate]) -> str | None:
    """이 문서의 날짜라고 적힌 날짜가 하나뿐이면 그 날짜."""
    labelled = [found.value for found in dates if found.labelled]
    return labelled[0] if len(labelled) == 1 else None


__all__ = [
    "DOCUMENT_TYPES",
    "OTHER",
    "DocumentType",
    "FoundDate",
    "date_by_rule",
    "find_dates",
    "text_lines",
    "type_by_rule",
    "type_key",
    "type_label",
]
