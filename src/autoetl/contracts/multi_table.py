"""다중 테이블 결정론적 분석·칼럼 정밀 분류·문자열 패턴 분해 계약(E1~E4)."""

from __future__ import annotations

from enum import Enum

from pydantic import Field, NonNegativeInt, model_validator

from autoetl.contracts.column_types import TypeAssignment
from autoetl.contracts.common import (
    CONTRACTS_VERSION,
    ContractModel,
    PhysicalType,
    Purpose,
    SemanticType,
)
from autoetl.contracts.ingest import IngestManifest, SamplingPlan
from autoetl.contracts.load import (
    ColumnMapping,
    DeduplicationRule,
    IncrementMode,
    LoadOrder,
)
from autoetl.contracts.names import NAME_PATTERN, UserName
from autoetl.contracts.profile import ColumnProfile
from autoetl.contracts.relations import RelationGraph
from autoetl.contracts.schema import SchemaCandidate, Scorecard
from autoetl.contracts.stats import ColumnStats


class TableSourceKind(str, Enum):
    """다중 테이블 입력 소스 유형."""

    CSV = "csv"
    TSV = "tsv"
    XLSX_SHEET = "xlsx_sheet"
    EXTRACTED_TABLE = "extracted_table"
    XBRL_ZIP = "xbrl_zip"


class ColumnRoleCategory(str, Enum):
    """데이터 분석·DB 설계 관점의 칼럼 정밀 유형."""

    INDEX = "index"
    DISCRETE_NUMERIC = "discrete_numeric"
    CONTINUOUS_NUMERIC = "continuous_numeric"
    CATEGORICAL_NOMINAL = "categorical_nominal"
    CATEGORICAL_ORDINAL = "categorical_ordinal"
    TEMPORAL = "temporal"
    STRUCTURED_STRING = "structured_string"
    CODE_IDENTIFIER = "code_identifier"
    FREE_TEXT = "free_text"
    BOOLEAN = "boolean"


class IndexMetadata(ContractModel):
    """정수/식별자 칼럼의 인덱스·순번 특성 지표."""

    is_unique: bool
    is_monotonic_increasing: bool
    starts_at_zero_or_one: bool
    contiguous_step_rate: float = Field(ge=0, le=1, description="인접 행 차분이 1인 비율")
    likely_surrogate_index: bool = Field(
        description="유일성 + 단조증가 + 순번 특성으로 보아 행번호/서로게이트 키일 가능성"
    )


class StringSegmentKind(str, Enum):
    """규칙 문자열 분해 세그먼트 종류(공통 고정부 vs 가변 슬롯)."""

    LITERAL = "literal"
    SLOT = "slot"


class StringSegment(ContractModel):
    """문자열 내부 규칙 분해 결과의 개별 세그먼트(고정부 또는 가변 슬롯)."""

    position: NonNegativeInt
    kind: StringSegmentKind
    literal_value: str | None = Field(default=None, description="고정부일 때 공통 문자열")
    slot_name: str | None = Field(default=None, description="가변 슬롯일 때 표준 식별자")
    slot_category: ColumnRoleCategory | None = Field(
        default=None, description="가변 슬롯 값의 세부 데이터 유형"
    )
    slot_physical_type: PhysicalType | None = None
    unique_count: NonNegativeInt = 0
    min_length: NonNegativeInt = 0
    max_length: NonNegativeInt = 0
    zero_padded: bool = False
    sample_pattern: str | None = Field(
        default=None, description="원문 값 대신 대표 형태 마스크(예: '9999', 'AA')"
    )
    capture_group: NonNegativeInt | None = Field(
        default=None, description="전체 정규식 내 1-기반 캡처 그룹 번호"
    )
    extract_sql_hint: str | None = Field(
        default=None, description="DuckDB/PostgreSQL에서 해당 슬롯을 파싱하는 표현식 힌트"
    )


class StringPatternDecomposition(ContractModel):
    """규칙성 문자열의 공통 고정부·가변 슬롯 분해 결과."""

    strategy: str = Field(description="적용된 분해 전략('delimiter', 'char_class', 'fixed_width')")
    delimiter: str | None = Field(default=None, description="주요 구분자(해당 시)")
    template: str = Field(description="템플릿 표현(예: 'ORD-{year}-{slot_1}-{seq}')")
    regex_pattern: str = Field(description="전체 문자열 매칭 + 가변 슬롯 캡처 정규식")
    coverage: float = Field(ge=0, le=1, description="비결측 표본 중 패턴에 일치한 비율")
    segments: list[StringSegment] = Field(default_factory=list)
    variable_slot_count: NonNegativeInt = 0


class ColumnClassification(ContractModel):
    """칼럼 하나의 결측치·정밀 유형·인덱스 특성·문자열 규칙 분해 통합 요약."""

    column: str
    physical_type: PhysicalType
    semantic_type: SemanticType
    category: ColumnRoleCategory
    missing_count: NonNegativeInt
    missing_rate: float = Field(ge=0, le=1)
    unique_count: NonNegativeInt
    cardinality_ratio: float = Field(ge=0, le=1)
    index_meta: IndexMetadata | None = None
    string_pattern: StringPatternDecomposition | None = None
    ordinal_order: list[str] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)


class TableSourceInfo(ContractModel):
    """다중 테이블 컨텍스트에 적재된 논리 테이블 하나의 메타데이터."""

    table_id: str = Field(
        pattern=r"^t\d+$",
        description="DuckDB 내부 스키마 식별자(t0, t1, ...). SQL 조립에는 이 이름만 쓴다.",
    )
    table_name: UserName = Field(
        pattern=NAME_PATTERN,
        description="PostgreSQL 호환 표준 테이블명(유일화 완료). 한글 등 유니코드 문자 허용",
    )
    display_name: str = Field(description="원본 파일명·시트명을 보존한 표시명")
    source_path: str = Field(description="원본 파일의 기준 표시 경로")
    source_kind: TableSourceKind
    sheet_name: str | None = Field(default=None, description="XLSX 시트명(해당 시)")
    row_count: NonNegativeInt
    column_count: NonNegativeInt


class TableProfileBundle(ContractModel):
    """단일 논리 테이블의 S0~S4 결정론적 프로파일·타입·통계·정밀 분류 묶음."""

    contract_version: str = CONTRACTS_VERSION
    source: TableSourceInfo
    ingest: IngestManifest
    sampling: SamplingPlan
    profiles: list[ColumnProfile] = Field(default_factory=list)
    types: list[TypeAssignment] = Field(default_factory=list)
    stats: list[ColumnStats] = Field(default_factory=list)
    classifications: list[ColumnClassification] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class RelationshipCardinality(str, Enum):
    """테이블 간 참조 관계 기수성."""

    ONE_TO_ONE = "1:1"
    MANY_TO_ONE = "N:1"
    MANY_TO_MANY = "N:M"


class PrimaryKeyRecommendation(ContractModel):
    """테이블 하나의 최적 Primary Key 선정 결과와 근거."""

    table_name: str
    columns: list[str] = Field(default_factory=list)
    is_composite: bool = False
    recommend_surrogate: bool = False
    surrogate_column_name: str | None = None
    score: float = Field(ge=0, le=100)
    referenced_by_count: NonNegativeInt = 0
    alternative_keys: list[list[str]] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)


class CrossTableForeignKey(ContractModel):
    """다중 테이블 간 포함 종속 기반 외래 키(FK) 관계."""

    child_table: str
    child_columns: list[str] = Field(min_length=1)
    child_slot_name: str | None = Field(
        default=None,
        description="규칙성 문자열 칼럼의 가변 슬롯에서 추출된 숨은 FK일 때 슬롯 이름",
    )
    child_extract_sql: str | None = Field(
        default=None,
        description="문자열 슬롯 FK일 때 DuckDB/PostgreSQL 추출 표현식",
    )
    parent_table: str
    parent_columns: list[str] = Field(min_length=1)
    cardinality: RelationshipCardinality
    inclusion_rate: float = Field(ge=0, le=1, description="child 비결측 값 중 parent에 포함된 비율")
    parent_coverage: float = Field(ge=0, le=1, description="parent 고유 값 중 child가 참조한 비율")
    matched_rows: NonNegativeInt
    orphan_rows: NonNegativeInt = 0
    confidence: float = Field(ge=0, le=1)
    reasons: list[str] = Field(default_factory=list)


class MultiTableRelationAnalysis(ContractModel):
    """Milestone E3 산출물: 테이블 내부 관계 + 테이블 간 FK + 최적 PK 선정 통합 결과."""

    contract_version: str = CONTRACTS_VERSION
    table_relations: dict[str, RelationGraph] = Field(default_factory=dict)
    primary_keys: dict[str, PrimaryKeyRecommendation] = Field(default_factory=dict)
    foreign_keys: list[CrossTableForeignKey] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class IndexRecommendation(ContractModel):
    """DB 적재 후 조회·조인 성능을 위한 권고 인덱스."""

    table: UserName = Field(pattern=NAME_PATTERN)
    columns: list[str] = Field(min_length=1)
    unique: bool = False
    reason: str


class MaskingPolicy(str, Enum):
    """개인정보·민감 컬럼의 DB 저장 시 보호 정책."""

    NONE = "none"
    MASK = "mask"
    HASH = "hash"


class OrphanPolicy(str, Enum):
    """변환 오류·고아 FK 행 발생 시 적재 처리 정책."""

    QUARANTINE = "quarantine"
    REJECT_ALL = "reject_all"


class DatasetKind(str, Enum):
    """적재된 데이터셋(표)의 자동 분류 데이터 종류."""

    MASTER_REFERENCE = "master_reference"
    TRANSACTION_EVENT = "transaction_event"
    RELATION_FACT = "relation_fact"
    LOG_APPEND = "log_append"
    STANDALONE = "standalone"


class ColumnOverride(ContractModel):
    """사용자가 UI/SDK에서 확정한 개별 컬럼 설계 변경(마지막 10% 확정)."""

    table: str
    source_column: str
    target_column: UserName | None = Field(
        default=None,
        pattern=NAME_PATTERN,
        description="사용자 지정 DB 저장 컬럼명(문자로 시작, 문자·숫자·밑줄, UTF-8 63바이트 이하)",
    )
    unique: bool | None = Field(
        default=None,
        description="True이면 업무 규칙 확인 후 물리 UNIQUE INDEX를 명시적으로 생성",
    )
    masking: MaskingPolicy = Field(
        default=MaskingPolicy.NONE,
        description="DB 적재 시 적용할 개인정보 보호 정책(none/mask/hash)",
    )


class SchemaOverrideSpec(ContractModel):
    """사용자가 확정한 스키마·개인정보·적재 옵션 묶음."""

    columns: list[ColumnOverride] = Field(default_factory=list)
    orphan_policy: OrphanPolicy = Field(
        default=OrphanPolicy.QUARANTINE,
        description="오류·고아 행 처리 정책(quarantine=격리함 분리, reject_all=전체 중단)",
    )
    include_audit_columns: bool = Field(
        default=True,
        description=(
            "적재 테이블에 _etl_batch_id/_etl_dataset_id/_etl_loaded_at 이력 컬럼 포함 여부"
        ),
    )
    include_management_tables: bool = Field(
        default=True,
        description="디폴트 데이터 관리 테이블(_etl_load_batches/_etl_datasets 등) 자동 생성 여부",
    )

    @model_validator(mode="after")
    def _check_duplicate_columns(self) -> SchemaOverrideSpec:
        """같은 컬럼 확정과 같은 저장 이름은 겹쳐 적을 수 없다."""
        sources = [(item.table, item.source_column) for item in self.columns]
        if len(set(sources)) != len(sources):
            raise ValueError("같은 컬럼을 두 번 확정할 수 없습니다")
        targets = [
            (item.table, item.target_column)
            for item in self.columns
            if item.target_column is not None
        ]
        if len(set(targets)) != len(targets):
            raise ValueError("같은 표에서 저장 컬럼명을 겹쳐 고를 수 없습니다")
        return self


class EmbeddedValueSource(ContractModel):
    """글 열 하나에 어느 열의 값이 들어 있는지(예: `파일명` 안의 `신청자.이름`)."""

    column: str = Field(description="다른 열의 값이 글 속에 들어 있는 원본 컬럼")
    source_table: str
    source_column: str


class TableLoadStrategy(ContractModel):
    """다중 테이블 적재 계획 내 개별 대상 테이블의 적재 전략."""

    source_table: str
    target_table: UserName = Field(pattern=NAME_PATTERN)
    source_encoding: str = Field(
        default="utf-8", description="원본 파일에서 감지된 문자 인코딩(UTF-8/CP949/EUC-KR 등)"
    )
    load_order_index: NonNegativeInt
    depends_on: list[str] = Field(default_factory=list)
    primary_key: list[str] = Field(default_factory=list)
    uses_surrogate_key: bool = False
    increment_mode: IncrementMode
    upsert_keys: list[str] = Field(default_factory=list)
    watermark_column: str | None = None
    deduplication: DeduplicationRule
    column_mappings: list[ColumnMapping] = Field(default_factory=list)
    recommended_indexes: list[IndexRecommendation] = Field(default_factory=list)
    sensitive_columns: list[str] = Field(
        default_factory=list,
        description="탐지된 개인정보·민감 컬럼 목록(원본 셀 값 미포함)",
    )
    column_masking: dict[str, MaskingPolicy] = Field(
        default_factory=dict,
        description="원본 컬럼별 확정 마스킹 정책(none/mask/hash)",
    )
    embedded_values: list[EmbeddedValueSource] = Field(
        default_factory=list,
        description=(
            "글 속에 다른 열의 값이 든 원본 컬럼과 그 값이 온 열. "
            "값이 온 열을 하나라도 가리면 글 컬럼도 hash로 저장한다."
        ),
    )
    confirmed_unique_columns: list[str] = Field(
        default_factory=list,
        description="사용자가 명시적으로 UNIQUE 제약을 확정한 대상 컬럼 목록",
    )
    expected_row_count: NonNegativeInt
    notes: list[str] = Field(default_factory=list)


class MultiTableLoadPlan(ContractModel):
    """Milestone E4 산출물: 다중 테이블 최적 스키마 후보·채점·위상 적재 플랜·DDL·ERD."""

    contract_version: str = CONTRACTS_VERSION
    purpose: Purpose
    selected_candidate_id: str
    candidates: list[SchemaCandidate] = Field(default_factory=list)
    scorecards: list[Scorecard] = Field(default_factory=list)
    load_order: list[LoadOrder] = Field(default_factory=list)
    table_plans: list[TableLoadStrategy] = Field(default_factory=list)
    ddl_sql: str = ""
    index_ddl_sql: str = ""
    comment_ddl_sql: str = ""
    erd_mermaid: str = ""
    cycle_warnings: list[str] = Field(default_factory=list)


class MultiTableAnalysisBundle(ContractModel):
    """다중 테이블 결정론적 분석 전체 번들(E1~E4 통합 최상위 계약)."""

    contract_version: str = CONTRACTS_VERSION
    purpose: Purpose
    tables: list[TableProfileBundle] = Field(default_factory=list)
    relations: MultiTableRelationAnalysis
    load_plan: MultiTableLoadPlan
    warnings: list[str] = Field(default_factory=list)


class TableLoadOutcome(ContractModel):
    """단일 테이블의 실제 DB 적재 결과 요약."""

    dataset_id: str
    target_table: str
    dataset_kind: DatasetKind
    source_name: str
    source_sha256: str | None = None
    schema_fingerprint: str
    increment_mode: IncrementMode
    rows_read: NonNegativeInt
    rows_loaded: NonNegativeInt
    rows_quarantined: NonNegativeInt
    skipped_duplicate_file: bool = False
    schema_drift_detected: bool = False
    masked_columns: list[str] = Field(default_factory=list)


class DbLoadResult(ContractModel):
    """실제 DB 적재(SQLite/DuckDB/PostgreSQL) 및 관리 테이블 기록 결과."""

    contract_version: str = CONTRACTS_VERSION
    batch_id: str
    loaded_at: str
    db_engine: str
    db_target: str
    status: str = Field(pattern="^(succeeded|partial|failed|skipped_duplicate)$")
    purpose: Purpose
    selected_candidate_id: str
    management_tables_created: list[str] = Field(default_factory=list)
    tables: list[TableLoadOutcome] = Field(default_factory=list)
    total_rows_read: NonNegativeInt
    total_rows_loaded: NonNegativeInt
    total_rows_quarantined: NonNegativeInt
    elapsed_seconds: float
    warnings: list[str] = Field(default_factory=list)


class FilingLoadStatus(str, Enum):
    """공시 하나를 저장한 결과."""

    LOADED = "loaded"
    SKIPPED = "skipped"
    FAILED = "failed"


class FilingLoadOutcome(ContractModel):
    """공시 원본(XBRL) ZIP 하나의 저장 결과 요약."""

    source: str | None = Field(default=None, description="받은 곳(opendart/sec)")
    filing_id: str | None = Field(default=None, description="접수번호")
    source_name: str = Field(description="ZIP 파일의 이름")
    status: FilingLoadStatus
    facts_loaded: NonNegativeInt = 0
    error_detail: str | None = Field(default=None, description="열지 못한 까닭")


class FilingLoadResult(DbLoadResult):
    """공시 원본(XBRL)을 저장한 배치의 결과."""

    filings: list[FilingLoadOutcome] = Field(description="공시마다의 결과")


class TableAndFilingLoadResult(DbLoadResult):
    """표 파일과 공시를 함께 저장한 결과. 표 파일의 배치에 공시의 배치를 덧붙인다."""

    filing_batch: FilingLoadResult = Field(description="공시를 저장한 배치의 결과")
