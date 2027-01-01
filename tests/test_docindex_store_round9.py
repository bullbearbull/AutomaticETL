"""문서 저장소 전각·정규화·개수 경계 회귀 테스트(합성 문서만 사용)."""

from __future__ import annotations

import hashlib
import unicodedata

from autoetl.docindex.store import DocumentIndex
from autoetl.parser.contracts import ParsedDocument


def _document(name: str, text: str, rows: list[list[str]] | None = None) -> ParsedDocument:
    data = f"{name}:{text}:{rows}".encode()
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
    tables = []
    if rows is not None:
        tables = [
            {
                "table_id": "모형표",
                "page": 1,
                "bbox": bbox,
                "strategy": "native_text",
                "confidence": 1,
                "row_count": len(rows),
                "col_count": 1,
                "headers": ["value"],
                "rows": rows,
            }
        ]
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
                            "block_id": "모형-조각",
                            "page": 1,
                            "reading_order": 0,
                            "kind": "paragraph",
                            "strategy": "native_text",
                            "bbox": bbox,
                            "text": text,
                        }
                    ],
                    "tables": tables,
                }
            ],
            "tables": tables,
        }
    )


def test_fullwidth_synonym_and_nfd_matched_terms() -> None:
    """전각 질의의 동의어와 자모로 풀린 본문의 일치 낱말을 찾는다."""
    with DocumentIndex(":memory:") as index:
        index.index_parsed_document(_document("모형-인공지능.pdf", "인공지능 안내"))
        index.index_parsed_document(
            _document(
                "모형-개인정보.pdf",
                unicodedata.normalize("NFD", "개인정보 보호 안내"),
            )
        )

        synonym_pack = index.search("\uff21\uff29", synonyms={"AI": ["인공지능"]})
        nfd_pack = index.search("개인정보")

    assert [hit.source_path for hit in synonym_pack.hits] == ["모형-인공지능.pdf"]
    assert "인공지능" in synonym_pack.hits[0].matched_terms
    nfd_hit = next(hit for hit in nfd_pack.hits if hit.source_path == "모형-개인정보.pdf")
    assert "개인정보" in nfd_hit.matched_terms


def test_fullwidth_table_numbers_aggregate() -> None:
    """전각 숫자와 쉼표·통화 기호가 든 표 열도 합계를 낸다."""
    with DocumentIndex(":memory:") as index:
        index.index_parsed_document(
            _document(
                "모형-금액.pdf",
                "금액 안내",
                [["\uffe6\uff11\uff0c\uff10\uff10\uff10"], ["\uff12\uff0c\uff15\uff10\uff10"]],
            )
        )
        table_uid = index.list_tables()[0].table_uid
        result = index.query_table(table_uid, "SELECT SUM(value) FROM tbl")

    assert result.rows == [["3500"]]


def test_negative_top_k_returns_nothing() -> None:
    """음수 개수는 뒤에서 센 결과나 전체 표를 돌려주지 않는다."""
    with DocumentIndex(":memory:") as index:
        index.index_parsed_document(_document("모형-첫째.pdf", "공통 안내", [["11"]]))
        index.index_parsed_document(_document("모형-둘째.pdf", "공통 안내"))

        pack = index.search("공통", top_k=-1)
        tables = index.search_tables("value", top_k=-1)

    assert pack.hits == []
    assert tables == []
