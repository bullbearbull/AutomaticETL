"""Part 2 (D1~D2) 원문 문서 인덱스·검색·표 SQL·EvidencePack 계약 모델."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from pydantic import Field, NonNegativeInt, PositiveInt

from autoetl.contracts.common import ContractModel
from autoetl.docindex.doc_type import DocumentType, DocumentTypeDetection

DOCINDEX_CONTRACT_VERSION = "0.1.0"
StartRestoreSource = Literal["original", "version_fallback"]


class IndexedDocument(ContractModel):
    """문서 인덱스에 등록된 단일 원본 문서 메타데이터."""

    doc_id: str
    source_path: str
    format: str
    sha256: str
    title: str
    page_count: PositiveInt
    section_count: NonNegativeInt = 0
    table_count: NonNegativeInt = 0


class IndexedProvisionVersion(ContractModel):
    """조항 문서 버전과 문서 단위 날짜 검토 여부."""

    doc_id: str
    version_insert_date_ms: int
    effective_start_date: str
    needs_review: bool


class IndexedProvision(ContractModel):
    """문서 인덱스에 보관된 조항과 적용 기간."""

    provision_id: str
    doc_id: str
    version_insert_date_ms: int
    seq: PositiveInt
    kind: str
    label: str
    title: str
    parent_id: str | None
    category_path: list[str]
    text: str
    text_sha256: str
    effective_start_date: str
    effective_end_date: str
    start_source: Literal["auto", "user", "insert"]
    end_source: Literal["auto", "user", "default"]
    needs_review: bool
    previous_provision_id: str | None = None


@dataclass(frozen=True)
class ProvisionDateEditResult:
    """The edited provision, changed review flags, and source of any start restoration."""

    provision: IndexedProvision
    review_changed_provision_ids: list[str]
    start_restore_source: StartRestoreSource | None = None


class ProvisionTreeNode(IndexedProvision):
    """하위 조항을 포함한 트리 노드."""

    children: list[ProvisionTreeNode] = Field(default_factory=list)


class IndexedProvisionReference(ContractModel):
    """저장된 조항 참조. 외부 또는 해소되지 않은 참조의 대상 ID는 없다."""

    from_id: str
    raw_text: str
    target_label: str
    target_id: str | None
    external_law: str | None


class SectionNode(ContractModel):
    """문서 목차(Outline) 트리의 단일 섹션 노드."""

    section_id: str
    doc_id: str
    source_path: str
    parent_section_id: str | None = None
    heading_level: NonNegativeInt = 0
    title: str
    section_path: list[str] = Field(default_factory=list)
    page_start: PositiveInt
    page_end: PositiveInt
    char_count: NonNegativeInt
    table_ids: list[str] = Field(default_factory=list)


class IndexedTableInfo(ContractModel):
    """문서 인덱스 안에 저장된 추출 표 메타데이터."""

    table_uid: str
    doc_id: str
    source_path: str
    table_id: str
    page: PositiveInt
    caption: str | None = None
    row_count: NonNegativeInt
    col_count: NonNegativeInt
    headers: list[str] = Field(default_factory=list)


class SectionContent(ContractModel):
    """청크 절단 없이 원문 전체를 반환하는 단일 섹션 내용."""

    section: SectionNode
    full_text: str
    tables: list[IndexedTableInfo] = Field(default_factory=list)


class TableQueryResult(ContractModel):
    """추출 표 대상 읽기 전용 DuckDB SQL 조회 결과."""

    table_uid: str
    source_path: str
    table_id: str
    page: PositiveInt
    columns: list[str] = Field(default_factory=list)
    rows: list[list[str]] = Field(default_factory=list)
    total_matched: NonNegativeInt
    truncated: bool = False
    sql_executed: str


class EvidenceHit(ContractModel):
    """질의에 매칭된 원문 섹션 근거 1건(출처·점수·원문 전체 포함)."""

    section_id: str
    doc_id: str
    source_path: str
    title: str
    section_path: list[str] = Field(default_factory=list)
    page_start: PositiveInt
    page_end: PositiveInt
    full_text: str
    bm25_score: float
    outline_boost: float = 0.0
    rerank_score: float | None = None
    final_score: float
    matched_terms: list[str] = Field(default_factory=list)
    table_ids: list[str] = Field(default_factory=list)


class EvidencePack(ContractModel):
    """에이전트·사용자에게 반환하는 원문 중심 근거 번들(VectorDB 미사용)."""

    contract_version: str = DOCINDEX_CONTRACT_VERSION
    query: str
    mode: str = Field(description="검색 모드('fts5_bm25' 또는 'fts5+onnx_rerank')")
    reranker_model: str | None = None
    floor_calibrated: bool = False
    elapsed_ms: float = Field(ge=0.0)
    total_candidates: NonNegativeInt = 0
    hits: list[EvidenceHit] = Field(default_factory=list)
    table_hits: list[IndexedTableInfo] = Field(default_factory=list)


class IndexedDocumentAnalysis(ContractModel):
    """선택한 문서 유형, 자동 판별 근거, 감지한 적용 날짜."""

    doc_type: DocumentType
    detection: DocumentTypeDetection
    detected_start_date: str | None
    detected_end_date: str | None
    needs_review: bool


class IndexBuildSummary(ContractModel):
    """문서 인덱스 구축 결과 요약."""

    contract_version: str = DOCINDEX_CONTRACT_VERSION
    db_path: str
    documents_indexed: NonNegativeInt
    documents_skipped: NonNegativeInt
    sections_indexed: NonNegativeInt
    tables_indexed: NonNegativeInt
    elapsed_seconds: float = Field(ge=0.0)
    warnings: list[str] = Field(default_factory=list)
    document_analyses: dict[str, IndexedDocumentAnalysis] = Field(
        default_factory=dict, exclude=True
    )
