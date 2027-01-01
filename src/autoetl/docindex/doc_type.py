"""Rule-based classification of general and provision documents."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from typing import Literal

from autoetl.parser.contracts import ElementKind, ParsedDocument

DocumentType = Literal["general", "provision"]
DocumentInput = ParsedDocument | Sequence[str]

_MIN_ARTICLES = 3
_MIN_ARTICLE_RATIO = 0.10
_ARTICLE_NUMBER = re.compile(r"^\s*제\s*([0-9]+)\s*조(?:\s*의\s*([0-9]+))?")
_REFERENCE_NUMBER = re.compile(r"^제\s*[0-9]+\s*[조항호목]")
_REFERENCE_SUFFIX = re.compile(
    r"^(?:에|에서|의|은|는|을|를|과|와|로|으로|까지|부터|및|또는|내지|도|만|조차|마저|밖에"
    r"|(?:참조|참고)(?:한다|하다|했다)?|라고|이라고|이라)(?=\s|[.,!?。;]|$)"
)
_SUPPLEMENT_WORD = re.compile(r"부\s*칙")
_SUPPLEMENT_NOTE = re.compile(r"\s*(?:<[^>]*>|\([^)]*\)|\[[^\]]*\]|\u3014[^\u3015]*\u3015)")
_ENFORCEMENT_CUE = re.compile(
    r"(?<![가-힣])시행\s*한다(?=\s*(?:[.。!?;](?!['\"\u2019\u201d\u300d\u300f])|$))"
)
_NON_HEADING_KINDS = frozenset(
    {
        ElementKind.HEADER_FOOTER,
        ElementKind.TABLE,
        ElementKind.CAPTION,
        ElementKind.FORMULA_OR_CODE,
        ElementKind.FIGURE_IMAGE,
        ElementKind.VECTOR_DIAGRAM,
    }
)


@dataclass(frozen=True)
class DocumentTypeDetection:
    """Chosen type and automatic evidence, including when an override was used."""

    doc_type: DocumentType
    article_count: int
    has_supplement: bool
    has_enforcement_cue: bool
    article_ratio: float


def is_provision_heading_block(kind: ElementKind) -> bool:
    """Indicate whether the block kind can supply provision structure."""
    return kind not in _NON_HEADING_KINDS


def _lines_with_block_kinds(document: DocumentInput) -> Iterator[tuple[str, ElementKind | None]]:
    texts: Iterable[tuple[str, ElementKind | None]]
    if isinstance(document, ParsedDocument):
        texts = (
            (block.text, block.kind)
            for page in sorted(document.pages, key=lambda page: page.page)
            for block in sorted(page.blocks, key=lambda block: block.reading_order)
            if block.kind is not ElementKind.HEADER_FOOTER
        )
    else:
        texts = ((text, None) for text in ((document,) if isinstance(document, str) else document))
    for text, kind in texts:
        for raw in text.splitlines():
            if line := raw.strip():
                yield line, kind


def _is_supplement_heading(line: str) -> bool:
    """Return whether the whole line is a supplement heading with optional bracketed notes."""
    match = _SUPPLEMENT_WORD.match(line)
    if match is None:
        return False
    position = match.end()
    # 제목 뒤에 붙은 쌍점이나 마침표는 제목의 일부로 본다.
    if position < len(line) and line[position] == ":":
        position += 1
    while position < len(line):
        if line[position:] in {".", "。", ":"}:
            return True
        note = _SUPPLEMENT_NOTE.match(line, position)
        if note is None:
            return False
        position = note.end()
    return True


def document_lines(document: DocumentInput, *, include_code: bool = True) -> tuple[str, ...]:
    """Return trimmed body lines in reading order, optionally excluding code and formulas."""
    return tuple(
        line
        for line, kind in _lines_with_block_kinds(document)
        if include_code or kind is not ElementKind.FORMULA_OR_CODE
    )


def source_offset(line: str, normalized: str, end: int) -> int:
    """Translate the end of a normalized heading prefix to a source offset."""
    prefix = normalized[:end]
    if end <= len(line) and unicodedata.normalize("NFKC", line[:end]) == prefix:
        return end
    return next(
        offset
        for offset in range(1, len(line) + 1)
        if unicodedata.normalize("NFKC", line[:offset]).startswith(prefix)
    )


def _article_title(line: str, start: int) -> tuple[str, int]:
    rest = line[start:]
    stripped = rest.lstrip()
    if not stripped:
        return "", start
    opening = unicodedata.normalize("NFKC", stripped[0])
    closing = {"(": ")", "[": "]", "【": "】"}.get(opening)
    if closing is None:
        return "", start
    depth = 0
    for index, char in enumerate(stripped):
        normalized = unicodedata.normalize("NFKC", char)
        if normalized == opening:
            depth += 1
        elif normalized == closing:
            depth -= 1
            if depth == 0:
                return stripped[1:index].strip(), start + len(rest) - len(stripped) + index + 1
    return "", start


def is_reference_continuation(tail: str, *, allow_number: bool = False) -> bool:
    """Recognize citation syntax after a normalized article or paragraph number."""
    body = tail.lstrip()
    return _REFERENCE_SUFFIX.match(body) is not None or (
        not allow_number and _REFERENCE_NUMBER.match(body) is not None
    )


def article_heading(line: str, normalized: str) -> tuple[str, str, int] | None:
    """Match an article heading and return its normalized label, title, and source offset."""
    article = _ARTICLE_NUMBER.match(normalized)
    if article is None:
        return None

    # A directly attached particle or hierarchical suffix belongs to a citation.
    tail = normalized[article.end() :]
    if tail and not (tail[0].isspace() or tail.startswith(("(", "[", "【"))):
        return None

    number_end = source_offset(line, normalized, article.end())
    title, end = _article_title(line, number_end)
    # The body of a titled heading may start with a citation of its own.
    body = tail if end == number_end else unicodedata.normalize("NFKC", line[end:])
    if is_reference_continuation(body, allow_number=end != number_end):
        return None

    number, suffix = article.groups()
    label = f"제{number.lstrip('0') or '0'}조"
    if suffix is not None:
        label += f"의{suffix.lstrip('0') or '0'}"
    return label, title, end


def detect_document_type(
    document: DocumentInput, override: DocumentType | None = None
) -> DocumentTypeDetection:
    """Detect provision text using distinct article heads and a supplementary or start cue.

    Automatic detection requires at least three article numbers and a ratio of at least
    10% of nonblank body lines. Heading-eligible blocks supply the evidence.
    A user override takes precedence without hiding evidence.
    """
    articles: set[str] = set()
    has_supplement = False
    has_enforcement_cue = False
    line_count = 0
    for original, kind in _lines_with_block_kinds(document):
        line_count += 1
        if kind is not None and not is_provision_heading_block(kind):
            continue
        line = unicodedata.normalize("NFKC", original)
        if (article := article_heading(original, line)) is not None:
            articles.add(article[0])
        has_supplement = has_supplement or _is_supplement_heading(line)
        has_enforcement_cue = has_enforcement_cue or _ENFORCEMENT_CUE.search(line) is not None

    ratio = len(articles) / line_count if line_count else 0.0
    provision = (
        len(articles) >= _MIN_ARTICLES
        and ratio >= _MIN_ARTICLE_RATIO
        and (has_supplement or has_enforcement_cue)
    )
    detected: DocumentType = "provision" if provision else "general"
    return DocumentTypeDetection(
        doc_type=override if override is not None else detected,
        article_count=len(articles),
        has_supplement=has_supplement,
        has_enforcement_cue=has_enforcement_cue,
        article_ratio=ratio,
    )
