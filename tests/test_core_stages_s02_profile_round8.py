"""열 통계·분류 회귀 테스트 — 가상의 표만 사용한다."""

from __future__ import annotations

from collections.abc import Sequence

from autoetl.contracts import ColumnClassification, ColumnRoleCategory
from autoetl.core.multi_context import MultiTableContext, NamedTableInput, profile_all_tables
from autoetl.core.stages.s02_profile import pattern_mask


def _classify(name: str, rows: Sequence[tuple[str, ...]]) -> ColumnClassification:
    table = NamedTableInput(name="가상표", headers=(name,), rows=tuple(rows))
    with MultiTableContext(extra_tables=[table]) as context:
        return profile_all_tables(context)[0].classifications[0]


def test_pattern_mask_treats_fullwidth_latin_as_letters() -> None:
    assert pattern_mask("\uff21\uff22\uff43\uff11\uff12") == "AAa99"


def test_ordinal_values_after_sample_limit_are_found() -> None:
    rows = [("상",)] * 2000 + [("중",), ("하",)] * 10
    result = _classify("등급", rows)

    assert result.category is ColumnRoleCategory.CATEGORICAL_ORDINAL
    assert result.ordinal_order == ["하", "중", "상"]
