"""조항 문서의 원문 구조와 참조를 결정론적으로 복원한다."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections import defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from typing import Literal, cast

from autoetl.docindex.doc_type import (
    article_heading,
    is_provision_heading_block,
    is_reference_continuation,
    source_offset,
)
from autoetl.parser.contracts import (
    BBox,
    DocumentBlock,
    ElementKind,
    ExtractedTable,
    ParsedDocument,
    ParsedPage,
    VisualRegion,
)
from autoetl.parser.exporters import render_table_markdown

ProvisionKind = Literal["편", "장", "절", "관", "조", "항", "호", "목", "부칙"]

_CATEGORY_KINDS = frozenset({"편", "장", "절", "관"})
_ITEM_KINDS = frozenset({"조", "항", "호", "목"})
_LEVEL = {
    kind: level
    for level, kind in enumerate(("부칙", "편", "장", "절", "관", "조", "항", "호", "목"))
}
_KOREAN_ITEMS = "가나다라마바사아자차카타파하거너더러머버서어저처커터퍼허"
_ARTICLE = r"제\s*[0-9]+\s*조(?:\s*의\s*[0-9]+)?"
_PARAGRAPH = r"제\s*[0-9]+\s*항"
_NUMBER = r"제\s*[0-9]+\s*호"
# "저 목표", "더 목적에"처럼 목으로 시작하는 다른 낱말은 뺀다.
_SUBITEM = rf"[{_KOREAN_ITEMS}]\s*목(?!록|적|표|소리|차)"
# 동조·본조·전조는 붙여 쓴 말만 받고, 뒤에 조사나 번호가 아닌 글자가 오면 다른 낱말로 본다.
_SAME = (
    r"(?:(?:같은|이)\s+조|(?:동|본|전)조"
    r"(?=$|[^가-힣]|제|의|에|를|은|는|와|과|도|부터|까지|내지|및))"
)
_PREVIOUS = (
    r"전\s*항(?=$|[^가-힣]|제|의|에|을|를|은|는|이|으로|와|과|도|만|조차|마저|밖에|처럼|보다"
    r"|부터|까지|내지|및|단서|전단|후단|각)"
)
_SCOPE = r"(?:본\s*칙|부\s*칙)"
_CATEGORY_HEAD = re.compile(r"^\s*(제\s*[0-9]+\s*([편장절관]))(?=\s|[:\uff1a.]|$)")
_SUPPLEMENT_HEAD = re.compile(r"^\s*부\s*칙(?=\s|[<(\[\u3014:\uff1a.]|$)")
_SUPPLEMENT_CITATION = re.compile(rf"^\s*{_ARTICLE}")
_CIRCLED_PARAGRAPH_HEAD = re.compile(r"^\s*([①-⑳㉑-㉟㊱-㊿])")
_PARAGRAPH_HEAD = re.compile(rf"^\s*({_PARAGRAPH})(?=\s|[:\uff1a]|$)")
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
    rf"(?P<first>{_CITATION})"
    rf"(?:\s*부터\s*(?P<last>{_CITATION})\s*까지|\s*내지\s*(?P<last2>{_CITATION}))?"
)
_CITATION_TOKEN = re.compile(
    rf"{_ARTICLE}|{_PARAGRAPH}|{_NUMBER}|{_SUBITEM}|같은조|동조|본조|이조|전조|전항"
)
_EXPLICIT_SCOPE = re.compile(_SCOPE)
_REFERENCE_CONNECTOR = re.compile(
    r"\s*(?:(?:[,、·\u119e및와과]|또는|내지|같은\s*법|본문|단서|전단|후단)\s*)+"
)
_SAME_ARTICLE_PREFIX = re.compile(r"(?:같은|동)\s*조")
_FROM_HERE = re.compile(r"[본이전]\s*조|전\s*항")
_LAW_ALIAS_DEFINITION = re.compile(
    r"「(?P<law>[^」\n]+)」\s*\(\s*이하\s*[\"“']?"
    r"(?P<alias>[^\"”'\s)]+)[\"”']?\s*이라\s*한다\s*\)"
)
_WORD = re.compile(r"[0-9A-Za-z가-힣]+")
_BARE_LAW_WINDOW = 64
_CURRENT_LAW_PREFIX = re.compile(r"(?:^|[^0-9A-Za-z가-힣])이\s+$")
_SAME_LAW_PREFIX = re.compile(r"같은\s+$")
_PAREN_SAME_LAW = re.compile(r"\s*\(\s*같은\s*법\s+")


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
            line[source_offset(line, normalized, found.end()) :].strip().lstrip(":\uff1a.").strip(),
            len(line),
        )
    if found := _SUPPLEMENT_HEAD.match(normalized):
        return _supplement_heading(line, normalized, found.end())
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


def _supplement_heading(line: str, normalized: str, end: int) -> _Heading | None:
    # "부칙:"처럼 구두점이 붙어도 부칙 제목이다. 구두점 뒤 조문이 오면 그 조문부터 나눈다.
    punctuation = re.match(r"\s*[:\uff1a.]\s*", normalized[end:])
    start = end + (punctuation.end() if punctuation else 0)
    stripped = normalized[start:]
    offset = source_offset(line, normalized, start)
    suffix = line[offset:]
    if _SUPPLEMENT_CITATION.match(stripped):
        article = article_heading(suffix, stripped)
        if article is None or not article[1]:
            return None
        return _Heading("부칙", "부칙", "", offset)
    return _Heading("부칙", "부칙", suffix.strip(), len(line))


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


@dataclass(frozen=True)
class _Attachment:
    bbox: BBox
    text: str


def _layout_position(bbox: BBox) -> tuple[float, float]:
    return bbox.top, bbox.x0


def _layout_distance(anchor: BBox, attachment: BBox) -> tuple[float, float]:
    # Prefer blocks in the same horizontal region, then the closest vertical anchor.
    center = (attachment.x0 + attachment.x1) / 2
    horizontal = max(anchor.x0 - center, center - anchor.x1, 0)
    return horizontal, abs(anchor.top - attachment.top)


def _attachment_slot(blocks: Sequence[DocumentBlock], bbox: BBox, *, multiple_columns: bool) -> int:
    position = _layout_position(bbox)
    if not multiple_columns:
        return next(
            (
                index
                for index, block in enumerate(blocks)
                if position < _layout_position(block.bbox)
            ),
            len(blocks),
        )
    index, anchor = min(enumerate(blocks), key=lambda item: _layout_distance(item[1].bbox, bbox))
    return index + int(position >= _layout_position(anchor.bbox))


def _unlinked_attachments(
    blocks: Sequence[DocumentBlock],
    tables: dict[str, ExtractedTable],
    visuals: dict[str, VisualRegion],
) -> dict[int, list[_Attachment]]:
    linked_tables = {block.table_id for block in blocks}
    linked_visuals = {block.visual_region_id for block in blocks}
    attachments = [
        _Attachment(table.bbox, _table_text(table))
        for table_id, table in tables.items()
        if table_id not in linked_tables
    ] + [
        _Attachment(region.bbox, _visual_text(region))
        for region_id, region in visuals.items()
        if region_id not in linked_visuals and region.element_kind is not ElementKind.SCANNED_PAGE
    ]
    slots: dict[int, list[_Attachment]] = defaultdict(list)
    multiple_columns = len({block.column_index for block in blocks}) > 1
    for attachment in sorted(attachments, key=lambda item: _layout_position(item.bbox)):
        slot = _attachment_slot(blocks, attachment.bbox, multiple_columns=multiple_columns)
        slots[slot].append(attachment)
    return slots


def _block_source_lines(
    block: DocumentBlock,
    tables: dict[str, ExtractedTable],
    visuals: dict[str, VisualRegion],
) -> Iterator[tuple[str, bool]]:
    if block.table_id is not None and (table := tables.pop(block.table_id, None)) is not None:
        yield _table_text(table), False
        return
    if (
        block.visual_region_id is not None
        and (region := visuals.pop(block.visual_region_id, None)) is not None
    ):
        text = _visual_text(region, block.text)
        if block.kind is ElementKind.SCANNED_PAGE:
            for line in text.splitlines():
                yield line, True
        else:
            yield text, False
        return
    structural = is_provision_heading_block(block.kind)
    for line in block.text.splitlines():
        yield line, structural


def _page_source_lines(
    page: ParsedPage,
    tables: dict[str, ExtractedTable],
    visuals: dict[str, VisualRegion],
) -> Iterator[tuple[str, bool]]:
    tables.update((table.table_id, table) for table in page.tables)
    visuals.update((region.region_id, region) for region in page.visual_regions)
    blocks = sorted(
        (block for block in page.blocks if block.kind is not ElementKind.HEADER_FOOTER),
        key=lambda block: block.reading_order,
    )
    attachments = _unlinked_attachments(blocks, tables, visuals)
    for index, block in enumerate(blocks):
        for attachment in attachments.get(index, []):
            yield attachment.text, False
        yield from _block_source_lines(block, tables, visuals)
    for attachment in attachments.get(len(blocks), []):
        yield attachment.text, False


def _source_lines(document: ParsedDocument | Sequence[str]) -> Iterator[tuple[str, bool]]:
    if not isinstance(document, ParsedDocument):
        for text in (document,) if isinstance(document, str) else document:
            for line in text.splitlines() or [""]:
                yield line, True
        return

    tables_by_page: dict[int, dict[str, ExtractedTable]] = defaultdict(dict)
    visuals_by_page: dict[int, dict[str, VisualRegion]] = defaultdict(dict)
    for table in document.tables:
        tables_by_page[table.page][table.table_id] = table
    for region in document.visual_regions:
        visuals_by_page[region.page][region.region_id] = region
    for page in sorted(document.pages, key=lambda item: item.page):
        yield from _page_source_lines(page, tables_by_page[page.page], visuals_by_page[page.page])


def _structural_segments(line: str, heading: _Heading) -> Iterator[tuple[_Heading, str]]:
    child_kind = {"부칙": "조", "조": "항"}.get(heading.kind)
    if child_kind is not None:
        body = line[heading.body_start :]
        child = _heading(body)
        if child is not None and child.kind == child_kind:
            yield heading, line[: heading.body_start]
            yield from _structural_segments(body, child)
            return
    yield heading, line


class _ProvisionBuilder:
    def __init__(self) -> None:
        self.drafts: list[_Draft] = []
        self.parents: list[_Draft] = []

    def add(self, heading: _Heading, line: str) -> None:
        while self.parents and _LEVEL[self.parents[-1].heading.kind] >= _LEVEL[heading.kind]:
            self.parents.pop()
        parent = self.parents[-1] if self.parents else None
        path = parent.category_path if parent else ()
        if heading.kind in _CATEGORY_KINDS:
            path = (*path, heading.title or heading.label)
        draft = _Draft(
            len(self.drafts) + 1,
            heading,
            parent.seq if parent else None,
            path,
            [line],
        )
        self.drafts.append(draft)
        self.parents.append(draft)

    def append_line(self, line: str, structural: bool) -> None:
        heading = _heading(line) if structural else None
        if heading is None or not self.accepts(heading):
            # 첫 조항보다 앞에 있는 제목·부제는 어느 조항의 글도 아니다. 목차에는 그대로 남는다.
            if self.drafts:
                self.drafts[-1].lines.append(line)
            return
        for segment_heading, segment in _structural_segments(line, heading):
            self.add(segment_heading, segment)

    def accepts(self, heading: _Heading) -> bool:
        return _LEVEL[heading.kind] <= _LEVEL["조"] or any(
            parent.heading.kind in {"조", "부칙"} for parent in self.parents
        )


def parse_provisions(document: ParsedDocument | Sequence[str]) -> list[Provision]:
    """읽기 순서의 본문에서 편·장·절·관, 조·항·호·목과 부칙을 분해한다."""
    builder = _ProvisionBuilder()
    for line, structural in _source_lines(document):
        builder.append_line(line, structural)
    return [draft.finish() for draft in builder.drafts]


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


def _law_aliases(provisions: Sequence[Provision]) -> dict[str, str]:
    aliases: dict[str, str] = {}
    for provision in provisions:
        normalized = unicodedata.normalize("NFKC", _provision_body(provision))
        for match in _LAW_ALIAS_DEFINITION.finditer(normalized):
            aliases[match["alias"]] = match["law"]
    return aliases


def _bare_law_before(text: str, start: int, aliases: dict[str, str]) -> tuple[str | None, bool]:
    # 바로 앞 낱말만 보면 된다. 본문 전체를 자르면 긴 조문에서 참조 수의 제곱으로 느려진다.
    window = text[max(0, start - _BARE_LAW_WINDOW) : start]
    prefix = window.rstrip()
    # 끝에서부터 읽는다. 앞에서부터 찾으면 낱말마다 끝까지 다시 본다.
    found = _WORD.match(prefix[::-1]) if prefix != window else None
    if found is None or re.search("[0-9]", found[0]):
        return None, False
    before = prefix[: -len(found[0])]
    alias = prefix[len(before) :]
    if alias == "법":
        if _CURRENT_LAW_PREFIX.search(before):
            return None, True
        if _SAME_LAW_PREFIX.search(before):
            return None, False
        return aliases.get(alias, alias), False
    if alias in aliases:
        return aliases[alias], False
    return None, False


@dataclass(frozen=True)
class _CitationAnchor:
    label: str
    target: Provision | None


@dataclass(frozen=True)
class _ResolvedCitation:
    label: str
    target: Provision | None
    law: str | None
    article: _CitationAnchor | None = field(default=None, compare=False)
    scope: str = field(default="", compare=False)
    paragraph: _CitationAnchor | None = field(default=None, compare=False)
    number: _CitationAnchor | None = field(default=None, compare=False)

    def coordinated_parent(self, token: str) -> _CitationAnchor | None:
        if token.endswith("항"):
            return self.article
        if token.endswith("호"):
            return self.paragraph or self.article
        if token.endswith("목"):
            return self.number
        return None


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

    def _preceding_paragraph(self, origin: Provision) -> Provision | None:
        paragraph = self.ancestor(origin, "항")
        if paragraph is None:
            return None
        return next(
            (p for p in reversed(self.groups[self.group(paragraph)]) if p.seq < paragraph.seq),
            None,
        )

    def _preceding_article(self, origin: Provision) -> Provision | None:
        article = self.ancestor(origin, "조")
        if article is None:
            return None
        return next(
            (item for item in reversed(self.groups[self.group(article)]) if item.seq < article.seq),
            None,
        )

    def _article_anchor(self, target: Provision | None) -> _CitationAnchor | None:
        article = self.ancestor(target, "조") if target is not None else None
        return _CitationAnchor(article.label, article) if article is not None else None

    def _ancestor_anchor(
        self, target: Provision | None, kind: ProvisionKind
    ) -> _CitationAnchor | None:
        """Keep the full label of the closest provision of the given kind."""
        ancestor = self.ancestor(target, kind) if target is not None else None
        if ancestor is None:
            return None
        return _CitationAnchor(self.full_labels[ancestor.seq], ancestor)

    def _relative_anchor(self, token: str, origin: Provision) -> _CitationAnchor:
        if token == "전항":
            target = self._preceding_paragraph(origin)
        elif token == "전조":
            target = self._preceding_article(origin)
        else:
            target = self.ancestor(origin, "조")
        label = {
            "같은조": "같은 조",
            "동조": "동조",
            "본조": "본조",
            "이조": "이 조",
            "전조": "전조",
            "전항": "전항",
        }[token]
        return _CitationAnchor(self.full_labels[target.seq] if target else label, target)

    def _implicit_anchor(self, token: str, origin: Provision) -> _CitationAnchor:
        kinds: tuple[ProvisionKind, ...]
        if token.endswith("항"):
            kinds = ("조", "부칙")
        elif token.endswith("호"):
            kinds = ("항", "조", "부칙")
        else:
            kinds = ("호", "항", "조", "부칙")
        target = self.ancestor(origin, *kinds)
        label = self.full_labels[target.seq] if target and target.kind != "부칙" else ""
        return _CitationAnchor(label, target)

    def _walk(
        self, anchor: _CitationAnchor, tokens: Sequence[str]
    ) -> tuple[_CitationAnchor, _CitationAnchor | None, _CitationAnchor | None]:
        label, current = anchor.label, anchor.target
        paragraph = anchor if label.endswith("항") else self._ancestor_anchor(current, "항")
        number = anchor if label.endswith("호") else self._ancestor_anchor(current, "호")
        for token in tokens:
            label += token
            matches = self.children.get((current.seq, token), []) if current else []
            current = matches[0] if len(matches) == 1 else None
            if token.endswith("항"):
                paragraph = _CitationAnchor(label, current)
            elif token.endswith("호"):
                number = _CitationAnchor(label, current)
        return _CitationAnchor(label, current), paragraph, number

    def resolve(
        self,
        citation: str,
        origin: Provision,
        law: str | None,
        previous: _ResolvedCitation | None,
    ) -> _ResolvedCitation:
        compact = _number_label(citation)
        explicit_scope = compact[:2] if compact.startswith(("본칙", "부칙")) else ""
        tokens = _CITATION_TOKEN.findall(compact[len(explicit_scope) :])
        if law is not None:
            return _ResolvedCitation("".join(tokens), None, law)

        scope = explicit_scope or (previous.scope if previous is not None else "")
        first = tokens[0]
        article: _CitationAnchor | None
        inherited_paragraph: _CitationAnchor | None = None
        if "조" in first and first.startswith("제"):
            article = anchor = _CitationAnchor(first, self.article(first, origin, scope))
            tokens = tokens[1:]
        elif first in {"같은조", "동조", "본조", "이조", "전조", "전항"}:
            if (
                first in {"같은조", "동조"}
                and previous is not None
                and previous.article is not None
            ):
                anchor = previous.article
            else:
                anchor = self._relative_anchor(first, origin)
            article = self._article_anchor(anchor.target)
            tokens = tokens[1:]
        elif (
            previous is not None
            and not explicit_scope
            and (parent := previous.coordinated_parent(first)) is not None
        ):
            anchor, article = parent, previous.article
            inherited_paragraph = previous.paragraph
        else:
            anchor = self._implicit_anchor(first, origin)
            article = self._article_anchor(anchor.target)
        endpoint, paragraph, number = self._walk(anchor, tokens)
        return _ResolvedCitation(
            endpoint.label,
            endpoint.target,
            None,
            article,
            scope,
            paragraph or inherited_paragraph,
            number,
        )

    def endpoints(
        self,
        first: str,
        last: str | None,
        origin: Provision,
        law: str | None,
        previous: _ResolvedCitation | None,
    ) -> list[_ResolvedCitation]:
        start = self.resolve(first, origin, law, previous)
        if last is None:
            return [start]
        if _EXPLICIT_SCOPE.match(last) or _FROM_HERE.match(last):
            law = None
        left = start.target
        end = self.resolve(last, left or origin, law, start)
        right = end.target
        if left and right and left.seq <= right.seq and self.group(left) == self.group(right):
            return [
                _ResolvedCitation(
                    self.full_labels[item.seq],
                    item,
                    None,
                    self._article_anchor(item),
                    end.scope,
                    self._ancestor_anchor(item, "항"),
                    self._ancestor_anchor(item, "호"),
                )
                for item in self.groups[self.group(left)]
                if left.seq <= item.seq <= right.seq
            ]
        return [end] if start == end else [start, end]


def _source_match(body: str, normalized: str, match: re.Match[str], group: str | int) -> str:
    if body == normalized:
        return match[group]
    start, end = match.span(group)
    return body[source_offset(body, normalized, start) : source_offset(body, normalized, end)]


def _continues_previous(
    normalized: str, previous: _ResolvedCitation, previous_end: int, match: re.Match[str]
) -> bool:
    """앞 참조에 이어진 참조인지. `같은 조`·`동조`는 떨어져 있어도 앞 참조를 가리킨다.

    `본조`·`이 조`·`전조`·`전항`은 다른 법의 조 뒤에 나와도 지금 문서를 가리킨다.
    """
    if match["law"] is not None or _EXPLICIT_SCOPE.match(match["first"]):
        return False
    if previous.law is not None and _FROM_HERE.match(match["first"]):
        return False
    bridge = normalized[previous_end : match.start()]
    return bool(
        _REFERENCE_CONNECTOR.fullmatch(bridge)
        or _PAREN_SAME_LAW.fullmatch(bridge)
        or _SAME_ARTICLE_PREFIX.match(match["first"])
    )


def _reference_row(source: int, raw: str, target: _ResolvedCitation) -> ProvisionReference:
    """읽어 낸 인용 하나를 참조 기록으로 만든다."""
    seq = target.target.seq if target.target else None
    return ProvisionReference(source, raw, target.label, seq, target.law)


def _references_for_provision(
    index: _ReferenceIndex, provision: Provision, law_aliases: dict[str, str]
) -> Iterator[ProvisionReference]:
    body = _provision_body(provision)
    normalized = unicodedata.normalize("NFKC", body)
    previous: _ResolvedCitation | None = None
    previous_end = 0
    for match in _REFERENCE.finditer(normalized):
        bare_law, current_document = _bare_law_before(normalized, match.start(), law_aliases)
        if previous is not None and (
            current_document or not _continues_previous(normalized, previous, previous_end, match)
        ):
            previous = None
        inherited = previous.law if previous is not None else None
        named = _source_match(body, normalized, match, "law") if match["law"] else bare_law
        law = named or inherited
        endpoints = index.endpoints(
            match["first"], match["last"] or match["last2"], provision, law, previous
        )
        raw = _source_match(body, normalized, match, 0)
        for target in endpoints:
            yield _reference_row(provision.seq, raw, target)
        previous = endpoints[-1]
        previous_end = match.end()


def find_provision_references(provisions: Sequence[Provision]) -> list[ProvisionReference]:
    """같은 문서의 조항·상대 참조·범위와 법 이름을 붙인 외부 참조를 찾는다."""
    index = _ReferenceIndex(provisions)
    law_aliases = _law_aliases(provisions)
    return [
        reference
        for provision in index.provisions
        for reference in _references_for_provision(index, provision, law_aliases)
    ]


__all__ = [
    "Provision",
    "ProvisionKind",
    "ProvisionReference",
    "find_provision_references",
    "parse_provisions",
]
