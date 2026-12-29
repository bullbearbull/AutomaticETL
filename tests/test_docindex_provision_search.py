"""조항 시행일 검색 테스트(합성 규정과 질의만 사용)."""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Any, cast

import pytest

from autoetl.docindex.contracts import IndexedProvision
from autoetl.docindex.provision_search import ProvisionSearchResult, search_provisions
from autoetl.docindex.store import DocumentIndex
from autoetl.parser.contracts import ParsedDocument

_FIXTURE = Path(__file__).parent / "fixtures" / "provision_questions.json"


def _document(name: str, text: str) -> ParsedDocument:
    data = text.encode()
    meta = {
        "source_path": name,
        "format": "pdf",
        "file_size_bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "page_count": 1,
    }
    bbox = {
        "x0": 0,
        "top": 0,
        "x1": 1,
        "bottom": 1,
        "norm_x0": 0,
        "norm_top": 0,
        "norm_x1": 1,
        "norm_bottom": 1,
    }
    route = {
        "page": 1,
        "category": "digital_text",
        "primary_strategy": "native_text",
        "confidence": 1,
        "metrics": {"page": 1, "width_pt": 1, "height_pt": 1, "aspect_ratio": 1},
    }
    return ParsedDocument.model_validate(
        {
            "document": meta,
            "routing_plan": {
                "document": meta,
                "summary": {"total_pages": 1, "analyzed_pages": 1},
            },
            "pages": [
                {
                    "page": 1,
                    "route": route,
                    "blocks": [
                        {
                            "block_id": "fictional-block",
                            "page": 1,
                            "reading_order": 0,
                            "kind": "paragraph",
                            "strategy": "native_text",
                            "bbox": bbox,
                            "text": text,
                        }
                    ],
                }
            ],
        }
    )


def _date_ms(value: str) -> int:
    return (date.fromisoformat(value) - date(1970, 1, 1)).days * 86_400_000


def _version_document(rule: dict[str, Any], version: dict[str, Any]) -> ParsedDocument:
    lines = [f"{rule['name']} {version['id']}"]
    for article in version["articles"]:
        lines.append(f"{article['label']}({article['title']}) {article['text']}")
        for paragraph in article.get("paragraphs", []):
            lines.append(f"{paragraph['label']} {paragraph['text']}")
    lines.extend(["부칙", f"이 규정은 {version['start']}부터 시행한다."])
    return _document(f"{rule['key']}/{rule['name']}.pdf", "\n".join(lines))


@contextmanager
def _build_fixture_index(
    path: Path,
) -> Iterator[
    tuple[
        DocumentIndex,
        dict[tuple[str, str, str], str],
        dict[str, tuple[str, str]],
        dict[str, str],
    ]
]:
    payload = json.loads(_FIXTURE.read_text(encoding="utf-8"))
    expected_ids: dict[tuple[str, str, str], str] = {}
    doc_versions: dict[str, tuple[str, str]] = {}
    article_by_provision: dict[str, str] = {}
    with DocumentIndex(path) as index:
        for rule in payload["rules"]:
            for version in reversed(rule["versions"]):
                doc_id, *_ = index.index_parsed_document(
                    _version_document(rule, version),
                    doc_type="provision",
                    version_insert_date_ms=_date_ms(version["start"]),
                )
                doc_versions[doc_id] = (rule["key"], version["id"])
                rows = index.list_provisions(doc_id)
                by_id = {row.provision_id: row for row in rows}
                for row in rows:
                    expected_ids[(rule["key"], version["id"], row.label)] = row.provision_id
                    current: IndexedProvision | None = row
                    while current is not None and current.kind != "조":
                        current = (
                            by_id.get(current.parent_id) if current.parent_id is not None else None
                        )
                    if current is not None:
                        article_by_provision[row.provision_id] = current.provision_id
                    if row.kind == "항" and row.parent_id is not None:
                        parent = by_id[row.parent_id]
                        expected_ids[(rule["key"], version["id"], f"{parent.label}{row.label}")] = (
                            row.provision_id
                        )
        yield index, expected_ids, doc_versions, article_by_provision


def _load_fixture() -> dict[str, Any]:
    return cast(dict[str, Any], json.loads(_FIXTURE.read_text(encoding="utf-8")))


def _hit_labels(hits: list[Any], doc_versions: dict[str, tuple[str, str]]) -> list[str]:
    return [f"{doc_versions.get(hit.doc_id, ('?', '?'))[0]}:{hit.label}" for hit in hits]


def test_fixture_quality_and_document_search_baseline(tmp_path: Path) -> None:
    payload = _load_fixture()
    questions = payload["questions"]
    assert len(questions) >= 40
    assert sum(item["expected"] is None for item in questions) >= 5

    with _build_fixture_index(tmp_path / "fixture.sqlite") as (
        index,
        expected_ids,
        doc_versions,
        article_by_provision,
    ):
        provision_hit1 = 0
        provision_hit3 = 0
        document_hit1 = 0
        document_hit3 = 0
        answered = 0
        no_answer_provision_false_positives = 0
        no_answer_document_false_positives = 0
        no_answer_provision_failures: list[str] = []
        no_answer_document_failures: list[str] = []
        provision_failures: list[str] = []
        document_failures: list[str] = []

        for item in questions:
            expected = item["expected"]
            result = search_provisions(index, item["query"], as_of=item["as_of"], top_k=3)
            document_result = index.search(item["query"], top_k=3)
            if expected is None:
                no_answer_provision_false_positives += int(bool(result.hits))
                no_answer_document_false_positives += int(bool(document_result.hits))
                if result.hits:
                    labels = _hit_labels(result.hits, doc_versions)
                    no_answer_provision_failures.append(
                        f"{item['query']} @ {item['as_of']}: {labels}"
                    )
                if document_result.hits:
                    versions = [
                        doc_versions.get(hit.doc_id, ("?", "?")) for hit in document_result.hits
                    ]
                    no_answer_document_failures.append(
                        f"{item['query']} @ {item['as_of']}: {versions}"
                    )
                continue

            answered += 1
            expected_id = expected_ids[(expected["rule"], expected["version"], expected["label"])]
            expected_doc_id = expected_id.split(":p", 1)[0]
            provision_ids = [hit.provision_id for hit in result.hits]
            document_ids = [hit.doc_id for hit in document_result.hits]
            if re.fullmatch(r"제\d+조(?:의\d+)?", expected["label"]):
                provision_hit1 += int(
                    bool(provision_ids)
                    and article_by_provision.get(provision_ids[0]) == expected_id
                )
                provision_hit3 += int(
                    any(
                        article_by_provision.get(provision_id) == expected_id
                        for provision_id in provision_ids[:3]
                    )
                )
            else:
                provision_hit1 += int(bool(provision_ids) and provision_ids[0] == expected_id)
                provision_hit3 += int(expected_id in provision_ids[:3])
            document_hit1 += int(bool(document_ids) and document_ids[0] == expected_doc_id)
            document_hit3 += int(expected_doc_id in document_ids[:3])
            if re.fullmatch(r"제\d+조(?:의\d+)?", expected["label"]):
                first_ok = (
                    bool(provision_ids)
                    and article_by_provision.get(provision_ids[0]) == expected_id
                )
            else:
                first_ok = bool(provision_ids) and provision_ids[0] == expected_id
            if not first_ok:
                provision_failures.append(
                    f"{item['query']} @ {item['as_of']}: expected "
                    f"{expected['rule']}:{expected['version']}:{expected['label']}, "
                    f"got {_hit_labels(result.hits, doc_versions)}"
                )
            if not document_ids or document_ids[0] != expected_doc_id:
                document_failures.append(
                    f"{item['query']} @ {item['as_of']}: expected "
                    f"{expected['rule']}:{expected['version']}, got "
                    f"{[doc_versions.get(doc_id, ('?', '?')) for doc_id in document_ids]}"
                )

        provision_hit1_rate = provision_hit1 / answered
        provision_hit3_rate = provision_hit3 / answered
        document_hit1_rate = document_hit1 / answered
        document_hit3_rate = document_hit3 / answered
        print(f"provision hit@1: {provision_hit1}/{answered} = {provision_hit1_rate:.3f}")
        print(f"provision hit@3: {provision_hit3}/{answered} = {provision_hit3_rate:.3f}")
        print(f"document hit@1: {document_hit1}/{answered} = {document_hit1_rate:.3f}")
        print(f"document hit@3: {document_hit3}/{answered} = {document_hit3_rate:.3f}")
        print(f"no-answer provision false positives: {no_answer_provision_false_positives}")
        print(f"no-answer document false positives: {no_answer_document_false_positives}")
        print("provision no-answer false positives:")
        for failure in no_answer_provision_failures:
            print(f"  - {failure}")
        print("document no-answer false positives:")
        for failure in no_answer_document_failures:
            print(f"  - {failure}")
        print("provision hit@1 failures:")
        for failure in provision_failures:
            print(f"  - {failure}")
        print("document hit@1 failures:")
        for failure in document_failures:
            print(f"  - {failure}")

        assert provision_hit1_rate >= 0.75
        assert provision_hit3_rate >= 0.90
        assert provision_hit1_rate >= document_hit1_rate
        assert provision_hit3_rate >= document_hit3_rate


@pytest.mark.parametrize("as_of", ["2025-02-30", "2025-1-1", "", "2025-04-31"])
def test_invalid_as_of_fails_before_index_access(as_of: str) -> None:
    with pytest.raises(ValueError):
        search_provisions(cast(Any, object()), "숙박비", as_of=as_of)


def test_empty_reasons_and_inclusive_boundaries(tmp_path: Path) -> None:
    with DocumentIndex(tmp_path / "empty.sqlite") as empty:
        result = search_provisions(empty, "숙박비", as_of="2025-01-01")
        assert result.reason == "no_provisions"
        assert result.hits == []

    payload = _load_fixture()
    travel = next(rule for rule in payload["rules"] if rule["key"] == "travel")
    with DocumentIndex(tmp_path / "travel.sqlite") as index:
        for version in travel["versions"]:
            index.index_parsed_document(
                _version_document(travel, version),
                doc_type="provision",
                version_insert_date_ms=_date_ms(version["start"]),
            )
        before = search_provisions(index, "숙박비", as_of="2022-12-31")
        assert before.reason == "no_valid_version"
        assert "2023-01-01" in before.message
        assert before.valid_provision_count == 0

        first_day = search_provisions(index, "숙박비", as_of="2023-01-01")
        assert first_day.hits
        assert all(
            hit.effective_start_date <= "2023-01-01" <= hit.effective_end_date
            for hit in first_day.hits
        )
        assert (
            first_day.valid_provision_count + first_day.excluded_provision_count
            == first_day.total_provision_count
        )

        border = search_provisions(index, "숙박비", as_of="2025-01-01")
        assert border.hits
        assert all("90000" in hit.text for hit in border.hits)

        missing = search_provisions(index, "없는질의", as_of="2025-01-01")
        assert missing.reason == "no_match"
        assert missing.valid_provision_count > 0


def test_article_number_is_exact_and_children_replace_ancestors(tmp_path: Path) -> None:
    articles = "\n".join(
        [
            "제2조(숙박비) 숙박비는 70000원이다.\n① 서울 숙박비는 70000원이다.",
            "제12조(교통비) 교통비는 실제 금액이다.\n① 기차 교통비\n② 버스 교통비\n③ 택시 교통비",
            "제12조의2(교통비 추가) 추가 교통비는 택시비이다.",
            "제120조(기타) 기타 비용은 승인받는다.",
        ]
    )
    parsed = _document(
        "규정.pdf", f"모형 규정\n{articles}\n부칙\n이 규정은 2031년 1월 1일부터 시행한다."
    )
    with DocumentIndex(tmp_path / "articles.sqlite") as index:
        _doc_id, *_ = index.index_parsed_document(parsed, doc_type="provision")
        twelfth = search_provisions(index, "제12조", as_of="2032-01-01")
        assert [hit.label for hit in twelfth.hits] == ["제12조"]

        supplement = search_provisions(index, "12조의2", as_of="2032-01-01")
        assert [hit.label for hit in supplement.hits] == ["제12조의2"]

        paragraph = search_provisions(index, "제12조제3항", as_of="2032-01-01")
        assert [hit.label for hit in paragraph.hits] == ["제3항"]
        assert paragraph.hits[0].parent_labels[-1] == "제12조"

        hotel = search_provisions(index, "서울 숙박비", as_of="2032-01-01")
        assert [hit.label for hit in hotel.hits] == ["제1항"]
        assert hotel.hits[0].parent_labels[-1] == "제2조"
        assert len({hit.provision_id for hit in hotel.hits}) == len(hotel.hits)


def test_doc_filter_insert_warning_and_deterministic_order(tmp_path: Path) -> None:
    payload = _load_fixture()
    travel = next(rule for rule in payload["rules"] if rule["key"] == "travel")
    paths = [tmp_path / "a.sqlite", tmp_path / "b.sqlite"]
    results: list[ProvisionSearchResult] = []
    for db_path, versions in zip(
        paths, (travel["versions"], list(reversed(travel["versions"]))), strict=True
    ):
        with DocumentIndex(db_path) as index:
            target_doc_id = ""
            for version in versions:
                doc_id, *_ = index.index_parsed_document(
                    _version_document(travel, version),
                    doc_type="provision",
                    version_insert_date_ms=_date_ms(version["start"]),
                )
                if version["id"] == "2025":
                    target_doc_id = doc_id
            scoped = search_provisions(index, "숙박비", as_of="2025-01-01", doc_id=target_doc_id)
            assert scoped.hits
            assert all(hit.doc_id == target_doc_id for hit in scoped.hits)
            results.append(search_provisions(index, "숙박비", as_of="2025-01-01", top_k=5))

    assert [(hit.provision_id, hit.score) for hit in results[0].hits] == [
        (hit.provision_id, hit.score) for hit in results[1].hits
    ]

    undated = _document("미정.pdf", "제1조(안내) 숙박비 안내\n부칙")
    with DocumentIndex(tmp_path / "undated.sqlite") as index:
        index.index_parsed_document(
            undated,
            doc_type="provision",
            version_insert_date_ms=_date_ms("2030-01-01"),
        )
        warned = search_provisions(index, "숙박비", as_of="2031-01-01")
        assert warned.hits
        assert any("추정" in warning for warning in warned.warnings)


def test_synonyms_and_title_weighting(tmp_path: Path) -> None:
    parsed = _document(
        "휴가 규정.pdf",
        "모형 규정\n제1조(휴가) 휴가 신청 방법을 정한다.\n"
        "제2조(기타) 급여와 휴가 기록을 보관한다.\n부칙\n"
        "이 규정은 2031년 1월 1일부터 시행한다.",
    )
    with DocumentIndex(tmp_path / "synonym.sqlite") as index:
        index.index_parsed_document(parsed, doc_type="provision")
        titled = search_provisions(index, "휴가", as_of="2032-01-01")
        assert titled.hits[0].label == "제1조"
        assert titled.hits[0].score > titled.hits[1].score

        expanded = search_provisions(index, "연차", as_of="2032-01-01", synonyms={"연차": ["휴가"]})
        assert expanded.hits[0].label == "제1조"


def test_amounts_in_jo_are_not_article_numbers(tmp_path: Path) -> None:
    lines = [
        "제1조(예산) 연간 예산은 12조원이다. 사업비는 1조 5천억이다.",
        "제12조(원칙) 지출은 승인을 받는다.",
        "부칙",
        "이 규정은 2025-01-01부터 시행한다.",
    ]
    with DocumentIndex(tmp_path / "amount.db") as index:
        index.index_parsed_document(
            _document("예산.pdf", "\n".join(lines)),
            doc_type="provision",
            version_insert_date_ms=_date_ms("2025-01-01"),
        )
        for query in ("12조원", "예산 12조원", "1조 5천억"):
            hits = search_provisions(index, query, as_of="2025-06-01").hits
            assert "제1조" in [hit.label for hit in hits], query
        for query in ("12조", "제12조 원칙", "12조 원칙"):
            hits = search_provisions(index, query, as_of="2025-06-01").hits
            assert [hit.label for hit in hits] == ["제12조"], query


@pytest.mark.parametrize("query", ["ABC", "abc"])
def test_compatibility_characters_match(tmp_path: Path, query: str) -> None:
    lines = [
        "제1조(대상) \uff21\uff22\uff23 장비를 다룬다.",
        "제2조(기타) 다른 내용이다.",
        "부칙",
        "이 규정은 2025-01-01부터 시행한다.",
    ]
    with DocumentIndex(tmp_path / "wide.db") as index:
        index.index_parsed_document(
            _document("장비.pdf", "\n".join(lines)),
            doc_type="provision",
            version_insert_date_ms=_date_ms("2025-01-01"),
        )
        hits = search_provisions(index, query, as_of="2025-06-01").hits

    assert [hit.label for hit in hits] == ["제1조"]


def test_performance_200_versions_300_articles() -> None:
    with DocumentIndex(":memory:") as index:
        documents: list[tuple[Any, ...]] = []
        provisions: list[tuple[Any, ...]] = []
        for version in range(200):
            doc_id = f"doc_{version:03d}"
            documents.append(
                (
                    doc_id,
                    f"rule_{version:03d}.pdf",
                    "pdf",
                    hashlib.sha256(doc_id.encode()).hexdigest(),
                    f"규정 {version}",
                    1,
                    "{}",
                )
            )
            for article in range(300):
                label = f"제{article + 1}조"
                provisions.append(
                    (
                        f"{doc_id}:p{article:04d}",
                        doc_id,
                        0,
                        article + 1,
                        "조",
                        label,
                        "숙박비",
                        None,
                        "[]",
                        "숙박비는 70000원이다.",
                        hashlib.sha256(f"{doc_id}:{article}".encode()).hexdigest(),
                        "2020-01-01",
                        "2999-12-31",
                        "auto",
                        "default",
                        0,
                        None,
                        "[]",
                        None,
                        0,
                    )
                )
        index._conn.executemany(
            "INSERT INTO documents (doc_id, source_path, format, sha256, title, page_count, "
            "metadata_json) VALUES (?, ?, ?, ?, ?, ?, ?)",
            documents,
        )
        index._conn.executemany(
            "INSERT INTO provisions (provision_id, doc_id, version_insert_date_ms, seq, kind, "
            "label, title, parent_id, category_path_json, text, text_sha256, "
            "effective_start_date, effective_end_date, start_source, end_source, needs_review, "
            "previous_provision_id, lineage_key, detected_end_date, detection_needs_review) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            provisions,
        )
        index._conn.commit()

        changes_before = index._conn.total_changes
        times = []
        # 시험 컴퓨터가 잠깐 멈추면 한 번 잰 값은 느리게 나온다. 가장 빠른 값으로 본다.
        for _ in range(3):
            started = time.perf_counter()
            result = search_provisions(index, "숙박비", as_of="2025-01-01", top_k=5)
            times.append(time.perf_counter() - started)
        elapsed = min(times)
        assert index._conn.total_changes == changes_before
        print(f"200 versions x 300 articles: {elapsed:.3f}s")
        assert result.valid_provision_count == 60_000
        assert len(result.hits) == 5
        assert elapsed < 1.0
