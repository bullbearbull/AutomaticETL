"""공시에 함께 든 계정 이름과 회사 스키마 읽기.

계정 이름은 이름 파일(`_lab.xml`, `_lab-ko.xml`)이나 회사 스키마(`.xsd`) 안에 있다. 이름
파일은 계정을 `파일#아이디`로 가리키는데, 파일은 열지 않고 아이디만 쓴다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from urllib.parse import unquote

from autoetl.xbrl.xml_stream import (
    LINK,
    NAME_SEPARATOR,
    XLINK,
    XML,
    XSD,
    Handler,
    Namespaces,
    StopReading,
)

_LINKBASE_ROOT = f"{LINK}{NAME_SEPARATOR}linkbase"
_SCHEMA_ROOT = f"{XSD}{NAME_SEPARATOR}schema"
_SCHEMA_ELEMENT = f"{XSD}{NAME_SEPARATOR}element"
_LABEL_LINK = f"{LINK}{NAME_SEPARATOR}labelLink"
_LOC = f"{LINK}{NAME_SEPARATOR}loc"
_LABEL = f"{LINK}{NAME_SEPARATOR}label"
_LABEL_ARC = f"{LINK}{NAME_SEPARATOR}labelArc"
_X_LABEL = f"{XLINK}{NAME_SEPARATOR}label"
_X_HREF = f"{XLINK}{NAME_SEPARATOR}href"
_X_ROLE = f"{XLINK}{NAME_SEPARATOR}role"
_X_FROM = f"{XLINK}{NAME_SEPARATOR}from"
_X_TO = f"{XLINK}{NAME_SEPARATOR}to"
_LANG = f"{XML}{NAME_SEPARATOR}lang"

#: 규격이 정한 역할의 이름. 접속하는 주소가 아니다.
_STANDARD_ROLE = "http://www.xbrl.org/2003/role/label"  # NOSONAR(S5332)
#: 이름이 아니라 설명이라 계정 이름으로 쓰지 않는 것.
_EXPLANATORY_ROLES = (
    "/documentation",
    "/definitionGuidance",
    "/disclosureGuidance",
    "/presentationGuidance",
    "/measurementGuidance",
    "/commentaryGuidance",
    "/exampleGuidance",
)


@dataclass(slots=True)
class Names:
    """계정 이름과 회사 스키마에서 모은 것."""

    #: 앞에 올수록 먼저 고를 언어.
    languages: tuple[str, ...]
    #: 계정 아이디별로 지금까지 가장 알맞은 (순위, 이름).
    labels: dict[str, tuple[tuple[int, int], str]] = field(default_factory=dict)
    #: (이름 공간, 이름)으로 찾는 계정 아이디.
    element_ids: dict[tuple[str, str], str] = field(default_factory=dict)
    #: 함께 든 스키마가 정의한 이름 공간.
    company_namespaces: set[str] = field(default_factory=set)

    def label_of(self, *element_ids: str) -> str | None:
        """아이디 가운데 처음으로 이름이 있는 것의 이름."""
        for element_id in element_ids:
            found = self.labels.get(element_id)
            if found is not None:
                return found[1]
        return None

    def rank(self, language: str, role: str) -> tuple[int, int]:
        """작을수록 먼저 고른다. 언어를 먼저 보고, 그다음에 표준 이름인지 본다."""
        base = language.lower().partition("-")[0]
        order = self.languages.index(base) if base in self.languages else len(self.languages)
        return order, 0 if role == _STANDARD_ROLE else 1

    def add(self, element_id: str, rank: tuple[int, int], label: str) -> None:
        current = self.labels.get(element_id)
        if current is None or rank < current[0]:
            self.labels[element_id] = (rank, label)


class NamesHandler(Handler):
    """이름 파일과 스키마를 읽는 처리기. 둘 다 아니면 바로 그친다."""

    def __init__(self, names: Names) -> None:
        self.namespaces = Namespaces()
        self._names = names
        self._depth = 0
        self._target: str | None = None
        self._root_lang = ""
        self._link_lang = ""
        self._locators: dict[str, list[str]] = {}
        self._resources: dict[str, list[tuple[tuple[int, int], str]]] = {}
        self._arcs: list[tuple[str, str]] = []
        self._label: tuple[str, tuple[int, int]] | None = None
        self._text: list[str] = []

    def start(self, name: str, attributes: dict[str, str]) -> None:
        self._depth += 1
        if self._depth == 1:
            self._start_root(name, attributes)
        elif name == _SCHEMA_ELEMENT:
            self._add_element(attributes)
        elif name == _LABEL_LINK:
            self._link_lang = attributes.get(_LANG, self._root_lang)
            self._locators, self._resources, self._arcs = {}, {}, []
        elif name == _LOC:
            _, _, fragment = attributes.get(_X_HREF, "").partition("#")
            key = attributes.get(_X_LABEL, "")
            self._locators.setdefault(key, []).append(unquote(fragment))
        elif name == _LABEL:
            role = attributes.get(_X_ROLE, _STANDARD_ROLE)
            if not role.endswith(_EXPLANATORY_ROLES):
                rank = self._names.rank(attributes.get(_LANG, self._link_lang), role)
                self._label = (attributes.get(_X_LABEL, ""), rank)
                self._text = []
        elif name == _LABEL_ARC and attributes.get("use") != "prohibited":
            self._arcs.append((attributes.get(_X_FROM, ""), attributes.get(_X_TO, "")))

    def end(self, name: str) -> None:
        self._depth -= 1
        if name == _LABEL and self._label is not None:
            key, rank = self._label
            label = " ".join("".join(self._text).split())
            if label:
                self._resources.setdefault(key, []).append((rank, label))
            self._label = None
        elif name == _LABEL_LINK:
            self._connect()
            self._link_lang = self._root_lang

    def text(self, data: str) -> None:
        if self._label is not None:
            self._text.append(data)

    def _start_root(self, name: str, attributes: dict[str, str]) -> None:
        if name == _SCHEMA_ROOT:
            self._target = attributes.get("targetNamespace")
            if self._target:
                self._names.company_namespaces.add(self._target)
        elif name != _LINKBASE_ROOT:
            raise StopReading
        else:
            self._root_lang = attributes.get(_LANG, "")
            self._link_lang = self._root_lang

    def _add_element(self, attributes: dict[str, str]) -> None:
        name, element_id = attributes.get("name"), attributes.get("id")
        if self._target and name and element_id:
            self._names.element_ids[(self._target, name)] = element_id

    def _connect(self) -> None:
        """계정 아이디와 이름을 잇는다. 잇는 선은 이름보다 먼저 적혀 있을 수도 있다."""
        for source, target in self._arcs:
            for element_id in self._locators.get(source, ()):
                for rank, label in self._resources.get(target, ()):
                    self._names.add(element_id, rank, label)
        self._locators, self._resources, self._arcs = {}, {}, []
