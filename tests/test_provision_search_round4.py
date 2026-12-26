"""조항 검색 라운드 4: 부칙 조항 질의, 조항+항+호 질의, 범위말 질의(합성 규정만 사용)."""

from __future__ import annotations

import hashlib
from datetime import date
from pathlib import Path

from autoetl.docindex.provision_search import search_provisions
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


def _date_ms(value: str) -> int:
    return (date.fromisoformat(value) - date(1970, 1, 1)).days * 86_400_000


SUPPLEMENT_DOC = """계약 관리 규정
제1조(목적) 이 규정은 계약 관리 절차를 정한다.
제2조(계약 체결) 계약은 서면으로 체결한다.
부칙
제1조(시행일) 이 규정은 2025년 1월 1일부터 시행한다.
제2조(경과 조치) 시행 당시 진행 중인 계약은 종전 규정에 따른다.
"""


def test_supplement_article_query_targets_supplement(tmp_path: Path) -> None:
    with DocumentIndex(tmp_path / "supplement.sqlite") as index:
        index.index_parsed_document(
            _document("계약.pdf", SUPPLEMENT_DOC),
            doc_type="provision",
            version_insert_date_ms=_date_ms("2025-01-01"),
        )
        result = search_provisions(index, "부칙 제2조", as_of="2025-06-01")
        assert [hit.label for hit in result.hits] == ["제2조"]
        assert [hit.parent_labels for hit in result.hits] == [["부칙"]]
        assert "종전 규정" in result.hits[0].text


ITEM_DOC = """표준 절차 규정
제1조(목적) 이 규정은 표준 절차를 정한다.
제2조(신청) 신청은 서면으로 한다.
① 신청서는 2부 제출한다.
1. 본사 양식을 쓴다.
2. 부서 인감을 찍는다.
② 온라인 신청도 가능하다.
제3조(처리) 처리 기한은 7일이다.
부칙
이 규정은 2025년 1월 1일부터 시행한다.
"""


def test_article_paragraph_item_query_finds_the_item(tmp_path: Path) -> None:
    with DocumentIndex(tmp_path / "items.sqlite") as index:
        index.index_parsed_document(
            _document("절차.pdf", ITEM_DOC),
            doc_type="provision",
            version_insert_date_ms=_date_ms("2025-01-01"),
        )
        result = search_provisions(index, "제2조제1항제1호", as_of="2025-06-01")
        assert [hit.label for hit in result.hits] == ["제1호"]
        assert [hit.parent_labels for hit in result.hits] == [["제2조", "제1항"]]

        short = search_provisions(index, "제2조제1호", as_of="2025-06-01")
        assert [hit.label for hit in short.hits] == ["제1호"]

        missing = search_provisions(index, "제2조제2항제1호", as_of="2025-06-01")
        assert missing.hits == []


RANGE_DOC = """여행 지원 규정
제1조(목적) 이 규정은 여행 지원을 정한다.
제2조(신청) 신청은 시즌 전에 한다.
제3조(처리) 처리 기한은 7일이다.
제4조(이의) 이의는 14일 내에 낸다.
제5조(폐기) 폐기는 매월 한다.
부칙
이 규정은 2025년 1월 1일부터 시행한다.
"""


def test_range_connector_words_do_not_kill_the_article(tmp_path: Path) -> None:
    with DocumentIndex(tmp_path / "range.sqlite") as index:
        index.index_parsed_document(
            _document("여행.pdf", RANGE_DOC),
            doc_type="provision",
            version_insert_date_ms=_date_ms("2025-01-01"),
        )
        result = search_provisions(index, "제3조부터 제5조까지", as_of="2025-06-01")
        assert [hit.label for hit in result.hits][:1] == ["제3조"]
        assert result.hits[0].kind == "조"

        until = search_provisions(index, "제3조까지", as_of="2025-06-01")
        assert [hit.label for hit in until.hits] == ["제3조"]
