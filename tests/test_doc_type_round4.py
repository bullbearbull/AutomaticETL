"""문서 종류 판정 회귀 테스트 — 가상의 문장만 사용한다."""

from __future__ import annotations

import unicodedata

import pytest

from autoetl.docindex.doc_type import article_heading


@pytest.mark.parametrize(
    "tail",
    [
        "도 참고한다.",
        "만 참고한다.",
        "조차 참고한다.",
        "마저 참고한다.",
        "밖에 없다.",
        "이라 한다.",
        "이라고 한다.",
    ],
)
def test_titled_citations_with_common_suffixes_are_not_headings(tail: str) -> None:
    line = f"제1조(목적){tail}"

    assert article_heading(line, unicodedata.normalize("NFKC", line)) is None
