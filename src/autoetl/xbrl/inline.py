"""값이 섞인 본문(iXBRL) 읽기.

요즘 미국 공시는 사람이 읽는 본문(HTML)에 값을 표시해 두고, SEC가 주는 ZIP에는 값만 뽑은
파일이 없다. 여기서는 본문에서 값을 뽑아 값 파일을 읽은 것과 같은 모양으로 만든다.

값은 본문의 글 사이에 `ix:` 요소로 표시되어 있다. 값 하나의 글이 여러 곳에 나뉘어 있을 수
있고, 값 안에 다른 값이 들어 있을 수도 있다. 기간과 단위는 값 파일과 같은 모양으로 본문의
앞부분에 숨겨져 있다. 공시 하나의 본문이 여러 파일이면 함께 읽어야 값과 기간이 이어진다.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from decimal import Decimal
from posixpath import normpath
from typing import TypeVar
from urllib.parse import urljoin, urlsplit

from autoetl.xbrl.archive import MAX_TOTAL_BYTES
from autoetl.xbrl.inline_formats import read_value
from autoetl.xbrl.instance import INSTANCE_ROOT, Context, Instance, InstanceHandler, RawFact, Unit
from autoetl.xbrl.models import FilingError
from autoetl.xbrl.xml_stream import (
    IX,
    LINK,
    NAME_SEPARATOR,
    XHTML,
    XLINK,
    XML,
    XSI,
    Handler,
    MalformedXmlError,
    Namespaces,
    QName,
    StopReading,
    read_xml,
)

_DOCUMENT_ROOT = f"{XHTML}{NAME_SEPARATOR}html"
_SCHEMA_REF = f"{LINK}{NAME_SEPARATOR}schemaRef"
_HREF = f"{XLINK}{NAME_SEPARATOR}href"
_LANG = f"{XML}{NAME_SEPARATOR}lang"
_NIL = f"{XSI}{NAME_SEPARATOR}nil"

#: 값을 나타내는 요소. 분수는 SEC가 받지 않는 방식이라 세기만 하고 읽지 않는다.
_FACTS = frozenset({"nonNumeric", "nonFraction", "fraction"})
#: 내용이 없어 `<br/>`처럼 적는 HTML 요소.
_VOID_TAGS = frozenset(
    [
        "area",
        "base",
        "basefont",
        "br",
        "col",
        "frame",
        "hr",
        "img",
        "input",
        "isindex",
        "link",
        "meta",
        "param",
    ]
)
#: 값 안에 값이 겹겹이 들어 있을 수 있는 최대 깊이. 실제 공시는 몇 겹뿐이다.
_MAX_NESTING = 100
#: 글 한 조각을 담아 두는 데 글자 말고 드는 크기.
_PIECE_COST = 8

_TRUE = frozenset({"true", "1"})
_PLAIN_NUMBER = re.compile(r"[0-9]+(?:\.[0-9]*)?|\.[0-9]+")
_SCALE = re.compile(r"[+-]?[0-9]{1,3}")
#: 숫자 칸에 올 수 있는, 숫자가 아닌 값.
_NOT_FINITE = frozenset({"INF", "-INF", "NaN"})

_T = TypeVar("_T")


class _Tag(str):
    """본문의 글이 아니라 HTML 요소의 표시."""

    __slots__ = ()


@dataclass(slots=True)
class _Passage:
    """본문의 한 곳에 적힌 글과 표시. 글이 다른 곳으로 이어지면 `next_id`가 있다."""

    pieces: list[str]
    next_id: str | None


@dataclass(slots=True)
class _InlineFact:
    """본문에 표시된 값 하나. 이어지는 글을 다 모은 다음에 값으로 바꾼다."""

    raw: RawFact
    rule: QName | None
    #: HTML 표시까지 값에 담는다.
    escape: bool
    scale: str
    negative: bool
    passage: _Passage = field(default_factory=lambda: _Passage([], None))


@dataclass(slots=True)
class InlineDocument:
    """본문 파일 하나에서 읽은 것."""

    #: 본문이 따르는 스키마의 전체 주소. 같은 공시의 본문끼리는 같다.
    schemas: frozenset[str]
    resources: Instance
    facts: list[_InlineFact]
    continuations: dict[str, _Passage]


@dataclass(slots=True)
class _OpenPassage:
    """읽고 있는 글 하나."""

    start: int
    next_id: str | None
    fact: _InlineFact | None
    #: 다른 곳에서 이어지는 글이면 그 아이디.
    identifier: str
    #: 값에서 빼라고 표시된 자리.
    excluded: list[tuple[int, int]] = field(default_factory=list)


class _InlineHandler(Handler):
    """본문을 읽는 처리기. 첫 요소가 `html`이 아니면 바로 그친다."""

    def __init__(self, name: str) -> None:
        self.namespaces = Namespaces()
        #: 값의 표시를 하나라도 만났다.
        self.is_inline = False
        self._name = name
        self._depth = 0
        self._languages: list[tuple[int, str]] = []
        self._schemas: set[str] = set()
        self._facts: list[_InlineFact] = []
        self._continuations: dict[str, _Passage] = {}
        # 기간과 단위는 값 파일과 같은 모양이라 값 파일의 처리기에 맡긴다.
        self._resources = InstanceHandler(name)
        self._resources.namespaces = self.namespaces
        self._resources.start(INSTANCE_ROOT, {})
        self._resources_depth = 0
        self._pieces: list[str] = []
        self._open: list[_OpenPassage] = []
        self._exclusions: list[int] = []
        self._held = 0

    def result(self, location: str) -> InlineDocument:
        """`location`은 ZIP 안에서 이 파일이 있는 자리다."""
        schemas = frozenset(_full_address(href, location) for href in self._schemas if href)
        return InlineDocument(schemas, self._resources.result(), self._facts, self._continuations)

    # 처리기 -----------------------------------------------------------------

    def start(self, name: str, attributes: dict[str, str]) -> None:
        self._depth += 1
        if self._depth == 1 and name != _DOCUMENT_ROOT:
            raise StopReading
        if self._resources_depth:
            self._resources.start(name, attributes)
            return
        if _LANG in attributes:
            self._languages.append((self._depth, attributes[_LANG]))
        namespace, _, local = name.rpartition(NAME_SEPARATOR)
        if namespace == IX:
            self.is_inline = True
            self._start_inline(local, attributes)
        elif name == _SCHEMA_REF:
            self._schemas.add(attributes.get(_HREF, "").strip())
        elif self._open:
            self._pieces.append(_Tag(f"<{self._written(name)}{self._attributes(attributes)}>"))

    def end(self, name: str) -> None:
        if self._resources_depth and self._depth > self._resources_depth:
            self._resources.end(name)
        else:
            namespace, _, local = name.rpartition(NAME_SEPARATOR)
            if namespace == IX:
                self._end_inline(local)
            elif self._open:
                self._end_tag(self._written(name))
            if self._languages and self._languages[-1][0] == self._depth:
                self._languages.pop()
        self._depth -= 1

    def text(self, data: str) -> None:
        if self._resources_depth:
            self._resources.text(data)
        elif self._open:
            self._pieces.append(data)

    # 값의 표시 ----------------------------------------------------------------

    def _start_inline(self, local: str, attributes: dict[str, str]) -> None:
        if local == "resources":
            self._resources_depth = self._depth
        elif local == "exclude":
            self._exclusions.append(len(self._pieces))
        elif local in _FACTS:
            # 값 안의 값보다 바깥 값이 먼저 온다. 값 파일의 차례와 같다.
            self._facts.append(self._new_fact(local, attributes))
            self._open_passage(attributes, self._facts[-1])
        elif local == "continuation":
            self._open_passage(attributes, None)

    def _end_inline(self, local: str) -> None:
        if local == "resources":
            self._resources_depth = 0
        elif local == "exclude":
            self._exclude(self._exclusions.pop())
        elif local in _FACTS or local == "continuation":
            self._close_passage()

    def _new_fact(self, local: str, attributes: dict[str, str]) -> _InlineFact:
        name = self.namespaces.resolve(attributes.get("name", ""))
        if not name.namespace:
            raise FilingError(f"{self._name}에 계정을 알 수 없는 값이 있습니다.")
        rule = attributes.get("format")
        raw = RawFact(
            name=name,
            context=attributes.get("contextRef", "").strip(),
            unit=None if local == "nonNumeric" else attributes.get("unitRef", "").strip(),
            decimals=attributes.get("decimals", "").strip() or None,
            lang=self._languages[-1][1] or None if self._languages else None,
            nil=attributes.get(_NIL, "").strip() in _TRUE,
            unreadable=local == "fraction",
        )
        return _InlineFact(
            raw=raw,
            rule=self.namespaces.resolve(rule) if rule is not None else None,
            escape=attributes.get("escape", "").strip() in _TRUE,
            scale=attributes.get("scale", "").strip() or "0",
            negative=attributes.get("sign", "").strip() == "-",
        )

    # 글 ---------------------------------------------------------------------

    def _open_passage(self, attributes: dict[str, str], fact: _InlineFact | None) -> None:
        if len(self._open) >= _MAX_NESTING:
            raise FilingError(f"{self._name}에 값이 너무 여러 겹으로 들어 있습니다.")
        next_id = attributes.get("continuedAt", "").strip() or None
        identifier = attributes.get("id", "").strip()
        self._open.append(_OpenPassage(len(self._pieces), next_id, fact, identifier))

    def _close_passage(self) -> None:
        opened = self._open.pop()
        pieces: list[str] = []
        at = opened.start
        for first, last in opened.excluded:
            pieces += self._pieces[at:first]
            at = last
        pieces += self._pieces[at:]
        # 겹쳐 든 값은 같은 글을 저마다 담으므로, 담은 양을 세어 한도를 둔다.
        self._held += sum(map(len, pieces)) + len(pieces) * _PIECE_COST
        if self._held > MAX_TOTAL_BYTES:
            raise FilingError(f"{self._name}에 든 값의 글자가 한도를 넘습니다.")
        passage = _Passage(pieces, opened.next_id)
        if opened.fact is not None:
            opened.fact.passage = passage
        elif opened.identifier in self._continuations:
            raise FilingError(f"{self._name}에 아이디가 겹친 이어지는 글이 있습니다.")
        else:
            self._continuations[opened.identifier] = passage
        if not self._open:
            self._pieces.clear()

    def _exclude(self, first: int) -> None:
        """`first`부터 지금까지를, 지금 읽고 있는 모든 글에서 뺀다."""
        for opened in self._open:
            while opened.excluded and opened.excluded[-1][0] >= first:
                opened.excluded.pop()
            opened.excluded.append((first, len(self._pieces)))

    # HTML 표시 ----------------------------------------------------------------

    def _end_tag(self, tag: str) -> None:
        last = self._pieces[-1] if self._pieces else ""
        if tag in _VOID_TAGS and isinstance(last, _Tag) and re.match(rf"<{tag}[ >]", last):
            self._pieces[-1] = _Tag(f"{last[:-1]}/>")
        else:
            self._pieces.append(_Tag(f"</{tag}>"))

    def _attributes(self, attributes: dict[str, str]) -> str:
        """속성을 이름의 차례로 적는다. 다른 이름 공간의 속성은 뒤에 둔다."""
        written = ""
        for name in sorted(attributes, key=lambda name: (NAME_SEPARATOR in name, name)):
            value = attributes[name].replace("&", "&amp;").replace('"', "&quot;")
            written += f' {self._written(name)}="{value}"'
        return written

    def _written(self, name: str) -> str:
        """요소나 속성의 이름을 접두어를 붙여 적는다. HTML의 것은 접두어가 없다."""
        namespace, _, local = name.rpartition(NAME_SEPARATOR)
        if not namespace or namespace == XHTML:
            return local
        prefix = "xml" if namespace == XML else self.namespaces.prefix_of(namespace)
        return f"{prefix}:{local}" if prefix else local


def read_document(chunks: Iterable[bytes], *, name: str, location: str) -> InlineDocument | None:
    """본문 파일 하나를 읽는다. 값이 표시된 본문이 아니면 None.

    `location`은 ZIP 안에서 파일이 있는 자리다. 본문에 적힌 스키마의 주소를 푸는 데만 쓴다.

    공시에 붙은 다른 HTML은 올바른 XML이 아닌 것이 많다. 값의 표시를 만나기 전에 읽지 못하게
    되면 값이 없는 파일로 본다.

    Raises:
        FilingError: 값이 표시된 본문인데 읽을 수 없을 때.
    """
    handler = _InlineHandler(name)
    try:
        read_xml(chunks, handler, name=name)
    except MalformedXmlError:
        if handler.is_inline:
            raise
    return handler.result(location) if handler.is_inline else None


def _full_address(href: str, location: str) -> str:
    """`a.xsd`와 `./a.xsd`를 같게 본다. 주소를 열지는 않는다."""
    try:
        address = urlsplit(urljoin(f"file:///{location}", href))
    except ValueError:
        return href
    return address._replace(path=normpath(address.path)).geturl()


def combine_documents(documents: Iterable[InlineDocument], *, name: str) -> list[Instance]:
    """본문들의 값을 값 파일을 읽은 것과 같은 모양으로 바꾼다. 값이 없으면 빈 목록.

    스키마가 같은 본문은 한 벌이라 값, 기간, 이어지는 글이 서로 다른 파일에 있을 수 있다.
    스키마가 다른 본문(수수료 표 등)은 같은 아이디를 다른 뜻으로 쓸 수 있어 따로 둔다.

    Raises:
        FilingError: 한 벌의 본문에서 아이디가 겹치거나 이어지는 글이 없을 때.
    """
    sets: dict[frozenset[str], list[InlineDocument]] = {}
    for document in documents:
        sets.setdefault(document.schemas, []).append(document)
    # 스키마를 적지 않은 본문은 값이 가장 많은 벌에 딸린 것으로 본다.
    loose = sets.pop(frozenset(), [])
    ordered = sorted(sets.values(), key=lambda group: -sum(len(one.facts) for one in group))
    if loose:
        ordered = [[*ordered[0], *loose], *ordered[1:]] if ordered else [loose]
    instances = [_combine_set(group, name) for group in ordered]
    return [instance for instance in instances if instance.facts]


def _combine_set(documents: list[InlineDocument], name: str) -> Instance:
    contexts: dict[str, Context] = {}
    units: dict[str, Unit] = {}
    continuations: dict[str, _Passage] = {}
    declared: set[str] = set()
    for document in documents:
        _merge(contexts, document.resources.contexts, name)
        _merge(units, document.resources.units, name)
        _merge(continuations, document.continuations, name)
        declared |= document.resources.declared_namespaces
    facts = [
        _finish(fact, continuations, name) for document in documents for fact in document.facts
    ]
    return Instance(contexts, units, facts, declared)


def _merge(into: dict[str, _T], more: dict[str, _T], name: str) -> None:
    """아이디가 같으면 내용도 같아야 한다. 다르면 어느 것인지 알 수 없다."""
    for identifier, item in more.items():
        known = into.setdefault(identifier, item)
        if known is not item and _meaning(known) != _meaning(item):
            raise FilingError(f"{name}의 본문들에 아이디가 같고 내용이 다른 것이 있습니다.")


def _meaning(item: object) -> object:
    """견줄 내용. 이름의 접두어와 나눔의 차례는 본문마다 달라도 같은 뜻이라 뺀다."""
    if isinstance(item, QName):
        return item.namespace, item.local
    if isinstance(item, Context):
        dimensions = {(_meaning(one.axis), _meaning(one.member)) for one in item.dimensions}
        return item.entity, item.period_start, item.period_end, dimensions
    if isinstance(item, Unit):
        return [_meaning(one) for one in item.numerator], [
            _meaning(one) for one in item.denominator
        ]
    return item


def _finish(fact: _InlineFact, continuations: dict[str, _Passage], name: str) -> RawFact:
    """이어지는 글까지 모아 값으로 바꾼다."""
    raw = fact.raw
    if raw.nil or raw.unreadable:
        return raw
    pieces = _follow(fact.passage, continuations, name)
    if fact.escape:
        text = "".join(piece if isinstance(piece, _Tag) else _escaped(piece) for piece in pieces)
    else:
        text = "".join(piece for piece in pieces if not isinstance(piece, _Tag))
    value: str | None = text.strip()
    if value is not None and fact.rule is not None:
        value = read_value(fact.rule, value)
    if value is not None and raw.unit is not None:
        value = _scaled(value, fact.scale, negative=fact.negative)
    if value is None:
        raw.unreadable = True
    else:
        raw.text = value
    return raw


def _follow(passage: _Passage, continuations: dict[str, _Passage], name: str) -> Iterator[str]:
    """글과 그 뒤에 이어지는 글. 이어지는 글은 한 값에만 딸리므로 쓴 것은 뺀다."""
    yield from passage.pieces
    while passage.next_id is not None:
        found = continuations.pop(passage.next_id, None)
        if found is None:
            raise FilingError(f"{name}에 이어지는 글을 찾을 수 없는 값이 있습니다.")
        passage = found
        yield from passage.pieces


def _escaped(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _scaled(value: str, scale: str, *, negative: bool) -> str | None:
    """본문에 적힌 숫자에 자릿수와 부호를 붙인다. `1,234`에 자릿수 6이면 `1234000000`이다."""
    if value in _NOT_FINITE and not negative:
        return value
    if _PLAIN_NUMBER.fullmatch(value) is None or _SCALE.fullmatch(scale) is None:
        return None
    # 글자로 지수를 붙여 만들면 자릿수가 아무리 길어도 반올림하지 않는다.
    number = Decimal(f"{'-' if negative else ''}{value}E{scale}")
    return format(number, "f")
