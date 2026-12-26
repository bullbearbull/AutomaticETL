"""Document-type detection tests using invented provisions and citations."""

from __future__ import annotations

import pytest

from autoetl.docindex.doc_type import detect_document_type, document_lines
from autoetl.docindex.provisions import parse_provisions
from autoetl.parser.contracts import (
    BBox,
    DocumentBlock,
    DocumentMetadata,
    ElementKind,
    PageCategory,
    PageMetrics,
    PageRouteDecision,
    ParsedDocument,
    ParsedPage,
    ParseStrategy,
    RoutingPlan,
    RoutingSummary,
    SourceFormat,
)

_HEADS = ("제1조(표식)", "제2조(바람 자루)", "제3조의2(조각 보관)")


def test_invented_rules_are_provision_with_evidence() -> None:
    rule_lines = (
        "별빛 조각 보관 내규",
        "제1조(목적) 별빛 조각은 푸른 상자에 둔다.",
        "제2조 바람 자루의 덮개는 접어 둔다.",
        "제3조(모형)",
        "제3조의2　(보완)",
        "제 4 조 (종료)",
        "부 칙 <별빛 제2호>",
    )

    result = detect_document_type(rule_lines)

    assert result.doc_type == "provision"
    assert result.article_count == 5
    assert result.has_supplement
    assert not result.has_enforcement_cue
    assert result.article_ratio == pytest.approx(5 / 7)


def test_enforcement_sentence_can_supply_the_cue_without_a_supplement() -> None:
    result = detect_document_type((*_HEADS, "이 실험 규칙은 모형을 완성한 날부터 시행한다."))

    assert result.doc_type == "provision"
    assert result.article_count == 3
    assert not result.has_supplement
    assert result.has_enforcement_cue


def test_embedded_and_line_start_references_do_not_count_as_article_heads() -> None:
    result = detect_document_type(
        (
            "설명문에는 제1조의 문구를 덧붙인다.",
            "제2조에 따라 정리했다.",
            "제 3 조 의 4 에 따라 뒷면을 확인해요.",
            "제5조(상자)를 참고한다.",
            "제6조 및 제7조를 인용했다.",
            "제8조 제1항에 대한 설명입니다.",
            "부칙 관련 문안을 검토했다.",
            "문안에서 '시행한다'를 설명한다.",
        )
    )

    assert result.doc_type == "general"
    assert result.article_count == 0
    assert not result.has_supplement
    assert not result.has_enforcement_cue


def test_duplicate_heads_do_not_inflate_evidence() -> None:
    result = detect_document_type(("제3조(목적)", "제03조", "제３조", "부칙"))

    assert result.doc_type == "general"
    assert result.article_count == 1
    assert result.article_ratio == 0.25


def test_automatic_detection_requires_a_cue_and_an_inclusive_ten_percent_ratio() -> None:
    assert detect_document_type(_HEADS).doc_type == "general"
    at_threshold = (*_HEADS, "부칙", *(["푸른 종이를 접는다."] * 26), "\n\t")

    assert detect_document_type(at_threshold).doc_type == "provision"
    below_threshold = detect_document_type((*at_threshold, "모형을 상자에 담는다."))
    assert below_threshold.doc_type == "general"
    assert below_threshold.article_count == 3
    assert below_threshold.article_ratio == pytest.approx(3 / 31)


def test_override_wins_in_either_direction_with_evidence_intact() -> None:
    empty = detect_document_type([])
    assert empty.doc_type == "general"
    assert empty.article_count == 0
    assert empty.article_ratio == 0.0

    overridden_to_provision = detect_document_type([], override="provision")
    assert overridden_to_provision.doc_type == "provision"
    assert overridden_to_provision.article_count == 0

    overridden_to_general = detect_document_type((*_HEADS, "부칙"), override="general")
    assert overridden_to_general.doc_type == "general"
    assert overridden_to_general.article_count == 3
    assert overridden_to_general.has_supplement


def _page(number: int, blocks: tuple[tuple[int, ElementKind, str], ...]) -> ParsedPage:
    strategy = ParseStrategy.NATIVE_TEXT
    bbox = BBox(x0=0, top=0, x1=5, bottom=5, norm_x0=0, norm_top=0, norm_x1=1, norm_bottom=1)

    def block(order: int, kind: ElementKind, text: str) -> DocumentBlock:
        return DocumentBlock(
            block_id=f"synthetic-{number}-{order}",
            page=number,
            reading_order=order,
            kind=kind,
            strategy=strategy,
            bbox=bbox,
            text=text,
        )

    return ParsedPage(
        page=number,
        route=PageRouteDecision(
            page=number,
            category=PageCategory.DIGITAL_TEXT,
            primary_strategy=strategy,
            secondary_strategies=[],
            confidence=1.0,
            reasons=[],
            metrics=PageMetrics(
                page=number,
                width_pt=5,
                height_pt=5,
                aspect_ratio=1.0,
                char_count=0,
                usable_char_count=0,
            ),
        ),
        blocks=[block(*entry) for entry in blocks],
        header_footer_blocks=[block(0, ElementKind.HEADER_FOOTER, "제98조(페이지 장식)")],
    )


def _parsed_document(*pages: ParsedPage) -> ParsedDocument:
    metadata = DocumentMetadata(
        source_path="synthetic.pdf",
        format=SourceFormat.PDF,
        file_size_bytes=0,
        sha256="0" * 64,
        page_count=len(pages),
    )
    return ParsedDocument(
        document=metadata,
        routing_plan=RoutingPlan(
            document=metadata,
            summary=RoutingSummary(total_pages=len(pages), analyzed_pages=len(pages)),
            pages=[page.route for page in sorted(pages, key=lambda item: item.page)],
        ),
        pages=list(pages),
    )


def test_parsed_document_lines_follow_page_order_and_exclude_header_footer() -> None:
    page_1 = _page(
        1,
        (
            (3, ElementKind.PARAGRAPH, f"{_HEADS[1]}\r\n  보관 지침  "),
            (2, ElementKind.HEADER_FOOTER, "제99조(페이지 장식)\n부칙"),
            (1, ElementKind.HEADING, f" {_HEADS[0]}\n\t"),
        ),
    )
    page_2 = _page(2, ((1, ElementKind.HEADING, _HEADS[2]),))
    parsed = _parsed_document(page_2, page_1)

    assert document_lines(parsed) == (*_HEADS[:2], "보관 지침", _HEADS[2])
    assert document_lines([" 한\r\n 두 ", "\n", "세"]) == ("한", "두", "세")
    assert document_lines(" 한\r\n 두 ") == ("한", "두")
    result = detect_document_type(parsed)
    assert result.doc_type == "general"
    assert result.article_count == 3
    assert not result.has_supplement


@pytest.mark.parametrize(
    "kind",
    [
        ElementKind.CAPTION,
        ElementKind.TABLE,
        ElementKind.FORMULA_OR_CODE,
        ElementKind.FIGURE_IMAGE,
        ElementKind.VECTOR_DIAGRAM,
    ],
)
def test_opaque_blocks_cannot_supply_article_headings(kind: ElementKind) -> None:
    parsed = _parsed_document(
        _page(
            1,
            (
                (1, ElementKind.HEADING, "제1조(별빛)"),
                (2, kind, "제2조 종이 상자 그림"),
                (3, kind, "제3조 모형 보관 사진"),
                (4, ElementKind.PARAGRAPH, "부칙"),
            ),
        )
    )

    assert [item.label for item in parse_provisions(parsed) if item.kind == "조"] == ["제1조"]
    result = detect_document_type(parsed)
    assert result.doc_type == "general"
    assert result.article_count == 1
    assert result.article_ratio == 0.25
    assert result.has_supplement
    assert document_lines(parsed) == (
        "제1조(별빛)",
        "제2조 종이 상자 그림",
        "제3조 모형 보관 사진",
        "부칙",
    )


def test_opaque_blocks_do_not_supply_supplement_or_enforcement_evidence() -> None:
    parsed = _parsed_document(
        _page(
            1,
            (
                (1, ElementKind.SCANNED_PAGE, "\n".join(_HEADS)),
                (2, ElementKind.CAPTION, "부칙"),
                (3, ElementKind.FORMULA_OR_CODE, "가상의 문구는 다음 해부터 시행한다."),
            ),
        )
    )

    result = detect_document_type(parsed)

    assert result.doc_type == "general"
    assert result.article_count == 3
    assert not result.has_supplement
    assert not result.has_enforcement_cue


@pytest.mark.parametrize("tail", [" 제2조를 따른다.", "제2조를 따른다."])
def test_titled_heading_accepts_a_citation_as_its_body_with_or_without_space(tail: str) -> None:
    result = detect_document_type((f"제1조(목적){tail}", *_HEADS[1:], "부칙"))

    assert result.article_count == 3
    assert result.doc_type == "provision"


@pytest.mark.parametrize("title", ["(목적)", "\ufe59목적\ufe5a"])
def test_spaced_particle_after_a_titled_citation_does_not_count_as_a_heading(title: str) -> None:
    result = detect_document_type((f"제1조{title} 를 참고한다.", *_HEADS[1:], "부칙"))

    assert result.article_count == 2
    assert result.doc_type == "general"


@pytest.mark.parametrize("heading", ["부칙\u3014가상 안내\u3015", "부 칙 \ufe5d가상 안내\ufe5e"])
def test_supplement_heading_accepts_tortoise_shell_brackets(heading: str) -> None:
    result = detect_document_type((*_HEADS, heading))

    assert result.doc_type == "provision"
    assert result.has_supplement
    assert any(provision.kind == "부칙" for provision in parse_provisions((*_HEADS, heading)))


def test_supplement_article_citation_is_not_a_heading() -> None:
    result = detect_document_type((*_HEADS, "부칙 제2조를 따른다."))

    assert result.doc_type == "general"
    assert not result.has_supplement


@pytest.mark.parametrize(
    "heading,title,label",
    [
        ("제1조[목적]", "목적", "제1조"),
        ("제1조【목적】", "목적", "제1조"),
        ("제１조［목적］", "목적", "제1조"),  # noqa: RUF001
        ("제１조（목적）", "목적", "제1조"),  # noqa: RUF001
        ("제03조의２　【  절차(예시)  】", "절차(예시)", "제3조의2"),  # noqa: RUF001
        ("제5조 [내용 [안내]]", "내용 [안내]", "제5조"),
        ("제6조【내용【안내】】", "내용【안내】", "제6조"),
    ],
)
def test_article_heading_bracket_titles_keep_source_offset(
    heading: str, title: str, label: str
) -> None:
    import unicodedata

    from autoetl.docindex.doc_type import article_heading

    line = heading + " 모형에 관한 규칙이다."
    result = article_heading(line, unicodedata.normalize("NFKC", line))
    assert result == (label, title, len(heading))
    assert line[result[2] :] == " 모형에 관한 규칙이다."


@pytest.mark.parametrize(
    "line",
    [
        "제3조에 따라 보관한다.",
        "제3조[목적]에 따라 보관한다.",
        "제3조【목적】를 참고한다.",
        "제3조［목적］에 따라 보관한다.",  # noqa: RUF001
    ],
)
def test_article_heading_bracket_citations_stay_nonheadings(line: str) -> None:
    import unicodedata

    from autoetl.docindex.doc_type import article_heading

    assert article_heading(line, unicodedata.normalize("NFKC", line)) is None
