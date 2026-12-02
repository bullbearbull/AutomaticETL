from __future__ import annotations

import hashlib

import pytest

from autoetl.docindex.doc_type import detect_document_type
from autoetl.docindex.provisions import find_provision_references, parse_provisions
from autoetl.parser.contracts import (
    BBox,
    DocumentBlock,
    DocumentMetadata,
    ElementKind,
    ExtractedTable,
    PageCategory,
    PageMetrics,
    PageRouteDecision,
    ParsedDocument,
    ParsedPage,
    ParseStrategy,
    RoutingPlan,
    RoutingSummary,
    SourceFormat,
    VisualRegion,
)


def test_fictional_rules_build_a_stable_hierarchy_and_keep_original_text() -> None:
    lines = [
        "제1편 작은전시장 운영",
        "제1장 전시 준비",
        "제1절 재료",
        "제1관 종이 작품",
        "제1조(목적) 이 내규는 종이 전시를 안내한다.",
        "① 첫 작품의 조건이다.",
        "1. 종이 표식을 붙인다.",
        "가. 받침을 놓는다.",
        "  색깔은 자유롭게 고른다.",
        "나. 표식을 확인한다.",
        "2. 종이 상자를 닫는다.",
        "제2항 작업을 마친다.",
        "제2조(수량) 종이 두 장을 준비한다.",
        "제2조의2(보충) 종이 고리를 추가할 수 있다.",
        "제2장 전시 운영",
        "제3조(전시) 종이 작품을 펼친다.",
        "제4조(기록) 기록지를 둔다.",
        "제5조(정리) 종료 후 기록지를 모은다.",
        "부 칙 <가상 증보>",
        "제1조(안내) 첫날 간판을 건다.",
        "제2조(정리) 다음 날 간판을 내린다.",
    ]

    provisions = parse_provisions(lines)

    assert provisions == parse_provisions(lines)
    assert [item.seq for item in provisions] == list(range(1, 21))
    assert [(item.kind, item.label, item.title, item.parent) for item in provisions] == [
        ("편", "제1편", "작은전시장 운영", None),
        ("장", "제1장", "전시 준비", 1),
        ("절", "제1절", "재료", 2),
        ("관", "제1관", "종이 작품", 3),
        ("조", "제1조", "목적", 4),
        ("항", "제1항", "", 5),
        ("호", "제1호", "", 6),
        ("목", "가목", "", 7),
        ("목", "나목", "", 7),
        ("호", "제2호", "", 6),
        ("항", "제2항", "", 5),
        ("조", "제2조", "수량", 4),
        ("조", "제2조의2", "보충", 4),
        ("장", "제2장", "전시 운영", 1),
        ("조", "제3조", "전시", 14),
        ("조", "제4조", "기록", 14),
        ("조", "제5조", "정리", 14),
        ("부칙", "부칙", "<가상 증보>", None),
        ("조", "제1조", "안내", 18),
        ("조", "제2조", "정리", 18),
    ]
    assert provisions[7].category_path == ("작은전시장 운영", "전시 준비", "재료", "종이 작품")
    assert provisions[14].category_path == ("작은전시장 운영", "전시 운영")
    assert provisions[19].category_path == ()
    text = "가. 받침을 놓는다.\n  색깔은 자유롭게 고른다."
    assert provisions[7].text == text
    assert provisions[7].text_sha256 == hashlib.sha256(text.encode()).hexdigest()
    assert provisions[4].text == lines[4]


def test_articles_without_categories_support_empty_titles_and_inline_paragraphs() -> None:
    provisions = parse_provisions(["제1조() ① 첫째 줄이다.\n② 둘째 줄이다.", "제2조", "본문이다."])

    assert [(item.kind, item.label, item.title, item.parent) for item in provisions] == [
        ("조", "제1조", "", None),
        ("항", "제1항", "", 1),
        ("항", "제2항", "", 1),
        ("조", "제2조", "", None),
    ]
    assert provisions[1].text.strip() == "① 첫째 줄이다."
    assert provisions[-1].text == "제2조\n본문이다."
    assert all(item.category_path == () for item in provisions)
    assert parse_provisions(["가상 안내문", "", "번호가 없는 본문"]) == []


def test_compatibility_headings_normalize_labels_and_preserve_source_slices() -> None:
    inline_article = " 제０１조\uff08종이 ㎖\uff09"
    inline_paragraph = "　①. 상자를 준비한다."
    lines = [
        "제０１장 종이 ㎖",
        inline_article + inline_paragraph,
        "제０２항 종이를 접는다.",
        "\uff11\uff0e색칠한다.",
        "가\uff0e 파랑을 고른다.",
        "제０２조의３\uff08부피 ㎖\uff09 제1조에 따른다.",
        "제３조",
        "부칙\uff3b가상 안내\uff3d",
    ]

    provisions = parse_provisions(lines)

    assert detect_document_type(lines).article_count == 3
    assert [(item.label, item.title, item.parent) for item in provisions] == [
        ("제1장", "종이 ㎖", None),
        ("제1조", "종이 ㎖", 1),
        ("제1항", "", 2),
        ("제2항", "", 2),
        ("제1호", "", 4),
        ("가목", "", 5),
        ("제2조의3", "부피 ㎖", 1),
        ("제3조", "", 1),
        ("부칙", "\uff3b가상 안내\uff3d", None),
    ]
    expected_texts = [lines[0], inline_article, inline_paragraph, *lines[2:]]
    assert [item.text for item in provisions] == expected_texts
    assert [item.text_sha256 for item in provisions] == [
        hashlib.sha256(original.encode()).hexdigest() for original in expected_texts
    ]
    references = find_provision_references(provisions)
    assert [(ref.from_seq, ref.raw_text, ref.target_seq) for ref in references] == [(7, "제1조", 2)]


@pytest.mark.parametrize(
    ("wrapped", "raw", "target"),
    [
        ("제2조 제1항에 따라 처리한다.", "제2조 제1항", 3),
        ("제2조 참조.", "제2조", 2),
        ("제2조 에 따라 처리한다.", "제2조", 2),
        ("제2조(보관) 를 참고한다.", "제2조", 2),
    ],
)
def test_wrapped_citations_stay_in_the_previous_article(
    wrapped: str, raw: str, target: int
) -> None:
    first_line = "제1조(목적) 규칙은 다음과 같다."
    lines = [first_line, wrapped, "제2조", "① 상자에 넣는다."]

    provisions = parse_provisions(lines)

    assert [(item.kind, item.label) for item in provisions] == [
        ("조", "제1조"),
        ("조", "제2조"),
        ("항", "제1항"),
    ]
    assert provisions[0].text == f"{first_line}\n{wrapped}"
    references = find_provision_references(provisions)
    assert [(ref.from_seq, ref.raw_text, ref.target_seq) for ref in references] == [
        (1, raw, target)
    ]


def test_ir_attachments_stay_with_the_current_provision_in_reading_order() -> None:
    bbox = BBox(x0=0, top=0, x1=1, bottom=1, norm_x0=0, norm_top=0, norm_x1=1, norm_bottom=1)
    source = DocumentMetadata(
        source_path="/unavailable/가상전시장.pdf",
        format=SourceFormat.PDF,
        file_size_bytes=0,
        sha256="fake",
        page_count=1,
    )
    strategy = ParseStrategy.NATIVE_TEXT
    route = PageRouteDecision(
        page=1,
        category=PageCategory.DIGITAL_TEXT,
        primary_strategy=strategy,
        confidence=1,
        metrics=PageMetrics(page=1, width_pt=10, height_pt=10, aspect_ratio=1),
    )
    table = ExtractedTable(
        table_id="synthetic-table",
        page=1,
        bbox=bbox,
        strategy=strategy,
        confidence=1,
        row_count=2,
        col_count=1,
        headers=["재료"],
        rows=[["종이"]],
        caption="제23조 가짜 표 제목",
    )
    photo = VisualRegion(
        region_id="synthetic-photo",
        page=1,
        element_kind=ElementKind.FIGURE_IMAGE,
        recommended_strategy=strategy,
        bbox=bbox,
        reason="가상 그림",
        confidence=1,
        crop_path="/unavailable/가상그림.png",
        caption="전시의 종이 사진",
        vision_text="제83조 사진 속 글자",
    )
    blocks = [
        DocumentBlock(
            block_id=f"b{order}",
            page=1,
            reading_order=order,
            kind=kind,
            text=text,
            table_id=table_id,
            visual_region_id=visual_id,
            strategy=strategy,
            bbox=bbox,
        )
        for order, kind, text, table_id, visual_id in [
            (4, ElementKind.PARAGRAPH, "제2조(정리) 표식을 정리한다.", None, None),
            (2, ElementKind.TABLE, "", table.table_id, None),
            (1, ElementKind.PARAGRAPH, "제1조(전시) 종이를 놓는다.", None, None),
            (0, ElementKind.HEADER_FOOTER, "제98조 가짜 머리글", None, None),
            (3, ElementKind.FIGURE_IMAGE, "", None, photo.region_id),
        ]
    ]
    document = ParsedDocument(
        document=source,
        routing_plan=RoutingPlan(
            document=source, summary=RoutingSummary(total_pages=1, analyzed_pages=1)
        ),
        pages=[
            ParsedPage(page=1, route=route, blocks=blocks, tables=[table], visual_regions=[photo])
        ],
        tables=[table],
        visual_regions=[photo],
    )

    first, second = parse_provisions(document)

    assert (first.label, second.label) == ("제1조", "제2조")
    assert "종이" in first.text
    assert first.text.count("제23조 가짜 표 제목") == 1
    assert "전시의 종이 사진" in first.text
    assert "제83조 사진 속 글자" in first.text
    assert first.text.index("제23조") < first.text.index("제83조")
    assert "/unavailable/" not in first.text
    assert "제98조" not in first.text
    assert second.text == "제2조(정리) 표식을 정리한다."


def test_absolute_relative_range_external_and_supplementary_references() -> None:
    provisions = parse_provisions(
        [
            "제1조(재료) 종이를 준비한다.",
            "① 종이의 색을 고른다.",
            "1. 파랑을 선택할 수 있다.",
            "제2조(전시) 제1조 제1항 제1호 및 제1조에 따른다.",
            "① 이 조 제2항과 「새빛전시법」 제1조제1항을 살핀다.",
            "② 제1항부터 제3항까지와 전항을 따른다.",
            "③ 같은 조 및 제99조를 확인한다.",
            "부칙 <가상 제1차>",
            "제1조(첫 전시) 제2조와 본칙 제1조를 살핀다.",
            "제2조(다음 전시) 제1조를 따른다.",
            "부칙 <가상 제2차>",
            "제1조(새 전시) 제2조를 따른다.",
        ]
    )

    references = find_provision_references(provisions)

    expected = [
        (4, "제1조 제1항 제1호", "제1조제1항제1호", 3, None),
        (4, "제1조", "제1조", 1, None),
        (5, "이 조 제2항", "제2조제2항", 6, None),
        (5, "「새빛전시법」 제1조제1항", "제1조제1항", None, "새빛전시법"),
        (6, "제1항부터 제3항까지", "제2조제1항", 5, None),
        (6, "제1항부터 제3항까지", "제2조제2항", 6, None),
        (6, "제1항부터 제3항까지", "제2조제3항", 7, None),
        (6, "전항", "제2조제1항", 5, None),
        (7, "같은 조", "제2조", 4, None),
        (7, "제99조", "제99조", None, None),
        (9, "제2조", "제2조", 10, None),
        (9, "본칙 제1조", "제1조", 1, None),
        (10, "제1조", "제1조", 9, None),
        (12, "제2조", "제2조", 4, None),
    ]
    assert [
        (ref.from_seq, ref.raw_text, ref.target_label, ref.target_seq, ref.external_law)
        for ref in references
    ] == expected


def test_wrapped_citations_and_ranges_across_chapters_keep_their_scope() -> None:
    provisions = parse_provisions(
        [
            "제1장 재료",
            "제1조(기준) 필요하면",
            "제2조 및 부칙 제1조를 확인한다.",
            "제2조(준비) 종이를 모은다.",
            "제2조의2(추가) 고리를 모은다.",
            "제2장 기록",
            "제3조(정리) 제2조부터 제3조까지 적용한다.",
            "부칙 <가상 안내>",
            "제1조(범위) 다음 문구를 보라.",
            "부칙 제1조와 본칙 제3조제9항을 참고한다.",
        ]
    )

    assert [item.label for item in provisions] == [
        "제1장",
        "제1조",
        "제2조",
        "제2조의2",
        "제2장",
        "제3조",
        "부칙",
        "제1조",
    ]
    assert [
        (item.from_seq, item.raw_text, item.target_label, item.target_seq)
        for item in find_provision_references(provisions)
    ] == [
        (2, "제2조", "제2조", 3),
        (2, "부칙 제1조", "제1조", 8),
        (6, "제2조부터 제3조까지", "제2조", 3),
        (6, "제2조부터 제3조까지", "제2조의2", 4),
        (6, "제2조부터 제3조까지", "제3조", 6),
        (8, "부칙 제1조", "제1조", 8),
        (8, "본칙 제3조제9항", "제3조제9항", None),
    ]


def test_external_law_qualifies_every_member_of_a_coordinated_list() -> None:
    provisions = parse_provisions(
        [
            "제1조(준비)",
            "제2조(정리)",
            "제3조(실행) 「가상법」 제1조·제2조 및 제3조를 따른다. 제2조를 확인한다.",
        ]
    )

    assert [
        (ref.raw_text, ref.target_label, ref.target_seq, ref.external_law)
        for ref in find_provision_references(provisions)
    ] == [
        ("「가상법」 제1조", "제1조", None, "가상법"),
        ("제2조", "제2조", None, "가상법"),
        ("제3조", "제3조", None, "가상법"),
        ("제2조", "제2조", 2, None),
    ]


def test_external_law_list_scope_can_change_after_a_range() -> None:
    provisions = parse_provisions(
        [
            "제1조(준비)",
            "제2조(정리)",
            "제3조(실행) 「가상법」 제1조부터 제2조까지와「모형법」 제3조 및 제1조, "
            "본칙 제2조 및 제3조를 따른다.",
        ]
    )

    assert [
        (ref.raw_text, ref.target_label, ref.target_seq, ref.external_law)
        for ref in find_provision_references(provisions)
    ] == [
        ("「가상법」 제1조부터 제2조까지", "제1조", None, "가상법"),
        ("「가상법」 제1조부터 제2조까지", "제2조", None, "가상법"),
        ("「모형법」 제3조", "제3조", None, "모형법"),
        ("제1조", "제1조", None, "모형법"),
        ("본칙 제2조", "제2조", 2, None),
        ("제3조", "제3조", 3, None),
    ]


def test_explicit_internal_range_endpoint_ends_the_external_law_scope() -> None:
    provisions = parse_provisions(
        [
            "제1조(준비)",
            "제2조(정리)",
            "제3조(실행) 「가상법」 제1조부터 본칙 제2조까지 및 제3조를 따른다.",
        ]
    )

    assert [
        (ref.raw_text, ref.target_label, ref.target_seq, ref.external_law)
        for ref in find_provision_references(provisions)
    ] == [
        ("「가상법」 제1조부터 본칙 제2조까지", "제1조", None, "가상법"),
        ("「가상법」 제1조부터 본칙 제2조까지", "제2조", 2, None),
        ("제3조", "제3조", 3, None),
    ]


@pytest.mark.parametrize(
    "citation",
    ["제2항 참조.", "제2항 제1호에 따라 처리한다.", "제2항 을 참고한다."],
)
@pytest.mark.parametrize("heading", ["제2항", "② 둘째 항."])
def test_wrapped_explicit_paragraph_citations_remain_in_the_previous_paragraph(
    citation: str, heading: str
) -> None:
    provisions = parse_provisions(["제1조(목적) ① 모형 규정은 아래를 정하며", citation, heading])
    assert [provision.label for provision in provisions] == ["제1조", "제1항", "제2항"]
    article, first, second = provisions
    assert article.label == "제1조"
    assert (first.label, first.parent) == ("제1항", article.seq)
    assert (second.label, second.parent) == ("제2항", article.seq)
    assert first.text.splitlines()[-1] == citation
    assert second.text == heading

    references = find_provision_references(provisions)
    assert any(
        reference.from_seq == first.seq and "제2항" in reference.raw_text
        for reference in references
    )
