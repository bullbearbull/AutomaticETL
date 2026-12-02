"""조항 문서의 원문 구조와 참조를 결정론적으로 복원한다."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections import defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Literal, cast

from autoetl.docindex.doc_type import article_heading, is_reference_continuation, source_offset
from autoetl.parser.contracts import ElementKind, ExtractedTable, ParsedDocument, VisualRegion
from autoetl.parser.exporters import render_table_markdown

ProvisionKind = Literal["편", "장", "절", "관", "조", "항", "호", "목", "부칙"]

_CATEGORY_KINDS = frozenset({"편", "장", "절", "관"})
_ITEM_KINDS = frozenset({"조", "항", "호", "목"})
_LEVEL = {
    kind: level
    for level, kind in enumerate(("부칙", "편", "장", "절", "관", "조", "항", "호", "목"))
}
_KOREAN_ITEMS = "가나다라마바사아자차카타파하"
_ARTICLE = r"제\s*[0-9]+\s*조(?:\s*의\s*[0-9]+)?"
_PARAGRAPH = r"제\s*[0-9]+\s*항"
_NUMBER = r"제\s*[0-9]+\s*호"
_SUBITEM = rf"[{_KOREAN_ITEMS}]\s*목"
_SAME = r"(?:같은|이)\s+조"
_PREVIOUS = r"전\s*항"
_SCOPE = r"(?:본\s*칙|부\s*칙)"
_CATEGORY_HEAD = re.compile(r"^\s*(제\s*[0-9]+\s*([편장절관]))(?=\s|$)")
_SUPPLEMENT_HEAD = re.compile(r"^\s*부\s*칙(?=\s|[<(\[\u3014]|$)")
_SUPPLEMENT_CITATION = re.compile(rf"^\s*{_ARTICLE}")
_CIRCLED_PARAGRAPH_HEAD = re.compile(r"^\s*([①-⑳㉑-㉟㊱-㊿])")
_PARAGRAPH_HEAD = re.compile(rf"^\s*({_PARAGRAPH})(?=\s|$)")
_NUMBER_HEAD = re.compile(r"^\s*([0-9]+)\.(?![0-9])")
_SUBITEM_HEAD = re.compile(rf"^\s*([{_KOREAN_ITEMS}])\.")
_CITATION = (
    rf"(?:{_SCOPE}\s*)?(?:"
    rf"(?:{_ARTICLE}|{_SAME})(?:\s*{_PARAGRAPH})?(?:\s*{_NUMBER})?(?:\s*{_SUBITEM})?"
    rf"|(?:{_PARAGRAPH}|{_PREVIOUS})(?:\s*{_NUMBER})?(?:\s*{_SUBITEM})?"
    rf"|{_NUMBER}(?:\s*{_SUBITEM})?|{_SUBITEM})"
)
_REFERENCE = re.compile(
    rf"(?:「(?P<law>[^」\n]+)」\s*(?:의\s*)?|(?<![0-9A-Za-z가-힣]))"
    rf"(?P<first>{_CITATION})(?:\s*부터\s*(?P<last>{_CITATION})\s*까지)?"
)
_CITATION_TOKEN = re.compile(rf"{_ARTICLE}|{_PARAGRAPH}|{_NUMBER}|{_SUBITEM}|같은조|이조|전항")
_EXPLICIT_SCOPE = re.compile(_SCOPE)
_REFERENCE_CONNECTOR = re.compile(r"\s*(?:(?:[,\uff0c、·ㆍ]|및|또는|와|과|내지)\s*)+")
_OPAQUE_KINDS = frozenset(
    {
        ElementKind.TABLE,
        ElementKind.CAPTION,
        ElementKind.FORMULA_OR_CODE,
        ElementKind.FIGURE_IMAGE,
        ElementKind.VECTOR_DIAGRAM,
    }
)


@dataclass(frozen=True)
class Provision:
    """문서 안에서 고유한 순번과 직계 부모를 가진 원문 조항."""

    seq: int
    kind: ProvisionKind
    label: str
    title: str
    parent: int | None
    category_path: tuple[str, ...]
    text: str
    text_sha256: str


@dataclass(frozen=True)
class ProvisionReference:
    """원문의 참조 문구와 같은 문서에서 찾은 대상의 순번."""

    from_seq: int
    raw_text: str
    target_label: str
    target_seq: int | None
    external_law: str | None


@dataclass(frozen=True)
class _Heading:
    kind: ProvisionKind
    label: str
    title: str
    body_start: int


@dataclass
class _Draft:
    seq: int
    heading: _Heading
    parent: int | None
    category_path: tuple[str, ...]
    lines: list[str]

    def finish(self) -> Provision:
        text = "\n".join(self.lines)
        return Provision(
            self.seq,
            self.heading.kind,
            self.heading.label,
            self.heading.title,
            self.parent,
            self.category_path,
            text,
            hashlib.sha256(text.encode("utf-8")).hexdigest(),
        )


def _number_label(value: str) -> str:
    return re.sub(r"[0-9]+", lambda match: match[0].lstrip("0") or "0", re.sub(r"\s+", "", value))


def _heading(line: str) -> _Heading | None:
    # NFKC turns circled paragraph markers into digits, so match them on the source text.
    if found := _CIRCLED_PARAGRAPH_HEAD.match(line):
        return _Heading("항", f"제{int(unicodedata.numeric(found[1]))}항", "", found.end())
    normalized = unicodedata.normalize("NFKC", line)
    if found := _CATEGORY_HEAD.match(normalized):
        return _Heading(
            cast(ProvisionKind, found[2]),
            _number_label(found[1]),
            line[source_offset(line, normalized, found.end()) :].strip(),
            len(line),
        )
    if found := _SUPPLEMENT_HEAD.match(normalized):
        if _SUPPLEMENT_CITATION.match(normalized[found.end() :]):
            return None
        title = line[source_offset(line, normalized, found.end()) :].strip()
        return _Heading("부칙", "부칙", title, len(line))
    if article := article_heading(line, normalized):
        return _Heading("조", *article)
    if found := _PARAGRAPH_HEAD.match(normalized):
        if is_reference_continuation(normalized[found.end() :]):
            return None
        end = source_offset(line, normalized, found.end())
        return _Heading("항", _number_label(found[1]), "", end)
    if found := _NUMBER_HEAD.match(normalized):
        end = source_offset(line, normalized, found.end())
        return _Heading("호", f"제{_number_label(found[1])}호", "", end)
    if found := _SUBITEM_HEAD.match(normalized):
        end = source_offset(line, normalized, found.end())
        return _Heading("목", f"{found[1]}목", "", end)
    return None


def _table_text(table: ExtractedTable) -> str:
    return f"[표]\n{render_table_markdown(table)}"


def _visual_text(region: VisualRegion, text: str = "") -> str:
    parts = dict.fromkeys(
        value
        for value in (
            region.caption,
            text,
            region.vision_text or region.vision_markdown,
            *region.embedded_text_hints,
        )
        if value
    )
    return "\n".join(parts) or "[그림]"


def _source_lines(document: ParsedDocument | Sequence[str]) -> Iterator[tuple[str, bool]]:
    if not isinstance(document, ParsedDocument):
        for text in (document,) if isinstance(document, str) else document:
            for line in text.splitlines() or [""]:
                yield line, True
        return

    tables_by_page: dict[int, dict[str, ExtractedTable]] = defaultdict(dict)
    visuals_by_page: dict[int, dict[str, VisualRegion]] = defaultdict(dict)
    for doc_table in document.tables:
        tables_by_page[doc_table.page][doc_table.table_id] = doc_table
    for doc_region in document.visual_regions:
        visuals_by_page[doc_region.page][doc_region.region_id] = doc_region
    for page in sorted(document.pages, key=lambda item: item.page):
        tables = tables_by_page[page.page]
        tables.update((table.table_id, table) for table in page.tables)
        visuals = visuals_by_page[page.page]
        visuals.update((region.region_id, region) for region in page.visual_regions)
        blocks = sorted(
            (block for block in page.blocks if block.kind is not ElementKind.HEADER_FOOTER),
            key=lambda block: block.reading_order,
        )
        linked_tables = {block.table_id for block in blocks}
        linked_visuals = {block.visual_region_id for block in blocks}
        # 블록에 연결되지 않은 표·그림도 그 위치의 본문에 붙인다.
        unlinked = sorted(
            [
                (table.bbox.top, table.bbox.x0, _table_text(table))
                for table_id, table in tables.items()
                if table_id not in linked_tables
            ]
            + [
                (region.bbox.top, region.bbox.x0, _visual_text(region))
                for region_id, region in visuals.items()
                if region_id not in linked_visuals
                and region.element_kind is not ElementKind.SCANNED_PAGE
            ],
            key=lambda item: (item[0], item[1]),
        )
        attachments = iter(unlinked)
        attachment = next(attachments, None)
        for block in blocks:
            while attachment is not None and attachment[:2] < (block.bbox.top, block.bbox.x0):
                yield attachment[2], False
                attachment = next(attachments, None)
            if (
                block.table_id is not None
                and (table := tables.pop(block.table_id, None)) is not None
            ):
                yield _table_text(table), False
            elif (
                block.visual_region_id is not None
                and (region := visuals.pop(block.visual_region_id, None)) is not None
            ):
                text = _visual_text(region, block.text)
                if block.kind is ElementKind.SCANNED_PAGE:
                    for line in text.splitlines():
                        yield line, True
                else:
                    yield text, False
            else:
                for line in block.text.splitlines():
                    yield line, block.kind not in _OPAQUE_KINDS
        if attachment is not None:
            yield attachment[2], False
        for _, _, text in attachments:
            yield text, False


def parse_provisions(document: ParsedDocument | Sequence[str]) -> list[Provision]:
    """읽기 순서의 본문에서 편·장·절·관, 조·항·호·목과 부칙을 분해한다."""
    drafts: list[_Draft] = []
    parents: list[_Draft] = []
    preamble: list[str] = []

    def add(heading: _Heading, line: str) -> None:
        while parents and _LEVEL[parents[-1].heading.kind] >= _LEVEL[heading.kind]:
            parents.pop()
        parent = parents[-1] if parents else None
        path = parent.category_path if parent else ()
        if heading.kind in _CATEGORY_KINDS:
            path = (*path, heading.title or heading.label)
        draft = _Draft(
            len(drafts) + 1,
            heading,
            parent.seq if parent else None,
            path,
            [*preamble, line],
        )
        preamble.clear()
        drafts.append(draft)
        parents.append(draft)

    for line, structural in _source_lines(document):
        heading = _heading(line) if structural else None
        if heading is None or (
            _LEVEL[heading.kind] > _LEVEL["조"]
            and not any(parent.heading.kind in {"조", "부칙"} for parent in parents)
        ):
            (drafts[-1].lines if drafts else preamble).append(line)
            continue
        if heading.kind == "조":
            body = line[heading.body_start :]
            paragraph = _heading(body)
            if paragraph is not None and paragraph.kind == "항":
                add(heading, line[: heading.body_start])
                add(paragraph, body)
                continue
        add(heading, line)
    return [draft.finish() for draft in drafts]


def _provision_body(provision: Provision) -> str:
    # 원문에 보존한 표제 자체를 참조로 세지 않는다.
    parts = provision.text.split("\n")
    for index, line in enumerate(parts):
        heading = _heading(line)
        if heading is not None and (heading.kind, heading.label) == (
            provision.kind,
            provision.label,
        ):
            parts[index] = line[heading.body_start :]
            break
    return "\n".join(parts)


class _ReferenceIndex:
    def __init__(self, provisions: Sequence[Provision]) -> None:
        self.provisions = sorted(provisions, key=lambda item: item.seq)
        self.by_seq = {item.seq: item for item in self.provisions}
        self.scopes: dict[int, int | None] = {}
        self.children: dict[tuple[int | None, str], list[Provision]] = defaultdict(list)
        self.groups: dict[tuple[ProvisionKind, int | None], list[Provision]] = defaultdict(list)
        self.articles: dict[tuple[int | None, str], list[Provision]] = defaultdict(list)
        self.full_labels: dict[int, str] = {}
        for item in self.provisions:
            scope = item.seq if item.kind == "부칙" else self.scopes.get(item.parent or 0)
            self.scopes[item.seq] = scope
            self.children[item.parent, item.label].append(item)
            self.groups[self.group(item)].append(item)
            if item.kind == "조":
                self.articles[scope, item.label].append(item)
            parent = self.by_seq.get(item.parent or 0)
            prefix = self.full_labels[parent.seq] if parent and parent.kind in _ITEM_KINDS else ""
            self.full_labels[item.seq] = prefix + item.label

    def group(self, item: Provision) -> tuple[ProvisionKind, int | None]:
        return item.kind, self.scopes[item.seq] if item.kind == "조" else item.parent

    def ancestor(self, item: Provision, *kinds: ProvisionKind) -> Provision | None:
        node: Provision | None = item
        while node is not None and node.kind not in kinds:
            node = self.by_seq.get(node.parent or 0)
        return node

    def article(self, label: str, item: Provision, scope_name: str) -> Provision | None:
        scope = self.scopes[item.seq]
        if scope_name == "부칙" and scope is None:
            matches = [
                p
                for (root, name), group in self.articles.items()
                if root is not None and name == label
                for p in group
            ]
        elif scope_name == "본칙":
            matches = self.articles.get((None, label), [])
        else:
            matches = self.articles.get((scope, label), [])
            if not matches and not scope_name:
                matches = self.articles.get((None, label), [])
        return matches[0] if len(matches) == 1 else None

    def resolve(
        self,
        citation: str,
        origin: Provision,
        external: bool,
    ) -> tuple[str, Provision | None]:
        compact = _number_label(citation)
        scope = compact[:2] if compact.startswith(("본칙", "부칙")) else ""
        tokens = _CITATION_TOKEN.findall(compact[len(scope) :])
        first = tokens[0]
        if external:
            return "".join(tokens), None

        if "조" in first and first.startswith("제"):
            current = self.article(first, origin, scope)
            label = first
            tokens = tokens[1:]
        elif first in {"같은조", "이조", "전항"}:
            if first != "전항":
                current = self.ancestor(origin, "조")
            else:
                paragraph = self.ancestor(origin, "항")
                siblings = reversed(self.groups[self.group(paragraph)]) if paragraph else ()
                current = next(
                    (item for item in siblings if paragraph and item.seq < paragraph.seq), None
                )
            label = (
                self.full_labels[current.seq]
                if current
                else {"같은조": "같은 조", "이조": "이 조", "전항": "전항"}[first]
            )
            tokens = tokens[1:]
        else:
            kinds: tuple[ProvisionKind, ...]
            if first.endswith("항"):
                kinds = ("조", "부칙")
            elif first.endswith("호"):
                kinds = ("항", "조", "부칙")
            else:
                kinds = ("호", "항", "조", "부칙")
            current = self.ancestor(origin, *kinds)
            label = self.full_labels[current.seq] if current and current.kind != "부칙" else ""
        for token in tokens:
            label += token
            matches = self.children.get((current.seq, token), []) if current else []
            current = matches[0] if len(matches) == 1 else None
        return label, current

    def endpoints(
        self,
        first: str,
        last: str | None,
        origin: Provision,
        law: str | None,
    ) -> list[tuple[str, Provision | None, str | None]]:
        label, left = self.resolve(first, origin, law is not None)
        start = (label, left, law)
        if last is None:
            return [start]
        if _EXPLICIT_SCOPE.match(last):
            law = None
        label, right = self.resolve(last, left or origin, law is not None)
        end = (label, right, law)
        if left and right and left.seq <= right.seq and self.group(left) == self.group(right):
            return [
                (self.full_labels[item.seq], item, None)
                for item in self.groups[self.group(left)]
                if left.seq <= item.seq <= right.seq
            ]
        return [start] if start == end else [start, end]


def find_provision_references(provisions: Sequence[Provision]) -> list[ProvisionReference]:
    """같은 문서의 조항·상대 참조·범위와 법 이름을 붙인 외부 참조를 찾는다."""
    index = _ReferenceIndex(provisions)
    references: list[ProvisionReference] = []
    for provision in index.provisions:
        body = _provision_body(provision)
        law: str | None = None
        previous_end = 0
        for match in _REFERENCE.finditer(body):
            if match["law"] is not None:
                law = match["law"]
            elif law is not None and (
                _EXPLICIT_SCOPE.match(match["first"])
                or not _REFERENCE_CONNECTOR.fullmatch(body, previous_end, match.start())
            ):
                law = None
            previous_end = match.end()
            endpoints = index.endpoints(match["first"], match["last"], provision, law)
            for label, target, endpoint_law in endpoints:
                references.append(
                    ProvisionReference(
                        provision.seq, match[0], label, target.seq if target else None, endpoint_law
                    )
                )
            law = endpoints[-1][2]
    return references


__all__ = [
    "Provision",
    "ProvisionKind",
    "ProvisionReference",
    "find_provision_references",
    "parse_provisions",
]
