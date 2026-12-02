"""S8 의미 해석 — SemanticModel."""

from __future__ import annotations

from autoetl.contracts import ColumnMeaning, Evidence, IngestManifest, SemanticModel
from autoetl.core.context import AnalysisContext
from autoetl.core.naming_english import english_ident
from autoetl.core.stages import STUB_NOTE
from autoetl.core.stages.s00_ingest import source_names


def run(ctx: AnalysisContext, ingest: IngestManifest) -> SemanticModel:
    """첫 컬럼 하나에 미확정 의미만 남긴다(LLM 없음)."""
    sources = source_names(ingest)
    # `ColumnMeaning.column`은 원본 이름을 그대로 쓴다. `standard_name`만 계약이
    # 요구하는 ASCII 소문자 스네이크 표준 영문 이름으로 만든다.
    standard_used: set[str] = set()
    standard_name = english_ident(sources[0], kind="column", used=standard_used)
    return SemanticModel(
        business_domain=f"{STUB_NOTE}: 미확정",
        column_meanings=[
            ColumnMeaning(
                column=sources[0],
                meaning=f"{STUB_NOTE}: 미확정",
                standard_name=standard_name,
                evidence=[Evidence(ref="IngestManifest:columns", reason=STUB_NOTE)],
            )
        ],
        unresolved_columns=sources[1:],
        evidence=[Evidence(ref="IngestManifest", reason=STUB_NOTE)],
    )
