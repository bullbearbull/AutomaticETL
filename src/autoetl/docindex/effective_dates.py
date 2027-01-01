"""Deterministic commencement and inclusive expiry dates for Korean provisions."""

from __future__ import annotations

import re
import unicodedata
from calendar import monthrange
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from string import ascii_letters, digits
from typing import TYPE_CHECKING, Literal

from autoetl.docindex.doc_type import article_heading, document_lines, source_offset

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence

    from autoetl.docindex.doc_type import DocumentInput, DocumentType
    from autoetl.docindex.provisions import Provision

_OPENING_LINES = 8
_ASCII_DIGITS = re.compile(r"[0-9]+")
_DATE_TEXT = (
    r"(?<![0-9\uff10-\uff19])(?:[0-9\uff10-\uff19]{4}\s*년\s*"
    r"[0-9\uff10-\uff19]{1,2}\s*월\s*[0-9\uff10-\uff19]{1,2}\s*일"
    r"|[0-9\uff10-\uff19]{4}\s*[.\uff0e]\s*[0-9\uff10-\uff19]{1,2}\s*[.\uff0e]\s*"
    r"[0-9\uff10-\uff19]{1,2}\s*[.\uff0e]?"
    r"|[0-9\uff10-\uff19]{4}[-\uff0d][0-9\uff10-\uff19]{1,2}"
    r"[-\uff0d][0-9\uff10-\uff19]{1,2})(?![0-9\uff10-\uff19])"
)
_ARTICLE_FORM = r"제\s*{digits}\s*조(?:\s*의\s*{digits})?"
_ARTICLE = re.compile(_ARTICLE_FORM.format(digits=_ASCII_DIGITS.pattern))
# Match fullwidth article labels in-place so commencement evidence keeps the original text.
_ARTICLE_TEXT = _ARTICLE_FORM.format(digits=r"[0-9\uff10-\uff19]+")
_SUPPLEMENT = re.compile(
    r"^부\s*칙(?=$|\s|[<(\[\u3014:.。])\s*[:]?"
    r"(?:\s*(?:<[^>]*>|\([^)]*\)|\[[^\]]*\]|\u3014[^\u3015]*\u3015))*"
    r"\s*[:.。]?"
)
_ANNEX = re.compile(r"^별\s*[표지](?=$|\s|[0-9<(\[\u3014])")
_ARTICLE_HEADING = rf"{_ARTICLE_TEXT}\s*[(\uff08][^)\uff09\n]*[)\uff09]\s*"
_RULE_TITLE = re.compile(r"시행일|유효\s*기간")
_RULE_HEADING = rf"{_ARTICLE_TEXT}\s*[(\uff08]\s*(?:{_RULE_TITLE.pattern})\s*[)\uff09]\s*"
_DOCUMENT_SUBJECT = (
    r"(?:이|본)\s*(?:법(?:률)?|영|시행령|시행규칙|규정|규칙|조례|지침|내규|약관|정관|고시|훈령|예규|세칙)"
    r"\s*(?:은|는)\s*"
)
_QUOTE_PAIRS = {'"': '"', "'": "'", "\u201c": "\u201d", "\u2018": "\u2019", "「": "」", "『": "』"}
_QUOTE_OPENERS = re.compile(f"[{re.escape(''.join(_QUOTE_PAIRS))}]")
_ASCII_ALNUM = frozenset(ascii_letters + digits)
_TARGET_ITEM = (
    rf"{_ARTICLE_TEXT}(?:\s*부터\s*{_ARTICLE_TEXT}\s*까지"
    rf"|\s*내지\s*{_ARTICLE_TEXT}(?:\s*까지)?)?"
)
_TARGET_TEXT = rf"{_TARGET_ITEM}(?:\s*(?:및|와|과|또는|·|,)\s*{_TARGET_ITEM})*"
_TARGET_ITEM_COMPACT = re.compile(
    rf"(?P<first>{_ARTICLE.pattern})(?:부터(?P<range_end>{_ARTICLE.pattern})까지"
    rf"|내지(?P<naeji_end>{_ARTICLE.pattern})(?:까지)?)?"
)
_TARGETS = "targets"
_RULE_PREFIX = (
    rf"(?:^|(?<=[.。!?;]))[ \t]*(?P<heading>{_RULE_HEADING})?"
    rf"(?:(?:{_ARTICLE_HEADING})?(?:(?:(?:다만|단)\s*[,\uff0c]?\s*)?"
    rf"(?:(?:본\s*칙|(?P<supplement_target>부\s*칙))\s*)?"
    rf"(?P<{_TARGETS}>{_TARGET_TEXT})(?:\s*의\s*개정\s*규정)?\s*(?:은|는)\s*"
    rf"|(?P<subject>{_DOCUMENT_SUBJECT})))?"
)
_RULE_END = r"(?=[ \t]*(?:[.。!?;]|$))"
_START_RULE = re.compile(
    rf"{_RULE_PREFIX}(?:(?:(?P<date>{_DATE_TEXT})|(?P<same>공포한\s*날|공포\s*일)"
    rf"|공포\s*후\s*(?P<count>[0-9\uff10-\uff19]+)\s*(?P<unit>년|개월|일)\s*(?:이|가)?\s*"
    rf"(?:경과한|지난)\s*날)\s*부터|(?P<simultaneous>공포와\s*동시에))"
    rf"\s*시행(?:한다|합니다){_RULE_END}",
    re.MULTILINE,
)
_END_RULE = re.compile(
    rf"{_RULE_PREFIX}(?:(?P<date>{_DATE_TEXT})\s*까지\s*효력을\s*가진다"
    rf"|시행일\s*부터\s*(?P<years>[0-9\uff10-\uff19]+)\s*년\s*간(?:\s*효력을\s*가진다)?){_RULE_END}",
    re.MULTILINE,
)
_GENERAL_START = re.compile(
    rf"(?P<label>시행일|적용일|개정일)\s*(?:은|는)?\s*[:\uff1a]?\s*(?P<date>{_DATE_TEXT})"
)
_PROMULGATION = re.compile(
    rf"(?:(?:공포\s*일(?:자)?|공포)\s*[:\uff1a]?\s*(?P<after>{_DATE_TEXT})"
    rf"|(?P<before>{_DATE_TEXT})\s*(?:에\s*)?공포)"
)


@dataclass(frozen=True)
class DocumentStart:
    """Detected document-wide start, leaving an absent date to the caller."""

    start_date: str | None = None
    source: Literal["auto"] = "auto"
    needs_review: bool = False
    evidence: str | None = None


@dataclass(frozen=True)
class ProvisionDates:
    """Date-only effective interval, including the end date."""

    start_date: str | None = None
    end_date: str | None = None
    source: Literal["auto"] = "auto"
    needs_review: bool = False
    end_years: int | None = None


def _date_from_text(text: str | None) -> date | None:
    if not text:
        return None
    normalized = unicodedata.normalize("NFKC", text)
    try:
        year, month, day = (int(part) for part in _ASCII_DIGITS.findall(normalized))
        return date(year, month, day)
    except ValueError:
        return None


def _iso(value: date | None) -> str | None:
    return value.isoformat() if value is not None else None


def _quote_spans(text: str) -> Iterator[tuple[int, int]]:
    """Find leftmost quotes while looking for each distinct closer only in forward order."""
    next_closers: dict[str, int] = {}
    consumed = 0
    for candidate in _QUOTE_OPENERS.finditer(text):
        start = candidate.start()
        if start < consumed:
            continue
        opener = candidate[0]
        apostrophe = opener == "'"
        if apostrophe and start > 0 and text[start - 1] in _ASCII_ALNUM:
            continue
        closer = _QUOTE_PAIRS[opener]
        end = next_closers.get(closer, start)
        if 0 <= end <= start:
            end = text.find(closer, start + 1)
            next_closers[closer] = end
        if end < 0:
            continue
        following = end + 1
        if apostrophe and following < len(text) and text[following] in _ASCII_ALNUM:
            continue
        consumed = following
        yield start, consumed


def _unquoted_lines(lines: Sequence[str]) -> tuple[str, ...]:
    # Keep a marker on each quoted line so removing a quotation exposes no new clause boundary.
    text = "\n".join(lines)
    parts: list[str] = []
    cursor = 0
    for start, end in _quote_spans(text):
        parts.append(text[cursor:start])
        parts.append(re.sub(r"[^\n]+", '"', text[start:end]))
        cursor = end
    parts.append(text[cursor:])
    return tuple("".join(parts).splitlines())


def _supplementary_heading_tail(line: str) -> str | None:
    normalized = unicodedata.normalize("NFKC", line)
    heading = _SUPPLEMENT.match(normalized)
    if heading is None:
        return None
    tail = normalized[heading.end() :].strip()
    if _ARTICLE.match(tail) and not re.match(_ARTICLE_HEADING, tail):
        return None
    return line[source_offset(line, normalized, heading.end()) :].strip()


def _body_and_supplement(lines: Sequence[str]) -> tuple[list[str], list[str]]:
    body: list[str] = []
    supplement: list[str] = []
    active: list[str] | None = body
    for line in lines:
        if (tail := _supplementary_heading_tail(line)) is not None:
            active = supplement
            line = tail
        elif _ANNEX.match(unicodedata.normalize("NFKC", line)):
            active = None
        if active is not None and line:
            active.append(line)
    return body, supplement


def _expiry_sections(lines: Sequence[str]) -> Iterator[tuple[str, bool]]:
    """Keep line breaks inside the article that determines whether bare expiry applies."""
    section: list[str] = []
    allows_bare = True
    in_annex = False
    for line in lines:
        supplement_tail = _supplementary_heading_tail(line)
        if supplement_tail is not None:
            line = supplement_tail
            in_annex = False
        normalized = unicodedata.normalize("NFKC", line)
        annex = _ANNEX.match(normalized) is not None
        in_annex = in_annex or annex
        article = article_heading(line, normalized)
        if annex or supplement_tail is not None or article is not None:
            if section:
                yield "\n".join(section), allows_bare
                section.clear()
            allows_bare = not in_annex and (
                article is None
                or _RULE_TITLE.fullmatch(unicodedata.normalize("NFKC", article[1])) is not None
            )
        if line:
            section.append(line)
    if section:
        yield "\n".join(section), allows_bare


def _resolve_dates(
    findings: Iterable[tuple[date | None, str]],
) -> tuple[date | None, bool, str | None]:
    first_evidence = None
    unresolved = False
    values: dict[date, str] = {}
    for value, evidence in findings:
        if first_evidence is None:
            first_evidence = evidence
        if value is None:
            unresolved = True
        else:
            values.setdefault(value, evidence)
    if len(values) == 1:
        value, evidence = next(iter(values.items()))
        return value, unresolved, evidence
    return None, first_evidence is not None, first_evidence


def _promulgation_date(lines: Sequence[str]) -> tuple[date | None, bool]:
    value, review, _ = _resolve_dates(
        (_date_from_text(match.group("after") or match.group("before")), match.group())
        for line in lines
        for match in _PROMULGATION.finditer(line)
    )
    return value, review


def _start_value(match: re.Match[str], promulgation: date | None) -> date | None:
    if match.group("date"):
        return _date_from_text(match.group("date"))
    if promulgation is None or match.group("same") or match.group("simultaneous"):
        return promulgation
    try:
        count = int(match.group("count"))
        # The clause takes effect the day after the elapsed period ends.
        unit = match.group("unit")
        if unit == "일":
            return promulgation + timedelta(days=count + 1)
        months = count * 12 if unit == "년" else count
        year, month = divmod(promulgation.year * 12 + promulgation.month - 1 + months, 12)
        last_day = monthrange(year, month + 1)[1]
        elapsed = date(year, month + 1, min(promulgation.day, last_day))
        return elapsed + timedelta(days=1)
    except (ValueError, OverflowError):
        return None


def _resolve_starts(
    rules: Iterable[re.Match[str]], promulgation: tuple[date | None, bool]
) -> tuple[date | None, bool, str | None]:
    promulgated_on, promulgation_review = promulgation
    matches = list(rules)
    value, review, evidence = _resolve_dates(
        (_start_value(match, promulgated_on), match.group()) for match in matches
    )
    used_promulgation = any(match["date"] is None for match in matches)
    return value, review or (used_promulgation and promulgation_review), evidence


def _opening_start(lines: Sequence[str]) -> tuple[date | None, bool, str | None]:
    findings: dict[str, list[tuple[date | None, str]]] = defaultdict(list)
    for line in lines[:_OPENING_LINES]:
        for match in _GENERAL_START.finditer(line):
            findings[match.group("label")].append(
                (_date_from_text(match.group("date")), match.group())
            )
    # Effective and application dates describe applicability more directly than revision dates.
    unresolved = False
    for label in ("시행일", "적용일", "개정일"):
        dates = findings[label]
        if any(value is not None for value, _ in dates):
            value, review, evidence = _resolve_dates(dates)
            return value, review or unresolved, evidence
        unresolved = unresolved or any(value is None for value, _ in dates)
    return _resolve_dates(finding for dates in findings.values() for finding in dates)


def detect_document_start(document: DocumentInput, doc_type: DocumentType) -> DocumentStart:
    """Read a document-wide commencement clause or the general document's opening date."""
    lines = _unquoted_lines(document_lines(document, include_code=False))
    value, review, evidence = None, False, None
    if doc_type == "provision":
        body, supplement = _body_and_supplement(lines)
        promulgation = _promulgation_date(lines)
        value, review, evidence = _resolve_starts(
            (
                match
                for match in _START_RULE.finditer("\n".join(supplement))
                if match[_TARGETS] is None
            ),
            promulgation,
        )
        if evidence is None:
            value, review, evidence = _resolve_starts(
                (
                    match
                    for match in _START_RULE.finditer("\n".join(body))
                    if match[_TARGETS] is None
                    and (match.group("subject") or match.group("heading"))
                ),
                promulgation,
            )
    if evidence is None:
        # Without a commencement clause, the opening date line dates either type of document.
        value, review, evidence = _opening_start(lines)
    return DocumentStart(start_date=_iso(value), needs_review=review, evidence=evidence)


def _relative_end_value(start: date | None, years: int) -> date | None:
    if start is None or years < 1:
        return None
    try:
        year = start.year + years
        last_day = monthrange(year, start.month)[1]
        if start.day > last_day:
            # A leap-day start ends on the final day of February in a non-leap target year.
            return date(year, start.month, last_day)
        return date(year, start.month, start.day) - timedelta(days=1)
    except (ValueError, OverflowError):
        return None


def relative_end_date(start_date: str, years: int) -> str | None:
    """Return the inclusive expiry of a calendar-year duration from an ISO start."""
    return _iso(_relative_end_value(_date_from_text(start_date), years))


def _relative_years(match: re.Match[str]) -> int | None:
    if match["years"] is None:
        return None
    try:
        years = int(match["years"])
    except ValueError:
        return None
    return years if 0 < years < date.max.year else None


def _resolve_ends(
    rules: Iterable[re.Match[str]], start: date | None
) -> tuple[date | None, bool, int | None]:
    findings: list[tuple[date | None, str]] = []
    durations: set[int | None] = set()
    for match in rules:
        years = _relative_years(match)
        durations.add(years)
        value = (
            _date_from_text(match["date"]) if years is None else _relative_end_value(start, years)
        )
        findings.append((value, match.group()))
    value, review, _ = _resolve_dates(findings)
    years = next(iter(durations)) if len(durations) == 1 else None
    return value, review or (start is not None and value is not None and value < start), years


def _document_end(lines: Sequence[str], start: date | None) -> tuple[date | None, bool, int | None]:
    rules = (
        match
        for section, allows_bare in _expiry_sections(lines)
        for match in _END_RULE.finditer(section)
        if match[_TARGETS] is None and (allows_bare or match.group("subject"))
    )
    return _resolve_ends(rules, start)


def detect_document_end_rule(
    document: DocumentInput, document_start: DocumentStart
) -> tuple[str | None, bool, int | None]:
    """Return the inclusive end, review flag and any unambiguous relative year count."""
    value, review, years = _document_end(
        _unquoted_lines(document_lines(document, include_code=False)),
        _date_from_text(document_start.start_date),
    )
    return _iso(value), review, years


def detect_document_end(
    document: DocumentInput, document_start: DocumentStart
) -> tuple[str | None, bool]:
    """Return the inclusive document-wide end and whether it needs review."""
    value, review, _ = detect_document_end_rule(document, document_start)
    return value, review


def _article_order(label: str) -> tuple[tuple[int, str], ...]:
    # Digit count then lexical order compares integer labels without converting long numeric tokens.
    return tuple((len(part), part) for part in _ASCII_DIGITS.findall(label))


def _article_labels(provisions: Sequence[Provision]) -> dict[str, tuple[tuple[int, str], ...]]:
    supplemental: set[int] = set()
    labels: dict[str, tuple[tuple[int, str], ...]] = {}
    for provision in sorted(provisions, key=lambda provision: provision.seq):
        if provision.kind == "부칙" or provision.parent in supplemental:
            supplemental.add(provision.seq)
        elif provision.kind == "조" and _ARTICLE.fullmatch(provision.label):
            labels[provision.label] = _article_order(provision.label)
    return labels


def _target_labels(
    target_text: str, labels: dict[str, tuple[tuple[int, str], ...]]
) -> tuple[list[str], set[str]]:
    """조항 나열과 범위를 조 번호로 펼친다. 거꾸로 적은 범위의 양 끝은 따로 돌려준다."""
    targets: list[str] = []
    backwards: set[str] = set()
    target_text = unicodedata.normalize("NFKC", target_text)
    for item in _TARGET_ITEM_COMPACT.finditer(re.sub(r"\s+", "", target_text)):
        endpoints = [
            _ASCII_DIGITS.sub(lambda number: number[0].lstrip("0") or "0", label)
            for label in (item["first"], item["range_end"] or item["naeji_end"])
            if label is not None
        ]
        if len(endpoints) == 1:
            targets.extend(endpoints)
            continue
        left, right = (_article_order(label) for label in endpoints)
        if left > right:
            backwards.update(endpoints)
            continue
        targets.extend(endpoints)
        targets.extend(label for label, order in labels.items() if left <= order <= right)
    return targets, backwards


def _by_article(
    rules: Iterable[re.Match[str]], labels: dict[str, tuple[tuple[int, str], ...]]
) -> tuple[dict[str, list[re.Match[str]]], set[str]]:
    found: dict[str, list[re.Match[str]]] = defaultdict(list)
    reversed_endpoints: set[str] = set()
    for match in rules:
        target_text = match[_TARGETS]
        if target_text is None or match["supplement_target"] is not None:
            continue
        targets, backwards = _target_labels(target_text, labels)
        reversed_endpoints.update(backwards)
        for label in dict.fromkeys(targets):
            found[label].append(match)
    return found, reversed_endpoints


def detect_provision_dates(
    document: DocumentInput,
    provisions: Sequence[Provision],
    document_start: DocumentStart | None = None,
) -> dict[str, ProvisionDates]:
    """Apply supplementary exceptions to main article labels and record unknown references."""
    if document_start is None:
        document_start = detect_document_start(document, "provision")
    lines = _unquoted_lines(document_lines(document, include_code=False))
    labels = _article_labels(provisions)
    _, supplementary_lines = _body_and_supplement(lines)
    supplement = "\n".join(supplementary_lines)
    starts, reversed_starts = _by_article(_START_RULE.finditer(supplement), labels)
    ends, reversed_ends = _by_article(_END_RULE.finditer(supplement), labels)
    reversed_endpoints = reversed_starts | reversed_ends
    promulgation = _promulgation_date(lines)
    global_start = _date_from_text(document_start.start_date)
    global_end, global_end_review, global_end_years = _document_end(lines, global_start)
    result: dict[str, ProvisionDates] = {}
    for label in dict.fromkeys((*labels, *starts, *ends, *sorted(reversed_endpoints))):
        if label in starts:
            start, start_review, _ = _resolve_starts(starts[label], promulgation)
        else:
            start, start_review = global_start, document_start.needs_review
        if label in ends:
            end, end_review, end_years = _resolve_ends(ends[label], start)
        elif global_end_years is not None and start != global_start:
            end = _relative_end_value(start, global_end_years)
            end_review, end_years = end is None, global_end_years
        else:
            end, end_review, end_years = global_end, global_end_review, global_end_years
        result[label] = ProvisionDates(
            start_date=_iso(start),
            end_date=_iso(end),
            end_years=end_years,
            needs_review=(
                label not in labels
                or label in reversed_endpoints
                or start_review
                or end_review
                or (start is not None and end is not None and end < start)
            ),
        )
    return result
