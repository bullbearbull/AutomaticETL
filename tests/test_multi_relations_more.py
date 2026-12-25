"""다중 테이블 관계 분석 추가 회귀 시험."""

from __future__ import annotations

from autoetl.core.multi_context import MultiTableContext, NamedTableInput, profile_all_tables
from autoetl.core.relations_multi import analyze_multi_table_relations


def test_running_index_does_not_link_to_shuffled_small_index_values() -> None:
    """행번호와 값만 같은 작은 정수 열은 이름 근거 없이 외래 키가 되면 안 된다."""
    events = NamedTableInput(
        name="events",
        headers=("row_idx", "event"),
        rows=tuple((str(i), "x") for i in range(1, 6)),
    )
    metrics = NamedTableInput(
        name="metrics",
        headers=("small", "label"),
        rows=tuple((value, f"m{value}") for value in ("3", "1", "5", "2", "4")),
    )

    with MultiTableContext(extra_tables=[events, metrics]) as mctx:
        analysis = analyze_multi_table_relations(mctx, profile_all_tables(mctx))

    assert not any(
        fk.child_table == "events"
        and fk.child_columns == ["row_idx"]
        and fk.parent_table == "metrics"
        and fk.parent_columns == ["small"]
        for fk in analysis.foreign_keys
    )
