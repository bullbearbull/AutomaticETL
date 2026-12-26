"""다중 테이블 관계 분석 2차 회귀 시험."""

from __future__ import annotations

from autoetl.core.multi_context import MultiTableContext, NamedTableInput, profile_all_tables
from autoetl.core.relations_multi import analyze_multi_table_relations


def test_zero_padded_text_key_matches_integer_parent_key() -> None:
    """앞자리 0이 붙은 문자 코드도 정수 부모 키와 같은 열쇠로 이어져야 한다."""
    items = NamedTableInput(
        name="items",
        headers=("item_id", "item_name"),
        rows=tuple((str(i), f"상품{i}") for i in range(1, 21)),
    )
    order_lines = NamedTableInput(
        name="order_lines",
        headers=("line_id", "item_code"),
        rows=(
            *((f"{i}a", f"{i:03d}") for i in range(1, 21)),
            *((f"{i}b", f"{i:03d}") for i in range(1, 21)),
            ("999", "999"),
        ),
    )

    with MultiTableContext(extra_tables=[items, order_lines]) as mctx:
        analysis = analyze_multi_table_relations(mctx, profile_all_tables(mctx))

    matches = [
        fk
        for fk in analysis.foreign_keys
        if fk.child_table == "order_lines"
        and fk.child_columns == ["item_code"]
        and fk.parent_table == "items"
        and fk.parent_columns == ["item_id"]
    ]
    assert len(matches) == 1
    assert matches[0].matched_rows == 40
    assert matches[0].orphan_rows == 1
    assert abs(matches[0].inclusion_rate - 40 / 41) < 1e-6


def test_very_small_unrelated_tables_do_not_form_fk() -> None:
    """이름 근거 없는 아주 작은 두 표는 값만 겹쳐도 외래 키가 되면 안 된다."""
    regions = NamedTableInput(
        name="regions",
        headers=("region_code", "region_label"),
        rows=(("AA", "가"), ("BB", "나"), ("CC", "다"), ("DD", "라"), ("EE", "마")),
    )
    zones = NamedTableInput(
        name="zones",
        headers=("zone_code", "zone_label"),
        rows=(("AA", "1"), ("BB", "2"), ("CC", "3"), ("DD", "4"), ("EE", "5")),
    )

    with MultiTableContext(extra_tables=[regions, zones]) as mctx:
        analysis = analyze_multi_table_relations(mctx, profile_all_tables(mctx))

    assert analysis.foreign_keys == []


def test_shared_key_column_prefers_matching_table_name_as_parent() -> None:
    """같은 키 칼럼을 두 표가 가질 때 키 이름과 맞는 표가 부모가 되어야 한다."""
    ids = [f"C{i:03d}" for i in range(1, 21)]
    customers = NamedTableInput(
        name="customers",
        headers=("customer_id", "customer_name"),
        rows=tuple((ids[i], f"고객{i}") for i in range(20)),
    )
    orders = NamedTableInput(
        name="orders",
        headers=("order_id", "customer_id"),
        rows=tuple((f"O{i:03d}", ids[i]) for i in range(20)),
    )

    with MultiTableContext(extra_tables=[customers, orders]) as mctx:
        analysis = analyze_multi_table_relations(mctx, profile_all_tables(mctx))

    pairs = {
        (fk.child_table, tuple(fk.child_columns), fk.parent_table, tuple(fk.parent_columns))
        for fk in analysis.foreign_keys
    }
    assert ("orders", ("customer_id",), "customers", ("customer_id",)) in pairs
    assert ("customers", ("customer_id",), "orders", ("customer_id",)) not in pairs


def test_column_holding_padded_and_plain_forms_is_not_a_parent_key() -> None:
    """ "001"과 "1"이 함께 있는 칼럼은 부모 키로 삼지 않는다."""
    items = NamedTableInput(
        name="items",
        headers=("item_id", "item_name"),
        rows=tuple((str(i), f"상품{i}") for i in range(1, 21)),
    )
    lines = NamedTableInput(
        name="order_lines",
        headers=("line_id", "item_code"),
        rows=(
            *((f"{i}a", f"{i:03d}") for i in range(1, 21)),
            *((f"{i}b", str(i)) for i in range(1, 21)),
        ),
    )

    with MultiTableContext(extra_tables=[items, lines]) as mctx:
        analysis = analyze_multi_table_relations(mctx, profile_all_tables(mctx))

    assert all(fk.parent_table != "order_lines" for fk in analysis.foreign_keys)
