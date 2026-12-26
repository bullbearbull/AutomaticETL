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


def test_title_lines_before_the_first_provision_belong_to_no_provision() -> None:
    provisions = parse_provisions(
        ["가상 기록 관리 규정", "2031년 개정판", "제1조(목적) 기록을 관리한다.", "둘째 줄이다."]
    )

    assert [item.label for item in provisions] == ["제1조"]
    assert provisions[0].text == "제1조(목적) 기록을 관리한다.\n둘째 줄이다."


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


@pytest.mark.parametrize("scoped_citation", ["부칙 제1조를 따른다.", "부칙 제1조"])
def test_supplement_and_its_article_can_share_one_source_line(scoped_citation: str) -> None:
    head = "부 칙"
    article = "　제１조(시행일) 이 규칙은 새해부터 시행한다."
    provisions = parse_provisions(["제1조(목적)", scoped_citation, head + article])

    assert [(p.label, p.parent, p.text) for p in provisions] == [
        ("제1조", None, f"제1조(목적)\n{scoped_citation}"),
        ("부칙", None, head),
        ("제1조", 2, article),
    ]
    (first,) = find_provision_references(provisions)
    assert (first.raw_text, first.target_seq) == ("부칙 제1조", 3)


def test_compatibility_citations_preserve_exact_source_spelling_and_offsets() -> None:
    provisions = parse_provisions(
        [
            "제1조(준비)",
            "제2조(들기)",
            "제3조(기록) ㎖가 든 「가상㎖법」 제１２조와 본칙 제０１조부터 제２조까지를 살핀다.",
        ]
    )

    assert [
        (r.raw_text, r.target_label, r.target_seq, r.external_law)
        for r in find_provision_references(provisions)
    ] == [
        ("「가상㎖법」 제１２조", "제12조", None, "가상㎖법"),
        ("본칙 제０１조부터 제２조까지", "제1조", 1, None),
        ("본칙 제０１조부터 제２조까지", "제2조", 2, None),
    ]


def test_coordinated_paragraph_citations_inherit_the_last_explicit_article() -> None:
    provisions = parse_provisions(
        [
            "제1조(준비)",
            "① 첫째다.",
            "② 둘째다.",
            "제2조(정리)",
            "① 첫째다.",
            "② 둘째다.",
            "제3조(기록) 제1조 제1항 및 제2항, 제2조 제1항과 제2항을 따른다. "
            "제2항도 별도로 살핀다.",
            "① 첫째다.",
            "② 둘째다.",
        ]
    )

    assert [
        (r.raw_text, r.target_label, r.target_seq) for r in find_provision_references(provisions)
    ] == [
        ("제1조 제1항", "제1조제1항", 2),
        ("제2항", "제1조제2항", 3),
        ("제2조 제1항", "제2조제1항", 5),
        ("제2항", "제2조제2항", 6),
        ("제2항", "제3조제2항", 9),
    ]


def test_unlinked_figures_follow_their_column_and_anchor_to_the_correct_article() -> None:
    def box(x: float, y: float) -> BBox:
        return BBox(
            x0=x,
            x1=x + 40,
            top=y,
            bottom=y + 5,
            norm_x0=x / 100,
            norm_x1=(x + 40) / 100,
            norm_top=y / 100,
            norm_bottom=(y + 5) / 100,
        )

    strategy = ParseStrategy.NATIVE_TEXT
    source = DocumentMetadata(
        source_path="synthetic.pdf",
        format=SourceFormat.PDF,
        file_size_bytes=0,
        sha256="0" * 64,
        page_count=1,
    )
    route = PageRouteDecision(
        page=1,
        category=PageCategory.DIGITAL_TEXT,
        primary_strategy=strategy,
        confidence=1,
        metrics=PageMetrics(page=1, width_pt=100, height_pt=100, aspect_ratio=1),
    )
    blocks = [
        DocumentBlock(
            block_id=str(order),
            page=1,
            reading_order=order,
            column_index=column,
            kind=ElementKind.PARAGRAPH,
            strategy=strategy,
            bbox=box(x, y),
            text=text,
        )
        for order, column, x, y, text in [
            (1, 0, 0, 25, "제1조(왼쪽) 왼쪽 내용을 적는다."),
            (2, 0, 0, 80, "왼쪽 끝이다."),
            (3, 1, 60, 10, "제2조(오른쪽) 오른쪽 내용을 적는다."),
            (4, 1, 60, 45, "오른쪽 끝이다."),
        ]
    ]
    figures = [
        VisualRegion(
            region_id=str(x),
            page=1,
            element_kind=ElementKind.FIGURE_IMAGE,
            recommended_strategy=strategy,
            bbox=box(x, y),
            reason="가상 그림",
            confidence=1,
            caption=caption,
        )
        for x, y, caption in [(0, 90, "왼쪽 그림"), (60, 20, "오른쪽 그림")]
    ]
    doc = ParsedDocument(
        document=source,
        routing_plan=RoutingPlan(
            document=source,
            summary=RoutingSummary(total_pages=1, analyzed_pages=1),
        ),
        pages=[ParsedPage(page=1, route=route, blocks=blocks, visual_regions=figures)],
    )

    left, right = parse_provisions(doc)

    assert left.text.splitlines() == [
        "제1조(왼쪽) 왼쪽 내용을 적는다.",
        "왼쪽 끝이다.",
        "왼쪽 그림",
    ]
    assert right.text.splitlines() == [
        "제2조(오른쪽) 오른쪽 내용을 적는다.",
        "오른쪽 그림",
        "오른쪽 끝이다.",
    ]


@pytest.mark.parametrize("connector", ["및", "또는", ","])
def test_explicit_main_scope_carries_through_a_coordinated_list(connector: str) -> None:
    provisions = parse_provisions(
        [
            "제1조(본칙 첫째)",
            "제2조(본칙 둘째)",
            "부칙",
            f"제1조(부칙 첫째) 본칙 제1조 {connector} 제2조를 따른다. 제2조를 다시 본다.",
            "제2조(부칙 둘째)",
        ]
    )

    assert [
        (reference.raw_text, reference.target_seq)
        for reference in find_provision_references(provisions)
    ] == [
        ("본칙 제1조", 1),
        ("제2조", 2),
        ("제2조", 5),
    ]


def test_coordinated_scope_is_replaced_by_a_supplement_scope_and_named_law() -> None:
    provisions = parse_provisions(
        [
            "제1조(본칙 첫째) 본칙 제1조 및 부칙 제1조와 제2조, "
            "「가상법」 제1조 및 제2조를 따른다.",
            "제2조(본칙 둘째)",
            "부칙",
            "제1조(부칙 첫째)",
            "제2조(부칙 둘째)",
        ]
    )

    assert [
        (reference.raw_text, reference.target_seq, reference.external_law)
        for reference in find_provision_references(provisions)
    ] == [
        ("본칙 제1조", 1, None),
        ("부칙 제1조", 4, None),
        ("제2조", 5, None),
        ("「가상법」 제1조", None, "가상법"),
        ("제2조", None, "가상법"),
    ]


def test_coordinated_main_scope_keeps_the_previous_article_for_a_bare_paragraph() -> None:
    provisions = parse_provisions(
        [
            "제1조(본칙 첫째)",
            "① 첫째다.",
            "② 둘째다.",
            "제2조(본칙 둘째)",
            "부칙",
            "제1조(부칙 첫째) 본칙 제1조 제1항 및 제2항, 제2조를 따른다.",
            "① 첫째다.",
            "② 둘째다.",
            "제2조(부칙 둘째)",
        ]
    )

    assert [
        (reference.raw_text, reference.target_label, reference.target_seq)
        for reference in find_provision_references(provisions)
    ] == [
        ("본칙 제1조 제1항", "제1조제1항", 2),
        ("제2항", "제1조제2항", 3),
        ("제2조", "제2조", 4),
    ]


def test_main_scope_remains_after_a_coordinated_article_range() -> None:
    phrase = "본칙 제1조부터 제2조까지"
    provisions = parse_provisions(
        [
            "제1조(본칙 첫째)",
            "제2조(본칙 둘째)",
            "제3조(본칙 셋째)",
            "부칙",
            f"제1조(부칙 첫째) {phrase} 및 제3조를 따른다.",
            "제2조(부칙 둘째)",
            "제3조(부칙 셋째)",
        ]
    )

    references = find_provision_references(provisions)
    assert [(ref.raw_text, ref.target_seq) for ref in references] == [
        (phrase, 1),
        (phrase, 2),
        ("제3조", 3),
    ]


@pytest.mark.parametrize(
    ("paragraph_head", "paragraph_label", "first", "second", "supplement_second"),
    [("", "", 2, 3, 7), ("① ", "제1항", 3, 4, 9)],
)
def test_coordinated_number_citations_keep_the_main_article_or_paragraph(
    paragraph_head: str, paragraph_label: str, first: int, second: int, supplement_second: int
) -> None:
    first_citation = f"본칙 제1조{paragraph_label}제1호"
    line = f"{first_citation} 및 제2호를 따른다. 제2호를 다시 본다."
    main = ["제1조(본칙)", f"{paragraph_head}첫째 항이다."] if paragraph_head else ["제1조(본칙)"]
    supplement = (
        ["제1조(부칙)", f"{paragraph_head}{line}"] if paragraph_head else [f"제1조(부칙) {line}"]
    )
    provisions = parse_provisions(
        [
            *main,
            "1. 본칙 첫째 호.",
            "2. 본칙 둘째 호.",
            "부칙",
            *supplement,
            "1. 부칙 첫째 호.",
            "2. 부칙 둘째 호.",
        ]
    )

    assert [
        (ref.raw_text, ref.target_label, ref.target_seq)
        for ref in find_provision_references(provisions)
    ] == [
        (first_citation, f"제1조{paragraph_label}제1호", first),
        ("제2호", f"제1조{paragraph_label}제2호", second),
        ("제2호", f"제1조{paragraph_label}제2호", supplement_second),
    ]


def test_number_citations_follow_the_latest_paragraph_scope_or_named_law() -> None:
    provisions = parse_provisions(
        [
            "제1조(본칙)",
            "① 본칙 첫째 항.",
            "1. 첫째 호.",
            "2. 둘째 호.",
            "② 본칙 둘째 항.",
            "1. 첫째 호.",
            "2. 둘째 호.",
            "부칙",
            "제1조(부칙)",
            "① 본칙 제1조제1항제1호 및 제2항제1호 및 제2호, "
            "부칙 제1조제1항제1호 및 제2호, 「가상법」 제1조제1항제1호 및 제2호를 살핀다.",
            "1. 첫째 호.",
            "2. 둘째 호.",
        ]
    )

    assert [
        (ref.raw_text, ref.target_label, ref.target_seq, ref.external_law)
        for ref in find_provision_references(provisions)
    ] == [
        ("본칙 제1조제1항제1호", "제1조제1항제1호", 3, None),
        ("제2항제1호", "제1조제2항제1호", 6, None),
        ("제2호", "제1조제2항제2호", 7, None),
        ("부칙 제1조제1항제1호", "제1조제1항제1호", 11, None),
        ("제2호", "제1조제1항제2호", 12, None),
        ("「가상법」 제1조제1항제1호", "제1조제1항제1호", None, "가상법"),
        ("제2호", "제2호", None, "가상법"),
    ]


def test_coordinated_number_keeps_the_parent_of_an_unresolved_number() -> None:
    provisions = parse_provisions(
        [
            "제1조(본칙)",
            "① 본칙 첫째 항.",
            "2. 둘째 호.",
            "부칙",
            "제1조(부칙)",
            "① 본칙 제1조제1항제9호 및 제2호를 따른다.",
            "2. 둘째 호.",
        ]
    )

    assert [
        (ref.target_label, ref.target_seq) for ref in find_provision_references(provisions)
    ] == [
        ("제1조제1항제9호", None),
        ("제1조제1항제2호", 3),
    ]


@pytest.mark.parametrize(
    ("citation", "targets"),
    [
        (
            "본칙 제1조제1항제1호 및 가목 및 나목",
            [("제1호", 3), ("제1호가목", 4), ("제1호나목", 5)],
        ),
        (
            "본칙 제1조제1항제1호가목부터 나목까지 및 가목",
            [("제1호가목", 4), ("제1호나목", 5), ("제1호가목", 4)],
        ),
        ("본칙 제1조제1항제9호 및 가목", [("제9호", None), ("제9호가목", None)]),
        (
            "본칙 제1조제1항제9호 및 가목 및 제2호",
            [("제9호", None), ("제9호가목", None), ("제2호", None)],
        ),
    ],
)
def test_coordinated_subitems_keep_the_cited_number_across_scopes(
    citation: str, targets: list[tuple[str, int | None]]
) -> None:
    provisions = parse_provisions(
        [
            "제1조(본칙)",
            "① 모형 상자 규격이다.",
            "1. 종이 상자.",
            "가. 작은 상자.",
            "나. 큰 상자.",
            "부칙",
            "제1조(부칙)",
            f"① {citation}을 따른다.",
            "1. 임시 상자.",
            "가. 빈 상자.",
        ]
    )

    assert [
        (ref.target_label, ref.target_seq) for ref in find_provision_references(provisions)
    ] == [(f"제1조제1항{label}", seq) for label, seq in targets]


def test_relative_article_words_use_the_previous_current_or_previous_article() -> None:
    provisions = parse_provisions(
        [
            "제1조(준비)",
            "제2조(정리)",
            "① 둘째 조 첫째 항.",
            "② 둘째 조 둘째 항.",
            "③ 둘째 조 셋째 항.",
            "제3조(실행) 제2조제1항에도 불구하고 같은 조 제2항, 동조 제3항 및 본조 제4항을 따른다.",
            "① 셋째 조 첫째 항.",
            "② 셋째 조 둘째 항.",
            "③ 셋째 조 셋째 항.",
            "④ 셋째 조 넷째 항.",
            "제4조(확인) 전조 제1항을 따른다.",
        ]
    )

    references = find_provision_references(provisions)

    assert [
        (ref.raw_text, ref.target_label, ref.target_seq)
        for ref in references
        if ref.from_seq in {6, 11}
    ] == [
        ("제2조제1항", "제2조제1항", 3),
        ("같은 조 제2항", "제2조제2항", 4),
        ("동조 제3항", "제2조제3항", 5),
        ("본조 제4항", "제3조제4항", 10),
        ("전조 제1항", "제3조제1항", 7),
    ]


def test_same_law_connector_keeps_the_named_external_law() -> None:
    provisions = parse_provisions(
        [
            "제1조(준비)",
            "제2조(실행) 「민법」 제3조 및 같은 법 제1조를 따른다.",
        ]
    )

    assert [
        (ref.raw_text, ref.target_label, ref.target_seq, ref.external_law)
        for ref in find_provision_references(provisions)
    ] == [
        ("「민법」 제3조", "제3조", None, "민법"),
        ("제1조", "제1조", None, "민법"),
    ]


@pytest.mark.parametrize("suffix", ["본문", "단서", "전단", "후단"])
def test_provision_part_words_do_not_end_an_external_law_list(suffix: str) -> None:
    citation = f"「민사집행법」 제288조제1항, 제288조제2항 {suffix}, 제1조 및 제293조를 따른다."
    provisions = parse_provisions(["제1조(실행) " + citation])

    assert [
        (ref.raw_text, ref.target_seq, ref.external_law)
        for ref in find_provision_references(provisions)
    ] == [
        ("「민사집행법」 제288조제1항", None, "민사집행법"),
        ("제288조제2항", None, "민사집행법"),
        ("제1조", None, "민사집행법"),
        ("제293조", None, "민사집행법"),
    ]


def test_defined_law_alias_is_used_but_this_law_stays_internal() -> None:
    provisions = parse_provisions(
        [
            '제1조(목적) 이 영은 「시험법」(이하 "법"이라 한다)에서 위임한 사항을 정한다.',
            "제2조(적용) 법 제1조 및 이 법 제2조를 따른다.",
        ]
    )

    assert [
        (ref.raw_text, ref.target_seq, ref.external_law)
        for ref in find_provision_references(provisions)
    ] == [
        ("제1조", None, "시험법"),
        ("제2조", 2, None),
    ]


def test_undefined_law_alias_has_no_target_and_lookalike_words_are_not_aliases() -> None:
    provisions = parse_provisions(
        [
            "제1조(준비)",
            "제2조(실행) 법 제1조 및 이 법 제2조를 따른다.",
            "제3조(확인) 협동조합 제1조, 기본조사 제2조, 민법 제3조 및 방법 제4조를 확인한다.",
        ]
    )

    references = find_provision_references(provisions)

    assert (references[0].raw_text, references[0].target_seq, references[0].external_law) == (
        "제1조",
        None,
        "법",
    )
    assert (references[1].raw_text, references[1].target_seq, references[1].external_law) == (
        "제2조",
        2,
        None,
    )
    assert all(ref.external_law is None for ref in references[2:])


def test_subitems_continue_after_ha_and_ordinary_text_is_not_an_item() -> None:
    item_chars = "가나다라마바사아자차카타파하거너더러머버서어저처커터퍼허"
    lines = ["제1조(목록)"] + [f"{char}. {char} 항목." for char in item_chars]
    lines += ["거목을 참조한다.", "일반 문장은 목으로 만들지 않는다."]

    provisions = parse_provisions(lines)
    references = find_provision_references(provisions)

    assert [item.label for item in provisions if item.kind == "목"] == [
        f"{char}목" for char in item_chars
    ]
    assert provisions[-1].text.splitlines()[-2:] == lines[-2:]
    assert any(
        ref.raw_text == "거목" and ref.target_label == "제1조거목" and ref.target_seq is not None
        for ref in references
    )
    assert parse_provisions(["일반 문장은 목으로 만들지 않는다."]) == []


@pytest.mark.parametrize(
    "text",
    [
        "작업 전 조치를 끝낸다.",
        "본 조합은 조합원을 위한다.",
        "해당 동 조합에 알린다.",
        "전조등을 켠다.",
        "결과에 동조하지 않는다.",
    ],
)
def test_ordinary_words_are_not_relative_articles(text: str) -> None:
    provisions = parse_provisions(["제1조(준비)", "제2조(실행) " + text])

    assert find_provision_references(provisions) == []


def test_words_that_start_like_a_subitem_are_not_references() -> None:
    provisions = parse_provisions(
        ["제1조(준비)", "제2조(실행) 저 목표와 더 목적에 맞는 일, 가 목록과 너 목소리를 본다."]
    )

    assert find_provision_references(provisions) == []


def test_law_name_is_found_in_a_long_provision() -> None:
    line = "법 제1조 및 이 법 제2조를 따른다. " * 200
    provisions = parse_provisions(["제1조(준비)", "제2조(실행) " + line])

    references = find_provision_references(provisions)

    assert [(ref.target_seq, ref.external_law) for ref in references] == [
        (None, "법"),
        (2, None),
    ] * 200


@pytest.mark.parametrize(
    ("words", "label"),
    [
        ("본조 제1항", "제3조제1항"),
        ("이 조 제1항", "제3조제1항"),
        ("전조 제1항", "제2조제1항"),
        ("전항", "제3조제1항"),
    ],
)
def test_words_for_this_document_do_not_inherit_another_law(words: str, label: str) -> None:
    provisions = parse_provisions(
        "제1조(목적) 목적을 정한다.\n제2조(정의) ① 뜻을 정한다.\n"
        f"제3조(적용) ① 모두에게 적용한다.\n② 「민법」 제1조 및 {words}을 따른다.\n"
    )

    outside, inside = find_provision_references(provisions)

    assert (outside.target_label, outside.external_law) == ("제1조", "민법")
    assert (inside.target_label, inside.external_law) == (label, None)
    assert inside.target_seq is not None
