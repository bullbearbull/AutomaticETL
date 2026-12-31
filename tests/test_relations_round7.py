"""S5 관계 분석 회귀 시험 — 우변 결측과 유한하지 않은 값."""

from __future__ import annotations

import math
from types import SimpleNamespace
from typing import Any

import duckdb
import pytest

from autoetl.contracts import (
    IngestFormat,
    IngestManifest,
    PhysicalType,
    RelationGraph,
    SemanticType,
    SourceColumn,
    SourceFile,
    TypeAssignment,
)
from autoetl.core.stages import s05_relations


def _graph(
    columns: list[tuple[str, str]],
    rows: list[tuple[Any, ...]],
    *,
    numeric: bool = False,
) -> RelationGraph:
    """지어낸 값으로 정규화 뷰를 흉내 내 S5를 돌린다."""
    conn = duckdb.connect()
    try:
        definitions = ", ".join(
            f"c{index} {sql_type}" for index, (_, sql_type) in enumerate(columns)
        )
        conn.execute(f"CREATE TABLE view_rows ({definitions})")
        if rows:
            placeholders = ", ".join("?" * len(columns))
            conn.executemany(f"INSERT INTO view_rows VALUES ({placeholders})", rows)
        ctx: Any = SimpleNamespace(
            connection=conn,
            normalized_view="view_rows",
            column_id_of=lambda index: f"c{index}",
        )
        ingest = IngestManifest(
            files=[
                SourceFile(
                    path="made-up.csv",
                    format=IngestFormat.CSV,
                    encoding="utf-8",
                    size_bytes=1,
                )
            ],
            columns=[
                SourceColumn(name=name, index=index) for index, (name, _) in enumerate(columns)
            ],
            row_count=len(rows),
        )
        physical = PhysicalType.FLOAT if numeric else PhysicalType.STRING
        semantic = SemanticType.CONTINUOUS_NUMBER if numeric else SemanticType.NOMINAL_CATEGORY
        types = [
            TypeAssignment(
                column=name,
                physical_type=physical,
                semantic_type=semantic,
                detector="test",
                confidence=1.0,
            )
            for name, _ in columns
        ]
        return s05_relations.run(ctx, ingest, types, [])
    finally:
        conn.close()


def test_support_counts_only_groups_where_rhs_is_observed() -> None:
    """우변이 전부 결측인 좌변 그룹은 support를 부풀리면 안 된다."""
    rows: list[tuple[Any, ...]] = [("가", "값1")] * 198
    rows += [("나", "값2"), ("나", "값3")]
    rows += [(f"미관측{index}", None) for index in range(98)]

    graph = _graph([("그룹", "VARCHAR"), ("값", "VARCHAR")], rows)

    found = [fd for fd in graph.functional_dependencies if fd.rhs == "값"]
    assert len(found) == 1
    # 관측된 좌변 그룹은 둘뿐이고 그중 하나가 위반이라 support는 절반이다.
    assert found[0].support == pytest.approx(0.5)
    assert found[0].violation_count == 2


def test_approximate_fd_gate_uses_observed_rhs_rows() -> None:
    """우변이 그룹마다 한 번만 관측되면 근사 FD를 구조상 받으면 안 된다."""
    rows: list[tuple[Any, ...]] = []
    for index in range(200):
        rows.append((f"그룹{index}", f"값{index % 7}"))
        rows += [(f"그룹{index}", None)] * 9
    rows.append(("그룹0", "다른값"))

    graph = _graph([("그룹", "VARCHAR"), ("값", "VARCHAR")], rows)

    assert not [fd for fd in graph.functional_dependencies if fd.lhs == ["그룹"] and fd.rhs == "값"]


@pytest.mark.parametrize("bad", [math.nan, math.inf])
def test_correlations_ignore_non_finite_pairs(bad: float) -> None:
    """NaN·무한대는 순위나 상관을 만들지 말고 짝에서 빼야 한다."""
    rows = [(1.0, 1.0), (2.0, 2.0), (3.0, 3.0), (bad, 4.0), (5.0, 5.0)]

    graph = _graph([("x", "DOUBLE"), ("y", "DOUBLE")], rows, numeric=True)

    values = {corr.method.value: corr.value for corr in graph.correlations}
    assert values == {"pearson": 1.0, "spearman": 1.0}
