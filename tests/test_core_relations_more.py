"""S5 관계 분석 추가 회귀 시험."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import duckdb
import pytest

from autoetl.core.stages.s05_relations import _pearson


def test_pearson_handles_large_offsets_and_finite_doubles() -> None:
    """큰 정수 오프셋과 큰 double에서도 상관이 사라지거나 잘못 묶이지 않아야 한다."""
    conn = duckdb.connect()
    ctx: Any = SimpleNamespace(connection=conn)
    conn.execute(
        "CREATE TABLE offset_values AS SELECT * FROM (VALUES "
        "('9223372036854775800'::BIGINT, 1::BIGINT), "
        "('9223372036854775800'::BIGINT, 2::BIGINT), "
        "('9223372036854775000'::BIGINT, 3::BIGINT)) AS v(x, y)"
    )
    assert _pearson(ctx, "offset_values", "x", "y") == pytest.approx(-0.8660254037844386)

    conn.execute(
        "CREATE TABLE double_values AS SELECT * FROM (VALUES "
        "(1e308::DOUBLE, 1e308::DOUBLE), "
        "(1e307::DOUBLE, 2e307::DOUBLE), "
        "(2e307::DOUBLE, 3e307::DOUBLE)) AS v(x, y)"
    )
    assert _pearson(ctx, "double_values", "x", "y") == pytest.approx(0.9999098733719048)
    conn.close()


@pytest.mark.parametrize("type_name", ["BIGINT", "HUGEINT", "DECIMAL(38, 0)"])
def test_pearson_does_not_depend_on_a_shared_offset(type_name: str) -> None:
    """모든 값에 같은 큰 수를 더해도 상관은 그대로다."""
    pairs = [(1, 4), (2, 1), (3, 5), (4, 9), (6, 7)]
    found = []
    for offset in (0, 9 * 10**18):
        conn = duckdb.connect()
        conn.execute(f"CREATE TABLE pairs (x {type_name}, y {type_name})")
        for x, y in pairs:
            conn.execute(f"INSERT INTO pairs VALUES ({offset + x}, {offset + y})")
        ctx: Any = SimpleNamespace(connection=conn)
        found.append(_pearson(ctx, "pairs", "x", "y"))
        conn.close()

    assert found[0] is not None
    assert found[1] == found[0]


def test_pearson_survives_a_difference_wider_than_the_type() -> None:
    conn = duckdb.connect()
    top = "9" * 38
    conn.execute(
        "CREATE TABLE wide AS SELECT * FROM (VALUES "
        f"({top}::DECIMAL(38, 0), 1), (-{top}::DECIMAL(38, 0), 2), (5::DECIMAL(38, 0), 4)"
        ") AS v(x, y)"
    )
    ctx: Any = SimpleNamespace(connection=conn)

    assert _pearson(ctx, "wide", "x", "y") == pytest.approx(-0.3273268353539886)
    conn.close()


@pytest.mark.parametrize("far", [-9 * 10**18, 9 * 10**18])
@pytest.mark.parametrize("missing", ["x", "y"])
def test_pearson_ignores_values_without_a_partner(far: int, missing: str) -> None:
    """짝이 없는 값은 상관에 들지 않으므로, 아주 커도 짝이 있는 값을 뭉개면 안 된다."""
    conn = duckdb.connect()
    ctx: Any = SimpleNamespace(connection=conn)
    conn.execute("CREATE TABLE pairs (x BIGINT, y BIGINT)")
    conn.execute("INSERT INTO pairs VALUES (1, 1), (2, 2), (3, 3)")
    lonely = (None, far) if missing == "x" else (far, None)
    conn.execute("INSERT INTO pairs VALUES (?, ?)", list(lonely))

    assert _pearson(ctx, "pairs", "x", "y") == pytest.approx(1.0)
    conn.close()
