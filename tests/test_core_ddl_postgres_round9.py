"""PostgreSQL DDL 생성의 경계 버그 회귀 테스트."""

import pytest

from autoetl.contracts import (
    PhysicalType,
    SchemaCandidate,
    SchemaPattern,
    TargetColumn,
    TargetTable,
)
from autoetl.core.ddl.postgres import build_column_comment_ddl, generate_ddl, verify_ddl


def _col(name: str, typ: PhysicalType = PhysicalType.INTEGER, **kw: object) -> TargetColumn:
    kw.setdefault("nullable", True)
    return TargetColumn(name=name, physical_type=typ, source_columns=[name], **kw)  # type: ignore[arg-type]


def _candidate(tables: list[TargetTable]) -> SchemaCandidate:
    return SchemaCandidate(
        id="C1", pattern=SchemaPattern.THIRD_NORMAL_FORM, rationale="시험", tables=tables
    )


def test_identity_requires_integer_type() -> None:
    """문자열 컬럼에 IDENTITY를 붙인 잘못된 DDL을 만들지 않는다."""
    table = TargetTable(
        name="회원",
        columns=[_col("이름", PhysicalType.STRING, is_identity=True, nullable=False)],
    )
    candidate = _candidate([table])
    with pytest.raises(ValueError, match="IDENTITY"):
        generate_ddl(candidate)


def test_empty_schema_is_rejected_and_verify_checks_qualification() -> None:
    """빈 스키마로 잘못된 DDL을 만들지 않고, 검증은 스키마 한정을 대조한다."""
    table = TargetTable(name="회원", columns=[_col("id", nullable=False, is_primary_key=True)])
    candidate = _candidate([table])
    with pytest.raises(ValueError, match="스키마"):
        generate_ddl(candidate, schema="")
    with pytest.raises(ValueError, match="스키마"):
        build_column_comment_ddl([("회원", "id", "원본")], schema="")
    qualified = generate_ddl(candidate, schema="다른스키마")
    with pytest.raises(ValueError, match="스키마"):
        verify_ddl(qualified, candidate)
