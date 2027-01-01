"""조항 분해·검색 라운드 8: 내지 범위, 쌍점 제목, 부칙의 질의(합성 규정만 사용)."""

from __future__ import annotations

import hashlib
from datetime import date
from pathlib import Path

from autoetl.docindex.provision_search import search_provisions
from autoetl.docindex.provisions import find_provision_references, parse_provisions
from autoetl.docindex.store import DocumentIndex
from autoetl.parser.contracts import ParsedDocument


def test_naeji_range_includes_the_middle_article() -> None:
    """'내지' 범위도 '부터~까지'처럼 가운데 조를 빠뜨리지 않는다."""
    provisions = parse_provisions(
        [
            "제1조(목적) 가나다.",
            "제2조(신청) 라마다.",
            "제3조(처리) 바사아.",
            "제4조(이의) 자차카.",
            "제5조(준용) 제2조 내지 제4조를 준용한다.",
        ]
    )
    references = find_provision_references(provisions)
    assert [item.target_label for item in references] == ["제2조", "제3조", "제4조"]
    assert [item.target_seq for item in references] == [2, 3, 4]


def test_colon_headings_start_their_sections() -> None:
    """쌍점이 붙은 장·항·부칙 제목도 제 구간을 연다."""
    provisions = parse_provisions(
        [
            "제1장: 총칙",
            "제1조(목적) 가나다.",
            "제1항: 첫째이다.",
            "제2항: 둘째이다.",
            "부칙:",
            "제1조(시행일) 이 규정은 공포한 날부터 시행한다.",
        ]
    )
    assert [(item.kind, item.label, item.title) for item in provisions] == [
        ("장", "제1장", "총칙"),
        ("조", "제1조", "목적"),
        ("항", "제1항", ""),
        ("항", "제2항", ""),
        ("부칙", "부칙", ""),
        ("조", "제1조", "시행일"),
    ]
    assert provisions[-1].parent == provisions[-2].seq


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


def test_supplement_query_with_particle_targets_supplement(tmp_path: Path) -> None:
    """'부칙의 제2조'도 부칙 안의 조를 찾는다."""
    text = (
        "계약 관리 규정\n"
        "제1조(목적) 이 규정은 계약 관리 절차를 정한다.\n"
        "제2조(계약 체결) 계약은 서면으로 체결한다.\n"
        "부칙\n"
        "제1조(시행일) 이 규정은 2025년 1월 1일부터 시행한다.\n"
        "제2조(경과 조치) 시행 당시 진행 중인 계약은 종전 규정에 따른다.\n"
    )
    inserted = (date(2025, 1, 1) - date(1970, 1, 1)).days * 86_400_000
    with DocumentIndex(tmp_path / "supplement.sqlite") as index:
        index.index_parsed_document(
            _document("계약.pdf", text),
            doc_type="provision",
            version_insert_date_ms=inserted,
        )
        for query in ("부칙의 제2조", "부칙: 제2조"):
            result = search_provisions(index, query, as_of="2025-06-01")
            assert [hit.parent_labels for hit in result.hits] == [["부칙"]], query
            assert "종전 규정" in result.hits[0].text, query
