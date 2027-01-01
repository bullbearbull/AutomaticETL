"""문서의 종류와 날짜를 정하는 규칙(모두 지어낸 글)."""

from __future__ import annotations

import pytest

from autoetl.folder.doc_rules import (
    DOCUMENT_TYPES,
    date_by_rule,
    find_dates,
    type_by_rule,
    type_key,
    type_label,
)


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("견 적 서\n가나상사 귀중", "quote"),
        ("[ 물품 공급 계약서 ]\n제1조", "contract"),
        ("(주)가나다\n\n영수증\n합계 1,000원", "invoice"),
        ("Meeting Minutes\n1. plan", "minutes"),
        ("분기 실적 보고서", "report"),
        ("보낸 사람: 가\n받는 사람: 나\n제목: 일정", "letter"),
        ("From: a\nTo: b\nhello", "letter"),
        # 본문에서 다른 문서를 말하거나, 종류가 둘이면 정하지 않는다.
        ("안녕하세요\n지난번 견적서를 보냅니다.", None),
        ("가나다\n견적서\n계약서", None),
        ("보낸 사람: 가\n본문", None),
        (f"{'긴 줄 ' * 20}보고서", None),
        ("", None),
    ],
)
def test_a_kind_is_set_only_when_it_is_plain(text: str, kind: str | None) -> None:
    assert type_by_rule(text) == kind


def test_a_kind_is_found_by_name_or_key() -> None:
    for key, kind in DOCUMENT_TYPES.items():
        assert type_key(key) == type_key(kind.label) == key
        assert type_label(key) == kind.label
    assert type_key("편지 메일") == "letter"
    assert type_key("그 밖의 문서") == type_key("other") == "other"
    assert type_key("소설") is None


def test_dates_are_taken_only_as_written() -> None:
    text = (
        "작성일: 2031년 3월 5일\n계약 기간 2031.04.01 ~ 2031-12-31 | 납기 2031/5/7\n"
        "생년월일: 1990-01-02\n문서 번호 1234-2031-03-05-7\n없는 날 2031-02-30\n"
    )
    dates = find_dates(text)
    assert [found.value for found in dates] == [
        "2031-03-05",
        "2031-04-01",
        "2031-12-31",
        "2031-05-07",
    ]
    assert dates[0].line == "작성일: 2031년 3월 5일"
    assert date_by_rule(dates) == "2031-03-05"


def test_the_labelled_line_of_a_date_is_kept() -> None:
    (found,) = find_dates("2031-03-05에 만남\n발행일 2031-03-05")
    assert (found.line, found.labelled) == ("발행일 2031-03-05", True)


def test_two_labelled_dates_are_not_settled_by_rule() -> None:
    assert date_by_rule(find_dates("작성일 2031-03-05\n시행일 2031-04-01")) is None
    assert date_by_rule(find_dates("모임 2031-03-05")) is None
