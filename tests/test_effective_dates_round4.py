"""시행일 판정 회귀 테스트 — 가상의 문서만 사용한다."""

from __future__ import annotations

from autoetl.docindex.effective_dates import detect_document_start


def test_general_document_ignores_a_quoted_opening_date() -> None:
    document = [
        "가상 기록 관리 안내",
        '예시: "시행일: 2031-04-02"',
        "본문은 실제 날짜를 정하지 않는다.",
    ]

    start = detect_document_start(document, "general")

    assert start.start_date is None
    assert start.needs_review is False
    assert start.evidence is None
