"""Effective-date inference using invented Korean provisions."""

import pytest

from autoetl.docindex.effective_dates import detect_document_start, detect_provision_dates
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
    assert start.evidence and date_text in start.evidence


@pytest.mark.parametrize(
    ("wording", "expected"),
    [
        ("공포한 날부터", "2032-01-31"),
        ("공포 후 1개월이 경과한 날부터", "2032-02-29"),
        ("공포 후 10일이 경과한 날부터", "2032-02-10"),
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
    "wording", ["공포한 날부터", "공포 후 2개월이 경과한 날부터", "2031년 2월 30일부터"]
)
def test_document_start_flags_unresolved_wording(wording: str) -> None:
    start = detect_document_start(["부칙", f"이 규정은 {wording} 시행한다."], "provision")

    assert start.start_date is None
    assert start.needs_review is True
    assert start.evidence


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
