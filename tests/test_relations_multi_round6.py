"""다중 테이블 관계 분석의 고아 행 회귀 시험."""

from __future__ import annotations

from autoetl.contracts import MultiTableRelationAnalysis
from autoetl.core.multi_context import MultiTableContext, NamedTableInput, profile_all_tables
from autoetl.core.relations_multi import analyze_multi_table_relations


def _analyze(tables: list[NamedTableInput]) -> MultiTableRelationAnalysis:
    with MultiTableContext(extra_tables=tables) as mctx:
        return analyze_multi_table_relations(mctx, profile_all_tables(mctx))


def test_fk_with_many_distinct_orphan_values_is_not_pruned() -> None:
    """고아 값이 제각각이어도 행 기준 포함률이 95%면 외래 키를 찾아야 한다."""
    customers = NamedTableInput(
        name="customers",
        headers=("customer_id", "customer_name"),
        rows=tuple((str(101 + i), f"고객{i}") for i in range(10)),
    )
    order_rows = [(str(101 + (i % 10)),) for i in range(950)]
    order_rows += [(str(1000 + i),) for i in range(50)]
    orders = NamedTableInput(name="orders", headers=("customer_id",), rows=tuple(order_rows))

    analysis = _analyze([customers, orders])

    fks = [
        fk
        for fk in analysis.foreign_keys
        if fk.child_table == "orders" and fk.parent_table == "customers"
    ]
    assert len(fks) == 1
    assert fks[0].inclusion_rate == 0.95
    assert fks[0].orphan_rows == 50
