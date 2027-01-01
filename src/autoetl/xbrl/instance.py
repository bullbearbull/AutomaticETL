"""XBRL 값 파일(인스턴스) 읽기.

값은 계정 이름의 요소로 적혀 있고, 기간과 나눔은 `context`에, 단위는 `unit`에 따로 적혀
있다. 적힌 순서가 정해져 있지 않으므로 다 읽은 다음에 잇는다.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Container
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import NamedTuple

from autoetl.xbrl.archive import parse_date
from autoetl.xbrl.models import FilingError
from autoetl.xbrl.xml_stream import (
    NAME_SEPARATOR,
    XBRLDI,
    XBRLI,
    XML,
    XSI,
    Handler,
    Namespaces,
    QName,
    StopReading,
)

INSTANCE_ROOT = f"{XBRLI}{NAME_SEPARATOR}xbrl"

_CONTEXT = f"{XBRLI}{NAME_SEPARATOR}context"
_UNIT = f"{XBRLI}{NAME_SEPARATOR}unit"
_IDENTIFIER = f"{XBRLI}{NAME_SEPARATOR}identifier"
_START_DATE = f"{XBRLI}{NAME_SEPARATOR}startDate"
_END_DATE = f"{XBRLI}{NAME_SEPARATOR}endDate"
_INSTANT = f"{XBRLI}{NAME_SEPARATOR}instant"
_DIMENSION_CONTAINERS = frozenset(
    {f"{XBRLI}{NAME_SEPARATOR}segment", f"{XBRLI}{NAME_SEPARATOR}scenario"}
)
_MEASURE = f"{XBRLI}{NAME_SEPARATOR}measure"
_DENOMINATOR = f"{XBRLI}{NAME_SEPARATOR}unitDenominator"
_EXPLICIT = f"{XBRLDI}{NAME_SEPARATOR}explicitMember"
_TYPED = f"{XBRLDI}{NAME_SEPARATOR}typedMember"
_LANG = f"{XML}{NAME_SEPARATOR}lang"
_NIL = f"{XSI}{NAME_SEPARATOR}nil"

_PERIOD = re.compile(
    r"(\d{4}-\d{2}-\d{2})"
    r"(?:T(\d{2}:\d{2}:\d{2}(?:\.\d+)?))?"
    r"(Z|[+-]\d{2}:\d{2})?",
    re.ASCII,
)
#: 통화 단위의 이름 공간. 여기와 XBRL 규격의 단위는 이름만 적는다.
_ISO4217 = "http://www.xbrl.org/2003/iso4217"  # NOSONAR(S5332)
_LOCAL_MEASURES = frozenset({XBRLI, _ISO4217})
_MIDNIGHT = re.compile(r"00:00:00(?:\.0+)?")
#: 직접 적은 나눔의 값에서 요소를 나타내는 표시.
_TAG = re.compile(r"(<[^<>]*>)")


@dataclass(frozen=True, slots=True)
class Dimension:
    """값을 나누는 기준 하나. `member`가 QName이면 정해진 구성원, 글자면 직접 적은 값이다."""

    axis: QName
    member: QName | str


@dataclass(slots=True)
class Context:
    """값의 기간과 나눔."""

    entity: str = ""
    period_start: date | None = None
    period_end: date | None = None
    dimensions: list[Dimension] = field(default_factory=list)


@dataclass(slots=True)
class Unit:
    """값의 단위. 나눗셈이면 분모가 있다."""

    #: 규격 단위는 이름만, 회사가 만든 단위는 이름 공간까지 담는다.
    numerator: list[str | QName] = field(default_factory=list)
    denominator: list[str | QName] = field(default_factory=list)

    def label(self, name_of: Callable[[QName], str] | None = None) -> str:
        """`KRW`, `USD/shares`처럼 적는다. 같은 단위가 늘 같은 글자가 되게 차례를 맞춘다.

        `name_of`는 회사가 만든 단위의 적는 법을 정한다. 없으면 적힌 접두어를 쓴다.
        """
        name_of = name_of or _as_written
        text = "*".join(sorted(_measure_text(measure, name_of) for measure in self.numerator))
        if self.denominator:
            below = sorted(_measure_text(measure, name_of) for measure in self.denominator)
            text += "/" + "*".join(below)
        return text


def _as_written(name: QName) -> str:
    return f"{name.prefix}:{name.local}"


def _measure_text(measure: str | QName, name_of: Callable[[QName], str]) -> str:
    return measure if isinstance(measure, str) else name_of(measure)


@dataclass(slots=True)
class RawFact:
    """값 파일에 적힌 그대로의 값."""

    name: QName
    context: str
    unit: str | None
    decimals: str | None
    lang: str | None
    nil: bool
    text: str = ""
    #: 값 안에 다른 요소가 들어 있다(분수 등). 글자를 이으면 다른 값이 되므로 읽지 않는다.
    nested: bool = False


@dataclass(slots=True)
class Instance:
    """값 파일 하나."""

    contexts: dict[str, Context]
    units: dict[str, Unit]
    facts: list[RawFact]
    declared_namespaces: set[str]


class _OpenDimension(NamedTuple):
    """읽고 있는 나눔 하나."""

    axis: QName
    explicit: bool
    depth: int
    #: 값이 바로 적히는 깊이. 이보다 깊은 요소는 값의 일부다.
    value_depth: int


class InstanceHandler(Handler):
    """값 파일을 읽는 처리기. 첫 요소가 `xbrl`이 아니면 바로 그친다."""

    def __init__(self, name: str) -> None:
        self.namespaces = Namespaces()
        self.is_instance = False
        self._name = name
        self._depth = 0
        self._root_lang: str | None = None
        self._prefixes: dict[str, str] = {}
        self._contexts: dict[str, Context] = {}
        self._units: dict[str, Unit] = {}
        self._facts: list[RawFact] = []
        self._context: Context | None = None
        self._unit: Unit | None = None
        self._in_denominator = False
        self._container_depth = 0
        self._dimension: _OpenDimension | None = None
        self._fact: RawFact | None = None
        self._fact_depth = 0
        self._text: list[str] | None = None

    def result(self) -> Instance:
        # 접두어가 뒤에서야 선언된 이름 공간은 먼저 읽은 값에도 같은 접두어를 붙인다.
        for fact in self._facts:
            fact.name = self._with_prefix(fact.name)
        for context in self._contexts.values():
            context.dimensions = [
                Dimension(
                    self._with_prefix(dimension.axis),
                    self._with_prefix(dimension.member)
                    if isinstance(dimension.member, QName)
                    else dimension.member,
                )
                for dimension in context.dimensions
            ]
        return Instance(self._contexts, self._units, self._facts, self.namespaces.declared)

    def _with_prefix(self, name: QName) -> QName:
        prefix = self._prefixes.get(name.namespace, "")
        return name._replace(prefix=prefix) if prefix and not name.prefix else name

    # 처리기 -----------------------------------------------------------------

    def start(self, name: str, attributes: dict[str, str]) -> None:
        self._depth += 1
        if self._depth == 1:
            if name != INSTANCE_ROOT:
                raise StopReading
            self.is_instance = True
            self._root_lang = attributes.get(_LANG)
        elif self._context is not None:
            self._start_in_context(name, attributes)
        elif self._unit is not None:
            self._start_in_unit(name)
        elif self._fact is not None:
            self._fact.nested = True
        elif name == _CONTEXT:
            self._context = Context()
            self._contexts[self._new_id(attributes, self._contexts)] = self._context
        elif name == _UNIT:
            self._unit = Unit()
            self._units[self._new_id(attributes, self._units)] = self._unit
        elif "contextRef" in attributes:
            self._start_fact(name, attributes)

    def end(self, name: str) -> None:
        if self._context is not None:
            self._end_in_context(self._context, name)
        elif self._unit is not None:
            self._end_in_unit(self._unit, name)
        elif self._fact is not None and self._depth == self._fact_depth:
            self._fact.text = self._take_text()
            self._facts.append(self._fact)
            self._fact = None
        self._depth -= 1

    def text(self, data: str) -> None:
        if self._text is not None:
            # 나눔의 값에는 요소를 `<이름>`으로 적으므로, 글자로 적힌 `<`와 섞이지 않게 한다.
            self._text.append(data.replace("<", "&lt;") if self._dimension is not None else data)

    # 값 ---------------------------------------------------------------------

    def _start_fact(self, name: str, attributes: dict[str, str]) -> None:
        decimals = attributes.get("decimals")
        self._fact = RawFact(
            name=self._qname(name),
            context=attributes["contextRef"].strip(),
            unit=attributes["unitRef"].strip() if "unitRef" in attributes else None,
            decimals=decimals.strip() or None if decimals is not None else None,
            lang=attributes.get(_LANG, self._root_lang) or None,
            nil=attributes.get(_NIL, "").strip() in {"true", "1"},
        )
        self._fact_depth = self._depth
        self._text = []

    # 기간과 나눔 --------------------------------------------------------------

    def _start_in_context(self, name: str, attributes: dict[str, str]) -> None:
        if name in _DIMENSION_CONTAINERS and not self._container_depth:
            self._container_depth = self._depth
        elif self._container_depth:
            if self._dimension is not None:
                self._mark_element(self._dimension, f"<{_local(name)}>")
            else:
                self._start_dimension(name, attributes)
        elif name in {_IDENTIFIER, _START_DATE, _END_DATE, _INSTANT}:
            self._text = []

    def _start_dimension(self, name: str, attributes: dict[str, str]) -> None:
        if name in {_EXPLICIT, _TYPED}:
            axis = self.namespaces.resolve(attributes.get("dimension", ""))
        else:
            # 나눔의 규격을 따르지 않은 옛 방식. 버리면 다른 값과 섞이므로 이름과 글자를 남긴다.
            axis = self._qname(name)
        value_depth = self._depth + 1 if name == _TYPED else self._depth
        self._dimension = _OpenDimension(axis, name == _EXPLICIT, self._depth, value_depth)
        self._text = []

    def _mark_element(self, dimension: _OpenDimension, mark: str) -> None:
        """값 안에 든 요소를 글자로 남긴다. 버리면 `ab`+`c`와 `a`+`bc`가 같은 값이 된다."""
        if self._depth > dimension.value_depth and self._text is not None:
            self._text.append(mark)

    def _end_in_context(self, context: Context, name: str) -> None:
        if self._dimension is not None:
            if self._depth == self._dimension.depth:
                text = "".join(part.strip() for part in _TAG.split(self._take_text()))
                member = self.namespaces.resolve(text) if self._dimension.explicit else text
                context.dimensions.append(Dimension(self._dimension.axis, member))
                self._dimension = None
            else:
                self._mark_element(self._dimension, f"</{_local(name)}>")
        elif self._depth == self._container_depth:
            self._container_depth = 0
        elif name == _IDENTIFIER:
            context.entity = self._take_text()
        elif name == _START_DATE:
            context.period_start = self._date(self._take_text(), end=False)
        elif name in {_END_DATE, _INSTANT}:
            context.period_end = self._date(self._take_text(), end=True)
        elif name == _CONTEXT:
            self._context = None

    def _date(self, text: str, *, end: bool) -> date:
        """날짜를 읽는다. 끝나는 날이 0시로 적혀 있으면 그 전날까지라는 뜻이다."""
        match = _PERIOD.fullmatch(text)
        parsed = parse_date(match.group(1)) if match is not None else None
        if match is None or parsed is None or not _valid_time(match.group(2), match.group(3)):
            raise FilingError(f"{self._name}에 읽을 수 없는 기간이 있습니다.")
        if match.group(2) is not None and match.group(2).startswith("24:"):
            # 하루의 끝인 24시는 다음 날 0시다.
            if end:
                return parsed
            try:
                return parsed + timedelta(days=1)
            except OverflowError as exc:
                raise FilingError(f"{self._name}에 읽을 수 없는 기간이 있습니다.") from exc
        if end and match.group(2) and _MIDNIGHT.fullmatch(match.group(2)) and parsed > date.min:
            return parsed - timedelta(days=1)
        return parsed

    # 단위 -------------------------------------------------------------------

    def _start_in_unit(self, name: str) -> None:
        if name == _DENOMINATOR:
            self._in_denominator = True
        elif name == _MEASURE:
            self._text = []

    def _end_in_unit(self, unit: Unit, name: str) -> None:
        if name == _MEASURE:
            qname = self.namespaces.resolve(self._take_text())
            # 규격 단위가 아니면 이름 공간을 남겨 같은 이름의 다른 단위와 섞이지 않게 한다.
            measure: str | QName = qname
            if qname.namespace in _LOCAL_MEASURES or not qname.prefix:
                measure = qname.local
            elif not qname.namespace:
                measure = f"{qname.prefix}:{qname.local}"
            (unit.denominator if self._in_denominator else unit.numerator).append(measure)
        elif name == _DENOMINATOR:
            self._in_denominator = False
        elif name == _UNIT:
            self._unit = None

    # 공통 -------------------------------------------------------------------

    def _new_id(self, attributes: dict[str, str], known: Container[str]) -> str:
        identifier = attributes.get("id", "").strip()
        if not identifier or identifier in known:
            raise FilingError(f"{self._name}에 id가 없거나 겹친 기간 또는 단위가 있습니다.")
        return identifier

    def _qname(self, name: str) -> QName:
        namespace, _, _ = name.rpartition(NAME_SEPARATOR)
        prefix = self._prefixes.get(namespace)
        if not prefix:
            # 접두어가 아직 선언되지 않았으면 뒤에서 선언될 때 다시 찾는다.
            prefix = self._prefixes[namespace] = self.namespaces.prefix_of(namespace)
        return QName(namespace, prefix, _local(name))

    def _take_text(self) -> str:
        text = "".join(self._text or ()).strip()
        self._text = None
        return text


def _local(name: str) -> str:
    """expat이 준 이름에서 이름 공간을 뗀다."""
    return name.rpartition(NAME_SEPARATOR)[2]


def _valid_time(time: str | None, zone: str | None) -> bool:
    """시각과 시간대가 있을 수 있는 값인지 본다. 24시는 하루의 끝만 되고, 윤초는 둔다."""
    if zone is not None and zone != "Z":
        zone_hour, zone_minute = int(zone[1:3]), int(zone[4:6])
        if zone_minute > 59 or zone_hour > 14 or (zone_hour == 14 and zone_minute):
            return False
    if time is None:
        return True
    hour, minute = int(time[0:2]), int(time[3:5])
    second, _, fraction = time[6:].partition(".")
    if minute > 59 or int(second) > 60:
        return False
    if hour == 24:
        return minute == 0 and int(second) == 0 and not fraction.strip("0")
    return hour < 24
