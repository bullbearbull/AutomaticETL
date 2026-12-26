"""조항 참조 회귀 테스트 — 가상의 문서만 사용한다."""

from __future__ import annotations

from autoetl.docindex.provisions import find_provision_references, parse_provisions


def test_ordinary_word_starting_with_previous_paragraph_is_not_a_reference() -> None:
    provisions = parse_provisions(
        [
            "제1조(준비)",
            "① 첫째 항이다.",
            "② 전항목을 확인한다.",
        ]
    )

    assert find_provision_references(provisions) == []
