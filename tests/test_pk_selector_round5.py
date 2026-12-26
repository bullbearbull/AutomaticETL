"""PK 선정기 5차 회귀 — 이름 경계·구분자 정규화·단수형 처리를 확인한다."""

from __future__ import annotations

import pytest

from autoetl.core.multi_context import MultiTableContext, NamedTableInput, profile_all_tables
from autoetl.core.relations_multi import analyze_multi_table_relations


def test_korean_key_suffix_after_hangul_breaks_tie() -> None:
    customers = NamedTableInput(
        name="고객",
        headers=("이메일", "고객번호"),
        rows=(
            ("gaon@example.invalid", "C001"),
            ("narae@example.invalid", "C002"),
            ("dasom@example.invalid", "C003"),
        ),
    )
    with MultiTableContext(extra_tables=[customers]) as mctx:
        analysis = analyze_multi_table_relations(mctx, profile_all_tables(mctx))

    assert analysis.primary_keys["고객"].columns == ["고객번호"]


def test_spaced_table_key_header_matches_singular_table_name() -> None:
    customers = NamedTableInput(
        name="customers",
        headers=("external_id", "Customer ID"),
        rows=(
            ("K001", "C001"),
            ("K002", "C002"),
            ("K003", "C003"),
        ),
    )
    with MultiTableContext(extra_tables=[customers]) as mctx:
        analysis = analyze_multi_table_relations(mctx, profile_all_tables(mctx))

    assert analysis.primary_keys["customers"].columns == ["Customer ID"]


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("series", "series_id"),
        ("species", "species_id"),
        ("analysis", "analysis_id"),
        ("news", "news_id"),
        ("buses", "bus_id"),
        ("lenses", "lens_id"),
        ("bonus", "bonus_id"),
        ("order_analysis", "order_analysis_id"),
    ],
)
def test_surrogate_key_name_keeps_irregular_singular_nouns(name: str, expected: str) -> None:
    table = NamedTableInput(name=name, headers=("color",), rows=(("red",), ("red",)))
    with MultiTableContext(extra_tables=[table]) as mctx:
        analysis = analyze_multi_table_relations(mctx, profile_all_tables(mctx))

    recommendation = analysis.primary_keys[name]
    assert recommendation.recommend_surrogate
    assert recommendation.surrogate_column_name == expected


def test_plurals_of_words_ending_in_i_are_still_singularized() -> None:
    from autoetl.core.pk_selector import singularize

    assert [singularize(word) for word in ("apis", "uris", "taxis", "analysis")] == [
        "api",
        "uri",
        "taxi",
        "analysis",
    ]
