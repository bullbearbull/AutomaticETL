"""Document-type detection regression tests with invented citations."""

from __future__ import annotations

import unicodedata

from autoetl.docindex.doc_type import article_heading, detect_document_type


def test_quoted_titled_article_citation_is_not_a_heading() -> None:
    lines = (
        "제1조(목적)라고 규정하고 있다.",
        "제2조(적용)라고 설명한다.",
        "제3조(절차)라고 인용한다.",
        "부칙",
    )

    for line in lines[:3]:
        assert article_heading(line, unicodedata.normalize("NFKC", line)) is None

    result = detect_document_type(lines)

    assert result.article_count == 0
    assert result.doc_type == "general"
