"""이름 계약 리뷰 반영: 표준 이름 ASCII 유지, 십진수 아닌 숫자 거부, 긴 헤더, 한글 DDL.

- `STANDARD_NAME_PATTERN`(`ColumnMeaning.standard_name`·`EntityGroup.name`)은 영어
  표준 이름용이라 ASCII 소문자 스네이크를 유지한다.
- `validate_name`은 `NAME_PATTERN`(`\\p{Nd}`)과 같게 `²` 같은 십진수 아닌 숫자를 거부한다.
- 63바이트를 넘는 헤더는 `sanitize_names`가 잘라 단일 테이블 분석이 끝까지 간다.
- DDL의 FK·파티셔닝 지정은 한글 이름도 받고 식별자를 인용한다.
"""

from pathlib import Path

import pytest
from pydantic import ValidationError

from autoetl.contracts import (
    EntityGroup,
    PhysicalType,
    SchemaCandidate,
    SchemaPattern,
    TargetColumn,
    TargetTable,
    is_valid_name,
    validate_name,
)
from autoetl.contracts.common import Evidence
from autoetl.contracts.semantic import STANDARD_NAME_PATTERN
from autoetl.core.ddl.postgres import generate_ddl, verify_ddl
from autoetl.core.pipeline import run_pipeline
from autoetl.core.stages.s00_ingest import sanitize_names

LONG_ENGLISH_HEADER = "customer_registration_and_billing_identifier_with_extra_words_" + "x" * 40
"""100자를 넘는 ASCII 헤더(63바이트 초과)."""


def test_standard_name_pattern_stays_ascii() -> None:
    assert STANDARD_NAME_PATTERN == r"^[a-z][a-z0-9_]*$"

    def group(name: str) -> EntityGroup:
        return EntityGroup(
            name=name,
            columns=["order_id"],
            rationale="주문 단위",
            evidence=[Evidence(ref="ColumnProfile:order_id", reason="주문 식별자")],
        )

    assert group("orders").name == "orders"
    with pytest.raises(ValidationError):
        group("주문")


@pytest.mark.parametrize("name", ["²", "a²", "a²b"])
def test_superscript_digits_are_rejected(name: str) -> None:
    assert not is_valid_name(name)
    with pytest.raises(ValueError):
        validate_name(name)


@pytest.mark.parametrize("name", ["고객_1", "고객1", "a1", "매출_2026"])
def test_decimal_digits_are_accepted(name: str) -> None:
    assert validate_name(name) == name


def test_sanitize_names_truncates_long_names_to_63_bytes() -> None:
    assert len(LONG_ENGLISH_HEADER) > 63
    (name,) = sanitize_names([LONG_ENGLISH_HEADER])
    assert len(name.encode("utf-8")) <= 63
    assert LONG_ENGLISH_HEADER.startswith(name)
    # 잘린 이름도 계약 검증을 통과한다.
    TargetColumn(
        name=name,
        physical_type=PhysicalType.STRING,
        source_columns=[LONG_ENGLISH_HEADER],
        nullable=True,
    )


def test_sanitize_names_keeps_colliding_suffixes_within_63_bytes() -> None:
    base = "customer_registration_and_billing_identifier_with_extra_words_" + "y" * 40
    assert len(base) > 63
    first, second, third = sanitize_names([base, base, base])
    assert len({first, second, third}) == 3
    for name in (first, second, third):
        assert len(name.encode("utf-8")) <= 63
    assert second.endswith("_2")
    assert third.endswith("_3")
    # 접미를 붙이려고 본이름을 먼저 줄였으므로 접미 앞부분은 원본 접두다.
    assert first.startswith(second[: len(second) - 2])
    for name in (second, third):
        TargetColumn(
            name=name,
            physical_type=PhysicalType.STRING,
            source_columns=[base],
            nullable=True,
        )


def test_single_table_pipeline_handles_overlong_header(tmp_path: Path) -> None:
    source = tmp_path / "long_header.csv"
    source.write_text(
        f"{LONG_ENGLISH_HEADER},amount\nalpha,10\nbeta,20\ngamma,30\n",
        encoding="utf-8",
    )
    result = run_pipeline(source)
    (candidate,) = result.candidates
    names = [column.name for table in candidate.tables for column in table.columns]
    assert names
    for name in names:
        assert len(name.encode("utf-8")) <= 63


def _korean_candidate() -> SchemaCandidate:
    customer = TargetTable(
        name="고객",
        columns=[
            TargetColumn(
                name="id",
                physical_type=PhysicalType.INTEGER,
                source_columns=["id"],
                nullable=False,
                is_primary_key=True,
            )
        ],
    )
    return SchemaCandidate(
        id="C1", pattern=SchemaPattern.THIRD_NORMAL_FORM, rationale="주문", tables=[customer]
    )


def test_foreign_key_spec_accepts_korean_names() -> None:
    orders = TargetTable(
        name="주문",
        columns=[
            TargetColumn(
                name="order_id",
                physical_type=PhysicalType.INTEGER,
                source_columns=["order_id"],
                nullable=False,
                is_primary_key=True,
            ),
            TargetColumn(
                name="customer_id",
                physical_type=PhysicalType.INTEGER,
                source_columns=["customer_id"],
                nullable=True,
                foreign_key="고객(id)",
            ),
        ],
    )
    candidate = _korean_candidate()
    candidate.tables.insert(0, orders)
    ddl = generate_ddl(candidate)
    assert 'REFERENCES "고객"("id")' in ddl
    assert verify_ddl(ddl, candidate)


def test_partition_spec_accepts_korean_columns() -> None:
    table = TargetTable(
        name="주문",
        partition="RANGE (주문일)",
        columns=[
            TargetColumn(
                name="order_id",
                physical_type=PhysicalType.INTEGER,
                source_columns=["order_id"],
                nullable=False,
                is_primary_key=True,
            ),
            TargetColumn(
                name="주문일",
                physical_type=PhysicalType.DATE,
                source_columns=["주문일"],
                nullable=False,
                is_primary_key=True,
            ),
        ],
    )
    ddl = generate_ddl(
        SchemaCandidate(
            id="C1", pattern=SchemaPattern.THIRD_NORMAL_FORM, rationale="주문", tables=[table]
        )
    )
    assert 'PARTITION BY RANGE("주문일")' in ddl
    assert verify_ddl(
        ddl,
        SchemaCandidate(
            id="C1", pattern=SchemaPattern.THIRD_NORMAL_FORM, rationale="주문", tables=[table]
        ),
    )


def test_ascii_partition_spec_is_unchanged() -> None:
    table = TargetTable(
        name="orders",
        partition="RANGE (order_date)",
        columns=[
            TargetColumn(
                name="order_id",
                physical_type=PhysicalType.INTEGER,
                source_columns=["order_id"],
                nullable=False,
                is_primary_key=True,
            ),
            TargetColumn(
                name="order_date",
                physical_type=PhysicalType.DATE,
                source_columns=["order_date"],
                nullable=False,
                is_primary_key=True,
            ),
        ],
    )
    ddl = generate_ddl(
        SchemaCandidate(
            id="C1", pattern=SchemaPattern.THIRD_NORMAL_FORM, rationale="orders", tables=[table]
        )
    )
    assert 'PARTITION BY RANGE("order_date")' in ddl
