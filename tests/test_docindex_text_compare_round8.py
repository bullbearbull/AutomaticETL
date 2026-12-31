"""글 비교 회귀 테스트 — 가상의 문장만 사용한다."""

from __future__ import annotations

import unicodedata

from autoetl.docindex.text_compare import compare_text


def test_decomposed_hangul_matches_composed_text() -> None:
    old = "계약은 유효하고 비용은 70,000원이다."
    new = unicodedata.normalize("NFD", "계약은 유효하고 비용은 90,000원이다.")
    parts = compare_text(old, new)
    assert [(part.kind, unicodedata.normalize("NFC", part.text)) for part in parts] == [
        ("same", "계약은 유효하고 비용은 "),
        ("deleted", "70,000원"),
        ("added", "90,000원"),
        ("same", "이다."),
    ]
    assert "".join(part.text for part in parts if part.kind in ("same", "deleted")) == old


def test_marks_that_do_not_compose_are_not_repeated() -> None:
    old = "확인 ✔️ 번호 1️⃣ 항목"
    new = "확인 ✔️ 번호 2️⃣ 항목"
    parts = compare_text(old, new)
    assert "".join(part.text for part in parts if part.kind in ("same", "deleted")) == old
    assert "".join(part.text for part in parts if part.kind in ("same", "added")) == new
