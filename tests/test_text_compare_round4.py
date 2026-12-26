"""글 비교 회귀 테스트 — 가상의 문장만 사용한다."""

from __future__ import annotations

import pytest

from autoetl.docindex.text_compare import compare_text, important_changes


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("가 1 나", "다 1 라"),
        ("가 70,000원 나", "다 70,000원 라"),
        ("가 2026-01-01 나", "다 2026-01-01 라"),
        ("가 이상 나", "다 이상 라"),
        ("가 없다 나", "다 없다 라"),
    ],
)
def test_unchanged_important_text_between_changes_is_not_reported(old: str, new: str) -> None:
    assert important_changes(compare_text(old, new)) == ()
