"""추가 문서 색인 회귀 테스트(합성 문서만 사용)."""

from __future__ import annotations

import hashlib
from pathlib import Path

from autoetl.docindex.contracts import IndexedProvision
from autoetl.docindex.store import DocumentIndex
from autoetl.parser.contracts import ParsedDocument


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


def _version(name: str, edition: str, articles: str, starts: str) -> ParsedDocument:
    return _document(
        name,
        f"모형 운영 규정 {edition}\n제1장 보관\n{articles}\n부칙\n이 규정은 {starts}부터 시행한다.",
    )


def _article(index: DocumentIndex, doc_id: str, label: str = "제1조") -> IndexedProvision:
    return next(p for p in index.list_provisions(doc_id) if p.kind == "조" and p.label == label)


def test_synonym_does_not_match_inside_an_english_word(tmp_path: Path) -> None:
    with DocumentIndex(tmp_path / "index.sqlite") as index:
        index.index_parsed_document(_document("detail.pdf", "ordinary detail"))
        index.index_parsed_document(_document("ai.pdf", "인공지능 AI"))

        pack = index.search("detail", synonyms={"AI": ["인공지능"]})

    assert [hit.source_path for hit in pack.hits] == ["detail.pdf"]


def test_percent_query_prefers_literal_percent_match(tmp_path: Path) -> None:
    with DocumentIndex(tmp_path / "index.sqlite") as index:
        index.index_parsed_document(_document("plain.pdf", "50"))
        index.index_parsed_document(_document("rate.pdf", "달성률 50%"))

        pack = index.search("50%", top_k=1)

    assert [hit.source_path for hit in pack.hits] == ["rate.pdf"]


def test_reappearing_article_keeps_previous_link_across_removal(tmp_path: Path) -> None:
    restored = _version("모형.pdf", "복원", "제1조 돌아온 기준", "2033년 1월 1일")
    removal = _version("모형.pdf", "삭제", "제2조 다음 기준", "2032년 1월 1일")
    first = _version("모형.pdf", "초안", "제1조 첫 기준", "2031년 1월 1일")

    with DocumentIndex(tmp_path / "index.sqlite") as index:
        restored_id, *_ = index.index_parsed_document(restored, doc_type="provision")
        removal_id, *_ = index.index_parsed_document(removal, doc_type="provision")
        first_id, *_ = index.index_parsed_document(first, doc_type="provision")

        current = _article(index, restored_id)
        old = _article(index, first_id)

        assert current.previous_provision_id == old.provision_id
        assert (old.effective_end_date, current.effective_start_date) == (
            "2031-12-31",
            "2033-01-01",
        )
        assert index.list_provisions(removal_id)
