"""Persist synthetic provisions alongside the existing document index."""

from __future__ import annotations

import hashlib
import sqlite3
import unicodedata
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from autoetl.docindex.store import DocumentIndex, build_document_index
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
        for table in (
            "provision_refs",
            "provision_relative_ends",
            "provision_start_baselines",
            "provisions",
            "provision_version_reviews",
            "provision_versions",
        ):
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
        assert index.get_provision_version(doc_id) is None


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
        assert new["제1조"].needs_review
        assert final["제1조"].needs_review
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
        previous_ids = {p.provision_id for p in index.list_provisions(old_id)}
        assert previous_ids
        assert index.list_provision_references(new_id)
        index._delete_document(new_id)
        assert index.list_provisions(new_id) == []
        assert index.list_provision_references(new_id) == []
        remaining = index.list_provisions(old_id)
        assert {p.provision_id for p in remaining} == previous_ids
        assert all(p.effective_end_date == "2999-12-31" for p in remaining)


def test_version_order_uses_effective_date_then_insert_date(tmp_path: Path) -> None:
    with DocumentIndex(tmp_path / "index.sqlite") as index:

        def add(edition: str, date: str, inserted: int) -> IndexedProvision:
            doc = _version("모형.pdf", edition, f"제1조 {edition} 본문", date)
            doc_id, *_ = index.index_parsed_document(
                doc, doc_type="provision", version_insert_date_ms=inserted
            )
            return next(p for p in index.list_provisions(doc_id) if p.kind == "조")

        latest = add("마지막", "2033년 1월 1일", 100)
        earliest = add("초안", "2031년 1월 1일", 300)
        tied_later = add("같은 날 후속", "2033년 1월 1일", 200)
        tied_same_time = add("같은 날 같은 시각", "2033년 1월 1일", 200)

        def read(previous: IndexedProvision) -> IndexedProvision:
            return next(p for p in index.list_provisions(previous.doc_id) if p.kind == "조")

        assert read(earliest).effective_end_date == "2032-12-31"
        assert read(latest).previous_provision_id == earliest.provision_id
        first_tied, second_tied = sorted(
            (tied_later, tied_same_time), key=lambda provision: provision.doc_id
        )
        assert read(first_tied).previous_provision_id == latest.provision_id
        assert read(second_tied).previous_provision_id == first_tied.provision_id


def test_unknown_article_exception_flags_the_version_without_creating_a_provision(
    tmp_path: Path,
) -> None:
    path = tmp_path / "index.sqlite"
    parsed = _version(
        "모형.pdf",
        "초안",
        "제1조 안내",
        "2031년 1월 1일",
        "다만, 제99조는 2031년 2월 1일부터 시행한다.",
    )
    known = _version(
        "별도.pdf",
        "초안",
        "제1조 안내",
        "2031년 1월 1일",
        "다만, 제1조는 2031년 2월 1일부터 시행한다.",
    )
    with DocumentIndex(path) as index:
        doc_id, *_ = index.index_parsed_document(parsed, doc_type="provision")
        known_id, *_ = index.index_parsed_document(known, doc_type="provision")

    with DocumentIndex(path) as index:
        assert "제99조" not in {p.label for p in index.list_provisions(doc_id)}
        version = index.get_provision_version(doc_id)
        assert version is not None
        assert version.needs_review
        version = index.get_provision_version(known_id)
        assert version is not None
        assert not version.needs_review


def test_existing_version_table_gains_review_flag_without_losing_rows(tmp_path: Path) -> None:
    path = tmp_path / "index.sqlite"
    parsed = _version("모형.pdf", "초안", "제1조 안내", "2031년 1월 1일")
    with DocumentIndex(path) as index:
        doc_id, *_ = index.index_parsed_document(
            parsed, doc_type="provision", version_insert_date_ms=123
        )
        provisions = index.list_provisions(doc_id)
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("DROP TABLE provision_version_reviews")

    with DocumentIndex(path) as index:
        version = index.get_provision_version(doc_id)
        assert version is not None
        assert (version.version_insert_date_ms, version.effective_start_date) == (123, "2031-01-01")
        assert not version.needs_review
        assert index.list_provisions(doc_id) == provisions


def test_reappearing_article_marks_overlaps_across_missing_versions(tmp_path: Path) -> None:
    initial = _version("모형.pdf", "초안", "제1조 첫 기준", "2031년 1월 1일")
    removal = _version("모형.pdf", "삭제", "제2조 다음 기준", "2032년 1월 1일")
    restored = _version("모형.pdf", "복원", "제1조 돌아온 기준", "2033년 1월 1일")
    with DocumentIndex(tmp_path / "index.sqlite") as index:
        old_id, *_ = index.index_parsed_document(initial, doc_type="provision")
        old = next(p for p in index.list_provisions(old_id) if p.kind == "조")
        index.update_provision_dates(old.provision_id, end_date="2033-01-01")
        index.index_parsed_document(removal, doc_type="provision")
        restored_id, *_ = index.index_parsed_document(restored, doc_type="provision")
        current = next(p for p in index.list_provisions(restored_id) if p.kind == "조")
        previous = next(p for p in index.list_provisions(old_id) if p.kind == "조")
        assert previous.needs_review
        assert current.needs_review

        index.update_provision_dates(old.provision_id, end_date="2032-12-31")
        current = next(p for p in index.list_provisions(restored_id) if p.kind == "조")
        assert not current.needs_review


def test_build_analysis_reports_provisions_that_need_review(tmp_path: Path) -> None:
    initial = _version("모형.pdf", "초안", "제1조 첫 기준", "2031년 1월 1일")
    revised = _version("모형.pdf", "개정", "제1조 다음 기준", "2032년 1월 1일")
    path = tmp_path / "index.sqlite"
    with DocumentIndex(path) as index:
        old_id, *_ = index.index_parsed_document(initial, doc_type="provision")
        old = next(p for p in index.list_provisions(old_id) if p.kind == "조")
        index.update_provision_dates(old.provision_id, end_date="2033-01-01")
    folder = tmp_path / "revised"
    folder.mkdir()
    (folder / "parsed.json").write_text(revised.model_dump_json(), encoding="utf-8")

    summary = build_document_index(folder, path, doc_type="provision", include_analysis=True)

    ((doc_id, analysis),) = summary.document_analyses.items()
    with DocumentIndex(path) as index:
        version = index.get_provision_version(doc_id)
        assert version is not None
        assert not version.needs_review
        assert any(p.needs_review for p in index.list_provisions(doc_id))
    assert analysis.needs_review


@pytest.mark.parametrize(
    ("has_existing_successor", "expected_review"),
    [(False, True), (True, False)],
    ids=["later-edition-adds-review", "intervening-edition-clears-review"],
)
def test_build_analysis_uses_final_review_status_for_earlier_versions(
    tmp_path: Path, has_existing_successor: bool, expected_review: bool
) -> None:
    initial = _version(
        "모형.pdf",
        "초안",
        "제1조 종이 모형을 둔다.",
        "2031년 1월 1일",
        "다만, 제1조는 2034년 1월 1일부터 시행한다.",
    )
    revised = _version(
        "모형.pdf",
        "개정",
        "제1조 나무 모형을 둔다.",
        "2033년 1월 1일",
        "이 규정은 2033년 6월 30일까지 효력을 가진다.",
    )
    db_path = tmp_path / "index.sqlite"
    if has_existing_successor:
        with DocumentIndex(db_path) as index:
            index.index_parsed_document(revised, doc_type="provision")
        revised = _version(
            "모형.pdf",
            "중간판",
            "제1조 상자에 모형을 둔다.",
            "2032년 1월 1일",
            "다만, 제1조는 2035년 1월 1일부터 시행한다.",
        )
    first_path = tmp_path / "initial.json"
    first_path.write_text(initial.model_dump_json(), encoding="utf-8")
    second_path = tmp_path / "revised.json"
    second_path.write_text(revised.model_dump_json(), encoding="utf-8")

    summary = build_document_index(
        [first_path, second_path], db_path, doc_type="provision", include_analysis=True
    )

    assert summary.documents_indexed == 2
    assert len(summary.document_analyses) == 2
    first_id, analysis = next(iter(summary.document_analyses.items()))
    with DocumentIndex(db_path) as index:
        article = next(p for p in index.list_provisions(first_id) if p.kind == "조")
        assert article.needs_review is expected_review
    assert analysis.needs_review is expected_review
    assert analysis.doc_type == "provision"
    assert analysis.detected_start_date == "2031-01-01"
    assert analysis.detected_end_date is None


def test_removed_paragraph_ends_no_later_than_its_article(tmp_path: Path) -> None:
    initial = _version("모형.pdf", "초안", "제1조 옛 기준\n① 옛 항목", "2031년 1월 1일")
    revised = _version(
        "모형.pdf",
        "개정",
        "제1조 새 기준",
        "2033년 4월 1일",
        "다만, 제1조는 2033년 3월 1일부터 시행한다.",
    )
    with DocumentIndex(tmp_path / "index.sqlite") as index:
        old_id, *_ = index.index_parsed_document(initial, doc_type="provision")
        index.index_parsed_document(revised, doc_type="provision")
        article, paragraph = (p for p in index.list_provisions(old_id) if p.kind in {"조", "항"})
        assert article.effective_end_date == "2033-02-28"
        assert (paragraph.effective_end_date, paragraph.end_source) == ("2033-02-28", "auto")

        fixed = index.update_provision_dates(paragraph.provision_id, end_date="2033-03-20")
        assert (fixed.effective_end_date, fixed.end_source) == ("2033-03-20", "user")


def test_updating_parent_recalculates_inherited_dates_and_preserves_child_pins(
    tmp_path: Path,
) -> None:
    parsed = _version(
        "모형.pdf",
        "초안",
        "제1조 기준\n① 첫째 방법\n1. 접기\n가. 종이\n② 둘째 방법",
        "2031년 1월 1일",
        "이 규정은 2032-12-31까지 효력을 가진다.",
    )
    with DocumentIndex(tmp_path / "index.sqlite") as index:
        doc_id, *_ = index.index_parsed_document(parsed, doc_type="provision")
        rows = {p.label: p for p in index.list_provisions(doc_id)}
        index.update_provision_dates(rows["제1항"].provision_id, start_date="2031-02-03")
        index.update_provision_dates(rows["제2항"].provision_id, end_date="2034-01-01")
        index.update_provision_dates(
            rows["제1조"].provision_id, start_date="2031-03-01", end_date="2033-01-01"
        )
        rows = {p.label: p for p in index.list_provisions(doc_id)}
        assert (rows["제1항"].effective_start_date, rows["제1항"].start_source) == (
            "2031-02-03",
            "user",
        )
        assert (rows["제2항"].effective_start_date, rows["제2항"].start_source) == (
            "2031-03-01",
            "auto",
        )
        assert rows["제1호"].effective_start_date == "2031-02-03"
        for label in ("제1항", "제1호"):
            assert (rows[label].effective_end_date, rows[label].end_source) == (
                "2033-01-01",
                "auto",
            )
        assert (rows["제2항"].effective_end_date, rows["제2항"].end_source) == (
            "2034-01-01",
            "user",
        )


def test_duplicate_with_type_override_only_changes_provision_index(tmp_path: Path) -> None:
    first = _version("초안/모형.pdf", "첫째", "제1조 가상 모형 초안", "2031년 1월 1일")
    second = _version("개정/모형.pdf", "둘째", "제1조 가상 모형 개정안", "2032년 1월 1일")
    with DocumentIndex(tmp_path / "index.sqlite") as index:
        old_id, *_ = index.index_parsed_document(first, doc_type="provision")
        doc_id, *_ = index.index_parsed_document(second, doc_type="general")
        documents = index.list_documents()
        outline = index.get_outline(doc_id)
        assert index.index_parsed_document(second) == (doc_id, False, 0, 0)
        assert index.list_provisions(doc_id) == []

        assert index.index_parsed_document(second, doc_type="provision") == (doc_id, True, 0, 0)
        previous = next(p for p in index.list_provisions(old_id) if p.kind == "조")
        current = next(p for p in index.list_provisions(doc_id) if p.kind == "조")
        assert current.previous_provision_id == previous.provision_id
        assert previous.effective_end_date == "2031-12-31"
        assert index.get_provision_version(doc_id) is not None
        assert index.index_parsed_document(second, doc_type="provision") == (doc_id, False, 0, 0)
        assert index.list_documents() == documents
        assert index.get_outline(doc_id) == outline
        assert index.search("개정안").hits

        assert index.index_parsed_document(second, doc_type="general") == (doc_id, True, 0, 0)
        assert index.get_provision_version(doc_id) is None
        assert index.list_provisions(doc_id) == []
        previous = next(p for p in index.list_provisions(old_id) if p.kind == "조")
        assert previous.effective_end_date == "2999-12-31"
        assert index.list_documents() == documents
        assert index.get_outline(doc_id) == outline


def test_start_edit_recalculates_only_unpinned_relative_expiry_after_reopening(
    tmp_path: Path,
) -> None:
    path = tmp_path / "index.sqlite"
    parsed = _version(
        "모형.pdf",
        "초안",
        "제1조 첫째 기준\n① 접기\n제2조 종료일 고정 기준\n제3조 절대 종료 기준",
        "2031년 3월 1일",
        "이 규정은 시행일부터 2년간 효력을 가진다.\n다만, 제3조는 2033-02-28까지 효력을 가진다.",
    )
    with DocumentIndex(path) as index:
        doc_id, *_ = index.index_parsed_document(parsed, doc_type="provision")
        nodes = {p.label: p for p in index.list_provisions(doc_id)}
        assert nodes["제1조"].effective_end_date == "2033-02-28"
        index.update_provision_dates(nodes["제2조"].provision_id, end_date="2032-10-01")

    with DocumentIndex(path) as index:
        changed = index.update_provision_dates(nodes["제1조"].provision_id, start_date="2032-03-01")
        assert changed.effective_end_date == "2034-02-28"
        assert changed.end_source == "auto"
        children = {p.label: p for p in index.list_provisions(doc_id)}
        assert children["제1항"].effective_end_date == "2034-02-28"

        index.update_provision_dates(changed.provision_id, end_date="2034-05-31")
        children = {p.label: p for p in index.list_provisions(doc_id)}
        assert children["제1항"].effective_end_date == "2034-05-31"

        pinned = index.update_provision_dates(nodes["제2조"].provision_id, start_date="2032-03-01")
        assert pinned.effective_end_date == "2032-10-01"
        assert pinned.end_source == "user"

        absolute = index.update_provision_dates(
            nodes["제3조"].provision_id, start_date="2032-03-01"
        )
        assert absolute.effective_end_date == "2033-02-28"
        assert absolute.end_source == "auto"


def test_date_edits_restore_article_baselines_and_relink_inherited_dates(tmp_path: Path) -> None:
    path = tmp_path / "index.sqlite"
    initial = _version("모형.pdf", "초안", "제1조 첫 기준\n① 첫 방법", "2030-01-01")
    revised = _version(
        "모형.pdf",
        "개정",
        "제1조 새 기준\n① 새 방법",
        "2031-01-01",
        "다만, 제1조는 2031-03-01부터 시행한다.\n이 규정은 시행일부터 2년간 효력을 가진다.",
    )
    with DocumentIndex(path) as index:
        old_id, *_ = index.index_parsed_document(initial, doc_type="provision")
        new_id, *_ = index.index_parsed_document(revised, doc_type="provision")
        article = next(p for p in index.list_provisions(new_id) if p.kind == "조")
        assert (article.effective_start_date, article.effective_end_date) == (
            "2031-03-01",
            "2033-02-28",
        )
        pinned = index.edit_provision_dates(
            article.provision_id, {"start_date": "2031-05-01", "end_date": "2034-07-31"}
        )
        assert (pinned.start_source, pinned.end_source) == ("user", "user")
        previous = next(p for p in index.list_provisions(old_id) if p.kind == "조")
        assert previous.effective_end_date == "2031-04-30"

    with DocumentIndex(path) as index:
        restored = index.edit_provision_dates(article.provision_id, {"end_date": None})
        assert (restored.effective_start_date, restored.start_source) == ("2031-05-01", "user")
        assert (restored.effective_end_date, restored.end_source) == ("2033-04-30", "auto")

        restored = index.edit_provision_dates(article.provision_id, {"start_date": None})
        assert restored == article
        prior_rows = [p for p in index.list_provisions(old_id) if p.kind in {"조", "항"}]
        assert [p.effective_end_date for p in prior_rows] == ["2031-02-28", "2031-02-28"]
        paragraph = next(p for p in index.list_provisions(new_id) if p.kind == "항")
        assert (paragraph.effective_start_date, paragraph.effective_end_date) == (
            article.effective_start_date,
            article.effective_end_date,
        )


def test_date_reset_restores_insert_fallback_and_keeps_an_omitted_pin(tmp_path: Path) -> None:
    timestamp = int(datetime(2037, 9, 4, 12).timestamp() * 1000)
    parsed = _document("모형.pdf", "제1조 안내")
    with DocumentIndex(tmp_path / "index.sqlite") as index:
        doc_id, *_ = index.index_parsed_document(
            parsed, doc_type="provision", version_insert_date_ms=timestamp
        )
        (original,) = index.list_provisions(doc_id)
        pinned = index.edit_provision_dates(
            original.provision_id, {"start_date": "2038-01-01", "end_date": "2040-01-01"}
        )
        restored = index.edit_provision_dates(original.provision_id, {"start_date": None})
        assert (restored.effective_start_date, restored.start_source) == ("2037-09-04", "insert")
        assert (restored.effective_end_date, restored.end_source) == (
            pinned.effective_end_date,
            "user",
        )
        assert index.update_provision_dates(original.provision_id, end_date=None) == restored
        assert index.edit_provision_dates(original.provision_id, {"end_date": None}) == original


def test_date_edit_rejects_invalid_intervals_and_rolls_back_related_rows(tmp_path: Path) -> None:
    first = _version("기록.pdf", "초안", "제1조 첫 기준\n① 종이", "2031-01-01")
    second = _version(
        "기록.pdf",
        "개정",
        "제1조 새 기준\n① 상자",
        "2032-01-01",
        "이 규정은 2033-12-31까지 효력을 가진다.",
    )
    with DocumentIndex(tmp_path / "index.sqlite") as index:
        old_id, *_ = index.index_parsed_document(first, doc_type="provision")
        new_id, *_ = index.index_parsed_document(second, doc_type="provision")
        old_rows, new_rows = index.list_provisions(old_id), index.list_provisions(new_id)
        article = next(p for p in new_rows if p.kind == "조")

        with pytest.raises(ValueError):
            index.edit_provision_dates(article.provision_id, {"start_date": "2034-01-01"})
        with pytest.raises(ValueError):
            index.edit_provision_dates(article.provision_id, {"end_date": "2032-02-30"})
        with pytest.raises(KeyError):
            index.edit_provision_dates("unknown-provision", {"start_date": None})

        assert index.list_provisions(old_id) == old_rows
        assert index.list_provisions(new_id) == new_rows


def test_legacy_pin_reset_uses_version_fallback_and_saves_unpinned_article_date(
    tmp_path: Path,
) -> None:
    path = tmp_path / "legacy.sqlite"
    parsed = _version(
        "모형.pdf",
        "초안",
        "제1조 첫 기준\n제2조 둘째 기준",
        "2031-01-01",
        "다만, 제1조 및 제2조는 2031-03-01부터 시행한다.",
    )
    with DocumentIndex(path) as index:
        doc_id, *_ = index.index_parsed_document(parsed, doc_type="provision")
        first, second = (p for p in index.list_provisions(doc_id) if p.kind == "조")
        index.update_provision_dates(first.provision_id, start_date="2031-06-01")
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("DROP TABLE IF EXISTS provision_start_baselines")

    with DocumentIndex(path) as index:
        restored = index.edit_provision_dates(first.provision_id, {"start_date": None})
        assert (restored.effective_start_date, restored.start_source) == ("2031-01-01", "auto")

        index.update_provision_dates(second.provision_id, start_date="2031-07-01")
        assert index.edit_provision_dates(second.provision_id, {"start_date": None}) == second


def test_detailed_date_edit_reports_earlier_invalid_periods_and_cleared_reviews(
    tmp_path: Path,
) -> None:
    initial = _version("기록.pdf", "초안", "제1조 첫 기준\n① 종이", "2031-01-01")
    revised = _version("기록.pdf", "개정", "제1조 다음 기준\n① 상자", "2032-01-01")
    with DocumentIndex(tmp_path / "index.sqlite") as index:
        old_id, *_ = index.index_parsed_document(initial, doc_type="provision")
        new_id, *_ = index.index_parsed_document(revised, doc_type="provision")
        old_rows = [p for p in index.list_provisions(old_id) if p.kind in {"조", "항"}]
        new = next(p for p in index.list_provisions(new_id) if p.kind == "조")
        old_ids = [p.provision_id for p in old_rows]
        assert all(not p.needs_review for p in old_rows)

        moved = index.edit_provision_dates_with_details(
            new.provision_id, {"start_date": "2030-06-01"}
        )

        assert moved.review_changed_provision_ids == old_ids
        assert moved.provision.effective_start_date == "2030-06-01"
        assert not moved.provision.needs_review
        flagged = [p for p in index.list_provisions(old_id) if p.provision_id in old_ids]
        assert [p.effective_end_date for p in flagged] == ["2030-05-31", "2030-05-31"]
        assert [p.needs_review for p in flagged] == [True, True]

        restored = index.edit_provision_dates_with_details(new.provision_id, {"start_date": None})
        assert restored.review_changed_provision_ids == old_ids
        assert restored.provision == new
        assert [p for p in index.list_provisions(old_id) if p.provision_id in old_ids] == old_rows


def test_detailed_date_edit_includes_the_edited_row_only_when_its_review_changes(
    tmp_path: Path,
) -> None:
    initial = _version("기록.pdf", "초안", "제1조 첫 기준", "2031-01-01")
    revised = _version("기록.pdf", "개정", "제1조 다음 기준", "2032-01-01")
    with DocumentIndex(tmp_path / "index.sqlite") as index:
        old_id, *_ = index.index_parsed_document(initial, doc_type="provision")
        new_id, *_ = index.index_parsed_document(revised, doc_type="provision")
        old = next(p for p in index.list_provisions(old_id) if p.kind == "조")
        new = next(p for p in index.list_provisions(new_id) if p.kind == "조")

        overlap = index.edit_provision_dates_with_details(
            old.provision_id, {"end_date": "2032-01-01"}
        )
        assert overlap.provision.needs_review
        assert overlap.review_changed_provision_ids == [old.provision_id, new.provision_id]

        same = index.edit_provision_dates_with_details(old.provision_id, {"end_date": "2032-01-01"})
        assert same.provision == overlap.provision
        assert same.review_changed_provision_ids == []


@pytest.mark.parametrize(
    ("has_original", "automatic_start", "restore_source"),
    [
        (True, "2031-03-01", "original"),
        (False, "2031-01-01", "version_fallback"),
    ],
)
def test_detailed_date_edit_identifies_the_source_of_a_restored_start(
    tmp_path: Path, has_original: bool, automatic_start: str, restore_source: str
) -> None:
    path = tmp_path / "index.sqlite"
    parsed = _version(
        "모형.pdf",
        "초안",
        "제1조 첫 기준",
        "2031-01-01",
        "다만, 제1조는 2031-03-01부터 시행한다.",
    )
    with DocumentIndex(path) as index:
        doc_id, *_ = index.index_parsed_document(parsed, doc_type="provision")
        article = next(p for p in index.list_provisions(doc_id) if p.kind == "조")
        index.edit_provision_dates(article.provision_id, {"start_date": "2031-06-01"})
    if not has_original:
        with closing(sqlite3.connect(path)) as conn:
            conn.execute("DROP TABLE provision_start_baselines")

    with DocumentIndex(path) as index:
        restored = index.edit_provision_dates_with_details(
            article.provision_id, {"start_date": None}
        )
        assert restored.provision.effective_start_date == automatic_start
        assert restored.provision.start_source == "auto"
        assert restored.start_restore_source == restore_source

        unpinned = index.edit_provision_dates_with_details(
            article.provision_id, {"start_date": None}
        )
        assert unpinned.provision == restored.provision
        assert unpinned.start_restore_source is None

        repinned = index.edit_provision_dates_with_details(
            article.provision_id, {"start_date": "2031-07-01"}
        )
        assert repinned.start_restore_source is None

        end_only = index.edit_provision_dates_with_details(
            article.provision_id, {"end_date": "2032-12-31"}
        )
        assert end_only.start_restore_source is None
