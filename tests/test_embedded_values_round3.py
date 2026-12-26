"""글 속 다른 열 값 찾기의 한글 붙여쓰기 회귀 시험."""

from __future__ import annotations

from collections.abc import Sequence

import pytest

from autoetl.core.embedded_values import find_embedded_values
from autoetl.core.multi_context import MultiTableContext, NamedTableInput, profile_all_tables
from autoetl.core.relations_multi import analyze_multi_table_relations
from autoetl.core.stages.s07_sensitivity import detect_table_sensitivity

# 지어낸 이름
_LATIN_NAMES = ("Ann", "Lee", "Kim", "Roy", "Eva", "Tom")


def _entries(values: Sequence[str], texts: Sequence[str], header: str) -> NamedTableInput:
    return NamedTableInput(
        "entries",
        ("entry_no", header, "file_name"),
        tuple(
            (f"E-{index + 1:03d}", value, text)
            for index, (value, text) in enumerate(zip(values, texts, strict=True))
        ),
    )


def _found(table: NamedTableInput) -> dict[tuple[str, str], set[tuple[str, str]]]:
    with MultiTableContext(extra_tables=[table]) as mctx:
        (bundle,) = profile_all_tables(mctx)
        relations = analyze_multi_table_relations(mctx, [bundle])
        sensitivity = {bundle.source.table_name: detect_table_sensitivity(bundle, None)}
        found = find_embedded_values(mctx, [bundle], relations, sensitivity)
    return {text: set(sources) for text, sources in found.items()}


@pytest.mark.parametrize(
    "pattern",
    ["{name}신청서.pdf", "제출_{name}확인서.pdf", "{name}님사진.jpg"],
    ids=["right", "between", "left"],
)
def test_latin_names_next_to_korean_without_a_space_are_found(pattern: str) -> None:
    """짧은 영문 이름이 띄어쓰기 없이 한글에 붙어 있어도 찾아야 한다."""
    names = _LATIN_NAMES * 2
    texts = [pattern.format(name=name) for name in names]

    assert _found(_entries(names, texts, "full_name")) == {
        ("entries", "file_name"): {("entries", "full_name")},
    }
