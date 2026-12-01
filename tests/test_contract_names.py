"""사용자에게 보이는 테이블·컬럼 이름의 유니코드 검증 규칙.

한글 등 유니코드 문자로 시작하고, 이후 문자·숫자·밑줄만 쓰며 UTF-8 63바이트 이하인
이름은 사용자 확정 값(`ColumnOverride.target_column` 포함)으로 허용한다. 내부
식별자(`_etl_…`, `t0…`, 값 정규화 뷰)는 ASCII 전용 규칙을 유지한다.
"""

import json
import re

import pytest
from pydantic import ValidationError

from autoetl.contracts import (
    ColumnMapping,
    ColumnOverride,
    DeduplicationRule,
    ErrorHandling,
    IncrementMode,
    IndexRecommendation,
    LoadOrder,
    NullHandling,
    PhysicalType,
    SchemaOverrideSpec,
    TableLoadStrategy,
    TableSourceInfo,
    TableSourceKind,
    TargetColumn,
    TargetTable,
    is_valid_internal_name,
    is_valid_name,
    validate_name,
)
from autoetl.contracts.names import (
    INTERNAL_NAME_PATTERN,
    NAME_MAX_BYTES,
    NAME_PATTERN,
    NAME_RE,
)

VALID_NAMES = ["고객_목록", "주문_일자", "c_2026_매출", "매출액", "customers", "a", "col_1"]
INVALID_NAMES = [
    "2026매출",
    "1_고객",
    "고객 목록",
    "고객-목록",
    "고객.목록",
    "고객(목록)",
    "",
    "_고객",
]


TOO_LONG_NAMES = ["가" * 22, "a" * 64]


@pytest.mark.parametrize("name", VALID_NAMES)
def test_valid_names_accepted(name: str) -> None:
    assert validate_name(name) == name
    assert is_valid_name(name)
    assert NAME_RE.fullmatch(name) is not None


@pytest.mark.parametrize("name", INVALID_NAMES)
def test_invalid_names_rejected(name: str) -> None:
    assert not is_valid_name(name)
    with pytest.raises(ValueError):
        validate_name(name)


@pytest.mark.parametrize("name", TOO_LONG_NAMES)
def test_too_long_names_rejected_by_byte_length(name: str) -> None:
    assert NAME_RE.fullmatch(name) is not None  # 글자 규칙은 통과
    assert not is_valid_name(name)  # 바이트 길이에서 탈락
    with pytest.raises(ValueError, match="63바이트"):
        validate_name(name)


def test_byte_length_boundary_is_utf8_not_characters() -> None:
    # 한글은 한 글자 3바이트이므로 63바이트 경계는 21글자다.
    at_limit = "가" * 21
    assert len(at_limit.encode("utf-8")) == NAME_MAX_BYTES
    assert validate_name(at_limit) == at_limit
    assert not is_valid_name("가" * 21 + "a")


def test_unicode_pattern_is_consistent_with_strict_regex() -> None:
    # `NAME_RE`(파이썬)와 `NAME_PATTERN`(JSON Schema) 판정이 같아야 한다.
    for name in VALID_NAMES:
        assert is_valid_name(name)
        assert NAME_RE.fullmatch(name) is not None
    for name in INVALID_NAMES:
        assert not is_valid_name(name)
        assert NAME_RE.fullmatch(name) is None


def test_json_schema_pattern_matches_validation() -> None:
    schema = TargetColumn.model_json_schema()
    assert schema["properties"]["name"]["pattern"] == NAME_PATTERN
    # JSON Schema(ECMA-262 \p{…}) 정규식으로 같은 판정이 나와야 한다.
    try:
        js_re = re.compile(NAME_PATTERN)
    except re.error:  # pragma: no cover - `re`가 \p를 모르는 버전
        js_re = None
    if js_re is not None:  # pragma: no cover
        for name in VALID_NAMES:
            assert js_re.fullmatch(name) is not None
        for name in INVALID_NAMES:
            assert js_re.fullmatch(name) is None


def test_schema_export_is_json_serializable() -> None:
    schema = json.loads(json.dumps(TargetTable.model_json_schema()))
    assert schema["properties"]["name"]["pattern"] == NAME_PATTERN
    assert schema["$defs"]["TargetColumn"]["properties"]["name"]["pattern"] == NAME_PATTERN


def test_internal_names_stay_ascii_only() -> None:
    for internal in ["t0", "t12", "customers", "col_1", "load_errors"]:
        assert is_valid_internal_name(internal)
    # `_etl_…` 관리 테이블은 밑줄로 시작하므로 별도 상수 없이 ASCII 규칙으로만 다룬다.
    assert not is_valid_internal_name("_etl_load_batches")
    for internal in ["고객", "t0고객", "고객_t0", "", "_ETL"]:
        assert not is_valid_internal_name(internal)
    assert INTERNAL_NAME_PATTERN == r"^[a-z][a-z0-9_]*$"

    good = TableSourceInfo(
        table_id="t0",
        table_name="고객_목록",
        display_name="고객 목록",
        source_path="<memory>",
        source_kind=TableSourceKind.EXTRACTED_TABLE,
        row_count=1,
        column_count=1,
    )
    assert good.table_name == "고객_목록"
    with pytest.raises(ValidationError):
        TableSourceInfo(
            table_id="고객",
            table_name="customers",
            display_name="d",
            source_path="<memory>",
            source_kind=TableSourceKind.EXTRACTED_TABLE,
            row_count=1,
            column_count=1,
        )


def test_override_target_column_accepts_korean() -> None:
    override = ColumnOverride(table="주문", source_column="고객명", target_column="고객_목록")
    assert override.target_column == "고객_목록"
    with pytest.raises(ValidationError):
        ColumnOverride(table="주문", source_column="고객명", target_column="2026고객")


@pytest.mark.parametrize("name", INVALID_NAMES)
def test_override_target_column_rejects_invalid(name: str) -> None:
    with pytest.raises(ValidationError):
        ColumnOverride(table="주문", source_column="고객명", target_column=name)


@pytest.mark.parametrize("name", TOO_LONG_NAMES)
def test_override_target_column_rejects_too_long(name: str) -> None:
    with pytest.raises(ValidationError):
        ColumnOverride(table="주문", source_column="고객명", target_column=name)


def test_table_and_column_models_accept_korean() -> None:
    column = TargetColumn(
        name="주문_일자",
        physical_type=PhysicalType.DATE,
        source_columns=["주문일"],
        nullable=True,
    )
    table = TargetTable(name="고객_목록", columns=[column])
    assert (table.name, table.columns[0].name) == ("고객_목록", "주문_일자")

    mapping = ColumnMapping(
        source_column="주문일",
        target_table="고객_목록",
        target_column="주문_일자",
        type_cast="date",
        null_handling=NullHandling.NULL,
    )
    assert (mapping.target_table, mapping.target_column) == ("고객_목록", "주문_일자")

    index = IndexRecommendation(table="고객_목록", columns=["주문_일자"], reason="조회")
    assert index.table == "고객_목록"
    assert LoadOrder(table="고객_목록").table == "고객_목록"
    assert ErrorHandling(quarantine_table="적재_오류").quarantine_table == "적재_오류"
    assert ErrorHandling().quarantine_table == "load_errors"


def test_table_load_strategy_accepts_korean_targets() -> None:
    plan = TableLoadStrategy(
        source_table="주문",
        target_table="고객_목록",
        load_order_index=0,
        increment_mode=IncrementMode.APPEND,
        deduplication=DeduplicationRule(enabled=False, keys=[]),
        expected_row_count=1,
        column_mappings=[
            ColumnMapping(
                source_column="매출",
                target_table="고객_목록",
                target_column="c_2026_매출",
                type_cast="integer",
                null_handling=NullHandling.NULL,
            )
        ],
    )
    assert plan.target_table == "고객_목록"
    assert plan.column_mappings[0].target_column == "c_2026_매출"
    with pytest.raises(ValidationError):
        TableLoadStrategy(
            source_table="주문",
            target_table="고객-목록",
            load_order_index=0,
            increment_mode=IncrementMode.APPEND,
            deduplication=DeduplicationRule(enabled=False, keys=[]),
            expected_row_count=1,
        )


def test_korean_override_is_accepted_by_planning() -> None:
    from autoetl.core.multi_analyze import analyze_tables
    from autoetl.core.multi_context import NamedTableInput

    members = NamedTableInput(
        "Members",
        ("Member No", "Mail Address"),
        (("1", "a@example.test"), ("2", "b@example.test")),
    )
    overrides = SchemaOverrideSpec(
        columns=[
            ColumnOverride(table="Members", source_column="Mail Address", target_column="고객_목록")
        ]
    )
    # 계약 검증은 통과하고 분석이 끝까지 수행된다. (이름 생성 로직은 ASCII 유지)
    bundle = analyze_tables(extra_tables=[members], overrides=overrides)
    assert bundle.load_plan.table_plans[0].column_mappings
