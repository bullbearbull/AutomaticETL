"""칼럼 정밀 유형 분류의 경계 회귀 테스트."""

from __future__ import annotations

from autoetl.contracts import ColumnRoleCategory
from autoetl.core.column_classifier import detect_ordinal_order
from autoetl.core.multi_context import MultiTableContext, NamedTableInput, profile_all_tables


def test_ordinal_scale_with_more_than_fifteen_steps_is_recognized() -> None:
    """16단계 서열도 값 수 상한 때문에 규칙 문자열로 빠지지 않아야 한다."""
    values = [f"{step}단계" for step in range(16, 0, -1)]
    expected = [f"{step}단계" for step in range(1, 17)]

    assert detect_ordinal_order(values) == expected

    table = NamedTableInput(
        name="procedure_levels",
        headers=("level",),
        rows=tuple((value,) for value in values),
    )
    with MultiTableContext(extra_tables=[table]) as context:
        (classification,) = profile_all_tables(context)[0].classifications

    assert classification.category is ColumnRoleCategory.CATEGORICAL_ORDINAL
    assert classification.ordinal_order == expected
