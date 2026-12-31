"""지정한 시행일의 조항만 검색한다."""

from __future__ import annotations

import re
import sqlite3
import time
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from functools import partial
from typing import Any, Literal

from autoetl.docindex.store import DocumentIndex
from autoetl.docindex.tokenizer import extract_index_tokens, extract_query_terms

# '12조원', '1조 5천억'은 금액이다. '제'를 붙였거나 '원칙'처럼 이어지면 조항 번호로 본다.
_AMOUNT_HEAD = r"(?<!제)(?<!제 )(?<![\d,.])\d[\d,.]*\s*조\s*"
_AMOUNT_RES = (
    re.compile(_AMOUNT_HEAD + r"(?:\d[\d,]*\s*[천백십]?|[천백십])\s*억"),
    re.compile(
        _AMOUNT_HEAD + r"(?:원|달러|유로|위안|엔)"
        r"(?=[^가-힣]|$|[은는이가을를의에과와도씩짜대]|규모|이상|이하|정도|가량|어치)"
    ),
)
_ARTICLE_LABEL_RE = re.compile(r"제?\s*(\d+)\s*조(?:\s*의\s*(\d+))?")
_PARAGRAPH_LABEL_RE = re.compile(r"제?\s*(\d+)\s*항")
_ITEM_LABEL_RE = re.compile(r"제?\s*(\d+)\s*호")
# 질의의 '제5조의2 제3항 제1호'. 항과 호는 없어도 된다.
_ARTICLE_QUERY_RE = re.compile(
    _ARTICLE_LABEL_RE.pattern
    + r"(?:\s*"
    + _PARAGRAPH_LABEL_RE.pattern
    + r")?(?:\s*"
    + _ITEM_LABEL_RE.pattern
    + ")?"
)
# 조항 번호를 지운 뒤 남는 범위말은 찾는 말이 아니다.
_CONNECTOR_TERMS = frozenset({"부터", "까지", "내지"})
_ASCII_TERM_RE = re.compile(r"[0-9a-z]")


# 칸 이름으로 읽는 sqlite3.Row. 검사기가 순번으로만 읽는 열로 보지 않게 Any로 둔다.
_Row = Any


@dataclass(frozen=True)
class ProvisionSearchHit:
    """시행일 조건을 통과한 조항 검색 결과 1건."""

    provision_id: str
    doc_id: str
    source_path: str
    kind: str
    label: str
    title: str
    parent_labels: list[str]
    text: str
    effective_start_date: str
    effective_end_date: str
    start_source: str
    end_source: str
    needs_review: bool
    score: float
    matched_terms: list[str]


@dataclass(frozen=True)
class ProvisionSearchResult:
    """조항 검색 결과와 시행일 제외 집계."""

    query: str
    as_of: str
    hits: list[ProvisionSearchHit] = field(default_factory=list)
    total_provision_count: int = 0
    valid_provision_count: int = 0
    excluded_provision_count: int = 0
    earliest_start_date: str | None = None
    latest_end_date: str | None = None
    reason: Literal["ok", "no_provisions", "no_valid_version", "no_match"] = "no_match"
    message: str = ""
    warnings: list[str] = field(default_factory=list)
    elapsed_ms: float = 0.0

    @property
    def total_count(self) -> int:
        """전체 조항 수 별칭."""
        return self.total_provision_count

    @property
    def valid_count(self) -> int:
        """유효 조항 수 별칭."""
        return self.valid_provision_count

    @property
    def excluded_count(self) -> int:
        """시행일로 제외된 조항 수 별칭."""
        return self.excluded_provision_count

    @property
    def empty_reason(self) -> str | None:
        """결과가 없을 때만 이유를 돌려준다."""
        return None if self.hits else self.reason

    @property
    def earliest_date(self) -> str | None:
        """가장 이른 시행일 별칭."""
        return self.earliest_start_date

    @property
    def latest_date(self) -> str | None:
        """가장 늦은 종료일 별칭."""
        return self.latest_end_date


@dataclass(frozen=True)
class _Parent:
    provision_id: str
    parent_id: str | None
    kind: str
    label: str


@dataclass(frozen=True)
class _ArticleReference:
    number: int
    supplement: int = 0
    paragraph: int | None = None
    item: int | None = None
    in_supplement: bool = False


def _validate_as_of(as_of: str) -> str:
    try:
        parsed = date.fromisoformat(as_of)
    except (TypeError, ValueError) as exc:
        raise ValueError("as_of는 유효한 YYYY-MM-DD 날짜여야 합니다.") from exc
    if parsed.isoformat() != as_of:
        raise ValueError("as_of는 유효한 YYYY-MM-DD 날짜여야 합니다.")
    return as_of


def _expand_terms(query: str, synonyms: Mapping[str, Sequence[str]] | None) -> list[str]:
    terms = extract_query_terms(query)
    if not synonyms or not query.strip():
        return terms
    low_q = query.lower()
    expanded = list(terms)
    for head, aliases in synonyms.items():
        group = [head, *aliases]
        if any(item.strip() and item.strip().lower() in low_q for item in group):
            expanded.extend(token for item in group for token in extract_query_terms(item))
    return list(dict.fromkeys(expanded))


def _article_key(label: str) -> tuple[int, int] | None:
    match = _ARTICLE_LABEL_RE.fullmatch(label.strip())
    if match is None:
        return None
    return int(match.group(1)), int(match.group(2) or 0)


def _paragraph_number(label: str) -> int | None:
    match = _PARAGRAPH_LABEL_RE.fullmatch(label.strip())
    return int(match.group(1)) if match is not None else None


def _item_number(label: str) -> int | None:
    match = _ITEM_LABEL_RE.fullmatch(label.strip())
    return int(match.group(1)) if match is not None else None


def _article_matches(query: str) -> list[re.Match[str]]:
    """질의에서 조항 번호를 찾는다. 금액의 '조'는 뺀다."""
    amounts = [match.span() for pattern in _AMOUNT_RES for match in pattern.finditer(query)]
    return [
        match
        for match in _ARTICLE_QUERY_RE.finditer(query)
        if not any(start <= match.start(1) < end for start, end in amounts)
    ]


def _without_spans(query: str, matches: Sequence[re.Match[str]]) -> str:
    for match in reversed(matches):
        query = f"{query[: match.start()]} {query[match.end() :]}"
    return query


def _query_article_reference(
    query: str, matches: Sequence[re.Match[str]]
) -> _ArticleReference | None:
    """첫 조항 번호를 읽는다. 바로 앞에 '부칙'이 있으면 부칙의 조항이다."""
    if not matches:
        return None
    match = matches[0]
    paragraph = int(match.group(3)) if match.group(3) is not None else None
    item = int(match.group(4)) if match.group(4) is not None else None
    # "부칙의 제2조", "부칙: 제2조"도 부칙의 조항을 묻는 것이다.
    in_supplement = bool(re.search(r"부칙\s*(?:의|[:\uff1a])?\s*$", query[: match.start()]))
    return _ArticleReference(
        int(match.group(1)), int(match.group(2) or 0), paragraph, item, in_supplement
    )


def _query_terms(
    query: str,
    matches: Sequence[re.Match[str]],
    reference: _ArticleReference | None,
    synonyms: Mapping[str, Sequence[str]] | None,
) -> list[str]:
    """조항 번호를 뺀 나머지에서 찾는 말을 고른다."""
    rest = _without_spans(query, matches)
    if reference is not None and reference.in_supplement:
        rest = re.sub(r"부칙\s*(?:의|[:\uff1a])?", " ", rest, count=1)
    terms = _expand_terms(rest, synonyms)
    if reference is None:
        return terms
    return [term for term in terms if term not in _CONNECTOR_TERMS]


def _ancestors(provision_id: str, parents: Mapping[str, _Parent]) -> list[_Parent]:
    chain: list[_Parent] = []
    seen: set[str] = set()
    row = parents.get(provision_id)
    current = row.parent_id if row is not None else None
    while current is not None and current not in seen:
        seen.add(current)
        parent = parents.get(current)
        if parent is None:
            break
        chain.append(parent)
        current = parent.parent_id
    chain.reverse()
    return chain


def _load_parents(conn: sqlite3.Connection, doc_id: str | None) -> dict[str, _Parent]:
    parent_rows = conn.execute(
        "SELECT provision_id, parent_id, kind, label FROM provisions"
        + (" WHERE doc_id = ?" if doc_id is not None else ""),
        (doc_id,) if doc_id is not None else (),
    ).fetchall()
    return {
        str(row["provision_id"]): _Parent(
            str(row["provision_id"]),
            str(row["parent_id"]) if row["parent_id"] is not None else None,
            str(row["kind"]),
            str(row["label"]),
        )
        for row in parent_rows
    }


def _article_for(provision_id: str, parents: Mapping[str, _Parent]) -> tuple[int, int] | None:
    current: str | None = provision_id
    seen: set[str] = set()
    while current is not None and current not in seen:
        seen.add(current)
        row = parents[current]
        if row.kind == "조":
            return _article_key(row.label)
        current = row.parent_id
    return None


def _in_supplement(provision_id: str, parents: Mapping[str, _Parent]) -> bool:
    if provision_id in parents and parents[provision_id].kind == "부칙":
        return True
    return any(parent.kind == "부칙" for parent in _ancestors(provision_id, parents))


def _folded(text: str) -> str:
    """색인 토큰과 같은 방식으로 호환 문자와 대소문자를 맞춘다."""
    return unicodedata.normalize("NFKC", text).lower()


def _match_terms(terms: Sequence[str], heading: str, text: str) -> tuple[list[str], int, int]:
    heading_tokens: set[str] | None = None
    text_tokens: set[str] | None = None
    matched: list[str] = []
    title_hits = 0
    text_hits = 0
    low_heading = _folded(heading)
    low_text = _folded(text)
    for term in terms:
        if _ASCII_TERM_RE.search(term):
            if heading_tokens is None or text_tokens is None:
                heading_tokens = set(extract_index_tokens(heading))
                text_tokens = set(extract_index_tokens(text))
            in_title = term in heading_tokens
            in_text = term in text_tokens
        else:
            in_title = term in low_heading
            in_text = term in low_text
        if in_title or in_text:
            matched.append(term)
        title_hits += int(in_title)
        text_hits += int(in_text)
    return matched, title_hits, text_hits


def _result(
    *,
    query: str,
    as_of: str,
    started: float,
    total: int,
    valid: int,
    earliest: str | None,
    latest: str | None,
    reason: Literal["ok", "no_provisions", "no_valid_version", "no_match"],
    message: str,
    hits: list[ProvisionSearchHit] | None = None,
) -> ProvisionSearchResult:
    final_hits = hits or []
    warnings: list[str] = []
    if any(hit.needs_review for hit in final_hits):
        warnings.append("검토가 필요한 조항이 포함되어 있습니다.")
    if any(hit.start_source == "insert" for hit in final_hits):
        warnings.append("파일을 넣은 날을 시행일로 추정한 조항이 포함되어 있습니다.")
    return ProvisionSearchResult(
        query=query,
        as_of=as_of,
        hits=final_hits,
        total_provision_count=total,
        valid_provision_count=valid,
        excluded_provision_count=total - valid,
        earliest_start_date=earliest,
        latest_end_date=latest,
        reason=reason,
        message=message,
        warnings=warnings,
        elapsed_ms=round((time.perf_counter() - started) * 1000.0, 3),
    )


def _scope_stats(
    conn: sqlite3.Connection, as_of: str, doc_id: str | None
) -> tuple[int, int, str | None, str | None]:
    """조회 범위의 전체 수, 그날 유효한 수, 가장 이른 시행일, 가장 늦은 종료일."""
    params: list[Any] = [as_of, as_of]
    if doc_id is not None:
        params.append(doc_id)
    stats = conn.execute(
        "SELECT COUNT(*), "
        "COALESCE(SUM(CASE WHEN effective_start_date <= ? AND effective_end_date >= ? "
        "THEN 1 ELSE 0 END), 0), "
        "MIN(effective_start_date), MAX(effective_end_date) "
        f"FROM provisions{' WHERE doc_id = ?' if doc_id is not None else ''}",
        params,
    ).fetchone()
    assert stats is not None
    earliest = str(stats[2]) if stats[2] is not None else None
    latest = str(stats[3]) if stats[3] is not None else None
    return int(stats[0]), int(stats[1]), earliest, latest


def _valid_rows(conn: sqlite3.Connection, as_of: str, doc_id: str | None) -> list[_Row]:
    """그날 유효한 조항."""
    conditions = ["p.effective_start_date <= ?", "p.effective_end_date >= ?"]
    params: list[Any] = [as_of, as_of]
    if doc_id is not None:
        conditions.append("p.doc_id = ?")
        params.append(doc_id)
    return conn.execute(
        "SELECT p.provision_id, p.doc_id, d.source_path, d.title AS document_title, "
        "p.kind, p.label, p.title, p.text, "
        "p.effective_start_date, p.effective_end_date, p.start_source, p.end_source, "
        "p.needs_review, p.parent_id "
        "FROM provisions p JOIN documents d ON d.doc_id = p.doc_id "
        "WHERE " + " AND ".join(conditions),
        params,
    ).fetchall()


def _with_any_term(rows: list[_Row], terms: Sequence[str]) -> list[_Row]:
    """영문·숫자 검색어는 토큰을 나누기 전에 글자가 있는 후보만 남긴다.

    SQLite의 lower()는 호환 문자를 맞추지 않으므로 여기서 거른다.
    """
    if not any(_ASCII_TERM_RE.search(term) for term in terms):
        return rows
    return [
        row
        for row in rows
        if (folded := _folded(f"{row['label']} {row['title']} {row['text']}"))
        and any(term in folded for term in terms)
    ]


def _is_item_target(
    row: _Row, reference: _ArticleReference, parents: Mapping[str, _Parent]
) -> bool:
    """물은 호인지 본다. 항까지 물었으면 윗단계 항의 번호도 맞아야 한다."""
    if row["kind"] != "호" or _item_number(str(row["label"])) != reference.item:
        return False
    if reference.paragraph is None or row["parent_id"] is None:
        return True
    return _paragraph_number(parents[str(row["parent_id"])].label) == reference.paragraph


def _exact_target(
    row: _Row,
    reference: _ArticleReference,
    terms: Sequence[str],
    parents: Mapping[str, _Parent],
) -> bool | None:
    """조항 번호를 물었을 때 이 조항을 볼지 정한다. 보지 않으면 None, 번호가 꼭 맞으면 True."""
    article = _article_for(str(row["provision_id"]), parents)
    if article != (reference.number, reference.supplement):
        return None
    if reference.in_supplement and not _in_supplement(str(row["provision_id"]), parents):
        return None
    if reference.item is not None:
        return True if _is_item_target(row, reference, parents) else None
    if reference.paragraph is not None:
        matches = (
            row["kind"] == "항" and _paragraph_number(str(row["label"])) == reference.paragraph
        )
        return True if matches else None
    exact = bool(row["kind"] == "조")
    return exact if terms or exact else None


_Scored = tuple[float, str, str, str, _Row, list[str]]


def _score_row(
    row: _Row,
    terms: Sequence[str],
    reference: _ArticleReference | None,
    parents: Mapping[str, _Parent],
) -> _Scored | None:
    exact_target = False
    if reference is not None:
        target = _exact_target(row, reference, terms, parents)
        if target is None:
            return None
        exact_target = target
    heading = f"{row['label']} {row['title']}"
    if exact_target:
        heading += f" {row['document_title']}"
    matched, title_hits, text_hits = _match_terms(terms, heading, str(row["text"]))
    if terms and not matched:
        return None
    term_count = max(len(terms), 1)
    lexical_score = 4.0 * title_hits / term_count + text_hits / term_count if terms else 0.0
    score = 1.0 + lexical_score if exact_target else lexical_score
    return (
        round(score, 6),
        str(row["effective_start_date"]),
        str(row["doc_id"]),
        str(row["provision_id"]),
        row,
        matched,
    )


def _ranked(
    rows: Sequence[_Row],
    terms: Sequence[str],
    reference: _ArticleReference | None,
    parents: Mapping[str, _Parent],
) -> list[_Scored]:
    """점수를 매기고, 아랫단계가 걸린 조항의 윗단계를 뺀 뒤 순서대로 놓는다."""
    scored = [
        item for row in rows if (item := _score_row(row, terms, reference, parents)) is not None
    ]
    suppressed = {parent.provision_id for item in scored for parent in _ancestors(item[3], parents)}
    scored = [item for item in scored if item[3] not in suppressed]
    scored.sort(key=lambda item: (-item[0], item[1], item[2], item[3]))
    return scored


def _hit(item: _Scored, parents: Mapping[str, _Parent]) -> ProvisionSearchHit:
    score, _start, _doc, provision_id, row, matched = item
    return ProvisionSearchHit(
        provision_id=provision_id,
        doc_id=str(row["doc_id"]),
        source_path=str(row["source_path"]),
        kind=str(row["kind"]),
        label=str(row["label"]),
        title=str(row["title"]),
        parent_labels=[parent.label for parent in _ancestors(provision_id, parents)],
        text=str(row["text"]),
        effective_start_date=str(row["effective_start_date"]),
        effective_end_date=str(row["effective_end_date"]),
        start_source=str(row["start_source"]),
        end_source=str(row["end_source"]),
        needs_review=bool(row["needs_review"]),
        score=score,
        matched_terms=matched,
    )


def search_provisions(
    index: DocumentIndex,
    query: str,
    *,
    as_of: str,
    top_k: int = 5,
    doc_id: str | None = None,
    synonyms: Mapping[str, Sequence[str]] | None = None,
) -> ProvisionSearchResult:
    """지정한 날짜에 유효한 조항만 조회해 관련 순서로 돌려준다."""
    started = time.perf_counter()
    as_of = _validate_as_of(as_of)
    conn = index._conn
    total, valid, earliest, latest = _scope_stats(conn, as_of, doc_id)
    finish = partial(
        _result,
        query=query,
        as_of=as_of,
        started=started,
        total=total,
        valid=valid,
        earliest=earliest,
        latest=latest,
    )
    if total == 0:
        return finish(reason="no_provisions", message="조회 범위에 조항을 가진 문서가 없습니다.")
    if valid == 0:
        return finish(
            reason="no_valid_version",
            message=(
                f"{as_of}에 유효한 조항 버전이 없습니다. "
                f"(가장 이른 시행일: {earliest}, 가장 늦은 종료일: {latest})"
            ),
        )

    no_match = f"{as_of}에 유효한 조항 중 질의와 일치하는 조항이 없습니다."
    article_matches = _article_matches(query)
    reference = _query_article_reference(query, article_matches)
    terms = _query_terms(query, article_matches, reference, synonyms)
    if not terms and reference is None:
        return finish(reason="no_match", message=no_match)

    rows = _valid_rows(conn, as_of, doc_id)
    if reference is None:
        rows = _with_any_term(rows, terms)
    needs_parents = reference is not None or any(row["parent_id"] is not None for row in rows)
    parents = _load_parents(conn, doc_id) if needs_parents else {}
    scored = _ranked(rows, terms, reference, parents)
    hits = [_hit(item, parents) for item in scored[: max(0, int(top_k))]]
    if hits:
        return finish(reason="ok", message="", hits=hits)
    return finish(reason="no_match", message=no_match)


__all__ = ["ProvisionSearchHit", "ProvisionSearchResult", "search_provisions"]
