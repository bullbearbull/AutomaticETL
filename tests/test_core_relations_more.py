"""S5 관계 분석 추가 회귀 시험."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import duckdb
import pytest

from autoetl.core.stages.s05_relations import _pearson


def test_pearson_handles_large_offsets_and_finite_doubles() -> None:
    """큔 정수 오프셋과 큰 double에서도 상관이 사라지거나 잘못 묶이지 않아야 한다."""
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
