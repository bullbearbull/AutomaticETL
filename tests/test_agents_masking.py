"""에이전트에게 넘기는 글에서 전화번호, 주민등록번호, 이메일을 가린다(모두 지어낸 값)."""

from __future__ import annotations

import pytest

from autoetl.agents.masking import hide_personal


@pytest.mark.parametrize(
    ("text", "hidden"),
    [
        ("연락처 010-1234-5678 입니다", "연락처 010-****-5678 입니다"),
        ("010 1234 5678", "010 **** 5678"),
        ("010.1234.5678", "010.****.5678"),
        ("01012345678", "010****5678"),
        ("(02) 123-4567", "(02) ***-4567"),
        ("031)123-4567", "031)***-4567"),
        ("070-1234-5678", "070-****-5678"),
        ("+82 10-1234-5678", "+82 10-****-5678"),
        ("+82-2-1234-5678", "+82-2-****-5678"),
        ("0082 10 1234 5678", "0082 10 **** 5678"),
        ("010\u20131234\u20135678", "010-****-5678"),
        ("０１０－１２３４－５６７８", "010-****-5678"),  # noqa: RUF001
        ("010\u00a01234\u00a05678", "010 **** 5678"),
        ("+1 (415) 555-0123", "+* (***) ***-0123"),
        ("전화 010-1111-2222, 010-3333-4444", "전화 010-****-2222, 010-****-4444"),
    ],
)
def test_phone_numbers_are_hidden_in_place(text: str, hidden: str) -> None:
    assert hide_personal(text) == hidden


@pytest.mark.parametrize(
    ("text", "hidden"),
    [
        ("900101-1234567", "900101-1******"),
        ("900101 - 1234567", "900101 - 1******"),
        ("9001011234567", "9001011******"),
        ("외국인 900101-5234567", "외국인 900101-5******"),
        ("210305-3000000", "210305-3******"),
        ("991399-1234567", "991399-1******"),
    ],
)
def test_resident_numbers_keep_only_the_first_seven_digits(text: str, hidden: str) -> None:
    assert hide_personal(text) == hidden


def test_emails_are_hidden() -> None:
    hidden = hide_personal("메일은 hong.gildong@example.co.kr 로")
    assert "gildong" not in hidden
    assert hidden.startswith("메일은 ho")
    assert hidden.endswith("@example.co.kr 로")


@pytest.mark.parametrize(
    "text",
    [
        "",
        "계약 금액은 3,000,000원이다",
        "2031-01-02 ~ 2031-12-31",
        "0.0212345678",
        "사업자등록번호 123-45-67890",
        # 끝자리가 맞는 바코드와, 생일이 될 수 없는 13자리 수.
        "8801234567893",
        "1234567890123",
        "주문번호 20310102-000123",
        "1588-1234",
        "+5% 성장, +12,345원",
    ],
)
def test_other_numbers_stay(text: str) -> None:
    assert hide_personal(text) == text


def test_other_text_around_a_hidden_value_stays_as_it_was() -> None:
    text = "가나\u00a0다 \u2013 \uff21\uff22 010-1234-5678 \uff0b라\u3000마"
    hidden = hide_personal(text)
    assert hidden == text.replace("1234", "****")
    assert len(hidden) == len(text)
