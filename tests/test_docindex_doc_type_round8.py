"""범위와 낱조문이 섞인 예외, 구두점 붙은 부칙 제목, 공포 동시 시행을 확인한다."""

from autoetl.docindex.doc_type import detect_document_type
from autoetl.docindex.effective_dates import detect_document_start, detect_provision_dates
from autoetl.docindex.provisions import Provision


def _provisions(count: int) -> list[Provision]:
    return [
        Provision(
            seq=number,
            kind="조",
            label=f"제{number}조",
            title="",
            parent=None,
            category_path=(),
            text="",
            text_sha256="",
        )
        for number in range(1, count + 1)
    ]


def test_range_and_extra_article_exception_applies_to_each_target() -> None:
    lines = [
        "제1조(목적) 가나다를 정한다.",
        "부칙",
        "이 법은 2026년 1월 1일부터 시행한다. "
        "다만, 제2조부터 제3조까지 및 제5조는 2026년 3월 2일부터 시행한다.",
    ]

    dates = detect_provision_dates(lines, _provisions(5))

    assert dates["제1조"].start_date == "2026-01-01"
    assert dates["제2조"].start_date == "2026-03-02"
    assert dates["제3조"].start_date == "2026-03-02"
    assert dates["제4조"].start_date == "2026-01-01"
    assert dates["제5조"].start_date == "2026-03-02"


def test_supplement_heading_with_colon_starts_supplement() -> None:
    lines = [
        "제1조(목적) 가나다를 정한다.",
        "제2조(범위) 가나다에 적용한다.",
        "제3조(정의) 가나다의 뜻은 다음과 같다.",
        "부칙:",
        "이 법은 2026년 1월 1일부터 시행한다. 다만, 제2조는 2026년 3월 2일부터 시행한다.",
    ]

    assert detect_document_type(lines).has_supplement is True
    dates = detect_provision_dates(lines, _provisions(3))
    assert dates["제2조"].start_date == "2026-03-02"


def test_promulgation_simultaneous_start_uses_promulgation_date() -> None:
    lines = [
        "부칙",
        "이 법은 공포와 동시에 시행한다.",
        "공포일: 2026년 3월 2일",
    ]

    result = detect_document_start(lines, "provision")

    assert result.start_date == "2026-03-02"
    assert result.needs_review is False
