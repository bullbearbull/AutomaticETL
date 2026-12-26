from __future__ import annotations

import pytest

from autoetl.docindex.provisions import find_provision_references, parse_provisions


@pytest.mark.parametrize(
    "citation",
    [
        "(이 법 제1조)",
        '"이 법 제1조"',
        "'이 법 제1조'",
        "「이 법 제1조」",
    ],
)
def test_this_law_after_punctuation_stays_internal(citation: str) -> None:
    provisions = parse_provisions(
        [
            '제1조(목적) 이 영은 「시험법」(이하 "법"이라 한다)에서 위임한 사항을 정한다.',
            f"제2조(적용) {citation}를 따른다.",
        ]
    )

    assert [
        (ref.target_label, ref.target_seq, ref.external_law)
        for ref in find_provision_references(provisions)
    ] == [("제1조", 1, None)]


def test_parenthesized_same_law_keeps_the_preceding_external_law() -> None:
    provisions = parse_provisions(
        [
            "제1조(목적) 이 규칙의 목적이다.",
            "제2조(적용) 「민법」 제3조(같은 법 제1조)를 따른다. 제1조도 본다.",
        ]
    )

    assert [
        (ref.raw_text, ref.target_label, ref.target_seq, ref.external_law)
        for ref in find_provision_references(provisions)
    ] == [
        ("「민법」 제3조", "제3조", None, "민법"),
        ("제1조", "제1조", None, "민법"),
        ("제1조", "제1조", 1, None),
    ]


@pytest.mark.parametrize(
    ("words", "label"),
    [
        ("본조 제1항", "제3조제1항"),
        ("이 조 제1항", "제3조제1항"),
        ("전조 제1항", "제2조제1항"),
        ("전항", "제3조제1항"),
    ],
)
def test_range_ending_with_current_document_word_does_not_inherit_external_law(
    words: str, label: str
) -> None:
    provisions = parse_provisions(
        [
            "제1조(목적) 목적을 정한다.",
            "제2조(정의) ① 뜻을 정한다.",
            "제3조(적용) ① 모두에게 적용한다.",
            f"② 「민법」 제1조부터 {words}까지를 따른다.",
        ]
    )

    outside, inside = find_provision_references(provisions)

    assert (outside.target_label, outside.target_seq, outside.external_law) == (
        "제1조",
        None,
        "민법",
    )
    assert (inside.target_label, inside.external_law) == (label, None)
    assert inside.target_seq is not None
