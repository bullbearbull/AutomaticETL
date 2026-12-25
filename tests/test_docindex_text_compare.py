"""글 단위 비교와 뜻 있는 바뀜, 안전한 Markdown 표시를 검증한다."""

from __future__ import annotations

import random
import unicodedata
from time import perf_counter

import pytest

from autoetl.docindex.text_compare import (
    TextPart,
    compare_text,
    important_changes,
    render_side_by_side,
)

_Shape = tuple[tuple[str, str], ...]

_MANUAL_PAIRS: list[tuple[str, str, _Shape]] = [
    ("계약은 유효하다.", "계약은 유효하다.", (("same", "계약은 유효하다."),)),
    ("", "새 조항", (("added", "새 조항"),)),
    ("옛 조항", "", (("deleted", "옛 조항"),)),
    ("숙박비", "교통비", (("deleted", "숙박비"), ("added", "교통비"))),
    ("규정은", "규정을", (("same", "규정"), ("deleted", "은"), ("added", "을"))),
    ("계약에서", "계약으로", (("same", "계약"), ("deleted", "에서"), ("added", "으로"))),
    ("70,000원", "90,000원", (("deleted", "70,000원"), ("added", "90,000원"))),
    (
        "2026년 1월 1일",
        "2026년 1월 2일",
        (("deleted", "2026년 1월 1일"), ("added", "2026년 1월 2일")),
    ),
    (
        "제12조제3항",
        "제12조제4항",
        (("deleted", "제12조제3항"), ("added", "제12조제4항")),
    ),
    ("5%", "7%", (("deleted", "5%"), ("added", "7%"))),
    (
        "70,000원 이상",
        "90,000원 초과",
        (("deleted", "70,000원 이상"), ("added", "90,000원 초과")),
    ),
    (
        "납부하여야 한다",
        "납부할 수 있다",
        (("same", "납부"), ("deleted", "하여야 한다"), ("added", "할 수 있다")),
    ),
    (
        "자료를 제출하지 아니한다",
        "자료를 제출한다",
        (("same", "자료를 "), ("deleted", "제출하지 아니한다"), ("added", "제출한다")),
    ),
    (
        "비용은 없다",
        "비용은 있다",
        (("same", "비용은 "), ("deleted", "없다"), ("added", "있다")),
    ),
    (
        "다음은 제외한다",
        "다음은 포함한다",
        (("same", "다음은 "), ("deleted", "제외한다"), ("added", "포함한다")),
    ),
    (
        "가나다라마바사",
        "아자차카타파하",
        (("deleted", "가나다라마바사"), ("added", "아자차카타파하")),
    ),
    (
        "계약은 유효하다.",
        "계약은 유효하다. 해지할 수 있다",
        (("same", "계약은 유효하다."), ("added", " 해지할 수 있다")),
    ),
    (
        "계약은 유효하다. 해지할 수 있다",
        "계약은 유효하다.",
        (("same", "계약은 유효하다."), ("deleted", " 해지할 수 있다")),
    ),
    (
        "A B C",
        "A X C",
        (("same", "A "), ("deleted", "B"), ("added", "X"), ("same", " C")),
    ),
    (
        "가 나 다",
        "나 다 라",
        (("deleted", "가 나 다"), ("added", "나 다 라")),
    ),
    (
        "가\n나 다",
        "나\n다 라",
        (
            ("deleted", "가"),
            ("added", "나"),
            ("same", "\n"),
            ("deleted", "나 다"),
            ("added", "다 라"),
        ),
    ),
    (
        "가. 나 다",
        "나. 다 라",
        (
            ("deleted", "가"),
            ("added", "나"),
            ("same", ". "),
            ("deleted", "나 다"),
            ("added", "다 라"),
        ),
    ),
    (
        "숙박비는 계약서에 명시된 방법으로 정산한다",
        "교통비는 계약서에 명시된 방법으로 반환한다",
        (
            ("deleted", "숙박비"),
            ("added", "교통비"),
            ("same", "는 계약서에 명시된 방법으로 "),
            ("deleted", "정산한다"),
            ("added", "반환한다"),
        ),
    ),
    ("가나 다", "가나다", (("deleted", "가나 다"), ("added", "가나다"))),
    (
        "가, 나",
        "가; 나",
        (("same", "가"), ("deleted", ","), ("added", ";"), ("same", " 나")),
    ),
    (
        "hello world",
        "hello there",
        (("same", "hello "), ("deleted", "world"), ("added", "there")),
    ),
    ("3개", "4개", (("deleted", "3개"), ("added", "4개"))),
    ("3개", "3건", (("deleted", "3개"), ("added", "3건"))),
    ("2026-01-01", "2026-01-02", (("deleted", "2026-01-01"), ("added", "2026-01-02"))),
    (
        "제 12 조 제 3 항",
        "제 12 조 제 4 항",
        (("deleted", "제 12 조 제 3 항"), ("added", "제 12 조 제 4 항")),
    ),
    ("5퍼센트", "7퍼센트", (("deleted", "5퍼센트"), ("added", "7퍼센트"))),
    ("5 이상", "5 미만", (("deleted", "5 이상"), ("added", "5 미만"))),
    ("\uff21\uff22\uff23", "ABC", (("deleted", "\uff21\uff22\uff23"), ("added", "ABC"))),
    ("숙박비와", "숙박비과", (("same", "숙박비"), ("deleted", "와"), ("added", "과"))),
    ("규정이", "규정가", (("same", "규정"), ("deleted", "이"), ("added", "가"))),
    (
        "계약은 2026년 1월 1일부터 2027년 1월 1일까지 유효하다",
        "계약은 2026년 1월 2일부터 2027년 1월 1일까지 유효하다",
        (
            ("same", "계약은 "),
            ("deleted", "2026년 1월 1일"),
            ("added", "2026년 1월 2일"),
            ("same", "부터 2027년 1월 1일까지 유효하다"),
        ),
    ),
]


def _shape(parts: tuple[TextPart, ...]) -> _Shape:
    return tuple((part.kind, part.text) for part in parts)


def _reconstruct(old: str, new: str, parts: tuple[TextPart, ...]) -> None:
    assert "".join(part.text for part in parts if part.kind in ("same", "deleted")) == old
    assert "".join(part.text for part in parts if part.kind in ("same", "added")) == new


@pytest.mark.parametrize(("old", "new", "expected"), _MANUAL_PAIRS)
def test_manual_pairs(old: str, new: str, expected: _Shape) -> None:
    parts = compare_text(old, new)
    assert _shape(parts) == expected
    _reconstruct(old, new, parts)


def test_offsets_point_at_the_original_text() -> None:
    old = "규정은 70,000원이다."
    new = "규정을 90,000원이다."
    for part in compare_text(old, new):
        if part.kind in ("same", "deleted"):
            assert old[part.old_start : part.old_start + len(part.text)] == part.text
        if part.kind in ("same", "added"):
            assert new[part.new_start : part.new_start + len(part.text)] == part.text


def test_random_texts_round_trip() -> None:
    rng = random.Random(0)
    alphabet = "가나다라마바사은는을를의에서0123456789,%. 원%\n\tABCabc!?;"
    for _ in range(300):
        old = "".join(rng.choice(alphabet) for _ in range(rng.randrange(70)))
        new = "".join(rng.choice(alphabet) for _ in range(rng.randrange(70)))
        _reconstruct(old, new, compare_text(old, new))


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("가나 다", "가나\n다"),
        ("가나 다", "가나다"),
        ("hello world", "helloworld"),
        ("\uff21\uff22\uff23 \uff11\uff12", "ABC 12"),
        ("제\uff11\uff12조제\uff13항", "제12조제3항"),
        ("비용은 70,000원이다.", "비용은\n90,000원이다."),
    ],
)
def test_ignore_layout_keeps_old_exactly(old: str, new: str) -> None:
    parts = compare_text(old, new, ignore_layout=True)
    assert "".join(part.text for part in parts if part.kind in ("same", "deleted")) == old
    normalized_old = "".join(unicodedata.normalize("NFKC", old).split())
    normalized_new = "".join(unicodedata.normalize("NFKC", new).split())
    rebuilt_new = "".join(part.text for part in parts if part.kind in ("same", "added"))
    assert "".join(unicodedata.normalize("NFKC", rebuilt_new).split()) == normalized_new
    assert normalized_old != normalized_new or parts[0].kind == "same"


def test_ignore_layout_docstring_explains_new_text() -> None:
    doc = compare_text.__doc__ or ""
    assert "new는" in doc
    assert "old는 정확히 복원" in doc


def test_important_changes_include_all_meaning_categories() -> None:
    old = "사업자는 70,000원 이상 납부하여야 한다. 비용은 없다."
    new = "사업자는 90,000원 미만 납부할 수 있다. 비용은 있다."
    changes = important_changes(compare_text(old, new))
    assert {change.kind for change in changes} >= {"amount", "bound", "modality", "negation"}
    assert all(change.old_text and change.new_text and change.context for change in changes)
    assert "안전하다는 뜻은 아니다" in (important_changes.__doc__ or "")


def test_important_changes_cover_dates_numbers_and_units() -> None:
    assert important_changes(compare_text("2026-01-01", "2026-01-02"))[0].kind == "date"
    assert important_changes(compare_text("5%", "7%"))[0].kind == "amount"
    assert important_changes(compare_text("3개", "4개"))[0].kind == "amount"
    assert important_changes(compare_text("제12조", "제13조"))[0].kind == "number"


def test_unimportant_change_is_not_called_harmless() -> None:
    changes = important_changes(compare_text("계약은 유효하다.", "계약은 강력하다."))
    assert changes == ()
    assert "안전하다는 뜻은 아니다" in (important_changes.__doc__ or "")


def test_render_side_by_side_marks_and_escapes_text() -> None:
    old = "비용은 70,000원이다. [링크](https://example.invalid) <b>태그</b>"
    new = "비용은 90,000원이다. ![사진](x.png) **별표**"
    left, right = render_side_by_side(old, new)
    assert "~~70,000원~~" in left
    assert "**90,000원**" in right
    assert "<b>" not in left
    assert "&lt;b&gt;" in left
    assert "![사진]" not in right
    assert "\\!\\[사진\\]" in right
    assert "[링크](https:" not in left


def test_render_keeps_spaces_outside_marks() -> None:
    left, right = render_side_by_side("옛 값", "새 값")
    assert left == "~~옛~~ 값"
    assert right == "**새** 값"


def test_large_inputs_finish_under_ten_seconds() -> None:
    pairs = [
        ("가" * 100_000, "나" * 100_000),
        ("같은말 " * 12_500, "같은말 " * 12_499 + "다른말 "),
    ]
    started = perf_counter()
    for old, new in pairs:
        parts = compare_text(old, new)
        _reconstruct(old, new, parts)
    assert perf_counter() - started < 10


@pytest.mark.parametrize(
    ("old", "new", "kind"),
    [
        ("자료를 제공한다.", "자료를 제공하지 않는다.", "negation"),
        ("자료를 제공할 것이다.", "자료를 제공해야 한다.", "modality"),
    ],
)
def test_important_changes_reads_plain_korean_endings(old: str, new: str, kind: str) -> None:
    assert kind in {change.kind for change in important_changes(compare_text(old, new))}


def test_units_inside_words_are_not_reported() -> None:
    for old, new in [("hello world", "hello there"), ("계약은 유효하다.", "계약은 명확하다.")]:
        assert not important_changes(compare_text(old, new))


def test_context_of_a_late_change_holds_the_change() -> None:
    lead = "가나다라마바사 " * 20
    changes = important_changes(
        compare_text(f"{lead}납부 기한은 30일이다.", f"{lead}납부 기한은 60일이다.")
    )

    assert changes
    assert all("30일" in change.context for change in changes)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("삼천만원을 낸다", "오천만원을 낸다"),
        ("이백만원", "삼백만원"),
        ("일억원 이내", "이억원 이내"),
    ],
)
def test_amounts_in_korean_number_words_are_reported(old: str, new: str) -> None:
    assert "unit" in {change.kind for change in important_changes(compare_text(old, new))}


def test_words_starting_like_numbers_are_not_units() -> None:
    assert important_changes(compare_text("그 사건을 본다", "그 안건을 본다")) == ()
