"""문서 검색 도구 9차 점검 — 붙여 쓴 소수 단위, 쉼표로 이어진 금액, 직접 부르는 검색의 동의어."""

from __future__ import annotations

import zipfile
from pathlib import Path

from autoetl.docindex import DocumentToolkit, build_document_index
from autoetl.docindex.tokenizer import extract_index_tokens


def _write_docx(path: Path, heading: str, body: str) -> None:
    """제목 하나와 본문 한 줄만 있는 작은 문서를 만든다."""
    document = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>"
        '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr>'
        f"<w:r><w:t>{heading}</w:t></w:r></w:p>"
        f"<w:p><w:r><w:t>{body}</w:t></w:r></w:p>"
        "</w:body></w:document>"
    )
    styles = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/></w:style>'
        "</w:styles>"
    )
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", document)
        archive.writestr("word/styles.xml", styles)


def _toolkit(tmp_path: Path, heading: str, body: str) -> DocumentToolkit:
    docs = tmp_path / "docs"
    docs.mkdir()
    _write_docx(docs / "규정.docx", heading, body)
    db_path = tmp_path / "index.sqlite"
    build_document_index(docs, db_path)
    return DocumentToolkit(db_path)


def test_decimal_with_unit_after_a_glued_korean_word_keeps_the_whole_decimal() -> None:
    """한글에 붙여 쓴 소수도 소수 부분만 떼어 색인하지 않는다."""
    tokens = extract_index_tokens("무게1.5kg")
    assert "1.5" in tokens
    assert "5kg" not in tokens
    other = extract_index_tokens("중량0.25kg")
    assert "0.25" in other
    assert "25kg" not in other
    assert "무게" in tokens


def test_thousands_after_a_list_comma_also_give_the_joined_number() -> None:
    """앞 금액 뒤 쉼표로 이어진 금액도 쉼표 없는 수로 찾게 색인한다."""
    tokens = extract_index_tokens("1,000원,2,000원,3,000원")
    assert "1000" in tokens
    assert "2000" in tokens
    assert "3000" in tokens
    # 숫자 묶음이 아닌 쉼표는 여전히 숫자 묶음 쉼표로 보지 않는다.
    assert "34567" not in extract_index_tokens("12,34,567")
    assert "123456" not in extract_index_tokens("0.123,456")


def test_search_finds_a_later_amount_without_thousands_commas(tmp_path: Path) -> None:
    """쉼표로 이어 쓴 금액 목록에서 뒤 금액을 쉼표 없이 적어 찾아도 찾는다."""
    with _toolkit(tmp_path, "수수료 안내", "수수료는 1,000원,2,000원,3,000원이다.") as kit:
        hits = kit.search_documents("2000원", top_k=3)["hits"]
    assert [hit["title"] for hit in hits] == ["수수료 안내"]


def test_direct_search_expands_a_single_word_given_as_a_string(tmp_path: Path) -> None:
    """도구를 직접 불러도 동의어를 단어 하나짜리 글로 주면 한 개로 본다."""
    with _toolkit(tmp_path, "재택 근무 규정", "재택근무는 팀장 승인을 받는다.") as kit:
        assert kit.search_documents("홈오피스 허가", top_k=3)["hits"] == []
        direct = kit.search_documents(
            "홈오피스 허가", top_k=3, synonyms={"홈오피스": "재택근무", "허가": "승인"}
        )
        assert [hit["title"] for hit in direct["hits"]] == ["재택 근무 규정"]
        dispatched = kit.dispatch(
            "search_documents",
            {
                "query": "홈오피스 허가",
                "top_k": 3,
                "synonyms": {"홈오피스": "재택근무", "허가": "승인"},
            },
        )
        assert [hit["title"] for hit in dispatched["hits"]] == ["재택 근무 규정"]
