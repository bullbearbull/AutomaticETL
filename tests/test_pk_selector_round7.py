"""PK 선정기의 한국어 명명·결측 후보·복합 FK 순서 버그 테스트."""

from __future__ import annotations

import pytest

from autoetl.contracts import (
    CandidateKey,
    CrossTableForeignKey,
    RelationshipCardinality,
    TableProfileBundle,
)
from autoetl.core.multi_context import MultiTableContext, NamedTableInput, profile_all_tables
from autoetl.core.pk_selector import _SEQ_DISCRIMINATOR_RE, select_primary_key
from autoetl.core.relations_multi import analyze_multi_table_relations


def test_korean_detail_table_composite_pk_is_selected() -> None:
    """주문번호+상세순번처럼 밑줄 없는 한국어 이름도 FK+순번 복합 키로 본다."""
    orders = NamedTableInput(
        name="orders",
        headers=("주문번호", "고객명"),
        rows=tuple((f"ORD-{1000 + i}", f"고객{i % 3}") for i in range(8)),
    )
    order_items = NamedTableInput(
        name="order_items",
        headers=("주문번호", "상세순번", "상품명"),
        rows=tuple((f"ORD-{1000 + i // 2}", str(i % 2 + 1), f"상품{i % 3}") for i in range(16)),
    )
    with MultiTableContext(extra_tables=[orders, order_items]) as mctx:
        bundles = profile_all_tables(mctx)
        analysis = analyze_multi_table_relations(mctx, bundles)

    pk = analysis.primary_keys["order_items"]
    assert pk.recommend_surrogate is False
    assert set(pk.columns) == {"주문번호", "상세순번"}


def _items_bundle() -> TableProfileBundle:
    """결측 표기가 한 건 있는 외부코드 칼럼을 가진 테이블 번들을 만든다."""
    items = NamedTableInput(
        name="items",
        headers=("external_code", "item_name"),
        rows=(
            ("EXT-1", "사과"),
            ("EXT-2", "배"),
            ("-", "포도"),
            ("EXT-4", "감"),
            ("EXT-5", "귤"),
            ("EXT-6", "밤"),
        ),
    )
    with MultiTableContext(extra_tables=[items]) as mctx:
        return profile_all_tables(mctx)[0]


def test_candidate_with_missing_values_is_not_selected() -> None:
    """결측이 있는 칼럼은 유일하다고 주장해도 PK로 뽑지 않는다."""
    bundle = _items_bundle()
    candidate = CandidateKey(columns=["external_code"], unique=True, violation_count=0)

    result = select_primary_key(bundle, [candidate], [])

    assert result.columns == []
    assert result.recommend_surrogate is True


def test_candidate_column_not_in_table_is_not_selected() -> None:
    """테이블에 없는 칼럼은 이름이 id여도 PK로 뽑지 않는다."""
    bundle = _items_bundle()
    candidate = CandidateKey(columns=["id"], unique=True, violation_count=0)

    result = select_primary_key(bundle, [candidate], [])

    assert result.columns == []
    assert result.recommend_surrogate is True


def test_fk_reference_counts_regardless_of_column_order() -> None:
    """복합 키를 참조하는 FK는 칼럼 순서가 달라도 피참조로 센다."""
    table = NamedTableInput(
        name="order_items",
        headers=("order_id", "line_no", "product_name"),
        rows=tuple((f"ORD-{1000 + i // 2}", str(i % 2 + 1), f"상품{i % 3}") for i in range(16)),
    )
    with MultiTableContext(extra_tables=[table]) as mctx:
        bundle = profile_all_tables(mctx)[0]
    candidate = CandidateKey(columns=["line_no", "order_id"], unique=True, violation_count=0)
    fk = CrossTableForeignKey(
        child_table="shipments",
        child_columns=["order_id", "line_no"],
        parent_table="order_items",
        parent_columns=["order_id", "line_no"],
        cardinality=RelationshipCardinality.MANY_TO_ONE,
        inclusion_rate=1.0,
        parent_coverage=1.0,
        matched_rows=16,
        confidence=1.0,
    )

    result = select_primary_key(bundle, [candidate], [fk])

    assert result.referenced_by_count == 1
    assert set(result.columns) == {"order_id", "line_no"}


@pytest.mark.parametrize(
    ("column", "is_row_number"),
    [
        ("상세행번호", True),
        ("주문_행번호", True),
        ("발행번호", False),
        ("진행번호", False),
        ("가이드라인번호", False),
    ],
)
def test_row_number_suffix_does_not_match_other_words(column: str, is_row_number: bool) -> None:
    """`행번호`·`라인번호`로 끝나는 다른 낱말은 순번 칼럼으로 보지 않는다."""
    assert bool(_SEQ_DISCRIMINATOR_RE.search(column)) is is_row_number
