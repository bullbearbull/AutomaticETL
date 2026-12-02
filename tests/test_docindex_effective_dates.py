"""Effective-date inference using invented Korean provisions."""

import pytest

from autoetl.docindex import effective_dates
from autoetl.docindex.effective_dates import (
    detect_document_end,
    detect_document_start,
    detect_provision_dates,
)
from autoetl.docindex.provisions import parse_provisions


@pytest.mark.parametrize("date_text", ["2031년 3월 1일", "2031. 3. 1.", "2031-03-01"])
def test_document_start_from_supplementary_explicit_date(date_text: str) -> None:
    document = [
        "제1조(목적) 이 규정은 가상의 기록 관리 방법을 정한다.",
        "부 칙",
        f"제1조(시행일) 이 규정은 {date_text}부터 시행한다.",
    ]

    start = detect_document_start(document, "provision")

    assert start.start_date == "2031-03-01"
    assert start.source == "auto"
    assert start.needs_review is False
    assert start.evidence is not None
    assert date_text in start.evidence


@pytest.mark.parametrize("heading", ["부칙", "부 칙 <가상규칙 제2호>"])
def test_document_start_from_inline_supplementary_heading(heading: str) -> None:
    document = [f"{heading} 제1조(시행일) 2031-03-01부터 시행한다."]

    assert detect_document_start(document, "provision").start_date == "2031-03-01"


@pytest.mark.parametrize(
    ("wording", "expected"),
    [
        ("공포한 날부터", "2032-01-31"),
        ("공포일부터", "2032-01-31"),
        ("공포 후 1개월이 경과한 날부터", "2032-03-01"),
        ("공포 후 10일이 경과한 날부터", "2032-02-11"),
    ],
)
def test_document_start_from_promulgation(wording: str, expected: str) -> None:
    document = [
        "공포일: 2032. 1. 31.",
        "부칙",
        f"이 규칙은 {wording} 시행한다.",
    ]

    start = detect_document_start(document, "provision")

    assert start.start_date == expected
    assert start.needs_review is False


@pytest.mark.parametrize(
    "wording",
    ["공포한 날부터", "공포일부터", "공포 후 2개월이 경과한 날부터", "2031년 2월 30일부터"],
)
def test_document_start_flags_unresolved_wording(wording: str) -> None:
    start = detect_document_start(["부칙", f"이 규정은 {wording} 시행한다."], "provision")

    assert start.start_date is None
    assert start.needs_review is True
    assert start.evidence


@pytest.mark.parametrize(
    ("other_start", "expected", "needs_review"),
    [
        ("2031년 2월 30일부터", "2031-03-01", True),
        ("공포일부터", "2031-03-01", True),
        ("2031년 3월 1일부터", "2031-03-01", False),
        ("2031년 3월 2일부터", None, True),
    ],
)
def test_document_start_resolves_matching_clauses(
    other_start: str, expected: str | None, needs_review: bool
) -> None:
    document = [
        "부칙",
        "이 규정은 2031-03-01부터 시행한다.",
        f"이 규정은 {other_start} 시행한다.",
    ]

    start = detect_document_start(document, "provision")

    assert start.start_date == expected
    assert start.needs_review is needs_review
    assert start.evidence is not None
    assert "2031-03-01" in start.evidence


@pytest.mark.parametrize(
    "clause",
    [
        "이 규정은 2031-03-01부터 시행한다.",
        "제1조(시행일) 이 규정은 2031-03-01부터 시행한다.",
        "가상의 기록을 관리한다. 이 규정은 2031-03-01부터 시행한다.",
    ],
)
def test_document_start_from_independent_clause_without_supplement(clause: str) -> None:
    start = detect_document_start(["가상 기록 관리 규정", clause], "provision")

    assert start.start_date == "2031-03-01"
    assert start.needs_review is False


@pytest.mark.parametrize(
    ("supplemental_common", "expected", "needs_review"),
    [
        ("", "2031-03-01", False),
        ("이 규정은 2031-05-01부터 시행한다.", "2031-05-01", False),
        ("이 규정은 공포일부터 시행한다.", None, True),
    ],
)
def test_body_start_is_fallback_when_supplement_has_no_common_clause(
    supplemental_common: str, expected: str | None, needs_review: bool
) -> None:
    document = [
        "제1조(목적) 기록을 관리한다. 이 규정은 2031-03-01부터 시행한다.",
        "제2조(보관) 기록을 보관한다.",
        "부칙",
        supplemental_common,
        "다만, 제2조는 2031-06-01부터 시행한다.",
    ]

    start = detect_document_start(document, "provision")
    dates = detect_provision_dates(document, parse_provisions(document), start)

    assert (start.start_date, start.needs_review) == (expected, needs_review)
    assert dates["제1조"].start_date == expected
    assert dates["제2조"].start_date == "2031-06-01"


def test_document_start_date_requires_ascii_digits() -> None:
    document = ["부칙", "이 규정은 203\u0661-03-01부터 시행한다."]

    start = detect_document_start(document, "provision")

    assert start.start_date is None
    assert start.evidence is None


@pytest.mark.parametrize(
    "clause",
    [
        '예시: "이 규정은 2031-03-01부터 시행한다."',
        '예시: "시행일 예시를 작성한다. 이 규정은 2031-03-01부터 시행한다."',
        "다만, 이 규정은 2031-03-01부터 시행한다.",
        "가상 규정에서 이 규정은 2031-03-01부터 시행한다 고 인용한다.",
        "이 규정은 2031-03-01부터 시행한다 는 문구를 인용한다.",
    ],
)
def test_document_start_excludes_citations_and_exceptions(clause: str) -> None:
    start = detect_document_start(["부칙", clause], "provision")

    assert start.start_date is None
    assert start.needs_review is False


@pytest.mark.parametrize("date_label", ["시행일", "적용일", "개정일"])
def test_general_document_start_from_opening_lines(date_label: str) -> None:
    document = ["가상 기록 관리 안내", f"{date_label}\uff1a2031-04-02", "가상의 문서 본문"]

    start = detect_document_start(document, "general")

    assert start.start_date == "2031-04-02"
    assert start.needs_review is False


def test_document_without_commencement_wording_leaves_date_for_caller() -> None:
    document = ["가상 기록 관리 안내", *(["내용"] * 12), "시행일: 2031-04-02"]

    start = detect_document_start(document, "general")

    assert start.start_date is None
    assert start.needs_review is False
    assert start.evidence is None


def test_supplementary_implementation_exceptions_and_unknown_articles() -> None:
    document = [
        "제1조(목적) 이 규정은 가상의 기록을 관리한다.",
        "제2조(등록) 제1조는 2030년 9월 9일부터 시행한다는 가상 예시를 보인다.",
        "제3조(검색) 검색 기준을 정한다.",
        "제4조(저장) 저장 기준을 정한다.",
        "제5조(검토) 검토 절차를 정한다.",
        "제6조(공지) 공지 절차를 정한다.",
        "부칙",
        "제1조(시행일) 이 규정은 2031년 3월 1일부터 시행한다.",
        "다만, 제2조의 개정규정은 2031년 4월 1일부터 시행한다.",
        "제3조 및 제99조는 2031-05-01부터 시행한다.",
        "제4조부터 제5조까지는 2031. 6. 1.부터 시행한다.",
    ]

    dates = detect_provision_dates(document, parse_provisions(document))

    assert {key: value.start_date for key, value in dates.items()} == {
        "제1조": "2031-03-01",
        "제2조": "2031-04-01",
        "제3조": "2031-05-01",
        "제4조": "2031-06-01",
        "제5조": "2031-06-01",
        "제6조": "2031-03-01",
        "제99조": "2031-05-01",
    }
    assert {key for key, value in dates.items() if value.needs_review} == {"제99조"}
    assert all(value.source == "auto" for value in dates.values())


def test_fullwidth_exception_targets_use_main_article_labels() -> None:
    document = [
        "제1조(목적) 기록을 관리한다.",
        "제2조(보관) 기록을 보관한다.",
        "제3조(폐기) 기록을 폐기한다.",
        "부칙",
        "이 규정은 2031-03-01부터 시행한다.",
        "다만, 제２조부터 제３조까지는 2031-04-01부터 시행한다.",
        "부칙 제２조는 2031-05-01부터 시행한다.",
        "다만, 제２조는 2032-12-31까지 효력을 가진다.",
        "부칙 제２조는 2033-12-31까지 효력을 가진다.",
    ]

    start = detect_document_start(document, "provision")
    dates = detect_provision_dates(document, parse_provisions(document), start)

    assert start.start_date == "2031-03-01"
    assert dates["제2조"].start_date == "2031-04-01"
    assert dates["제3조"].start_date == "2031-04-01"
    assert dates["제2조"].end_date == "2032-12-31"
    assert dates["제2조"].needs_review is False


@pytest.mark.parametrize("heading", ["", "부칙"])
def test_supplementary_article_target_does_not_override_main_article(heading: str) -> None:
    document = [
        "제1조(목적) 이 규정은 가상의 기록을 관리한다.",
        "제2조(등록) 기록을 등록한다.",
        heading,
        "부칙 제2조는 2031-04-01부터 시행한다.",
        "이 규정은 2031-03-01부터 시행한다.",
    ]

    start = detect_document_start(document, "provision")
    dates = detect_provision_dates(document, parse_provisions(document), start)

    assert start.start_date == "2031-03-01"
    assert dates["제2조"].start_date == "2031-03-01"
    assert dates["제2조"].needs_review is False


def test_supplementary_article_citation_does_not_start_supplement() -> None:
    document = [
        "제1조(목적) 이 규정은 가상의 기록을 관리한다.",
        "부칙 제2조는 2031-04-01부터 시행한다.",
        "2031-03-01부터 시행한다.",
    ]

    start = detect_document_start(document, "provision")
    dates = detect_provision_dates(document, parse_provisions(document), start)

    assert start.start_date is None
    assert set(dates) == {"제1조"}


def test_document_and_article_expiry_are_inclusive() -> None:
    document = [
        "제1조(목적) 이 규정은 가상의 기록을 관리한다.",
        "제2조(등록) 기록을 등록한다.",
        "부칙",
        "제1조(시행일) 이 규정은 2031-03-01부터 시행한다.",
        "제2조(유효기간) 이 규정은 2033년 2월 28일까지 효력을 가진다.",
        "다만, 제2조는 2032. 12. 31.까지 효력을 가진다.",
    ]

    dates = detect_provision_dates(document, parse_provisions(document))

    assert dates["제1조"].end_date == "2033-02-28"
    assert dates["제2조"].end_date == "2032-12-31"
    assert dates["제2조"].needs_review is False


@pytest.mark.parametrize(
    "clause",
    [
        '예시: "이 규정은 2032-12-31까지 효력을 가진다."',
        '예시: "유효기간을 적는다. 이 규정은 2032-12-31까지 효력을 가진다."',
        "예시: \u2018유효기간을 적는다.\n이 규정은 2032-12-31까지 효력을 가진다.\u2019",
        "다만, 이 규정은 2032-12-31까지 효력을 가진다.",
        "이 규정은 2032-12-31까지 효력을 가진다 는 문구를 인용한다.",
        "시행일부터 3년간 기록을 보관한다.",
        "제3조(확인서) 2032-12-31까지 효력을 가진다.",
    ],
)
def test_document_expiry_excludes_body_examples_and_unrelated_periods(clause: str) -> None:
    document = [
        "제1조(목적) 이 규정은 가상의 기록을 관리한다.",
        clause,
        "부칙",
        "이 규정은 2031-03-01부터 시행한다.",
    ]

    start = detect_document_start(document, "provision")

    assert detect_document_end(document, start) == (None, False)


def test_document_expiry_from_independent_clause_under_an_article_heading() -> None:
    document = ["제3조(존속기간) 이 규정은 2032-12-31까지 효력을 가진다."]

    start = detect_document_start(document, "provision")

    assert detect_document_end(document, start) == ("2032-12-31", False)


def test_document_expiry_keeps_valid_date_when_another_clause_needs_review() -> None:
    document = [
        "제1조(목적) 이 규정은 가상의 기록을 관리한다.",
        "제2조(유효기간) 이 규정은 2032-12-31까지 효력을 가진다.",
        "이 규정은 2032년 2월 30일까지 효력을 가진다.",
    ]

    start = detect_document_start(document, "provision")

    assert detect_document_end(document, start) == ("2032-12-31", True)


@pytest.mark.parametrize(
    ("start_date", "years", "expected"),
    [
        ("2031-03-01", 2, "2033-02-28"),
        ("2032-02-29", 1, "2033-02-28"),
        ("2032-02-29", 4, "2036-02-28"),
    ],
)
def test_years_of_validity_uses_inclusive_calendar_end(
    start_date: str, years: int, expected: str
) -> None:
    document = [
        "제1조(목적) 이 규정은 가상의 기록을 관리한다.",
        "부칙",
        f"제1조(시행일) 이 규정은 {start_date}부터 시행한다.",
        f"제2조(유효기간) 이 규정은 시행일부터 {years}년간 효력을 가진다.",
    ]

    dates = detect_provision_dates(document, parse_provisions(document))

    assert dates["제1조"].end_date == expected
    assert dates["제1조"].needs_review is False


def test_relative_expiry_without_document_start_needs_review() -> None:
    document = [
        "제1조(목적) 이 규정은 가상의 기록을 관리한다.",
        "부칙",
        "제1조(유효기간) 시행일부터 3년간",
    ]

    dates = detect_provision_dates(document, parse_provisions(document))

    assert dates["제1조"].start_date is None
    assert dates["제1조"].end_date is None
    assert dates["제1조"].needs_review is True
    assert dates["제1조"].end_years == 3
    assert effective_dates.detect_document_end_rule(
        document, detect_document_start(document, "provision")
    ) == (None, True, 3)


@pytest.mark.parametrize(
    ("other_clause", "expected"),
    [
        ("이 규정은 시행일부터 2년간 효력을 가진다.", ("2033-02-28", False, 2)),
        ("이 규정은 2033-02-28까지 효력을 가진다.", ("2033-02-28", False, None)),
        ("이 규정은 시행일부터 3년간 효력을 가진다.", (None, True, None)),
        ("이 규정은 시행일부터 0년간 효력을 가진다.", ("2033-02-28", True, None)),
    ],
)
def test_end_rule_exposes_only_unambiguous_relative_duration(
    other_clause: str, expected: tuple[str | None, bool, int | None]
) -> None:
    document = [
        "부칙",
        "이 규정은 2031-03-01부터 시행한다.",
        "이 규정은 시행일부터 2년간 효력을 가진다.",
        other_clause,
    ]

    start = detect_document_start(document, "provision")

    assert effective_dates.detect_document_end_rule(document, start) == expected
    assert detect_document_end(document, start) == expected[:2]


def test_relative_expiry_inheritance_uses_article_start() -> None:
    document = [
        "제1조(목적) 기록을 관리한다.",
        "제2조(보관) 기록을 보관한다.",
        "제3조(폐기) 기록을 폐기한다.",
        "부칙",
        "이 규정은 2031-03-01부터 시행한다.",
        "이 규정은 시행일부터 2년간 효력을 가진다.",
        "다만, 제2조는 2031-04-01부터 시행한다.",
        "다만, 제3조는 2032-12-31까지 효력을 가진다.",
    ]

    dates = detect_provision_dates(document, parse_provisions(document))

    assert (dates["제1조"].end_date, dates["제1조"].end_years) == ("2033-02-28", 2)
    assert (dates["제2조"].end_date, dates["제2조"].end_years) == ("2033-03-31", 2)
    assert (dates["제3조"].end_date, dates["제3조"].end_years) == ("2032-12-31", None)


def test_relative_end_date_uses_inclusive_leap_year_arithmetic() -> None:
    assert effective_dates.relative_end_date("2032-02-29", 1) == "2033-02-28"
    assert effective_dates.relative_end_date("2032-02-29", 4) == "2036-02-28"
    assert effective_dates.relative_end_date("9999-01-01", 1) is None


@pytest.mark.parametrize("heading", ["별표 1", "별지\uff11", "별 표 [가상 안내]"])
def test_annex_ends_bare_expiry_scope(heading: str) -> None:
    document = [
        "제1조(목적) 이 규정은 기록을 관리한다.",
        "부칙",
        "제1조(유효기간) 시행일부터 2년간",
        heading,
        "2032-12-31까지 효력을 가진다.",
    ]

    start = detect_document_start(document, "provision")

    assert detect_document_end(document, start) == (None, True)
    dates = detect_provision_dates(document, parse_provisions(document), start)
    assert dates["제1조"].end_date is None


@pytest.mark.parametrize(
    ("clause", "expected"),
    [
        ("제3조(확인서) 2032-12-31까지 효력을 가진다.", None),
        ("제3조(확인서)\n2032-12-31까지 효력을 가진다.", None),
        ("제3조(확인서)\n확인서를 발급한다.\n2032-12-31까지 효력을 가진다.", None),
        ("제3조(확인서)\n이 규정은 2032-12-31까지 효력을 가진다.", "2032-12-31"),
        ("제3조(확인서)\n부칙\n2032-12-31까지 효력을 가진다.", "2032-12-31"),
        ("제3조(유효기간)\n2032-12-31까지 효력을 가진다.", "2032-12-31"),
    ],
)
def test_document_expiry_preserves_article_context_across_lines(
    clause: str, expected: str | None
) -> None:
    document = ["제1조(시행일) 이 규정은 2031-03-01부터 시행한다.", clause]
    start = detect_document_start(document, "provision")

    assert detect_document_end(document, start) == (expected, False)
    dates = detect_provision_dates(document, parse_provisions(document), start)
    assert dates["제1조"].end_date == expected


@pytest.mark.parametrize(
    "heading", ["부칙[가상 안내]", "부칙\uff3b가상 안내\uff3d", "부칙 \ufe5d가상 안내\ufe5e"]
)
def test_supplementary_heading_compatibility_does_not_change_exception_scope(
    heading: str,
) -> None:
    document = [
        "제1조(목적) 종이 모형을 보관한다.",
        "제2조(보관) 모형에 종이 덮개를 씌운다.",
        heading,
        "이 규정은 2031-03-01부터 시행한다.",
        "다만, 제2조는 2031-04-01부터 시행한다.",
        "부칙 제２조는 2031-05-01부터 시행한다.",
    ]
    start = detect_document_start(document, "provision")
    dates = detect_provision_dates(document, parse_provisions(document), start)

    assert start.start_date == "2031-03-01"
    assert (dates["제2조"].start_date, dates["제2조"].needs_review) == ("2031-04-01", False)


@pytest.mark.parametrize(
    ("wording", "expected", "needs_review"),
    [
        ("공포일부터", "2031-03-01", True),
        ("공포 후 1개월이 경과한 날부터", "2031-04-02", True),
        ("공포 후 2일이 경과한 날부터", "2031-03-04", True),
        ("2031-06-01부터", "2031-06-01", False),
    ],
)
def test_promulgation_review_only_follows_dates_that_use_it(
    wording: str, expected: str, needs_review: bool
) -> None:
    header = [
        "공포일: 2031-03-01",
        "공포일: 2031-02-30",
        "제1조(목적) 종이 모형을 보관한다.",
        "부칙",
    ]
    start = detect_document_start([*header, f"이 규정은 {wording} 시행한다."], "provision")
    assert (start.start_date, start.needs_review) == (expected, needs_review)

    document = [
        *header,
        "이 규정은 2031-02-01부터 시행한다.",
        f"다만, 제1조는 {wording} 시행한다.",
    ]
    article = detect_provision_dates(document, parse_provisions(document))["제1조"]
    assert (article.start_date, article.needs_review) == (expected, needs_review)
