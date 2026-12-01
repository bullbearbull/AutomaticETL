"""Persist synthetic provisions alongside the existing document index."""

from __future__ import annotations

import hashlib
import sqlite3
import unicodedata
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from autoetl.docindex.store import DocumentIndex
from autoetl.parser.contracts import ParsedDocument

if TYPE_CHECKING:
    from autoetl.docindex.contracts import IndexedProvision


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


def _version(
    name: str, edition: str, articles: str, starts: str, extra: str = ""
) -> ParsedDocument:
    return _document(
        name,
        f"모형 운영 규정 {edition}\n제1장 보관\n{articles}\n부칙\n"
        f"이 규정은 {starts}부터 시행한다.\n{extra}",
    )


def test_index_stores_detected_provisions_references_and_user_dates(tmp_path: Path) -> None:
    parsed = _version(
        "모형.pdf",
        "개정",
        "제1조(목적) 제2조에 따른다.\n① 종이 모형을 보관한다.\n제2조(방법) 상자를 닫는다.\n"
        "제3조(점검) 빈 칸을 살핀다.",
        "2033년 1월 1일",
        "다만, 제2조는 2033년 1월 5일부터 시행한다.\n이 규정은 2034년 2월 28일까지 효력을 가진다.",
    )
    with DocumentIndex(tmp_path / "index.sqlite") as index:
        doc_id, indexed, *_ = index.index_parsed_document(parsed)
        assert indexed
        articles = {p.label: p for p in index.list_provisions(doc_id) if p.kind == "조"}
        assert list(articles) == ["제1조", "제2조", "제3조"]
        assert articles["제1조"].effective_start_date == "2033-01-01"
        second = articles["제2조"]
        assert (second.effective_start_date, second.start_source) == ("2033-01-05", "auto")
        assert (second.effective_end_date, second.end_source) == ("2034-02-28", "auto")
        chapter = next(p for p in index.get_provision_tree(doc_id) if p.kind == "장")
        assert [p.provision_id for p in chapter.children] == [
            p.provision_id for p in articles.values()
        ]
        assert chapter.children[0].children[0].label == "제1항"
        assert any(
            ref.from_id == articles["제1조"].provision_id and ref.target_id == second.provision_id
            for ref in index.list_provision_references(doc_id)
        )
        saved = index.update_provision_dates(
            second.provision_id, start_date="2033-01-07", end_date="2034-01-15"
        )
        assert (saved.effective_start_date, saved.start_source) == ("2033-01-07", "user")
        assert (saved.effective_end_date, saved.end_source) == ("2034-01-15", "user")


def test_old_index_and_forced_general_keep_the_existing_search_data(tmp_path: Path) -> None:
    path = tmp_path / "legacy.sqlite"
    plain = _document("기록.pdf", "파란 모형을 나무 상자에 보관한다.")
    with DocumentIndex(path) as index:
        index.index_parsed_document(plain)
    with closing(sqlite3.connect(path)) as conn:
        for table in ("provision_refs", "provisions", "provision_versions"):
            conn.execute(f"DROP TABLE IF EXISTS {table}")
        before = conn.execute("SELECT * FROM documents").fetchall()
    with DocumentIndex(path) as index:
        assert index.search("모형").hits
        with closing(sqlite3.connect(path)) as conn:
            assert conn.execute("SELECT * FROM documents").fetchall() == before
        structured = _version(
            "분류.pdf", "사본", "제1조 안내\n제2조 보관\n제3조 점검", "2031년 1월 1일"
        )
        doc_id, *_ = index.index_parsed_document(structured, doc_type="general")
        assert index.list_provisions(doc_id) == []


def test_missing_start_uses_the_local_insert_date(tmp_path: Path) -> None:
    timestamp = int(datetime(2037, 9, 4, 12).timestamp() * 1000)
    parsed = _document("모형.pdf", "제1조 안내")
    with DocumentIndex(tmp_path / "index.sqlite") as index:
        doc_id, *_ = index.index_parsed_document(
            parsed, doc_type="provision", version_insert_date_ms=timestamp
        )
        (provision,) = index.list_provisions(doc_id)
        assert (provision.effective_start_date, provision.start_source) == ("2037-09-04", "insert")
        assert (provision.effective_end_date, provision.end_source) == ("2999-12-31", "default")


def test_version_chain_matches_normalized_name_and_labels(tmp_path: Path) -> None:
    first = _version(
        "old/모형 규정.pdf",
        "첫째",
        "제1조 이전 문장\n제2조 빠질 문장\n제3조 같은 문장",
        "2031년 1월 1일",
    )
    second = _version(
        "new/" + unicodedata.normalize("NFD", " 모형 규정.pdf "),
        "둘째",
        "제1조 새 문장\n제3조 같은 문장\n제4조 추가 문장",
        "2035년 3월 1일",
        "다만, 제1조는 2035년 3월 5일부터 시행한다.",
    )
    third = _version(
        "third/모형 규정.pdf", "셋째", "제1조 최종 문장\n제3조 같은 문장", "2036년 1월 1일"
    )
    other = _version("third/별도 규정.pdf", "별도", "제1조 별도 문장", "2035년 1월 1일")
    with DocumentIndex(tmp_path / "index.sqlite") as index:

        def articles(doc_id: str) -> dict[str, IndexedProvision]:
            return {p.label: p for p in index.list_provisions(doc_id) if p.kind == "조"}

        old_id, *_ = index.index_parsed_document(first, version_insert_date_ms=100)
        new_id, *_ = index.index_parsed_document(second, version_insert_date_ms=200)
        old = articles(old_id)
        new = articles(new_id)
        assert old["제1조"].effective_end_date == "2035-03-04"
        assert old["제2조"].effective_end_date == "2035-02-28"
        assert old["제2조"].end_source == "auto"
        assert new["제1조"].previous_provision_id == old["제1조"].provision_id
        assert new["제3조"].text_sha256 == old["제3조"].text_sha256
        assert new["제3조"].previous_provision_id == old["제3조"].provision_id
        assert new["제3조"].provision_id != old["제3조"].provision_id
        assert new["제4조"].previous_provision_id is None

        fixed = index.update_provision_dates(new["제1조"].provision_id, end_date="2036-02-01")
        final_id, *_ = index.index_parsed_document(
            third, doc_type="provision", version_insert_date_ms=300
        )
        other_id, *_ = index.index_parsed_document(
            other, doc_type="provision", version_insert_date_ms=400
        )
        new = articles(new_id)
        final = articles(final_id)
        other_articles = articles(other_id)
        assert new["제1조"].effective_end_date == fixed.effective_end_date
        assert new["제1조"].end_source == "user"
        assert new["제1조"].needs_review and final["제1조"].needs_review
        assert final["제1조"].previous_provision_id == new["제1조"].provision_id
        assert new["제3조"].effective_end_date == "2035-12-31"
        assert other_articles["제1조"].previous_provision_id is None
        assert other_articles["제1조"].effective_end_date == "2999-12-31"


def test_deleting_a_version_cascades_and_restores_the_remaining_timeline(tmp_path: Path) -> None:
    first = _version("모형.pdf", "초안", "제1조 제2조에 따른다.\n제2조 초안", "2031년 1월 1일")
    second = _version("모형.pdf", "개정", "제1조 제2조에 따른다.\n제2조 개정", "2032년 1월 1일")
    with DocumentIndex(tmp_path / "index.sqlite") as index:
        old_id, *_ = index.index_parsed_document(first, doc_type="provision")
        new_id, *_ = index.index_parsed_document(second, doc_type="provision")
        assert index.list_provision_references(new_id)
        index._delete_document(new_id)
        assert index.list_provisions(new_id) == []
        assert index.list_provision_references(new_id) == []
        assert all(p.effective_end_date == "2999-12-31" for p in index.list_provisions(old_id))
