"""S5 관계 분석 회귀 시험 — NaN과 좌변 예산."""

from __future__ import annotations

import math
from types import SimpleNamespace
from typing import Any

import duckdb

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
    columns: list[tuple[str, str, PhysicalType]],
    rows: list[tuple[Any, ...]],
    **kwargs: Any,
) -> RelationGraph:
    """지어낸 값으로 정규화 뷰를 흉내 내 S5를 돌린다."""
    conn = duckdb.connect()
    try:
        definitions = ", ".join(
            f"c{index} {sql_type}" for index, (_, sql_type, _) in enumerate(columns)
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
                SourceColumn(name=name, index=index) for index, (name, _, _) in enumerate(columns)
            ],
            row_count=len(rows),
        )
        types = [
            TypeAssignment(
                column=name,
                physical_type=physical,
                semantic_type=(
                    SemanticType.CONTINUOUS_NUMBER
                    if physical is PhysicalType.FLOAT
                    else SemanticType.NOMINAL_CATEGORY
                ),
                detector="test",
                confidence=1.0,
            )
            for name, _, physical in columns
        ]
        return s05_relations.run(ctx, ingest, types, [], **kwargs)
    finally:
        conn.close()


def test_nan_is_missing_for_keys_and_dependencies() -> None:
    """NaN은 알 수 없는 값이라 키가 되거나 다른 값을 결정하면 안 된다."""
    rows = [(math.nan, "가"), (1.0, "나"), (2.0, "다")]
    columns = [
        ("측정값", "DOUBLE", PhysicalType.FLOAT),
        ("이름", "VARCHAR", PhysicalType.STRING),
    ]

    graph = _graph(columns, rows)

    assert [key.columns for key in graph.candidate_keys] == [["이름"]]
    pairs = {(tuple(fd.lhs), fd.rhs) for fd in graph.functional_dependencies}
    assert (("측정값",), "이름") not in pairs
    assert (("이름",), "측정값") in pairs


def test_single_lhs_without_targets_does_not_spend_budget() -> None:
    """잴 우변이 없는 단일 좌변은 쿼리를 하지 않으니 예산을 쓰면 안 된다."""
    rows = [(str(index % 2), str(index % 10), f"값{index % 10}") for index in range(20)]
    columns = [(name, "VARCHAR", PhysicalType.STRING) for name in ("a", "z", "w")]

    graph = _graph(columns, rows, lhs_budget=1)

    pairs = {(tuple(fd.lhs), fd.rhs) for fd in graph.functional_dependencies}
    assert (("w",), "z") in pairs


def test_compound_lhs_checks_every_member_for_exact_dependency() -> None:
    """복합 좌변의 중간 컬럼이 이미 결정하는 우변은 다시 재면 안 된다."""
    # m이 t를 정확히 결정한다. 정렬된 복합 좌변 (a, m, z)에서는 m이 중간이다.
    rows = [
        (
            str(a),
            str(m),
            str(z),
            str(d),
            str(m % 2),
            str(m % 2),
            str((z * 33 + m * 9 + d * 5) % 64),
        )
        for a in range(2)
        for m in range(4)
        for z in range(2)
        for d in range(32)
    ]
    columns = [
        (name, "VARCHAR", PhysicalType.STRING) for name in ("a", "m", "z", "d", "t", "s", "u")
    ]

    graph = _graph(columns, rows, max_lhs=3, lhs_budget=34)

    pairs = {(tuple(fd.lhs), fd.rhs) for fd in graph.functional_dependencies}
    assert (("d", "m", "z"), "u") in pairs
