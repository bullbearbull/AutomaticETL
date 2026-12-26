"""More effective-date inference using invented Korean provisions."""

import pytest

from autoetl.docindex.effective_dates import detect_document_start, detect_provision_dates
from autoetl.docindex.provisions import parse_provisions


@pytest.mark.parametrize(
    ("document", "expected"),
    [
        (
            ["부칙", "이 규정은 \uff12\uff10\uff12\uff15년 \uff11월 \uff11일부터 시행한다."],
            "2025-01-01",
        ),
        (
            [
                "부칙",
                "이 규정은 \uff12\uff10\uff12\uff15\uff0e\uff11\uff0e\uff11\uff0e부터 시행한다.",
            ],
            "2025-01-01",
        ),
        (
            [
                "공포일: \uff12\uff10\uff13\uff12\uff0e\uff11\uff0e\uff13\uff11\uff0e",
                "부칙",
                "이 규칙은 공포 후 \uff11개월이 경과한 날부터 시행한다.",
            ],
            "2032-03-01",
        ),
    ],
)
def test_fullwidth_digits_are_read_in_commencement_dates(
    document: list[str], expected: str
) -> None:
    start = detect_document_start(document, "provision")

    assert start.start_date == expected
    assert start.needs_review is False


def test_fullwidth_digits_are_read_in_relative_expiry() -> None:
    document = [
        "제1조(목적) 기록을 관리한다.",
        "부칙",
        "이 규정은 2031-03-01부터 시행한다.",
        "이 규정은 시행일부터 \uff12년간 효력을 가진다.",
    ]

    dates = detect_provision_dates(document, parse_provisions(document))

    assert dates["제1조"].end_date == "2033-02-28"
    assert dates["제1조"].end_years == 2
    assert dates["제1조"].needs_review is False


def test_supplementary_exceptions_accept_or_and_naeji_targets() -> None:
    document = [
        "제1조(목적) 기록을 관리한다.",
        "제2조(등록) 기록을 등록한다.",
        "제3조(보관) 기록을 보관한다.",
        "제4조(폐기) 기록을 폐기한다.",
        "제5조(검토) 기록을 검토한다.",
        "부칙",
        "이 규정은 2031-03-01부터 시행한다.",
        "다만, 제2조 또는 제3조는 2031-04-01부터 시행한다.",
        "다만, 제4조 내지 제5조는 2031-05-01부터 시행한다.",
        "다만, 제2조 또는 제3조는 2031-12-31까지 효력을 가진다.",
    ]

    dates = detect_provision_dates(document, parse_provisions(document))

    assert {label: item.start_date for label, item in dates.items()} == {
        "제1조": "2031-03-01",
        "제2조": "2031-04-01",
        "제3조": "2031-04-01",
        "제4조": "2031-05-01",
        "제5조": "2031-05-01",
    }
    assert dates["제2조"].end_date == "2031-12-31"
    assert dates["제3조"].end_date == "2031-12-31"
    assert all(item.needs_review is False for item in dates.values())


def test_opening_start_keeps_review_when_priority_label_has_invalid_date() -> None:
    document = ["가상 기록 관리 안내", "시행일: 2031-02-30", "적용일: 2031-03-01"]

    start = detect_document_start(document, "general")

    assert start.start_date == "2031-03-01"
    assert start.needs_review is True
    assert start.evidence == "적용일: 2031-03-01"
