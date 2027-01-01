"""PK 선정기 8차 회귀 — 공백 결측 표기·유일성 모순·연결 테이블 복합 키를 확인한다."""

from __future__ import annotations

import pytest

from autoetl.contracts import CandidateKey, TableProfileBundle
from autoetl.core.multi_context import MultiTableContext, NamedTableInput, profile_all_tables
from autoetl.core.pk_selector import select_primary_key
from autoetl.core.relations_multi import analyze_multi_table_relations
from autoetl.core.stages.s02_profile import APPROX_NOTE


def _bundle(table: NamedTableInput) -> TableProfileBundle:
    with MultiTableContext(extra_tables=[table]) as mctx:
        return profile_all_tables(mctx)[0]


def test_spaced_missing_marker_column_is_not_selected() -> None:
    """공백이 붙은 `-`도 결측 표기라 그 칼럼은 PK가 될 수 없다."""
    items = NamedTableInput(
        name="items",
        headers=("item_code", "item_name"),
        rows=(
            ("A-1", "사과"),
            ("A-2", "배"),
            (" - ", "포도"),
            ("A-4", "감"),
            ("A-5", "귤"),
            ("A-6", "밤"),
        ),
    )
    candidate = CandidateKey(columns=["item_code"], unique=True, violation_count=0)

    result = select_primary_key(_bundle(items), [candidate], [])

    assert result.columns == []
    assert result.recommend_surrogate is True


def test_candidate_contradicted_by_profile_unique_count_is_not_selected() -> None:
    """프로파일에 중복이 있는데 유일하다고 주장하는 후보는 PK로 뽑지 않는다."""
    items = NamedTableInput(
        name="items",
        headers=("external_code", "item_name"),
        rows=tuple((f"EXT-{i // 2}", f"상품{i}") for i in range(12)),
    )
    candidate = CandidateKey(columns=["external_code"], unique=True, violation_count=0)

    result = select_primary_key(_bundle(items), [candidate], [])

    assert result.columns == []
    assert result.recommend_surrogate is True


def test_small_mapping_table_composite_fk_beats_accidental_quantity() -> None:
    """작은 연결 테이블에서 우연히 유일한 수량이 복합 FK 키를 이기지 않는다."""
    orders = NamedTableInput(
        name="orders",
        headers=("order_id", "ordered_on"),
        rows=(("O1", "2026-01-01"), ("O2", "2026-01-02"), ("O3", "2026-01-03")),
    )
    products = NamedTableInput(
        name="products",
        headers=("product_id", "price"),
        rows=(("P1", "1000"), ("P2", "2000"), ("P3", "3000")),
    )
    order_products = NamedTableInput(
        name="order_products",
        headers=("order_id", "product_id", "qty"),
        rows=(("O1", "P1", "1"), ("O1", "P2", "2"), ("O2", "P1", "3")),
    )
    with MultiTableContext(extra_tables=[orders, products, order_products]) as mctx:
        analysis = analyze_multi_table_relations(mctx, profile_all_tables(mctx))

    pk = analysis.primary_keys["order_products"]
    assert pk.recommend_surrogate is False
    assert set(pk.columns) == {"order_id", "product_id"}


def test_approximate_distinct_count_does_not_reject_a_key() -> None:
    """메모리가 모자라 어림한 고유값 수가 작게 나와도 키를 버리지 않는다."""
    items = NamedTableInput(
        name="items",
        headers=("item_code", "item_name"),
        rows=(("A-1", "사과"), ("A-2", "배"), ("A-3", "감")),
    )
    bundle = _bundle(items)
    approximated = bundle.model_copy(
        update={
            "profiles": [
                p.model_copy(update={"unique_count": 2, "notes": [APPROX_NOTE]})
                if p.column == "item_code"
                else p
                for p in bundle.profiles
            ]
        }
    )
    candidate = CandidateKey(columns=["item_code"], unique=True, violation_count=0)

    result = select_primary_key(approximated, [candidate], [])

    assert result.columns == ["item_code"]


@pytest.mark.parametrize(
    ("value", "usable"),
    [(" B/C ", True), (" X/Y ", True), (" N/a ", False), (" n/A ", False), ("N/A ", False)],
)
def test_only_padded_missing_markers_disqualify_a_column(value: str, usable: bool) -> None:
    """형태가 비슷한 코드는 남기고, 빈칸이 붙은 결측 표기만 거른다."""
    codes = ("A-1", "A-2", value, "A-4", "A-5", "A-6")
    items = NamedTableInput(
        name="items",
        headers=("item_code", "item_name"),
        rows=tuple((code, f"상품{i}") for i, code in enumerate(codes)),
    )
    candidate = CandidateKey(columns=["item_code"], unique=True, violation_count=0)

    result = select_primary_key(_bundle(items), [candidate], [])

    assert (result.columns == ["item_code"]) is usable
