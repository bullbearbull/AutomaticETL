"""Milestone E4: 다중 테이블 스키마 후보 생성·채점·시험 적재·위상 플랜·DDL/ERD/리포트 생성기.

전 과정이 100% 결정론적(0MB AI/LLM)이며, PostgreSQL DDL은 ``autoetl.core.ddl.postgres``의
``resolve_postgres_column_types`` + ``generate_ddl`` + ``verify_ddl``(sqlglot AST 재파싱 검증)을
통과하고, ``MultiTableContext``가 제공될 때 DuckDB 실제 시험 적재(변환·캐스팅·PK·FK 검증)를
거친 정직한 결과만 내보낸다.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from datetime import time as dt_time
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from duckdb import DuckDBPyConnection
from sqlglot import exp

from autoetl.adapters.detectors.builtin import EXCEL_SERIAL_MAX, EXCEL_SERIAL_MIN, parse_date_text
from autoetl.contracts import (
    ColumnClassification,
    ColumnMapping,
    ColumnOverride,
    ColumnProfile,
    ColumnRoleCategory,
    ColumnStats,
    CriterionScore,
    CrossTableForeignKey,
    DeduplicationRule,
    EmbeddedValueSource,
    IncrementMode,
    IndexRecommendation,
    LengthStats,
    LoadOrder,
    MaskingPolicy,
    MultiTableAnalysisBundle,
    MultiTableLoadPlan,
    MultiTableRelationAnalysis,
    NameStyle,
    NullHandling,
    NumericStats,
    PhysicalType,
    PrimaryKeyRecommendation,
    Purpose,
    RelationshipCardinality,
    SamplingMethod,
    SamplingPlan,
    SchemaCandidate,
    SchemaOverrideSpec,
    SchemaPattern,
    Scorecard,
    SemanticType,
    SensitivityAssignment,
    SensitivityLevel,
    SensitivityMap,
    StatsKind,
    StringSegment,
    StringSegmentKind,
    TableLoadStrategy,
    TableProfileBundle,
    TableSourceInfo,
    TableSourceKind,
    TargetColumn,
    TargetTable,
    TypeAssignment,
    ValidationSummary,
)
from autoetl.core.append_pieces import PieceLink, follow_pieces
from autoetl.core.context import RAW_TABLE, quote_identifier
from autoetl.core.ddl.postgres import (
    INT4_MAX,
    INT4_MIN,
    NUMERIC_LIMIT,
    build_column_comment_ddl,
    generate_ddl,
    resolve_postgres_column_types,
    verify_ddl,
)
from autoetl.core.embedded_values import (
    EMBEDDED_DETECTOR,
    ColumnKey,
    find_embedded_values,
    with_embedded_columns,
)
from autoetl.core.errors import InputError
from autoetl.core.naming import MAX_IDENT_BYTES, ascii_lower, original_ident
from autoetl.core.naming_english import english_ident
from autoetl.core.split_rules import is_split_rule
from autoetl.core.stages.s02_profile import DEFAULT_MISSING_MARKERS
from autoetl.core.stages.s03_types import CURRENCY_DECIMAL_SHAPE
from autoetl.core.stages.s07_sensitivity import detect_table_sensitivity, masking_recommendation
from autoetl.core.stored_tables import StoredTable

if TYPE_CHECKING:
    from autoetl.core.multi_context import MultiTableContext

_VARCHAR_LEN_RE = re.compile(r"^VARCHAR\((\d+)\)$", re.IGNORECASE)
_NUMERIC_PS_RE = re.compile(r"^NUMERIC\((\d+),\s*(\d+)\)$", re.IGNORECASE)

# 이전 버전이 쓰던 ASCII 전용 식별자 정리 규칙. 저장된 계약의 표·열 이름을
# 새 이름으로 이어 주는 별칭을 만들 때만 쓴다.
_LEGACY_CAMEL_RE = re.compile(r"([a-z0-9])([A-Z])")
_LEGACY_NON_IDENT_RE = re.compile(r"[^a-z0-9]+")

_KOREAN_DATE_RE = re.compile(r"^(\d{4})년\s*(\d{1,2})월\s*(\d{1,2})일$")
_KEY_INTEGER_RE = re.compile(r"[+-]?\d+")
_KEY_CURRENCY_SHAPE_RE = re.compile(CURRENCY_DECIMAL_SHAPE)
_KEY_CURRENCY_STRIP_RE = re.compile(r"[₩$원,\s]")

_PURPOSE_WEIGHTS: dict[Purpose, dict[str, float]] = {
    Purpose.OLTP: {
        "integrity": 0.30,
        "redundancy": 0.20,
        "fitness": 0.20,
        "extensibility": 0.15,
        "load_simplicity": 0.10,
        "storage_efficiency": 0.05,
    },
    Purpose.ANALYTICS: {
        "fitness": 0.30,
        "extensibility": 0.20,
        "integrity": 0.15,
        "storage_efficiency": 0.15,
        "load_simplicity": 0.10,
        "redundancy": 0.10,
    },
    Purpose.ARCHIVE: {
        "load_simplicity": 0.35,
        "integrity": 0.25,
        "storage_efficiency": 0.20,
        "fitness": 0.10,
        "redundancy": 0.05,
        "extensibility": 0.05,
    },
}

_SLOT_ROLE_KEEP = {
    ColumnRoleCategory.TEMPORAL,
    ColumnRoleCategory.CODE_IDENTIFIER,
    ColumnRoleCategory.CATEGORICAL_NOMINAL,
    ColumnRoleCategory.CATEGORICAL_ORDINAL,
}

_LEVEL_RANK = {
    SensitivityLevel.L0: 0,
    SensitivityLevel.L1: 1,
    SensitivityLevel.L2: 2,
    SensitivityLevel.L3: 3,
}


def _to_sql_ident(
    raw: str,
    *,
    used: set[str],
    fallback_prefix: str = "col",
    kind: Literal["table", "column"] = "column",
    name_style: NameStyle | str = NameStyle.ORIGINAL,
) -> str:
    """임의 칼럼/테이블명을 PostgreSQL 안전 식별자로 변환한다.

    기본값(``original``)은 ``original_ident``를 써서 한글 등 유니코드 문자를 그대로
    남긴다. ``english``이면 ``english_ident``로 사전·로마자 표기 영어 이름을 만든다.
    ``kind``가 ``"table"``이면 테이블 규칙(숫자 시작 시 ``t_``, 대체 이름 형식)을
    쓴다. ``used``는 이 함수가 직접 갱신해 이후 호출이 충돌을 피하게 한다.
    ``fallback_prefix``는 호환용으로 남겨 두었으며 두 이름 생성기의 대체 이름 규칙이
    우선한다.
    """
    del fallback_prefix  # 이름 생성기가 대체 이름을 결정한다.
    if NameStyle(name_style) is NameStyle.ENGLISH:
        return english_ident(raw, kind=kind, used=used)
    candidate = original_ident(raw, kind=kind, used=used)
    used.add(candidate)
    return candidate


def _reserve_ident(raw: str, *, used: set[str]) -> str:
    """이미 검증된 사용자 지정 이름을 그대로 예약하되 충돌하면 유일화한다.

    ``ColumnOverride.target_column``은 계약 검증(문자로 시작, 문자·숫자·밑줄,
    63바이트 이하)을 이미 통과했으므로 사용자가 고른 이름을 그대로 보존한다.
    SQLite·DuckDB와 호환되도록 ASCII 대문자만 소문자로 바꾼 뒤 이름이 같은 경우
    충돌로 판단하며, 충돌 시 원래 대소문자를 유지하면서 ``_2``, ``_3``, ... 접미사를
    붙인다.
    """
    taken = {ascii_lower(name) for name in used}
    candidate = raw
    suffix = 2
    while ascii_lower(candidate) in taken:
        tail = f"_{suffix}"
        max_base_bytes = MAX_IDENT_BYTES - len(tail.encode("utf-8"))
        base = raw.encode("utf-8")[:max_base_bytes].decode("utf-8", errors="ignore")
        candidate = f"{base}{tail}"
        suffix += 1
    used.add(candidate)
    return candidate


def surrogate_ident(
    name: str, *, used: set[str], stored: StoredTable | None, name_style: NameStyle | str
) -> str:
    """자동 번호 열의 DB 이름을 정한다. 이미 있는 표의 열을 가리키면 저장된 이름을 그대로 쓴다."""
    if stored is not None and name in stored.types:
        return _reserve_ident(name, used=used)
    return _to_sql_ident(name, used=used, fallback_prefix="id", name_style=name_style)


def chosen_column_names(overrides: SchemaOverrideSpec | None) -> dict[str, dict[str, str]]:
    """사용자가 고른 DB 열 이름을 `{표: {원본 열: 이름}}`으로 모은다."""
    chosen: dict[str, dict[str, str]] = {}
    for ov in overrides.columns if overrides is not None else ():
        if ov.target_column:
            chosen.setdefault(ov.table, {})[ov.source_column] = ov.target_column
    return chosen


def planned_column_names(
    bundle: TableProfileBundle,
    chosen: Mapping[str, str],
    *,
    used: set[str],
    stored: StoredTable | None,
    name_style: NameStyle | str,
) -> dict[str, str]:
    """원본 열마다 DB에 쓸 이름을 정한다.

    ``chosen``은 사용자가 고른 이름이고 ``used``에는 자동 번호 열처럼 먼저 차지한 이름이 들어
    있다. 이미 있는 표에 DB가 같은 열로 보는 이름이 있으면 저장된 이름을 그대로 쓴다.
    """
    mapping: dict[str, str] = {}
    # 사용자가 명시적으로 지정한 영문 컬럼명을 우선 배정해 불필요한 _2 접미 충돌을 방지한다.
    for col_info in bundle.ingest.columns:
        if col_info.name in chosen:
            mapping[col_info.name] = _reserve_ident(chosen[col_info.name], used=used)
    for col_info in bundle.ingest.columns:
        if col_info.name in mapping:
            continue
        mapping[col_info.name] = _to_sql_ident(
            col_info.name,
            used=used,
            fallback_prefix=f"c{col_info.index}",
            name_style=name_style,
        )
    if stored is None:
        return mapping
    return {source: stored.column(name) or name for source, name in mapping.items()}


def _legacy_sql_ident(raw: str, *, used: set[str], fallback_prefix: str) -> str:
    """이전 버전의 ASCII 전용 식별자 변환 규칙을 그대로 재현한다.

    저장된 계약이 참조하는 옛 표·열 이름을 찾기 위한 별칭 계산에만 쓴다.
    """
    step1 = _LEGACY_CAMEL_RE.sub(r"\1_\2", raw.strip()).lower()
    cleaned = _LEGACY_NON_IDENT_RE.sub("_", step1).strip("_")
    if not cleaned:
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:6]
        cleaned = f"{fallback_prefix}_{digest}"
    elif not cleaned[0].isalpha():
        cleaned = f"{fallback_prefix}_{cleaned}"
    cleaned = cleaned[:52].rstrip("_")
    if not cleaned or not cleaned[0].isalpha():
        cleaned = f"{fallback_prefix}_0"

    candidate = cleaned
    suffix = 2
    while candidate in used:
        candidate = f"{cleaned[:48]}_{suffix}"
        suffix += 1
    used.add(candidate)
    return candidate


def _legacy_table_ident(raw: str, *, index: int, used: set[str]) -> str:
    """이전 버전의 표 이름 정리 규칙(ASCII 전용, ``table_N`` 대체)을 재현한다."""
    cleaned = "".join(ch if ch.isascii() and ch.isalnum() else "_" for ch in raw.lower())
    parts = [part for part in cleaned.split("_") if part]
    base = "_".join(parts)
    if not base or not base[0].isalpha():
        base = f"table_{index + 1}"
    base = base[:54].rstrip("_") or f"table_{index + 1}"

    candidate = base
    suffix = 2
    while candidate in used:
        candidate = f"{base}_{suffix}"
        suffix += 1
    used.add(candidate)
    return candidate


def _legacy_raw_table_names(source: TableSourceInfo) -> list[str]:
    """옛 표 이름을 계산할 때 쓰던 원본 표시명 후보를 돌려준다."""
    if source.source_kind in {TableSourceKind.CSV, TableSourceKind.TSV}:
        return [Path(source.display_name).stem]
    if source.source_kind is TableSourceKind.XLSX_SHEET:
        sheet = source.display_name.removeprefix(f"{source.source_path}::")
        stem = Path(source.source_path).stem
        # 단일 XLSX 모드에서는 시트 이름만, 여러 파일 모드에서는 파일명이 붙는다.
        return [sheet, f"{stem}_{sheet}"]
    return [source.display_name]


def _slot_table_names(
    bundles: Sequence[TableProfileBundle],
    make: Callable[[str, int, set[str]], str],
) -> list[list[str]]:
    """표마다 같은 슬롯의 원본 이름 후보를 ``make``로 변환한 이름 목록을 만든다.

    모든 표를 같은 방식(단일 파일/다중 파일)으로 계산하며, 후보가 여러 개면
    각각의 이름 목록을 따로 만든다. 후보 슬롯과 유일화 순서는 이름 방식과
    무관하게 같다.
    """
    variants: list[list[str]] = [[] for _ in bundles]
    candidate_count = max((len(_legacy_raw_table_names(b.source)) for b in bundles), default=0)
    for slot in range(candidate_count):
        used: set[str] = set()
        for index, bundle in enumerate(bundles):
            raws = _legacy_raw_table_names(bundle.source)
            raw = raws[slot] if slot < len(raws) else raws[0]
            candidate = make(raw, index, used)
            used.add(candidate)
            variants[index].append(candidate)
    return variants


def _legacy_table_names(bundles: Sequence[TableProfileBundle]) -> list[list[str]]:
    """표마다 이전 버전이 만들었을 표 이름 별칭 후보를 계산한다."""
    return _slot_table_names(
        bundles, lambda raw, index, used: _legacy_table_ident(raw, index=index, used=used)
    )


def _original_style_table_names(bundles: Sequence[TableProfileBundle]) -> list[list[str]]:
    """표마다 `original` 이름 방식이 만들었을 표 이름 별칭 후보를 재현한다.

    `english` 방식에서도 원본 방식 이름을 별칭으로 받기 위해 쓴다.
    """
    return _slot_table_names(
        bundles, lambda raw, _index, used: original_ident(raw, kind="table", used=used)
    )


def _english_style_table_names(bundles: Sequence[TableProfileBundle]) -> list[list[str]]:
    """표마다 `english` 이름 방식이 만들었을 표 이름 별칭 후보를 재현한다."""
    return _slot_table_names(
        bundles, lambda raw, _index, used: english_ident(raw, kind="table", used=used)
    )


def _is_legacy_unicode_kept_char(ch: str) -> bool:
    """이전 `naming._is_kept_char`처럼 한글·ASCII 글자·숫자만 남긴다."""
    if ch.isascii() and ch.isalnum():
        return True
    code = ord(ch)
    return 0xAC00 <= code <= 0xD7A3 or 0x1100 <= code <= 0x11FF or 0x3130 <= code <= 0x318F


def _truncate_utf8(text: str, limit: int) -> str:
    if len(text.encode("utf-8")) <= limit:
        return text
    budget = limit
    kept: list[str] = []
    for ch in text:
        size = len(ch.encode("utf-8"))
        if size > budget:
            break
        kept.append(ch)
        budget -= size
    return "".join(kept)


def _legacy_unicode_ident(raw: str, *, kind: Literal["table", "column"], used: set[str]) -> str:
    """영문자 아닌 유니코드 글자를 `_`로 바꾸던 옛 원본 이름 규칙을 재현한다."""
    split: list[str] = []
    for index, ch in enumerate(raw):
        if "A" <= ch <= "Z":
            prev = raw[index - 1] if index > 0 else ""
            nxt = raw[index + 1] if index + 1 < len(raw) else ""
            if (
                ("a" <= prev <= "z")
                or ("0" <= prev <= "9")
                or (("A" <= prev <= "Z") and ("a" <= nxt <= "z"))
            ):
                split.append("_")
            split.append(ch.lower())
        else:
            split.append(ch)
    replaced = "".join(ch if _is_legacy_unicode_kept_char(ch) else "_" for ch in "".join(split))
    parts = [part for part in replaced.split("_") if part]
    cleaned = "_".join(parts)
    if not cleaned:
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:6]
        cleaned = f"table_{digest}" if kind == "table" else f"c{digest}"
    elif not cleaned[0].isalpha():
        cleaned = f"{'t' if kind == 'table' else 'c'}_{cleaned}"

    base = _truncate_utf8(cleaned, MAX_IDENT_BYTES).rstrip("_")
    taken = {ascii_lower(name) for name in used}
    candidate = base
    suffix = 2
    while ascii_lower(candidate) in taken:
        tail = f"_{suffix}"
        trimmed = _truncate_utf8(base, MAX_IDENT_BYTES - len(tail)).rstrip("_")
        if not trimmed:
            digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:6]
            trimmed = _truncate_utf8(
                f"table_{digest}" if kind == "table" else f"c{digest}",
                MAX_IDENT_BYTES - len(tail),
            )
        candidate = f"{trimmed}{tail}"
        suffix += 1
    return candidate


def _legacy_unicode_table_names(bundles: Sequence[TableProfileBundle]) -> list[list[str]]:
    """표마다 한글·ASCII만 남기던 옛 원본 이름 방식의 별칭 후보를 재현한다."""
    return _slot_table_names(
        bundles, lambda raw, _index, used: _legacy_unicode_ident(raw, kind="table", used=used)
    )


def _legacy_sql_columns(bundle: TableProfileBundle) -> dict[str, str]:
    used: set[str] = set()
    return {
        col.name: _legacy_sql_ident(col.name, used=used, fallback_prefix=f"c{col.index}")
        for col in bundle.ingest.columns
    }


def _original_style_columns(bundle: TableProfileBundle) -> dict[str, str]:
    used: set[str] = set()
    mapping: dict[str, str] = {}
    for col in bundle.ingest.columns:
        candidate = original_ident(col.name, kind="column", used=used)
        used.add(candidate)
        mapping[col.name] = candidate
    return mapping


def _english_style_columns(bundle: TableProfileBundle) -> dict[str, str]:
    used: set[str] = set()
    return {
        col.name: english_ident(col.name, kind="column", used=used) for col in bundle.ingest.columns
    }


def _legacy_unicode_columns(bundle: TableProfileBundle) -> dict[str, str]:
    used: set[str] = set()
    mapping: dict[str, str] = {}
    for col in bundle.ingest.columns:
        candidate = _legacy_unicode_ident(col.name, kind="column", used=used)
        used.add(candidate)
        mapping[col.name] = candidate
    return mapping


@dataclass(frozen=True)
class ProtectionNameAliases:
    """현재 대상 표·열 이름에서 같은 원본을 가리키던 이전 이름 후보."""

    tables: dict[str, set[str]]
    columns: dict[tuple[str, str], set[str]]


def protection_name_aliases(
    bundles: Sequence[TableProfileBundle],
    table_plans: Sequence[TableLoadStrategy],
) -> ProtectionNameAliases:
    """적재 계획의 표·열마다 보호 이력을 이어 볼 이전 이름 별칭을 모은다."""
    current_table = {tp.source_table: tp.target_table for tp in table_plans}
    plan_by_source = {tp.source_table: tp for tp in table_plans}
    tables: dict[str, set[str]] = {}
    columns: dict[tuple[str, str], set[str]] = {}

    table_variants = [
        _legacy_table_names(bundles),
        _original_style_table_names(bundles),
        _english_style_table_names(bundles),
        _legacy_unicode_table_names(bundles),
    ]
    for variants in table_variants:
        for index, bundle in enumerate(bundles):
            target = current_table.get(bundle.source.table_name, bundle.source.table_name)
            for alias in variants[index]:
                if alias != target:
                    tables.setdefault(target, set()).add(alias)

    column_variants = [
        _legacy_sql_columns,
        _original_style_columns,
        _english_style_columns,
        _legacy_unicode_columns,
    ]
    for bundle in bundles:
        plan = plan_by_source.get(bundle.source.table_name)
        if plan is None:
            continue
        source_to_targets: dict[str, list[str]] = {}
        for mapping in plan.column_mappings:
            # 글에서 떼어 낸 열은 원본 열의 이전 이름을 물려받지 않는다.
            if mapping.source_column == "__surrogate__" or is_split_rule(mapping.transform):
                continue
            source_to_targets.setdefault(mapping.source_column, []).append(mapping.target_column)
        variant_maps = [maker(bundle) for maker in column_variants]
        for source_column, targets in source_to_targets.items():
            for variant in variant_maps:
                column_alias = variant.get(source_column)
                if column_alias is None:
                    continue
                for target in targets:
                    if column_alias != target:
                        columns.setdefault((plan.target_table, target), set()).add(column_alias)

    return ProtectionNameAliases(tables=tables, columns=columns)


def _decimal_precision_scale(
    stat: ColumnStats | None,
    assignment: TypeAssignment | None = None,
) -> tuple[int | None, int | None]:
    if assignment is not None and assignment.precision is not None and assignment.scale is not None:
        return (assignment.precision, assignment.scale)
    if stat is None or stat.numeric is None:
        return (None, None)
    num = stat.numeric
    max_abs = max(abs(num.minimum), abs(num.maximum))
    int_digits = len(str(int(max_abs))) if max_abs >= 1 else 1
    raw_scale = min(max(num.max_decimal_digits, 0), NUMERIC_LIMIT - 1)
    scale = min(raw_scale, max(0, NUMERIC_LIMIT - int_digits)) if int_digits <= NUMERIC_LIMIT else 0
    precision = min(max(int_digits + scale, scale + 1), NUMERIC_LIMIT)
    return (precision, scale)


def _select_acyclic_fks(
    relations: MultiTableRelationAnalysis,
) -> tuple[list[CrossTableForeignKey], list[str]]:
    """부모 단일 PK를 가리키는 FK 중 순환 없는 집합만 결정론적으로 채택한다."""
    warnings: list[str] = []
    valid: list[CrossTableForeignKey] = []
    for fk in relations.foreign_keys:
        parent_pk = relations.primary_keys.get(fk.parent_table)
        if parent_pk is None or parent_pk.recommend_surrogate:
            continue
        if len(fk.parent_columns) != 1 or parent_pk.columns != fk.parent_columns:
            continue
        if fk.child_table == fk.parent_table:
            continue
        valid.append(fk)

    # 신뢰도·포함률·커버리지 순으로 수락하며 순환 여부를 DFS로 판정한다.
    valid.sort(
        key=lambda f: (
            f.confidence,
            f.inclusion_rate,
            f.parent_coverage,
            f.child_slot_name is None,
            f.child_table,
            f.parent_table,
        ),
        reverse=True,
    )

    adj: dict[str, set[str]] = {}
    accepted: list[CrossTableForeignKey] = []

    def _has_path(src: str, dst: str) -> bool:
        stack = [src]
        visited: set[str] = set()
        while stack:
            cur = stack.pop()
            if cur == dst:
                return True
            if cur in visited:
                continue
            visited.add(cur)
            stack.extend(adj.get(cur, ()))
        return False

    for fk in valid:
        # child -> parent 간선 추가 시 parent -> ... -> child 경로가 이미 있으면 순환
        if _has_path(fk.parent_table, fk.child_table):
            warnings.append(
                f"순환 FK 방지를 위해 `{fk.child_table}.{fk.child_columns[0]}` → "
                f"`{fk.parent_table}.{fk.parent_columns[0]}` 제약은 제외했다."
            )
            continue
        adj.setdefault(fk.child_table, set()).add(fk.parent_table)
        accepted.append(fk)

    return accepted, warnings


def _planned_links(
    relations: MultiTableRelationAnalysis, protected_sources: Collection[ColumnKey]
) -> tuple[list[CrossTableForeignKey], list[str]]:
    """보호한 원본에서 떼어 낸 조각의 연결을 뺀 뒤 순환 없는 FK를 고른다."""
    if protected_sources:
        relations = relations.model_copy(
            update={
                "foreign_keys": [
                    fk
                    for fk in relations.foreign_keys
                    if fk.child_slot_name is None
                    or (fk.child_table, fk.child_columns[0]) not in protected_sources
                ]
            }
        )
    return _select_acyclic_fks(relations)


def _key_columns(
    relations: MultiTableRelationAnalysis, links: Sequence[CrossTableForeignKey]
) -> set[ColumnKey]:
    keys = {
        (table, column)
        for table, pk in relations.primary_keys.items()
        if not pk.recommend_surrogate
        for column in pk.columns
    }
    keys.update((fk.child_table, fk.child_columns[0]) for fk in links if fk.child_slot_name is None)
    return keys


def planned_key_columns(
    relations: MultiTableRelationAnalysis, protected_sources: Collection[ColumnKey]
) -> set[ColumnKey]:
    """적재 계획이 키로 쓰는 원본 열(대표 키와 다른 표를 직접 가리키는 열)을 돌려준다.

    키 열은 일부만 가리면 서로 다른 값이 겹칠 수 있어 ``hash``로만 보호한다.
    ``protected_sources``는 ``mask``나 ``hash``로 보호할 원본 열이다. 보호한 열에서 떼어 낸
    조각은 다른 표와 잇지 않으므로 어떤 연결이 남는지에 영향을 준다.
    """
    links, _ = _planned_links(relations, protected_sources)
    return _key_columns(relations, links)


@dataclass(frozen=True)
class _ProtectionScope:
    """보호 정책이 실제로 닿는 범위."""

    links: list[CrossTableForeignKey]
    cycle_warnings: list[str]
    # 떼어 낸 조각을 따로 저장하지 않을 원본 열
    sealed_sources: set[ColumnKey]
    # 가린 열의 값이 들어 있어 함께 해시할 글 열
    linked_texts: set[ColumnKey]


def _protection_scope(
    relations: MultiTableRelationAnalysis,
    masking: Mapping[ColumnKey, MaskingPolicy],
    embedded: Mapping[ColumnKey, Collection[ColumnKey]],
) -> _ProtectionScope:
    protected = {key for key, policy in masking.items() if policy is not MaskingPolicy.NONE}
    links, cycle_warnings = _planned_links(relations, protected)
    # 슬롯은 원본 키를 참조하는 말단이므로 직접 FK만으로 원본 열의 해시 전파를 알 수 있다.
    parents = {
        (fk.child_table, fk.child_columns[0]): (fk.parent_table, fk.parent_columns[0])
        for fk in links
        if fk.child_slot_name is None
    }
    hash_requests = {key for key, policy in masking.items() if policy is MaskingPolicy.HASH}
    # 키 열의 `mask`는 적용하지 않으므로 그 값은 바뀌지 않는다.
    masked = protected - hash_requests - _key_columns(relations, links)

    linked_texts: set[ColumnKey] = set()
    while True:
        hash_roots = {_key_root(key, parents) for key in hash_requests | linked_texts}
        hashed_keys = {
            key
            for key in parents.keys() | set(parents.values())
            if _key_root(key, parents) in hash_roots
        }
        changed = masked | hash_requests | linked_texts | hashed_keys
        texts = {
            text
            for text, sources in embedded.items()
            if text not in protected and text not in changed and not changed.isdisjoint(sources)
        }
        if not texts:
            break
        linked_texts |= texts

    sealed_sources = (protected | hashed_keys) - linked_texts
    return _ProtectionScope(
        links=[
            fk
            for fk in links
            if fk.child_slot_name is None
            or (fk.child_table, fk.child_columns[0]) not in sealed_sources
        ],
        cycle_warnings=cycle_warnings,
        sealed_sources=sealed_sources,
        linked_texts=linked_texts,
    )


def _with_text_hashes(
    overrides: SchemaOverrideSpec, texts: Collection[ColumnKey]
) -> SchemaOverrideSpec:
    columns = [
        ov.model_copy(update={"masking": MaskingPolicy.HASH})
        if (ov.table, ov.source_column) in texts
        else ov
        for ov in overrides.columns
    ]
    listed = {(ov.table, ov.source_column) for ov in columns}
    columns.extend(
        ColumnOverride(table=table, source_column=column, masking=MaskingPolicy.HASH)
        for table, column in sorted(set(texts) - listed)
    )
    return overrides.model_copy(update={"columns": columns})


def _has_indirect_path(
    direct_adj: Mapping[str, set[str]],
    src: str,
    dst: str,
) -> bool:
    """직접 FK 그래프에서 `src -> ... -> dst` 경로가 존재하는지 확인한다."""
    stack = list(direct_adj.get(src, ()))
    visited: set[str] = set()
    while stack:
        cur = stack.pop()
        if cur == dst:
            return True
        if cur in visited:
            continue
        visited.add(cur)
        stack.extend(direct_adj.get(cur, ()))
    return False


@dataclass(frozen=True)
class _BuiltCandidate:
    candidate: SchemaCandidate
    # (target_table, target_col) -> transform metadata
    transforms: dict[tuple[str, str], str]
    # (target_table, target_col) -> (source_column, regex_pattern, capture_group)
    slot_extract_specs: dict[tuple[str, str], tuple[str, str, int]]
    # 표본에서 이미 빈칸이나 규칙에 맞지 않는 값이 나온 슬롯 (target_table, target_col)
    partial_slots: set[tuple[str, str]]
    # 앞서 만든 표에 떼어 둔 열이라, 맞지 않는 값은 비우고 저장하는 슬롯 (target_table, target_col)
    followed_slots: set[tuple[str, str]]
    # target_table -> source_table
    source_table_map: dict[str, str]
    # target_table -> surrogate key used?
    surrogate_tables: set[str]
    # dropped derived columns per table (for reporting)
    omitted_derivations: dict[str, list[str]]
    # analytics partition deferred notes per table
    partition_notes: dict[str, list[str]]
    # decomposed string slot columns count
    materialized_slot_count: int
    # target_table -> {source_column: MaskingPolicy}
    column_masking: dict[str, dict[str, MaskingPolicy]]
    skipped_key_masking: dict[str, dict[str, MaskingPolicy]]
    propagated_key_hashes: dict[str, list[str]]
    # target_table -> [target_column, ...] explicitly confirmed UNIQUE by user
    confirmed_unique_cols: dict[str, list[str]]


def _materializable_slots(
    cls: ColumnClassification,
    row_count: int,
    slot_fk_names: set[str],
) -> list[StringSegment]:
    """규칙 문자열에서 대상 테이블 컬럼으로 구체화할 가치가 있는 가변 슬롯을 고른다."""
    if cls.string_pattern is None:
        return []
    variable_slots = [
        seg
        for seg in cls.string_pattern.segments
        if seg.kind is StringSegmentKind.SLOT and seg.slot_name is not None
    ]
    out: list[StringSegment] = []
    for seg in variable_slots:
        assert seg.slot_name is not None
        if seg.slot_name in slot_fk_names:
            out.append(seg)
            continue
        # 단일 가변 슬롯이 사실상 원본 식별자와 1:1 대응(예: 'C000161'의 '000161')이면
        # 중복 컬럼을 늘릴 실익이 없으므로 구체화하지 않는다.
        if (
            len(variable_slots) == 1
            and row_count > 0
            and seg.unique_count >= max(1, int(row_count * 0.95))
        ):
            continue
        if (
            seg.slot_category in _SLOT_ROLE_KEEP
            and seg.unique_count >= 2
            and (seg.slot_category is ColumnRoleCategory.TEMPORAL or seg.unique_count < row_count)
        ):
            out.append(seg)
    return out


def _build_candidate(
    candidate_id: str,
    pattern: SchemaPattern,
    rationale: str,
    bundles: Sequence[TableProfileBundle],
    relations: MultiTableRelationAnalysis,
    scope: _ProtectionScope,
    *,
    decompose_strings: bool,
    omit_derivations: bool,
    analytics_mode: bool,
    overrides: SchemaOverrideSpec | None = None,
    name_style: NameStyle | str = NameStyle.ORIGINAL,
    stored_tables: Mapping[str, StoredTable] | None = None,
) -> _BuiltCandidate:
    """단일 후보 SchemaCandidate와 변환/원본 매핑 메타데이터를 결정론적으로 조립한다."""
    acyclic_fks = scope.links
    pk_map = relations.primary_keys
    override_by_col: dict[tuple[str, str], ColumnOverride] = (
        {(ov.table, ov.source_column): ov for ov in overrides.columns}
        if overrides is not None
        else {}
    )
    records_slots = overrides is None or overrides.include_management_tables
    chosen_names = chosen_column_names(overrides)
    stored_by_name = stored_tables or {}

    # 테이블별 원본 컬럼명 -> SQL 식별자 맵을 먼저 확정(FK가 부모 SQL 컬럼명을 참조해야 함)
    col_sql_map: dict[str, dict[str, str]] = {}
    used_cols_by_table: dict[str, set[str]] = {}
    for bundle in bundles:
        t_name = bundle.source.table_name
        used: set[str] = set()
        pk_rec = pk_map.get(t_name)
        if pk_rec is not None and pk_rec.recommend_surrogate and pk_rec.surrogate_column_name:
            surrogate_ident(
                pk_rec.surrogate_column_name,
                used=used,
                stored=stored_by_name.get(t_name),
                name_style=name_style,
            )
        col_sql_map[t_name] = planned_column_names(
            bundle,
            chosen_names.get(t_name, {}),
            used=used,
            stored=stored_by_name.get(t_name),
            name_style=name_style,
        )
        used_cols_by_table[t_name] = used

    # 부모 PK 물리 타입 조회용 맵
    parent_pk_phys: dict[tuple[str, str], PhysicalType] = {}
    for bundle in bundles:
        t_name = bundle.source.table_name
        type_by_col = {t.column: t.physical_type for t in bundle.types}
        for col_name, phys in type_by_col.items():
            parent_pk_phys[(t_name, col_name)] = phys

    # 직접 FK 그래프와 슬롯 FK 필터링
    direct_fk_by_col: dict[tuple[str, str], CrossTableForeignKey] = {}
    direct_adj: dict[str, set[str]] = {}
    for fk in acyclic_fks:
        if fk.child_slot_name is None:
            direct_fk_by_col[(fk.child_table, fk.child_columns[0])] = fk
            direct_adj.setdefault(fk.child_table, set()).add(fk.parent_table)

    slot_fk_by_key: dict[tuple[str, str, str], CrossTableForeignKey] = {}
    for fk in acyclic_fks:
        if fk.child_slot_name is None:
            continue
        # OLTP 모드에서 직접 FK 경로(예: transactions -> accounts -> branches)로 이미
        # 도달 가능한 조상 테이블로의 이행적(transitive) 슬롯 FK는 3NF 정규화를 위해 생략한다.
        if not analytics_mode and _has_indirect_path(direct_adj, fk.child_table, fk.parent_table):
            continue
        slot_fk_by_key[(fk.child_table, fk.child_columns[0], fk.child_slot_name)] = fk

    guarded_texts = scope.sealed_sources | scope.linked_texts
    slot_links = {
        key: PieceLink(
            f"{fk.parent_table}({col_sql_map[fk.parent_table][fk.parent_columns[0]]})",
            parent_pk_phys[(fk.parent_table, fk.parent_columns[0])],
        )
        for key, fk in slot_fk_by_key.items()
    }

    referenced_parents: set[str] = {fk.parent_table for fk in direct_fk_by_col.values()}
    if decompose_strings:
        referenced_parents.update(fk.parent_table for fk in slot_fk_by_key.values())

    tables: list[TargetTable] = []
    transforms: dict[tuple[str, str], str] = {}
    slot_extract_specs: dict[tuple[str, str], tuple[str, str, int]] = {}
    partial_slots: set[tuple[str, str]] = set()
    followed_slots: set[tuple[str, str]] = set()
    source_table_map: dict[str, str] = {}
    surrogate_tables: set[str] = set()
    omitted_derivations: dict[str, list[str]] = {}
    partition_notes: dict[str, list[str]] = {}
    partition_choices: dict[str, list[str]] = {}
    column_masking: dict[str, dict[str, MaskingPolicy]] = {}
    skipped_key_masking: dict[str, dict[str, MaskingPolicy]] = {}
    confirmed_unique_cols: dict[str, list[str]] = {}
    materialized_slot_count = 0

    for bundle in bundles:
        t_name = bundle.source.table_name
        source_table_map[t_name] = t_name
        table_pk: PrimaryKeyRecommendation | None = pk_map.get(t_name)
        pk_set = set(table_pk.columns) if table_pk is not None else set()
        cls_by_col = {c.column: c for c in bundle.classifications}
        prof_by_col = {p.column: p for p in bundle.profiles}
        stat_by_col = {s.column: s for s in bundle.stats}
        assign_by_col = {t.column: t for t in bundle.types}
        rel_graph = relations.table_relations.get(t_name)
        stored = stored_by_name.get(t_name)

        # 정규화 후보(C2)에서는 PK/FK에 속하지 않는 정확한 산술 파생 컬럼을 생략(뷰/계산식 위임).
        # 이어서 저장할 표에 이미 있는 열은 빼지 않는다. 빼면 고친 행에 바뀌기 전 값이 남는다.
        derived_drop: set[str] = set()
        if omit_derivations and rel_graph is not None:
            for d in rel_graph.derivations:
                if (
                    d.target not in pk_set
                    and (t_name, d.target) not in direct_fk_by_col
                    and (stored is None or col_sql_map[t_name][d.target] not in stored.types)
                ):
                    derived_drop.add(d.target)
                    omitted_derivations.setdefault(t_name, []).append(f"{d.target} ({d.rule_hint})")

        target_cols: list[TargetColumn] = []
        used_cols = set(used_cols_by_table[t_name])
        if stored is not None:
            used_cols.update(stored.pieces)

        # 1. 자연 PK가 없으면 BIGINT GENERATED ALWAYS AS IDENTITY 서로게이트 PK를 첫 컬럼으로 추가
        if table_pk is not None and table_pk.recommend_surrogate:
            raw_surr = table_pk.surrogate_column_name or f"{t_name}_id"
            surr_sql = surrogate_ident(raw_surr, used=set(), stored=stored, name_style=name_style)
            if surr_sql in col_sql_map[t_name].values():
                surr_sql = _to_sql_ident(
                    f"{t_name}_surrogate_id", used=used_cols, name_style=name_style
                )
            surrogate_tables.add(t_name)
            target_cols.append(
                TargetColumn(
                    name=surr_sql,
                    physical_type=PhysicalType.INTEGER,
                    source_columns=["__surrogate__"],
                    nullable=False,
                    is_primary_key=True,
                    is_identity=True,
                    description="자연 PK 부재로 자동 생성되는 서로게이트 IDENTITY PK",
                )
            )
            transforms[(t_name, surr_sql)] = "generated_always_as_identity"

        # 2. 원본 컬럼 매핑
        index_cols: list[str] = []

        for src_col in bundle.ingest.columns:
            col_name = src_col.name
            if col_name in derived_drop:
                continue

            sql_col = col_sql_map[t_name][col_name]
            cls = cls_by_col[col_name]
            prof = prof_by_col[col_name]
            stat = stat_by_col.get(col_name)
            t_assign = assign_by_col[col_name]
            ov = override_by_col.get((t_name, col_name))

            is_pk = col_name in pk_set and not (
                table_pk is not None and table_pk.recommend_surrogate
            )
            direct_fk = direct_fk_by_col.get((t_name, col_name))
            phys = cls.physical_type

            fk_spec: str | None = None
            transform = _default_transform(cls, t_assign)

            if direct_fk is not None:
                p_table = direct_fk.parent_table
                p_col_src = direct_fk.parent_columns[0]
                p_col_sql = col_sql_map[p_table][p_col_src]
                p_phys = parent_pk_phys[(p_table, p_col_src)]
                if phys is not p_phys:
                    phys = p_phys
                    transform = f"cast_to_{p_phys.value}"
                fk_spec = f"{p_table}({p_col_sql})"

            key_hash: tuple[PhysicalType, bool] | None = None
            if ov is not None and ov.masking is not MaskingPolicy.NONE:
                if not is_pk and direct_fk is None:
                    phys = PhysicalType.STRING
                    transform = f"pii_{ov.masking.value}"
                    column_masking.setdefault(t_name, {})[col_name] = ov.masking
                    # 이번 파일만 보면 키가 아니어도, 앞서 키로 해시해 저장한 열은 그때와 같은
                    # 방식으로 해시해야 이어진 표의 값과 맞는다.
                    if ov.masking is MaskingPolicy.HASH and stored is not None:
                        key_hash = stored.key_hashes.get(sql_col)
                elif ov.masking is MaskingPolicy.MASK:
                    skipped_key_masking.setdefault(t_name, {})[col_name] = ov.masking

            if ov is not None and ov.unique is True:
                uq_list = confirmed_unique_cols.setdefault(t_name, [])
                if sql_col not in uq_list:
                    uq_list.append(sql_col)

            prec: int | None = None
            scale: int | None = None
            if phys is PhysicalType.DECIMAL:
                prec, scale = _decimal_precision_scale(stat, t_assign)

            nullable = False if is_pk else (prof.missing_count > 0)
            desc_parts = [f"유형: {cls.category.value}"]
            if sql_col != col_name:
                desc_parts.append(f"원본: {col_name}")
            if cls.string_pattern is not None:
                desc_parts.append(f"패턴: {cls.string_pattern.template}")
            applied_masking = column_masking.get(t_name, {}).get(col_name)
            if applied_masking is not None:
                desc_parts.append(f"개인정보보호: {applied_masking.value}")

            target_cols.append(
                TargetColumn(
                    name=sql_col,
                    physical_type=phys,
                    precision=prec,
                    scale=scale,
                    source_columns=[col_name],
                    nullable=nullable,
                    is_primary_key=is_pk,
                    foreign_key=fk_spec,
                    key_hash_source_type=key_hash[0] if key_hash is not None else None,
                    key_hash_currency=key_hash is not None and key_hash[1],
                    description=" · ".join(desc_parts),
                )
            )
            transforms[(t_name, sql_col)] = transform

            if fk_spec is not None and sql_col not in index_cols:
                index_cols.append(sql_col)
            if (
                analytics_mode
                and cls.category is ColumnRoleCategory.TEMPORAL
                and not nullable
                and (ov is None or ov.masking is MaskingPolicy.NONE)
            ):
                partition_choices.setdefault(t_name, []).append(sql_col)
            if (
                analytics_mode
                and cls.category
                in {
                    ColumnRoleCategory.TEMPORAL,
                    ColumnRoleCategory.CATEGORICAL_NOMINAL,
                    ColumnRoleCategory.CATEGORICAL_ORDINAL,
                }
                and sql_col not in index_cols
            ):
                index_cols.append(sql_col)

            # 앞서 만든 표에 떼어 둔 열은 그때 적어 둔 규칙으로 채운다.
            segments = cls.string_pattern.segments if cls.string_pattern is not None else []
            followed = follow_pieces(
                stored,
                sql_col,
                col_name,
                {
                    seg.extract_sql_hint: slot_links.get((t_name, col_name, seg.slot_name or ""))
                    for seg in segments
                    if seg.extract_sql_hint is not None
                },
                guarded=(t_name, col_name) in guarded_texts,
                taken=col_sql_map[t_name].values(),
            )
            for piece, rule in followed.columns:
                target_cols.append(piece)
                transforms[(t_name, piece.name)] = rule.text
                slot_extract_specs[(t_name, piece.name)] = (col_name, rule.regex, rule.group)
                followed_slots.add((t_name, piece.name))
                materialized_slot_count += 1
                if piece.foreign_key is not None:
                    index_cols.append(piece.name)

            # 보호 정책을 요청한 원본에서 보호되지 않은 파생 슬롯을 따로 저장하지 않는다.
            if (
                decompose_strings
                and cls.string_pattern is not None
                and (t_name, col_name) not in scope.sealed_sources
            ):
                slot_fk_names = {
                    s_name for (ct, cc, s_name) in slot_fk_by_key if ct == t_name and cc == col_name
                }
                for seg in _materializable_slots(cls, bundle.source.row_count, slot_fk_names):
                    assert seg.slot_name is not None
                    slot_fk = slot_fk_by_key.get((t_name, col_name, seg.slot_name))
                    # 가린 값이 든 글에서는 다른 표와 잇는 조각만 남긴다.
                    if slot_fk is None and (t_name, col_name) in scope.linked_texts:
                        continue
                    if seg.extract_sql_hint in followed.covered:
                        continue
                    names = used_cols | followed.reserved
                    if slot_fk is not None:
                        p_table = slot_fk.parent_table
                        p_col_src = slot_fk.parent_columns[0]
                        p_col_sql = col_sql_map[p_table][p_col_src]
                        p_phys = parent_pk_phys[(p_table, p_col_src)]
                        preferred_name = (
                            p_col_sql if p_col_sql not in names else f"{sql_col}_{p_col_sql}"
                        )
                        slot_sql_col = _to_sql_ident(
                            preferred_name, used=names, name_style=name_style
                        )
                        slot_fk_spec = f"{p_table}({p_col_sql})"
                        slot_phys = p_phys
                        slot_desc = (
                            f"`{col_name}` 슬롯 `{seg.slot_name}`에서 추출된 숨은 FK → "
                            f"{p_table}({p_col_sql})"
                        )
                    else:
                        slot_sql_col = _to_sql_ident(
                            f"{sql_col}_{seg.slot_name}", used=names, name_style=name_style
                        )
                        slot_fk_spec = None
                        slot_phys = seg.slot_physical_type or PhysicalType.STRING
                        slot_desc = (
                            f"`{col_name}` 규칙 문자열의 가변 슬롯 `{seg.slot_name}` 파싱 컬럼"
                        )

                    used_cols.add(slot_sql_col)
                    cap_group = seg.capture_group or 1
                    extract_expr = seg.extract_sql_hint or (
                        f"NULLIF(regexp_extract({col_name}, '{cls.string_pattern.regex_pattern}', "
                        f"{cap_group}), '')"
                    )
                    partial_slot = prof.missing_count > 0 or cls.string_pattern.coverage < 1.0
                    target_cols.append(
                        TargetColumn(
                            name=slot_sql_col,
                            physical_type=slot_phys,
                            source_columns=[col_name],
                            # 이어서 저장하는 파일은 행이 적거나 모양이 달라 같은 조각을 만들지
                            # 못할 수 있다. 원본 값이 따로 있으니 비워 두어도 잃는 값이 없다.
                            # 어느 열이 조각인지 기록하지 않는 DB에서는 행을 고칠 때 앞 조각을
                            # 비울 수 없으므로 빈칸을 막아 둔다.
                            nullable=partial_slot or records_slots,
                            is_primary_key=False,
                            foreign_key=slot_fk_spec,
                            description=slot_desc,
                        )
                    )
                    transforms[(t_name, slot_sql_col)] = extract_expr
                    slot_extract_specs[(t_name, slot_sql_col)] = (
                        col_name,
                        cls.string_pattern.regex_pattern,
                        cap_group,
                    )
                    if partial_slot:
                        partial_slots.add((t_name, slot_sql_col))
                    materialized_slot_count += 1
                    if slot_fk_spec is not None and slot_sql_col not in index_cols:
                        index_cols.append(slot_sql_col)

        tables.append(TargetTable(name=t_name, columns=target_cols, index=index_cols))

    if not tables:
        raise ValueError("스키마 후보를 생성할 테이블이 없습니다.")

    propagated_key_hashes = _apply_key_hashes(
        tables, transforms, slot_extract_specs, override_by_col, column_masking
    )
    # 해시로 바뀐 날짜 키는 범위 파티션에 사용할 수 없다.
    for table in tables:
        choices = partition_choices.get(table.name)
        if not choices or not any(col.foreign_key is not None for col in table.columns):
            continue
        hash_columns = {col.name for col in table.columns if col.key_hash_source_type is not None}
        partition_col = next((name for name in choices if name not in hash_columns), None)
        if partition_col is None:
            continue
        existing = stored_by_name.get(table.name)
        # 이미 있는 표의 키는 바꿀 수 없으므로 파티션 때문에 키를 넓히지 않는다.
        if existing is not None and partition_col not in existing.primary_key:
            continue
        pk_names = [col.name for col in table.columns if col.is_primary_key]
        # 자식이 단일 PK를 참조 중인 부모의 PK를 복합 키로 바꾸면 FK가 깨진다.
        if table.name in referenced_parents and pk_names and partition_col not in pk_names:
            partition_notes[table.name] = [
                f"하위 테이블이 단일 PK를 참조 중이라 `{partition_col}` 자동 "
                "PARTITION BY RANGE 생성을 보류했다(파티셔닝 적용 시 자식 테이블에도 "
                "파티션 키를 포함한 복합 FK 설계 필요)."
            ]
            continue
        table.columns = [
            col.model_copy(update={"is_primary_key": True, "nullable": False})
            if col.name == partition_col
            else col
            for col in table.columns
        ]
        table.partition = f"RANGE ({partition_col})"

    candidate = SchemaCandidate(
        id=candidate_id,
        pattern=pattern,
        tables=tables,
        rationale=rationale,
        source="code",
    )
    return _BuiltCandidate(
        candidate=candidate,
        transforms=transforms,
        slot_extract_specs=slot_extract_specs,
        partial_slots=partial_slots,
        followed_slots=followed_slots,
        source_table_map=source_table_map,
        surrogate_tables=surrogate_tables,
        omitted_derivations=omitted_derivations,
        partition_notes=partition_notes,
        materialized_slot_count=materialized_slot_count,
        column_masking=column_masking,
        skipped_key_masking=skipped_key_masking,
        propagated_key_hashes=propagated_key_hashes,
        confirmed_unique_cols=confirmed_unique_cols,
    )


def _key_root(
    key: tuple[str, str], parents: Mapping[tuple[str, str], tuple[str, str]]
) -> tuple[str, str]:
    while key in parents:
        key = parents[key]
    return key


def _apply_key_hashes(
    tables: Sequence[TargetTable],
    transforms: Mapping[tuple[str, str], str],
    slots: Mapping[tuple[str, str], tuple[str, str, int]],
    overrides: Mapping[tuple[str, str], ColumnOverride],
    masking: dict[str, dict[str, MaskingPolicy]],
) -> dict[str, list[str]]:
    keys = {
        (table.name, col.name): col
        for table in tables
        for col in table.columns
        if not col.is_identity and (col.is_primary_key or col.foreign_key is not None)
    }

    # 각 FK에는 부모 하나만 있고 순환 FK는 제외되어 있다. 같은 최상위
    # 키를 가리키는 열은 같은 그룹에 속하며 그 키의 원래 타입으로 정규화한다.
    parents: dict[tuple[str, str], tuple[str, str]] = {}
    for key, col in keys.items():
        if col.foreign_key is not None:
            parent, field = col.foreign_key.split("(", 1)
            parent_key = (parent, field.removesuffix(")"))
            if parent_key in keys:
                parents[key] = parent_key

    # 글에서 떼어 낸 조각은 글의 정책이 아니라 가리키는 키의 정책을 따른다.
    requested = {
        key
        for key, col in keys.items()
        if key not in slots
        and (override := overrides.get((key[0], col.source_columns[0]))) is not None
        and override.masking is MaskingPolicy.HASH
    }
    hash_roots = {_key_root(key, parents) for key in requested}
    propagated: dict[str, list[str]] = {}
    for table in tables:
        for index, col in enumerate(table.columns):
            key = (table.name, col.name)
            if key not in keys:
                continue
            root_key = _key_root(key, parents)
            if root_key not in hash_roots:
                continue
            source_type = keys[root_key].physical_type
            table.columns[index] = col.model_copy(
                update={
                    "physical_type": PhysicalType.STRING,
                    "precision": None,
                    "scale": None,
                    "key_hash_source_type": source_type,
                    "key_hash_currency": (
                        source_type is PhysicalType.INTEGER
                        and transforms[root_key] == "strip_currency_and_comma"
                    ),
                    "description": f"{col.description} · 개인정보보호: hash",
                }
            )
            if key not in slots:
                masking.setdefault(table.name, {})[col.source_columns[0]] = MaskingPolicy.HASH
            if key not in requested:
                propagated.setdefault(table.name, []).append(col.name)
    return propagated


def _default_transform(cls: ColumnClassification, t_assign: TypeAssignment) -> str:
    if (
        t_assign.semantic_type in {SemanticType.AMOUNT, SemanticType.RATIO}
        or cls.physical_type is PhysicalType.DECIMAL
    ):
        return "strip_currency_and_comma"
    if cls.category is ColumnRoleCategory.TEMPORAL:
        if any(("한국어 날짜" in r or "한글 날짜" in r) for r in cls.reasons):
            return "parse_korean_date"
        return "parse_iso_temporal"
    if (
        t_assign.semantic_type is SemanticType.BOOLEAN_LIKE
        or cls.physical_type is PhysicalType.BOOLEAN
        or cls.category is ColumnRoleCategory.BOOLEAN
    ):
        return "normalize_boolean"
    return "identity"


def _merge_profiles_and_stats(
    bundles: Sequence[TableProfileBundle],
) -> tuple[list[ColumnProfile], list[ColumnStats], SamplingPlan]:
    """`generate_ddl`용으로 모든 테이블의 관측 길이·수치 범위를 안전하게 병합한다."""
    merged_profiles: dict[str, ColumnProfile] = {}
    merged_stats: dict[str, ColumnStats] = {}
    all_full = True
    total_rows = 0

    for bundle in bundles:
        total_rows += bundle.source.row_count
        if bundle.sampling.strategy != "full":
            all_full = False
        for prof in bundle.profiles:
            prev = merged_profiles.get(prof.column)
            if prev is None:
                merged_profiles[prof.column] = prof
            else:
                merged_profiles[prof.column] = prev.model_copy(
                    update={
                        "length": LengthStats(
                            minimum=min(prev.length.minimum, prof.length.minimum),
                            maximum=max(prev.length.maximum, prof.length.maximum),
                            mean=max(prev.length.mean, prof.length.mean),
                            p50=max(prev.length.p50, prof.length.p50),
                            p95=max(prev.length.p95, prof.length.p95),
                        )
                    }
                )
        for st in bundle.stats:
            prev_st = merged_stats.get(st.column)
            if prev_st is None or st.numeric is None:
                if prev_st is None:
                    merged_stats[st.column] = st
            elif prev_st.numeric is not None:
                merged_stats[st.column] = prev_st.model_copy(
                    update={
                        "kind": StatsKind.NUMERIC,
                        "numeric": NumericStats(
                            mean=prev_st.numeric.mean,
                            std=prev_st.numeric.std,
                            minimum=min(prev_st.numeric.minimum, st.numeric.minimum),
                            maximum=max(prev_st.numeric.maximum, st.numeric.maximum),
                            p25=prev_st.numeric.p25,
                            p50=prev_st.numeric.p50,
                            p75=prev_st.numeric.p75,
                            skew=prev_st.numeric.skew,
                            max_decimal_digits=max(
                                prev_st.numeric.max_decimal_digits,
                                st.numeric.max_decimal_digits,
                            ),
                            outliers=prev_st.numeric.outliers,
                        ),
                    }
                )
            else:
                merged_stats[st.column] = st

    sampling = SamplingPlan(
        strategy="full" if all_full else "sample",
        method=None if all_full else SamplingMethod.RANDOM,
        total_rows=total_rows,
        sample_rows=None if all_full else max(1, total_rows),
        rationale="다중 테이블 병합 스캔 요약",
    )
    return list(merged_profiles.values()), list(merged_stats.values()), sampling


def _sql_literal(val: str) -> str:
    return "'" + val.replace("'", "''") + "'"


def _raw_missing_predicate(qcol: str) -> str:
    clauses = [f"{qcol} IS NULL", f"regexp_matches({qcol}, '^\\s*$')"]
    clauses += [f"{qcol} = {_sql_literal(m)}" for m in sorted(DEFAULT_MISSING_MARKERS)]
    return " OR ".join(f"({c})" for c in clauses)


def parse_temporal_date(raw: str, *, korean: bool) -> date | None:
    s = raw.strip()
    if korean:
        m_ko = _KOREAN_DATE_RE.fullmatch(s)
        if m_ko is not None:
            try:
                return date(int(m_ko.group(1)), int(m_ko.group(2)), int(m_ko.group(3)))
            except ValueError:
                return None
    parsed = parse_date_text(s)
    if parsed is not None:
        return parsed
    if not korean and s.isascii() and s.isdigit():
        num = int(s)
        if EXCEL_SERIAL_MIN <= num <= EXCEL_SERIAL_MAX:
            return date(1899, 12, 30) + timedelta(days=num)
    return None


def parse_temporal_timestamp(raw: str) -> datetime | None:
    s = raw.strip()
    iso_s = s[:-1] + "+00:00" if s.endswith(("Z", "z")) else s
    try:
        return datetime.fromisoformat(iso_s)
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S", "%Y.%m.%d %H:%M:%S"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


def parse_temporal_time(raw: str) -> dt_time | None:
    s = raw.strip()
    try:
        return dt_time.fromisoformat(s)
    except ValueError:
        pass
    for fmt in ("%H:%M:%S.%f", "%H:%M:%S", "%H:%M"):
        try:
            return datetime.strptime(s, fmt).time()
        except ValueError:
            continue
    return None


def canonical_key_value(raw: str | None, physical_type: str, currency: bool) -> str | None:
    """시험 적재와 실제 해시에 공통으로 사용할 연결 키의 정규화 값."""
    if raw is None:
        return None
    value = raw.strip()
    if not value:
        return None
    if physical_type == PhysicalType.STRING:
        # 일반 적재와 같게 글자 키의 앞뒤 공백도 값의 일부로 유지한다.
        return raw
    try:
        if physical_type == PhysicalType.DECIMAL or currency:
            if not _KEY_CURRENCY_SHAPE_RE.search(raw):
                return None
            dec = Decimal(_KEY_CURRENCY_STRIP_RE.sub("", raw))
            if not dec.is_finite():
                return None
            if dec.is_zero():
                return "0"
            normalized = format(dec, "f")
            normalized = normalized.rstrip("0").rstrip(".") if "." in normalized else normalized
            return None if currency and "." in normalized else normalized
        if physical_type == PhysicalType.INTEGER:
            return str(int(value)) if _KEY_INTEGER_RE.fullmatch(value) else None
        if physical_type == PhysicalType.FLOAT:
            number = float(value)
            if not math.isfinite(number):
                return None
            return str(number if number else 0.0)
        if physical_type == PhysicalType.BOOLEAN:
            if value.lower() in {"y", "yes", "예", "o", "true"}:
                return "true"
            if value.lower() in {"n", "no", "아니오", "x", "false"}:
                return "false"
            return None
        if physical_type == PhysicalType.DATE:
            day = parse_temporal_date(value, korean=True) or parse_temporal_date(
                value, korean=False
            )
            return day.isoformat() if day is not None else None
        if physical_type == PhysicalType.TIME:
            clock = parse_temporal_time(value)
            return clock.replace(tzinfo=None).isoformat() if clock is not None else None
        if physical_type in {PhysicalType.TIMESTAMP, PhysicalType.TIMESTAMPTZ}:
            timestamp = parse_temporal_timestamp(value)
            if timestamp is None:
                return None
            if physical_type == PhysicalType.TIMESTAMP:
                return timestamp.replace(tzinfo=None).isoformat()
            if timestamp.tzinfo is None:
                timestamp = timestamp.replace(tzinfo=timezone.utc)
            return timestamp.astimezone(timezone.utc).isoformat()
    except (InvalidOperation, OverflowError, ValueError):
        return None
    return value


def _trial_cast_expr(
    qcol: str,
    col: TargetColumn,
    transform: str,
    pg_type: exp.DataType,
    extracted: str | None,
) -> tuple[str, int | None, bool]:
    """시험 적재용 DuckDB 변환 SQL, VARCHAR 최대 길이, INT4 범위 검사 여부를 반환한다."""
    pg_sql = pg_type.sql(dialect="postgres")
    varchar_limit: int | None = None
    m_vc = _VARCHAR_LEN_RE.fullmatch(pg_sql)
    if m_vc is not None:
        varchar_limit = int(m_vc.group(1))
    check_int4 = pg_sql.upper() in {"INT", "INTEGER"}

    if col.is_identity or transform == "generated_always_as_identity":
        return "row_number() OVER ()", None, False

    if extracted is not None:
        if col.physical_type is PhysicalType.INTEGER:
            inner = (
                f"CASE WHEN regexp_matches({extracted}, '^[+-]?\\d+$') "
                f"THEN TRY_CAST({extracted} AS BIGINT) ELSE NULL END"
            )
        elif col.physical_type is PhysicalType.DECIMAL:
            inner = f"TRY_CAST({extracted} AS DOUBLE)"
        else:
            inner = extracted
        return inner, varchar_limit, check_int4

    if transform == "strip_currency_and_comma" or col.physical_type is PhysicalType.DECIMAL:
        cleaned = f"regexp_replace({qcol}, '[₩$원,\\s]', '', 'g')"
        shape_lit = _sql_literal(CURRENCY_DECIMAL_SHAPE)
        m_num = _NUMERIC_PS_RE.fullmatch(pg_sql)
        if col.physical_type is PhysicalType.INTEGER:
            cast_target = "BIGINT"
        elif m_num is not None:
            cast_target = f"DECIMAL({int(m_num.group(1))}, {int(m_num.group(2))})"
        else:
            cast_target = "DOUBLE"
        inner = (
            f"CASE WHEN regexp_matches({qcol}, {shape_lit}) "
            f"THEN TRY_CAST({cleaned} AS {cast_target}) ELSE NULL END"
        )
        return inner, None, check_int4

    if transform == "normalize_boolean" or col.physical_type is PhysicalType.BOOLEAN:
        inner = (
            f"CASE WHEN lower(trim({qcol})) IN ('y', 'yes', '예', 'o', 'true') THEN TRUE "
            f"WHEN lower(trim({qcol})) IN ('n', 'no', '아니오', 'x', 'false') THEN FALSE "
            "ELSE NULL END"
        )
        return inner, None, False

    if transform == "parse_korean_date":
        inner = (
            "COALESCE("
            f"CAST(TRY_STRPTIME(trim({qcol}), '%Y년 %m월 %d일') AS DATE), "
            f"CAST(TRY_STRPTIME(trim({qcol}), '%Y년%m월%d일') AS DATE), "
            f"CAST(TRY_STRPTIME(trim({qcol}), '%Y-%m-%d') AS DATE), "
            f"CAST(TRY_STRPTIME(trim({qcol}), '%Y/%m/%d') AS DATE), "
            f"CAST(TRY_STRPTIME(trim({qcol}), '%Y.%m.%d') AS DATE)"
            ")"
        )
        return inner, None, False

    if transform == "parse_iso_temporal" or col.physical_type in {
        PhysicalType.DATE,
        PhysicalType.TIMESTAMP,
        PhysicalType.TIMESTAMPTZ,
        PhysicalType.TIME,
    }:
        if col.physical_type is PhysicalType.TIME:
            return f"TRY_CAST(trim({qcol}) AS TIME)", None, False
        if col.physical_type is PhysicalType.TIMESTAMP:
            return f"TRY_CAST(trim({qcol}) AS TIMESTAMP)", None, False
        if col.physical_type is PhysicalType.TIMESTAMPTZ:
            return f"TRY_CAST(trim({qcol}) AS TIMESTAMPTZ)", None, False
        inner = (
            "COALESCE("
            f"CAST(TRY_STRPTIME(trim({qcol}), '%Y-%m-%d') AS DATE), "
            f"CAST(TRY_STRPTIME(trim({qcol}), '%Y/%m/%d') AS DATE), "
            f"CAST(TRY_STRPTIME(trim({qcol}), '%Y.%m.%d') AS DATE), "
            f"CASE WHEN regexp_full_match(trim({qcol}), '[0-9]{{8}}') "
            f"THEN CAST(TRY_STRPTIME(trim({qcol}), '%Y%m%d') AS DATE) END, "
            f"CASE WHEN regexp_matches(trim({qcol}), '^\\d+$') "
            f"AND TRY_CAST(trim({qcol}) AS INTEGER) "
            f"BETWEEN {EXCEL_SERIAL_MIN} AND {EXCEL_SERIAL_MAX} "
            f"THEN DATE '1899-12-30' + TRY_CAST(trim({qcol}) AS INTEGER) ELSE NULL END"
            ")"
        )
        return inner, None, False

    if col.physical_type is PhysicalType.INTEGER:
        inner = (
            f"CASE WHEN regexp_matches(trim({qcol}), '^[+-]?\\d+$') "
            f"THEN TRY_CAST(trim({qcol}) AS BIGINT) ELSE NULL END"
        )
        return inner, None, check_int4

    if col.physical_type is PhysicalType.FLOAT:
        return f"TRY_CAST(trim({qcol}) AS DOUBLE)", None, False

    return f"CAST({qcol} AS VARCHAR)", varchar_limit, False


def _stage_trial_key_values(
    conn: DuckDBPyConnection,
    temp_table: str,
    source_table: str,
    source_column: str,
    column: TargetColumn,
    slot: tuple[str, str, int] | None,
    *,
    partial_slot: bool,
) -> None:
    """조인과 중복 검사에 쓸 정규화 값을 비밀 키 없이 임시 테이블에 둔다."""
    source_type = column.key_hash_source_type
    assert source_type is not None
    regex = re.compile(slot[1]) if slot is not None else None
    raw_values: list[str] = []
    cast_inputs: list[bool] = []
    canonical_values: list[str | None] = []
    for (raw,) in conn.execute(
        f"SELECT DISTINCT {source_column} FROM {source_table} WHERE {source_column} IS NOT NULL"
    ).fetchall():
        value = str(raw)
        has_input = bool(value.strip()) and value not in DEFAULT_MISSING_MARKERS
        slot_value = value if has_input else None
        if has_input and regex is not None and slot is not None:
            match = regex.search(value)
            slot_value = (match.group(slot[2]) or None) if match is not None else None
        raw_values.append(value)
        cast_inputs.append(has_input and (not partial_slot or slot_value is not None))
        canonical_values.append(
            canonical_key_value(slot_value, source_type.value, column.key_hash_currency)
        )
    conn.execute(
        f"CREATE TEMP TABLE {temp_table} AS "
        "SELECT unnest(?::VARCHAR[]) AS raw, unnest(?::BOOLEAN[]) AS cast_input, "
        "unnest(?::VARCHAR[]) AS key_value",
        [raw_values, cast_inputs, canonical_values],
    )


def _run_trial_load(
    mctx: MultiTableContext | None,
    built: _BuiltCandidate,
    bundles: Sequence[TableProfileBundle],
    relations: MultiTableRelationAnalysis,
    col_types: Mapping[tuple[str, str], exp.DataType],
    *,
    ddl_ok: bool,
) -> ValidationSummary:
    """실제 DuckDB 시험 적재(변환·캐스팅·PK·FK 무결성)를 실행해 정직한 검증 요약을 산출한다."""
    total_rows = sum(b.source.row_count for b in bundles)

    if not ddl_ok:
        return ValidationSummary(
            ddl_parse_ok=False,
            trial_load_ok=False,
            trial_load_executed=False,
            constraint_violation_count=1,
            cast_failure_count=0,
            pk_violation_count=0,
            fk_violation_count=0,
            data_loss_rate=0.0,
        )

    # mctx가 없으면 시험 적재를 수행하지 않았음을 정직하게 보고하되,
    # 관계 분석에서 관측된 물리 FK 고아 행 수는 그대로 반영한다.
    if mctx is None or mctx.connection is None:
        orphan_by_pair: dict[tuple[str, str], int] = {}
        for fk in relations.foreign_keys:
            key = (fk.child_table, fk.parent_table)
            orphan_by_pair[key] = max(orphan_by_pair.get(key, 0), fk.orphan_rows)
        fk_orphans = 0
        for tbl in built.candidate.tables:
            seen_parents: set[str] = set()
            for col in tbl.columns:
                if col.foreign_key is None:
                    continue
                parent = col.foreign_key.split("(", 1)[0]
                if parent not in seen_parents:
                    seen_parents.add(parent)
                    fk_orphans += orphan_by_pair.get((tbl.name, parent), 0)
        return ValidationSummary(
            ddl_parse_ok=True,
            trial_load_ok=False,
            trial_load_executed=False,
            constraint_violation_count=fk_orphans,
            cast_failure_count=0,
            pk_violation_count=0,
            fk_violation_count=fk_orphans,
            data_loss_rate=min(1.0, round(fk_orphans / max(total_rows, 1), 6)),
        )

    conn = mctx.connection
    cand = built.candidate
    load_order = _topological_order(cand)
    table_by_name = {t.name: t for t in cand.tables}
    bundle_by_name = {b.source.table_name: b for b in bundles}
    trial_name_by_table: dict[str, str] = {}
    col_alias_by_table: dict[str, dict[str, str]] = {}
    created_temps: list[str] = []

    cast_failure_count = 0
    failed_cast_rows = 0
    pk_violation_count = 0
    fk_violation_count = 0

    try:
        for idx, lo in enumerate(load_order):
            t_name = lo.table
            target_table = table_by_name[t_name]
            src_name = built.source_table_map[t_name]
            slot = mctx.get_by_name(src_name)
            col_id_by_src = {
                c.name: slot.column_id_of(c.index) for c in bundle_by_name[src_name].ingest.columns
            }
            src_rel = f"{slot.table_info.table_id}.{RAW_TABLE}"
            temp_tbl = f"_autoetl_trial_{idx}"
            trial_name_by_table[t_name] = temp_tbl
            col_aliases: dict[str, str] = {}
            select_exprs: list[str] = []
            fail_predicates: list[str] = []
            joins: list[str] = []

            for c_idx, col in enumerate(target_table.columns):
                alias = f"v{c_idx}"
                col_aliases[col.name] = alias
                transform = built.transforms.get((t_name, col.name), "identity")
                pg_type = col_types[(t_name, col.name)]
                slot_spec = built.slot_extract_specs.get((t_name, col.name))
                partial_slot = (t_name, col.name) in built.partial_slots

                if col.is_identity or transform == "generated_always_as_identity":
                    select_exprs.append(f"row_number() OVER () AS {alias}")
                    continue

                src_col_name = col.source_columns[0]
                raw_cid = col_id_by_src.get(src_col_name)
                if raw_cid is None:
                    select_exprs.append(f"NULL AS {alias}")
                    continue

                qcol = quote_identifier(raw_cid)
                miss_pred = _raw_missing_predicate(qcol)
                extracted = None
                if slot_spec is not None:
                    _src_name, pattern, cap_group = slot_spec
                    pat_lit = _sql_literal(pattern)
                    extracted = f"NULLIF(regexp_extract({qcol}, {pat_lit}, {cap_group}), '')"
                if col.key_hash_source_type is not None:
                    key_alias = f"k{c_idx}"
                    key_table = f"_autoetl_trial_key_{idx}_{c_idx}"
                    _stage_trial_key_values(
                        conn, key_table, src_rel, qcol, col, slot_spec, partial_slot=partial_slot
                    )
                    created_temps.append(key_table)
                    joins.append(
                        f"LEFT JOIN temp.main.{key_table} {key_alias} ON {qcol} = {key_alias}.raw"
                    )
                    inner_expr = f"{key_alias}.key_value"
                    varchar_limit, check_int4 = None, False
                    miss_pred = f"{key_alias}.cast_input IS NOT TRUE"
                    extracted = None
                else:
                    inner_expr, varchar_limit, check_int4 = _trial_cast_expr(
                        qcol, col, transform, pg_type, extracted
                    )
                wrapped = f"CASE WHEN ({miss_pred}) THEN NULL ELSE ({inner_expr}) END"
                select_exprs.append(f"{wrapped} AS {alias}")

                # 비결측 원시 값이 변환 후 NULL이 되거나 DDL 길이/정수 범위를 초과하면 실패
                cast_input = f"NOT ({miss_pred})"
                if extracted is not None and partial_slot:
                    cast_input += f" AND ({extracted}) IS NOT NULL"
                fail_parts = [f"({cast_input} AND ({wrapped}) IS NULL)"]
                if varchar_limit is not None:
                    fail_parts.append(
                        f"(({wrapped}) IS NOT NULL AND "
                        f"length(CAST({wrapped} AS VARCHAR)) > {varchar_limit})"
                    )
                if check_int4:
                    fail_parts.append(
                        f"(({wrapped}) IS NOT NULL AND "
                        f"(({wrapped}) < {INT4_MIN} OR ({wrapped}) > {INT4_MAX}))"
                    )
                if (t_name, col.name) not in built.followed_slots:
                    fail_predicates.append("(" + " OR ".join(fail_parts) + ")")

            col_alias_by_table[t_name] = col_aliases
            from_sql = " ".join([src_rel, *joins])
            conn.execute(
                f"CREATE OR REPLACE TEMP TABLE {temp_tbl} AS "
                f"SELECT {', '.join(select_exprs)} FROM {from_sql}"
            )
            created_temps.append(temp_tbl)

            if fail_predicates:
                sum_cells = " + ".join(
                    f"COALESCE(SUM(CASE WHEN {pred} THEN 1 ELSE 0 END), 0)"
                    for pred in fail_predicates
                )
                any_fail = " OR ".join(fail_predicates)
                row_res = conn.execute(
                    f"SELECT ({sum_cells}), "
                    f"COALESCE(SUM(CASE WHEN {any_fail} THEN 1 ELSE 0 END), 0) "
                    f"FROM {from_sql}"
                ).fetchone()
                if row_res is not None:
                    cast_failure_count += int(row_res[0] or 0)
                    failed_cast_rows += int(row_res[1] or 0)

            # PK 무결성 검사 (NULL 및 중복 행)
            # 서로게이트 IDENTITY 컬럼이 포함된 복합 PK(예: Analytics 파티션 키)는
            # 비-IDENTITY PK 컬럼의 NULL 여부만 검사하고 중복 검사는 생략한다.
            all_pk_cols = [c.name for c in target_table.columns if c.is_primary_key]
            pk_cols = [
                c.name for c in target_table.columns if c.is_primary_key and not c.is_identity
            ]
            has_identity_pk = len(all_pk_cols) != len(pk_cols)
            if pk_cols:
                pk_aliases = [col_aliases[c] for c in pk_cols]
                null_cond = " OR ".join(f"{a} IS NULL" for a in pk_aliases)
                pk_null_row = conn.execute(
                    f"SELECT COUNT(*) FROM temp.main.{temp_tbl} WHERE {null_cond}"
                ).fetchone()
                pk_nulls = int(pk_null_row[0]) if pk_null_row is not None else 0
                pk_dups = 0
                if not has_identity_pk:
                    not_null_cond = " AND ".join(f"{a} IS NOT NULL" for a in pk_aliases)
                    group_expr = ", ".join(pk_aliases)
                    pk_dup_row = conn.execute(
                        f"SELECT COALESCE(SUM(cnt - 1), 0) FROM ("
                        f"SELECT COUNT(*) AS cnt FROM temp.main.{temp_tbl} "
                        f"WHERE {not_null_cond} GROUP BY {group_expr} HAVING COUNT(*) > 1)"
                    ).fetchone()
                    pk_dups = int(pk_dup_row[0]) if pk_dup_row is not None else 0
                pk_violation_count += pk_nulls + pk_dups

            # 사용자 확정 UNIQUE 컬럼 중복 검사 (NULL 제외)
            for uq_col in built.confirmed_unique_cols.get(t_name, ()):
                if all_pk_cols == [uq_col]:
                    continue
                uq_alias = col_aliases.get(uq_col)
                if uq_alias is None:
                    continue
                uq_dup_row = conn.execute(
                    f"SELECT COALESCE(SUM(cnt - 1), 0) FROM ("
                    f"SELECT COUNT(*) AS cnt FROM temp.main.{temp_tbl} "
                    f"WHERE {uq_alias} IS NOT NULL GROUP BY {uq_alias} HAVING COUNT(*) > 1)"
                ).fetchone()
                pk_violation_count += int(uq_dup_row[0]) if uq_dup_row is not None else 0

        # FK 참조 무결성 검사 (실제 변환된 임시 테이블 간 anti-join)
        for target_table in cand.tables:
            child_temp = trial_name_by_table[target_table.name]
            child_aliases = col_alias_by_table[target_table.name]
            for col in target_table.columns:
                if col.foreign_key is None:
                    continue
                parent_table, rest = col.foreign_key.split("(", 1)
                parent_col = rest.rstrip(")")
                parent_temp = trial_name_by_table.get(parent_table)
                parent_alias = col_alias_by_table.get(parent_table, {}).get(parent_col)
                child_alias = child_aliases.get(col.name)
                if parent_temp is None or parent_alias is None or child_alias is None:
                    continue
                fk_res = conn.execute(
                    f"SELECT COUNT(*) FROM temp.main.{child_temp} c "
                    f"WHERE c.{child_alias} IS NOT NULL "
                    f"AND NOT EXISTS ("
                    f"SELECT 1 FROM temp.main.{parent_temp} p "
                    f"WHERE p.{parent_alias} = c.{child_alias})"
                ).fetchone()
                if fk_res is not None:
                    fk_violation_count += int(fk_res[0] or 0)
    finally:
        for temp_tbl in created_temps:
            conn.execute(f"DROP TABLE IF EXISTS temp.main.{temp_tbl}")

    constraint_violations = pk_violation_count + fk_violation_count
    lost_rows = failed_cast_rows + constraint_violations
    loss_rate = min(1.0, round(lost_rows / max(total_rows, 1), 6))
    trial_ok = ddl_ok and cast_failure_count == 0 and constraint_violations == 0

    return ValidationSummary(
        ddl_parse_ok=ddl_ok,
        trial_load_ok=trial_ok,
        trial_load_executed=True,
        constraint_violation_count=constraint_violations,
        cast_failure_count=cast_failure_count,
        pk_violation_count=pk_violation_count,
        fk_violation_count=fk_violation_count,
        data_loss_rate=loss_rate,
    )


def _trial_load_detail(validation: ValidationSummary) -> str:
    """Format the trial-load status used in the integrity score."""
    if not validation.trial_load_executed:
        return f"시험적재 미실행(FK고아 {validation.fk_violation_count})"
    result = "통과" if validation.trial_load_ok else "실패"
    return (
        f"시험적재 {result}"
        f"(캐스트실패 {validation.cast_failure_count}, PK위반 {validation.pk_violation_count}, "
        f"FK고아 {validation.fk_violation_count})"
    )


def _score_candidate(
    built: _BuiltCandidate,
    purpose: Purpose,
    bundles: Sequence[TableProfileBundle],
    relations: MultiTableRelationAnalysis,
    merged_profiles: Sequence[ColumnProfile],
    merged_stats: Sequence[ColumnStats],
    merged_sampling: SamplingPlan,
    total_derivations: int,
    sensitivity_by_table: Mapping[str, SensitivityMap],
    mctx: MultiTableContext | None,
) -> tuple[Scorecard, str, dict[tuple[str, str], exp.DataType]]:
    """후보 스키마를 `generate_ddl` + `verify_ddl` + DuckDB 시험 적재로 검증하고 채점한다."""
    cand = built.candidate
    ddl_ok = False
    ddl_sql = ""
    col_types: dict[tuple[str, str], exp.DataType] = {}
    try:
        col_types = resolve_postgres_column_types(
            cand,
            profiles=merged_profiles,
            stats=merged_stats,
            sampling=merged_sampling,
        )
        ddl_sql = generate_ddl(
            cand,
            profiles=merged_profiles,
            stats=merged_stats,
            sampling=merged_sampling,
        )
        verify_ddl(ddl_sql, cand)
        ddl_ok = True
    except ValueError:
        ddl_ok = False

    validation = _run_trial_load(
        mctx,
        built,
        bundles,
        relations,
        col_types,
        ddl_ok=ddl_ok,
    )

    n_tables = len(cand.tables)
    total_rows = sum(b.source.row_count for b in bundles)
    pk_tables = sum(1 for t in cand.tables if any(c.is_primary_key for c in t.columns))
    fk_count = sum(1 for t in cand.tables for c in t.columns if c.foreign_key is not None)
    omitted_count = sum(len(v) for v in built.omitted_derivations.values())
    partition_count = sum(1 for t in cand.tables if t.partition is not None)
    idx_count = sum(len(t.index) for t in cand.tables)

    integrity_val = 0.0
    if ddl_ok:
        pk_ratio = pk_tables / max(n_tables, 1)
        fk_bonus = min(15.0, fk_count * 4.0)
        integrity_val = min(100.0, 65.0 + 20.0 * pk_ratio + fk_bonus)
        total_issues = validation.constraint_violation_count + validation.cast_failure_count
        if total_issues > 0:
            issue_ratio = total_issues / max(total_rows, 1)
            penalty = min(45.0, 15.0 + 100.0 * issue_ratio)
            integrity_val = max(20.0, integrity_val - penalty)

    # 중복도: 파생 컬럼을 제거(정규화)했을수록 높음
    if total_derivations > 0:
        redundancy_val = 76.0 + (20.0 * omitted_count / total_derivations)
    else:
        redundancy_val = 88.0 if cand.pattern is SchemaPattern.THIRD_NORMAL_FORM else 80.0
    if cand.id == "C2_COMPACT_RAW":
        redundancy_val = min(100.0, redundancy_val + 4.0)

    # 용도 적합성
    if purpose is Purpose.OLTP:
        if cand.id == "C2_NORMALIZED":
            fitness_val = 95.0
        elif cand.id == "C1_RELATIONAL":
            fitness_val = 91.0 if omitted_count == 0 else 86.0
        elif cand.id == "C3_ANALYTICS":
            fitness_val = 72.0
        else:
            fitness_val = 78.0
    elif purpose is Purpose.ANALYTICS:
        if cand.id == "C3_ANALYTICS":
            fitness_val = 94.0 + min(6.0, partition_count * 3.0 + min(idx_count, 3))
        elif cand.id == "C1_RELATIONAL":
            fitness_val = 84.0
        else:
            fitness_val = 74.0
    else:  # ARCHIVE
        if cand.id == "C2_COMPACT_RAW":
            fitness_val = 94.0
        elif cand.id == "C1_RELATIONAL":
            fitness_val = 88.0
        elif cand.id == "C2_NORMALIZED":
            fitness_val = 75.0
        else:
            fitness_val = 70.0

    # 적재 단순성: 변환·분리 컬럼이 적을수록 단순
    extra_ops = built.materialized_slot_count + omitted_count + len(built.surrogate_tables)
    load_simplicity_val = max(55.0, 95.0 - extra_ops * 4.0)

    # 저장 효율: 파생 컬럼 제거 시 보너스, 추가 슬롯 구체화 시 소폭 차감
    storage_val = min(
        100.0,
        max(60.0, 84.0 + omitted_count * 6.0 - built.materialized_slot_count * 1.5),
    )

    # 확장 용이성: FK + 문자열 슬롯 분해로 조인·분석 확장성이 높아짐
    extensibility_val = min(
        100.0,
        75.0 + min(15.0, fk_count * 3.5) + min(10.0, built.materialized_slot_count * 3.5),
    )

    # 보안·민감정보 격리 점수(S7 PII 탐지 결과 + 사용자 확정 마스킹 정책 반영)
    all_pii_pairs: list[tuple[str, SensitivityAssignment]] = [
        (t_name, a) for t_name, smap in sensitivity_by_table.items() for a in smap.assignments
    ]
    if not all_pii_pairs:
        security_val = 92.0
        security_detail = "민감(PII) 컬럼 미탐지 · 원본 셀 값 비노출 결정론적 스키마 생성"
    else:
        masked_pii = [
            (t_name, a)
            for t_name, a in all_pii_pairs
            if built.column_masking.get(t_name, {}).get(a.column, MaskingPolicy.NONE)
            is not MaskingPolicy.NONE
        ]
        unmasked_high = [
            a
            for t_name, a in all_pii_pairs
            if a.level in {SensitivityLevel.L2, SensitivityLevel.L3}
            and built.column_masking.get(t_name, {}).get(a.column, MaskingPolicy.NONE)
            is MaskingPolicy.NONE
        ]
        if masked_pii and not unmasked_high:
            security_val = 95.0
            security_detail = (
                f"민감(PII) 컬럼 {len(all_pii_pairs)}건 중 보호 대상 전체"
                f"({len(masked_pii)}건)에 마스킹·해시 정책 확정됨"
            )
        else:
            unmasked_all = [
                a
                for t_name, a in all_pii_pairs
                if built.column_masking.get(t_name, {}).get(a.column, MaskingPolicy.NONE)
                is MaskingPolicy.NONE
            ]
            max_level = max(
                (a.level for a in (unmasked_all or [a for _, a in all_pii_pairs])),
                key=lambda lv: _LEVEL_RANK[lv],
            )
            if max_level is SensitivityLevel.L3:
                base_sec = 60.0
            elif max_level is SensitivityLevel.L2:
                base_sec = 72.0
            else:
                base_sec = 82.0
            if masked_pii:
                security_val = min(88.0, base_sec + 8.0)
                security_detail = (
                    f"민감(PII) 컬럼 {len(all_pii_pairs)}건 중 {len(masked_pii)}건 보호 적용"
                    f"(미보호 최고 등급 {max_level.value})"
                )
            else:
                security_val = base_sec
                security_detail = (
                    f"민감(PII) 컬럼 {len(all_pii_pairs)}건 탐지(최고 등급 {max_level.value}) — "
                    "적재 시 암호화·마스킹 및 접근 통제 적용 권고"
                )

    weights = _PURPOSE_WEIGHTS[purpose]
    weighted = round(
        integrity_val * weights["integrity"]
        + redundancy_val * weights["redundancy"]
        + fitness_val * weights["fitness"]
        + load_simplicity_val * weights["load_simplicity"]
        + storage_val * weights["storage_efficiency"]
        + extensibility_val * weights["extensibility"],
        2,
    )

    trial_detail = _trial_load_detail(validation)

    scorecard = Scorecard(
        candidate_id=cand.id,
        integrity=CriterionScore(
            score=round(integrity_val, 2),
            detail=(
                f"DDL 검증 {'통과' if ddl_ok else '실패'}, "
                f"PK {pk_tables}/{n_tables}, FK {fk_count}건, {trial_detail}"
            ),
        ),
        redundancy=CriterionScore(
            score=round(redundancy_val, 2),
            detail=f"파생 중복 제거 {omitted_count}/{total_derivations}건",
        ),
        fitness=CriterionScore(
            score=round(fitness_val, 2),
            detail=f"목적 `{purpose.value}` 기준 스키마 적합도",
        ),
        load_simplicity=CriterionScore(
            score=round(load_simplicity_val, 2),
            detail=(
                f"슬롯 파싱 {built.materialized_slot_count}건, "
                f"서로게이트 {len(built.surrogate_tables)}건"
            ),
        ),
        storage_efficiency=CriterionScore(
            score=round(storage_val, 2),
            detail="관측 범위 기반 최소 안전 타입 매핑",
        ),
        extensibility=CriterionScore(
            score=round(extensibility_val, 2),
            detail=f"FK {fk_count}건 및 구조화 슬롯 {built.materialized_slot_count}건 반영",
        ),
        security_isolation=CriterionScore(
            score=security_val,
            detail=security_detail,
        ),
        weighted_total=weighted,
        purpose=purpose,
        validation=validation,
    )
    return scorecard, ddl_sql, col_types


def _parent_tables(
    table: TargetTable, stored: StoredTable | None, names: Collection[str]
) -> set[str]:
    """이 표보다 먼저 넣어야 하는 표 이름. DB가 이어 둔 표는 이번에 넣는 표만 본다."""
    linked = {parent for parent, _ in stored.links.values()} if stored is not None else set()
    planned = {c.foreign_key.split("(", 1)[0] for c in table.columns if c.foreign_key is not None}
    return (linked.intersection(names) | planned) - {table.name}


def _recorded_parents(stored: StoredTable | None, names: Collection[str]) -> set[str]:
    """떼어 둔 열이 가리킨다고 적어 둔 표 가운데 이번에 넣는 표. DB가 지키지 않는 연결도 있다."""
    pieces = stored.pieces.values() if stored is not None else ()
    linked = {piece.parent[0] for piece in pieces if piece.parent is not None}
    return linked.intersection(names)


def _topological_order(
    candidate: SchemaCandidate, stored_tables: Mapping[str, StoredTable] | None = None
) -> list[LoadOrder]:
    """후보 스키마의 FK 의존성으로 Kahn 위상 적재 순서를 계산한다(부모 먼저).

    이미 있는 표끼리 DB가 이어 둔 연결도 따른다. 파일 사이에서 그 연결을 다시 찾지 못해도
    부모의 새 행을 먼저 넣어야 자식 행이 들어간다. 앞서 떼어 둔 열의 연결은 기록만 있어도
    따르되, 표가 서로 물려 차례를 정할 수 없으면 DB가 지키는 연결을 앞세운다.
    """
    names = {table.name for table in candidate.tables}
    needed: dict[str, set[str]] = {}
    depends: dict[str, set[str]] = {}
    for table in candidate.tables:
        stored = (stored_tables or {}).get(table.name)
        needed[table.name] = _parent_tables(table, stored, names)
        depends[table.name] = needed[table.name] | _recorded_parents(stored, names)

    ordered: list[LoadOrder] = []
    done: set[str] = set()
    remaining = sorted(depends.keys())
    while remaining:
        ready = [name for name in remaining if depends[name] <= done]
        if not ready:
            ready = [next((n for n in remaining if needed[n] <= done), remaining[0])]
        for name in ready:
            ordered.append(LoadOrder(table=name, depends_on=sorted(depends[name])))
            done.add(name)
        remaining = [name for name in remaining if name not in done]
    return ordered


def _pg_type_cast_label(
    col: TargetColumn,
    resolved_type: exp.DataType | None = None,
) -> str:
    """`ddl.sql`과 1:1 일치하는 PostgreSQL 캐스팅 타입 문자열을 반환한다."""
    if resolved_type is not None:
        return resolved_type.sql(dialect="postgres").lower()
    if col.physical_type is PhysicalType.INTEGER:
        return "bigint" if col.is_identity or col.source_columns == ["__surrogate__"] else "int"
    if col.physical_type is PhysicalType.DECIMAL:
        if col.precision is not None and col.scale is not None:
            return f"numeric({col.precision}, {col.scale})"
        return "numeric"
    if col.physical_type is PhysicalType.FLOAT:
        return "double precision"
    if col.physical_type is PhysicalType.STRING:
        return "text"
    return str(col.physical_type.value)


def _build_index_ddl(indexes: Sequence[IndexRecommendation]) -> str:
    """`sqlglot` AST로 결정론적 PostgreSQL `CREATE [UNIQUE] INDEX` DDL을 생성한다."""
    stmts: list[str] = []
    seen_names: set[str] = set()
    for idx in indexes:
        prefix = "uq" if idx.unique else "idx"
        raw_name = f"{prefix}_{idx.table}_{'_'.join(idx.columns)}"
        idx_name = _to_sql_ident(raw_name, used=seen_names, fallback_prefix=prefix)
        create_idx = exp.Create(
            this=exp.Index(
                this=exp.Identifier(this=idx_name, quoted=True),
                table=exp.Table(this=exp.Identifier(this=idx.table, quoted=True)),
                params=exp.IndexParameters(
                    columns=[
                        exp.Ordered(this=exp.Column(this=exp.Identifier(this=c, quoted=True)))
                        for c in idx.columns
                    ]
                ),
            ),
            kind="INDEX",
            unique=idx.unique,
        )
        stmts.append(create_idx.sql(dialect="postgres", identify=True))
    return ";\n".join(stmts) + (";" if stmts else "")


def _build_table_load_strategies(
    built: _BuiltCandidate,
    load_order: Sequence[LoadOrder],
    bundles: Sequence[TableProfileBundle],
    relations: MultiTableRelationAnalysis,
    purpose: Purpose,
    col_types: Mapping[tuple[str, str], exp.DataType],
    sensitivity_by_table: Mapping[str, SensitivityMap],
    embedded: Mapping[ColumnKey, Collection[ColumnKey]],
) -> tuple[list[TableLoadStrategy], str, str]:
    """위상 정렬 순서에 맞춰 테이블별 적재 전략·컬럼 변환·권고 인덱스·컬럼 주석 DDL을 생성한다."""
    bundle_by_name = {b.source.table_name: b for b in bundles}
    table_by_name = {t.name: t for t in built.candidate.tables}
    all_indexes: list[IndexRecommendation] = []
    column_comments: list[tuple[str, str, str]] = []
    strategies: list[TableLoadStrategy] = []

    for order_idx, lo in enumerate(load_order):
        t_name = lo.table
        target_table = table_by_name[t_name]
        src_name = built.source_table_map[t_name]
        bundle = bundle_by_name[src_name]
        pk_rec = relations.primary_keys.get(src_name)
        cls_by_col = {c.column: c for c in bundle.classifications}
        uses_surrogate = t_name in built.surrogate_tables
        src_encoding = bundle.ingest.files[0].encoding if bundle.ingest.files else "utf-8"

        pk_cols = [c.name for c in target_table.columns if c.is_primary_key]
        mappings: list[ColumnMapping] = []
        temporal_cols: list[str] = []
        table_indexes: list[IndexRecommendation] = []
        indexed_tuples: set[tuple[str, ...]] = set()

        for col in target_table.columns:
            src_col = col.source_columns[0]
            transform = built.transforms.get((t_name, col.name), "identity")
            null_handling = NullHandling.REJECT_ROW if not col.nullable else NullHandling.NULL
            resolved_dt = col_types.get((t_name, col.name))
            mappings.append(
                ColumnMapping(
                    source_column=src_col,
                    target_table=t_name,
                    target_column=col.name,
                    transform=transform,
                    type_cast=_pg_type_cast_label(col, resolved_dt),
                    null_handling=null_handling,
                )
            )
            if col.name != src_col and src_col != "__surrogate__":
                if (t_name, col.name) in built.slot_extract_specs:
                    column_comments.append((t_name, col.name, f"원본 '{src_col}'에서 추출된 슬롯"))
                else:
                    column_comments.append((t_name, col.name, src_col))

            src_cls = cls_by_col.get(src_col)
            if (
                src_cls is not None
                and col.key_hash_source_type is None
                and src_cls.category is ColumnRoleCategory.TEMPORAL
                and src_cls.missing_count == 0
                and (t_name, col.name) not in built.slot_extract_specs
            ):
                temporal_cols.append(col.name)

            # FK 컬럼 인덱스 (PK의 선두 컬럼과 겹치지 않을 때만)
            if col.foreign_key is not None:
                is_pk_prefix = len(pk_cols) > 0 and pk_cols[0] == col.name
                if not is_pk_prefix and (col.name,) not in indexed_tuples:
                    indexed_tuples.add((col.name,))
                    table_indexes.append(
                        IndexRecommendation(
                            table=t_name,
                            columns=[col.name],
                            unique=False,
                            reason=f"FK 조인 성능 최적화 ({col.foreign_key})",
                        )
                    )

        # 시간 컬럼 인덱스 (워터마크·기간 조회용)
        for t_col in temporal_cols[:1]:
            if (t_col,) not in indexed_tuples and (not pk_cols or pk_cols[0] != t_col):
                indexed_tuples.add((t_col,))
                table_indexes.append(
                    IndexRecommendation(
                        table=t_name,
                        columns=[t_col],
                        unique=False,
                        reason="시계열 기간 조회 및 워터마크 증분 스캔 최적화",
                    )
                )

        # 표본 관측 대안 유일 키는 미래 배치에서 중복이 발생할 수 있으므로(예: 우편번호)
        # 물리 UNIQUE INDEX로 자동 승격하지 않고 권고 노트/리포트에만 기록한다.
        alt_key_advisories: list[str] = []
        if pk_rec is not None:
            for alt_key in pk_rec.alternative_keys[:3]:
                if alt_key != pk_rec.columns:
                    alt_key_advisories.append(", ".join(alt_key))

        # 사용자가 명시적으로 확정한 UNIQUE 제약은 물리 UNIQUE INDEX로 생성한다.
        confirmed_uq_cols = list(built.confirmed_unique_cols.get(t_name, ()))
        for uq_col in confirmed_uq_cols:
            if pk_cols == [uq_col]:
                continue
            if (uq_col,) in indexed_tuples:
                table_indexes = [
                    idx.model_copy(
                        update={
                            "unique": True,
                            "reason": f"{idx.reason} · 사용자 확정 유일 제약(UNIQUE)",
                        }
                    )
                    if idx.columns == [uq_col]
                    else idx
                    for idx in table_indexes
                ]
            else:
                indexed_tuples.add((uq_col,))
                table_indexes.append(
                    IndexRecommendation(
                        table=t_name,
                        columns=[uq_col],
                        unique=True,
                        reason="사용자 확정 유일 제약(UNIQUE)",
                    )
                )

        # 분석 목적일 때 범주형 필터 컬럼 인덱스 추가
        if purpose is Purpose.ANALYTICS:
            for col in target_table.columns:
                src_cls = cls_by_col.get(col.source_columns[0])
                if (
                    src_cls is not None
                    and (t_name, col.name) not in built.slot_extract_specs
                    and src_cls.category
                    in {
                        ColumnRoleCategory.CATEGORICAL_NOMINAL,
                        ColumnRoleCategory.CATEGORICAL_ORDINAL,
                    }
                    and (col.name,) not in indexed_tuples
                ):
                    indexed_tuples.add((col.name,))
                    table_indexes.append(
                        IndexRecommendation(
                            table=t_name,
                            columns=[col.name],
                            unique=False,
                            reason="분석용 범주 필터/GROUP BY 성능 최적화",
                        )
                    )

        # 증분 적재 방식 결정
        watermark_col = temporal_cols[0] if temporal_cols else None
        if uses_surrogate:
            inc_mode = IncrementMode.APPEND
            upsert_keys: list[str] = []
            dedup = DeduplicationRule(enabled=False, keys=[])
        elif watermark_col is not None and pk_cols:
            inc_mode = IncrementMode.WATERMARK
            upsert_keys = list(pk_cols)
            dedup = DeduplicationRule(enabled=True, keys=list(pk_cols), keep="last")
        elif pk_cols:
            inc_mode = IncrementMode.UPSERT
            upsert_keys = list(pk_cols)
            dedup = DeduplicationRule(enabled=True, keys=list(pk_cols), keep="last")
        else:
            inc_mode = IncrementMode.APPEND
            upsert_keys = []
            dedup = DeduplicationRule(enabled=False, keys=[])

        notes: list[str] = []
        if propagated := built.propagated_key_hashes.get(t_name):
            notes.append(
                "연결된 키에 해시 정책을 적용합니다. " + ", ".join(f"`{c}`" for c in propagated)
            )
        if uses_surrogate:
            notes.append(
                "자연 PK 부재로 `GENERATED ALWAYS AS IDENTITY` 서로게이트 BIGINT 키와 "
                "APPEND 적재를 권고한다."
            )
        if t_name in built.omitted_derivations:
            notes.append(
                "정규화 후보 선택으로 산술 파생 컬럼을 테이블에서 제외하고 뷰/계산식 계산을 "
                f"권고한다: {', '.join(built.omitted_derivations[t_name])}"
            )
        if target_table.partition:
            notes.append(
                f"시계열 분석용 선언적 파티셔닝 반영: PARTITION BY {target_table.partition}"
            )
        if t_name in built.partition_notes:
            notes.extend(built.partition_notes[t_name])
        if confirmed_uq_cols:
            notes.append(
                "사용자 확정 유일(UNIQUE) 제약 반영: "
                + ", ".join(f"`{c}`" for c in confirmed_uq_cols)
            )
        if alt_key_advisories:
            notes.append(
                "표본 관측 유일 후보(비즈니스 규칙 확인 후 UNIQUE 제약 적용 검토): "
                + "; ".join(alt_key_advisories)
            )

        table_masking = dict(built.column_masking.get(t_name, {}))
        if table_masking:
            mask_summary = ", ".join(
                f"`{col_k}`={pol.value}" for col_k, pol in table_masking.items()
            )
            notes.append(f"사용자 확정 개인정보 보호 정책: {mask_summary}")

        smap = sensitivity_by_table.get(src_name)
        sensitive_cols: list[str] = []
        if smap is not None and smap.assignments:
            for item in smap.assignments:
                sensitive_cols.append(item.column)
                recommendation = (
                    _EMBEDDED_VALUE_RECOMMENDATION
                    if item.detector == EMBEDDED_DETECTOR
                    else masking_recommendation(item.types[0])
                )
                notes.append(
                    f"민감(PII) 컬럼 `{item.column}` [{item.level.value} / "
                    f"{', '.join(t.value for t in item.types)}]: "
                    f"{recommendation}"
                )

        all_indexes.extend(table_indexes)
        strategies.append(
            TableLoadStrategy(
                source_table=src_name,
                target_table=t_name,
                source_encoding=src_encoding,
                load_order_index=order_idx,
                depends_on=list(lo.depends_on),
                primary_key=pk_cols,
                uses_surrogate_key=uses_surrogate,
                increment_mode=inc_mode,
                upsert_keys=upsert_keys,
                watermark_column=watermark_col,
                deduplication=dedup,
                column_mappings=mappings,
                recommended_indexes=table_indexes,
                sensitive_columns=sensitive_cols,
                column_masking=table_masking,
                embedded_values=[
                    EmbeddedValueSource(
                        column=column, source_table=source_table, source_column=source_column
                    )
                    for (table, column), sources in embedded.items()
                    if table == src_name
                    for source_table, source_column in sources
                ],
                confirmed_unique_columns=confirmed_uq_cols,
                expected_row_count=bundle.source.row_count,
                notes=notes,
            )
        )

    index_ddl = _build_index_ddl(all_indexes)
    comment_ddl = build_column_comment_ddl(column_comments)
    return strategies, index_ddl, comment_ddl


def render_mermaid_erd(
    candidate: SchemaCandidate,
    relations: MultiTableRelationAnalysis,
    *,
    col_types: Mapping[tuple[str, str], exp.DataType] | None = None,
) -> str:
    """선택된 스키마 후보와 관계 정보를 Mermaid ``erDiagram`` 코드로 렌더링한다."""
    card_by_pair: dict[tuple[str, str], RelationshipCardinality] = {}
    for fk in relations.foreign_keys:
        card_by_pair[(fk.child_table, fk.parent_table)] = fk.cardinality

    lines: list[str] = ["erDiagram"]
    for table in candidate.tables:
        lines.append(f"    {table.name} {{")
        for col in table.columns:
            resolved_dt = col_types.get((table.name, col.name)) if col_types is not None else None
            mtype = _mermaid_type(col.physical_type, resolved_dt)
            tags: list[str] = []
            if col.is_primary_key:
                tags.append("PK")
            if col.foreign_key is not None:
                tags.append("FK")
            tag_str = f" {','.join(tags)}" if tags else ""
            lines.append(f"        {mtype} {col.name}{tag_str}")
        lines.append("    }")

    for table in candidate.tables:
        for col in table.columns:
            if col.foreign_key is None:
                continue
            parent_table = col.foreign_key.split("(", 1)[0]
            card = card_by_pair.get((table.name, parent_table), RelationshipCardinality.MANY_TO_ONE)
            connector = "||--o|" if card is RelationshipCardinality.ONE_TO_ONE else "||--o{"
            src_col = col.source_columns[0]
            label = (
                f"{col.name} (from {src_col})"
                if src_col != col.name and src_col != "__surrogate__"
                else col.name
            )
            lines.append(f'    {parent_table} {connector} {table.name} : "{label}"')

    return "\n".join(lines) + "\n"


def _mermaid_type(phys: PhysicalType, resolved_type: exp.DataType | None = None) -> str:
    """`ddl.sql`과 모순 없는 Mermaid `erDiagram` 타입 토큰을 반환한다."""
    if resolved_type is not None:
        pg = resolved_type.sql(dialect="postgres").upper()
        if pg in {"INT", "INTEGER"}:
            return "INT"
        if pg == "BIGINT":
            return "BIGINT"
        if pg.startswith("NUMERIC"):
            return "NUMERIC"
        if pg.startswith("VARCHAR"):
            return "VARCHAR"
        if pg == "TEXT":
            return "TEXT"
        if pg == "DOUBLE PRECISION":
            return "DOUBLE"
        return pg.replace(" ", "_")

    mapping = {
        PhysicalType.INTEGER: "BIGINT",
        PhysicalType.FLOAT: "DOUBLE",
        PhysicalType.DECIMAL: "NUMERIC",
        PhysicalType.BOOLEAN: "BOOLEAN",
        PhysicalType.DATE: "DATE",
        PhysicalType.TIME: "TIME",
        PhysicalType.TIMESTAMP: "TIMESTAMP",
        PhysicalType.TIMESTAMPTZ: "TIMESTAMPTZ",
        PhysicalType.JSON: "JSONB",
        PhysicalType.BINARY: "BYTEA",
        PhysicalType.STRING: "VARCHAR",
    }
    return mapping.get(phys, "TEXT")


_SKIPPED_KEY_MASKING_WARNING = "키 열 가리기 미적용"
_EMBEDDED_VALUE_RECOMMENDATION = (
    "글 속에 개인정보 열의 값이 들어 있어, 그 열을 가리면 글 전체를 해시로 저장"
)
# 내보내기에서 개인정보 컬럼 패턴의 슬롯 추출 정규식(고정부 포함)을 대신하는 표시
_REDACTED_SLOT_EXTRACT = "pii_pattern_redacted"


def plan_multi_table_load(
    bundles: Sequence[TableProfileBundle],
    relations: MultiTableRelationAnalysis,
    *,
    purpose: Purpose = Purpose.OLTP,
    decompose_strings: bool = True,
    mctx: MultiTableContext | None = None,
    overrides: SchemaOverrideSpec | None = None,
    name_style: NameStyle | str = NameStyle.ORIGINAL,
    overrides_resolved: bool = False,
) -> MultiTableLoadPlan:
    """Milestone E4 통합 실행: PII 탐지 → 후보 합성 → DDL+DuckDB 시험 적재 채점 → 플랜·ERD."""
    return build_multi_table_load_plan(
        bundles,
        relations,
        purpose=purpose,
        decompose_strings=decompose_strings,
        mctx=mctx,
        overrides=overrides,
        name_style=name_style,
        overrides_resolved=overrides_resolved,
    ).plan


def resolve_column_overrides(
    bundles: Sequence[TableProfileBundle],
    relations: MultiTableRelationAnalysis,
    overrides: SchemaOverrideSpec,
    *,
    name_style: NameStyle | str = NameStyle.ORIGINAL,
) -> tuple[SchemaOverrideSpec, list[str]]:
    """원본 표시명·정리된 이름을 원본 열과 표준 표 이름으로 연결한다."""
    if not overrides.columns:
        return overrides, []

    style = NameStyle(name_style)
    by_name = {bundle.source.table_name: bundle for bundle in bundles}
    legacy_table_names = _legacy_table_names(bundles)
    # 어느 이름 방식을 쓰든 저장된 계약이 참조할 수 있는 다른 방식의 이름도 별칭으로 받는다.
    original_table_names = _original_style_table_names(bundles)
    english_table_names = _english_style_table_names(bundles)
    legacy_unicode_table_names = _legacy_unicode_table_names(bundles)
    aliases: dict[str, set[str]] = {}
    column_names: dict[str, dict[str, str]] = {}
    ambiguous_columns: dict[str, set[str]] = {}
    for index, bundle in enumerate(bundles):
        table = bundle.source.table_name
        source = bundle.source
        original_names = {source.display_name}
        if source.source_kind in {TableSourceKind.CSV, TableSourceKind.TSV}:
            original_names.add(Path(source.display_name).stem)
        elif source.source_kind is TableSourceKind.XLSX_SHEET:
            sheet = source.display_name.removeprefix(f"{source.source_path}::")
            original_names.update({sheet, f"{Path(source.source_path).stem}_{sheet}"})
            if source.sheet_name is not None:
                original_names.add(source.sheet_name)
        # 이전 버전이 만든 ASCII 이름·`table_N` 대체 이름도 같은 표의 별칭으로 받는다.
        original_names.update(legacy_table_names[index])
        original_names.update(original_table_names[index])
        original_names.update(english_table_names[index])
        original_names.update(legacy_unicode_table_names[index])
        for name in original_names:
            aliases.setdefault(name, set()).add(table)

        used: set[str] = set()
        pk = relations.primary_keys.get(table)
        if pk is not None and pk.recommend_surrogate and pk.surrogate_column_name:
            _to_sql_ident(
                pk.surrogate_column_name,
                used=used,
                fallback_prefix="id",
                name_style=style,
            )

        legacy_used: set[str] = set()
        if pk is not None and pk.recommend_surrogate and pk.surrogate_column_name:
            _legacy_sql_ident(pk.surrogate_column_name, used=legacy_used, fallback_prefix="id")
        legacy_columns = {
            col.name: _legacy_sql_ident(col.name, used=legacy_used, fallback_prefix=f"c{col.index}")
            for col in bundle.ingest.columns
        }

        style_columns = {
            _to_sql_ident(
                col.name,
                used=used,
                fallback_prefix=f"c{col.index}",
                name_style=style,
            ): col.name
            for col in bundle.ingest.columns
        }

        # 어느 이름 방식을 쓰든 다른 방식으로 만든 컬럼 이름도 같은 열의 별칭으로 받는다.
        original_style_columns: dict[str, str] = {}
        original_used: set[str] = set()
        if pk is not None and pk.recommend_surrogate and pk.surrogate_column_name:
            candidate = original_ident(pk.surrogate_column_name, kind="column", used=original_used)
            original_used.add(candidate)
        for col in bundle.ingest.columns:
            candidate = original_ident(col.name, kind="column", used=original_used)
            original_used.add(candidate)
            original_style_columns[col.name] = candidate

        english_style_columns = _english_style_columns(bundle)
        legacy_unicode_columns = _legacy_unicode_columns(bundle)

        # 원본 열 이름과 겹치는 별칭은 어느 열을 뜻하는지 정할 수 없으므로 모호하게 남긴다.
        exact_columns = {col.name for col in bundle.ingest.columns}
        # 대소문자만 다른 이름이 여럿이면 집합 순회 순서에 기대지 않도록 모두 모아 둔다.
        exact_by_lower: dict[str, set[str]] = {}
        for name in exact_columns:
            exact_by_lower.setdefault(ascii_lower(name), set()).add(name)
        # 같은 이름을 두 개 이상의 열이 서로 다른 경로(영어/원본 생성 이름, 옛 별칭)로
        # 주장하면 어느 열을 뜻하는지 정할 수 없으므로 모호한 별칭으로 남긴다.
        alias_claims: dict[str, set[str]] = {}
        for alias, source_column in style_columns.items():
            alias_claims.setdefault(alias, set()).add(source_column)
        for mapping in (
            original_style_columns,
            english_style_columns,
            legacy_columns,
            legacy_unicode_columns,
        ):
            for source_column, alias in mapping.items():
                alias_claims.setdefault(alias, set()).add(source_column)

        names: dict[str, str] = {name: name for name in exact_columns}
        ambiguous: set[str] = set()
        for alias, claimants in alias_claims.items():
            if alias in exact_columns:
                # 별칭이 원본 열 이름과 똑같이 있으면 그 열을 정확 일치로 먼저 본다.
                # 다른 열이 같은 별칭을 함께 주장하면 어느 열인지 정할 수 없다.
                if claimants <= {alias}:
                    names[alias] = alias
                else:
                    ambiguous.add(alias)
                continue
            folded = exact_by_lower.get(ascii_lower(alias), set())
            if folded:
                # 대소문자만 다른 별칭은 접힌 이름이 같은 원본 열이 하나뿐이고,
                # 그 열만 별칭을 주장할 때만 그 열로 받는다. 후보가 여럿이면
                # 집합 순회 순서와 무관하게 항상 모호하다.
                if len(folded) == 1 and claimants == folded:
                    names[alias] = next(iter(folded))
                else:
                    ambiguous.add(alias)
                    ambiguous.update(folded)
                continue
            if len(claimants) == 1:
                names[alias] = next(iter(claimants))
            else:
                ambiguous.add(alias)
        column_names[table] = names
        ambiguous_columns[table] = ambiguous

    resolved: list[ColumnOverride] = []
    warnings: list[str] = []
    unresolved_masking: list[str] = []
    for override in overrides.columns:
        requested_table = override.table
        # 표 이름은 직접 일치와 모든 별칭 후보를 함께 본다. 서로 다른 표를 가리키면
        # 하나로 정해지지 않은 것으로 본다(영어 이름과 다른 표의 원본 이름 충돌).
        table_candidates: set[str] = set()
        direct = by_name.get(requested_table)
        if direct is not None:
            table_candidates.add(direct.source.table_name)
        table_candidates.update(aliases.get(requested_table, set()))
        table = ""
        issue = "적용 대상을 찾지 못했습니다."
        if len(table_candidates) > 1:
            issue = "적용 대상이 하나로 정해지지 않았습니다."
        elif len(table_candidates) == 1:
            table = next(iter(table_candidates))

        column: str | None = None
        if table:
            ambiguous_names = {ascii_lower(name) for name in ambiguous_columns.get(table, set())}
            if ascii_lower(override.source_column) in ambiguous_names:
                issue = "적용 대상 열이 하나로 정해지지 않았습니다."
            else:
                column = column_names[table].get(override.source_column)
        if column is None:
            message = f"오버라이드 {issue} {override.table!r}.{override.source_column!r}"
            if override.masking is not MaskingPolicy.NONE:
                unresolved_masking.append(message)
            else:
                warnings.append(message)
            continue
        resolved.append(override.model_copy(update={"table": table, "source_column": column}))

    if unresolved_masking:
        raise InputError(
            "개인정보 보호(mask/hash) 오버라이드가 적용 대상 열을 찾지 못해 적재를 "
            "중단했습니다: " + "; ".join(unresolved_masking)
        )

    return overrides.model_copy(update={"columns": resolved}), warnings


@dataclass(frozen=True)
class LoadPlanningResult:
    plan: MultiTableLoadPlan
    skipped_key_masking: dict[str, dict[str, MaskingPolicy]]
    warnings: list[str]
    sensitivity_by_table: dict[str, SensitivityMap]


def build_multi_table_load_plan(
    bundles: Sequence[TableProfileBundle],
    relations: MultiTableRelationAnalysis,
    *,
    purpose: Purpose,
    decompose_strings: bool,
    mctx: MultiTableContext | None,
    overrides: SchemaOverrideSpec | None,
    name_style: NameStyle | str = NameStyle.ORIGINAL,
    overrides_resolved: bool = False,
    stored_tables: Mapping[str, StoredTable] | None = None,
) -> LoadPlanningResult:
    """적재 계획 및 관계 분석과 별도로 보고할 마스킹 경고를 만든다.

    ``overrides_resolved``가 참이면 ``overrides``가 이미 표준 표 이름과 원본 열
    이름으로 확정된 것으로 보고 다시 해석하지 않는다. 한 번 확정한 결과는 표준
    이름이 다른 표의 별칭과 겹칠 수 있어 재해석하면 모호해지기 때문이다.

    ``stored_tables``는 이어서 저장할 DB에 이미 있는 표다. 다른 열로 계산할 수 있는 열도
    그 표에 있으면 계획에서 빼지 않고, 열 이름·키·적재 순서를 그 표에 맞춘다. 앞서 글에서
    떼어 둔 열도 그때의 규칙으로 채우며, ``decompose_strings``가 거짓이면 떼지 않는다.
    """
    if not decompose_strings:
        stored_tables = {
            name: replace(table, pieces={}) for name, table in (stored_tables or {}).items()
        }
    override_warnings: list[str] = []
    masking: dict[tuple[str, str], MaskingPolicy] = {}
    if overrides is not None:
        if overrides_resolved:
            masking = {(ov.table, ov.source_column): ov.masking for ov in overrides.columns}
        else:
            overrides, override_warnings = resolve_column_overrides(
                bundles, relations, overrides, name_style=name_style
            )
            masking = {(ov.table, ov.source_column): ov.masking for ov in overrides.columns}

    # S7 결정론적 PII·민감 컬럼 탐지 (원본 셀 값 비노출)
    sensitivity_by_table: dict[str, SensitivityMap] = {}
    for bundle in bundles:
        slot = None
        if mctx is not None:
            slot = mctx.activate(bundle.source.table_id)
        sensitivity_by_table[bundle.source.table_name] = detect_table_sensitivity(bundle, slot)
    embedded = find_embedded_values(mctx, bundles, relations, sensitivity_by_table)
    sensitivity_by_table = with_embedded_columns(sensitivity_by_table, embedded)

    scope = _protection_scope(relations, masking, embedded)
    if overrides is not None and scope.linked_texts:
        overrides = _with_text_hashes(overrides, scope.linked_texts)
    cycle_warnings = scope.cycle_warnings
    for fk in scope.links:
        if fk.orphan_rows > 0:
            cycle_warnings.append(
                f"물리 FK `{fk.child_table}.{fk.child_columns[0]}` → "
                f"`{fk.parent_table}.{fk.parent_columns[0]}`에 참조 대상 없는 고아 행 "
                f"{fk.orphan_rows}건이 존재한다(포함률 {fk.inclusion_rate:.1%}). "
                "PostgreSQL FK 제약 적용 전 고아 행 정제·격리(quarantine) 또는 "
                "부모 키 보완이 필요하다."
            )

    merged_profiles, merged_stats, merged_sampling = _merge_profiles_and_stats(bundles)

    total_derivations = sum(
        len(relations.table_relations[b.source.table_name].derivations)
        for b in bundles
        if b.source.table_name in relations.table_relations
    )

    built_candidates: list[_BuiltCandidate] = []

    # C1: 기본 관계형 스키마 (PK + FK + 문자열 슬롯 분해 반영, 원본 파생 컬럼 유지)
    c1 = _build_candidate(
        "C1_RELATIONAL",
        SchemaPattern.THIRD_NORMAL_FORM,
        (
            "모든 원본 테이블을 보존하면서 최적 PK·교차 FK 및 규칙 문자열 가변 슬롯을 "
            "컬럼/숨은 FK로 반영한 균형형 관계형 스키마"
        ),
        bundles,
        relations,
        scope,
        decompose_strings=decompose_strings,
        omit_derivations=False,
        analytics_mode=False,
        overrides=overrides,
        name_style=name_style,
        stored_tables=stored_tables,
    )
    built_candidates.append(c1)

    # C2: 산술 파생 중복을 제거한 3NF 정규화 후보 (또는 원본 최소 변환 아카이브 후보)
    if total_derivations > 0:
        c2 = _build_candidate(
            "C2_NORMALIZED",
            SchemaPattern.THIRD_NORMAL_FORM,
            (
                "산술 파생 중복 컬럼을 테이블에서 제외(뷰/계산식 위임)해 갱신 이상을 방지하는 "
                "OLTP 3NF 정규화 스키마"
            ),
            bundles,
            relations,
            scope,
            decompose_strings=decompose_strings,
            omit_derivations=True,
            analytics_mode=False,
            overrides=overrides,
            name_style=name_style,
            stored_tables=stored_tables,
        )
        built_candidates.append(c2)

    if decompose_strings and c1.materialized_slot_count > 0:
        c2_raw = _build_candidate(
            "C2_COMPACT_RAW",
            SchemaPattern.WIDE,
            (
                "문자열 슬롯 분해 없이 원본 컬럼 구조를 최소 변환으로 보존하는 "
                "아카이브/스테이징 스키마"
            ),
            bundles,
            relations,
            scope,
            decompose_strings=False,
            omit_derivations=False,
            analytics_mode=False,
            overrides=overrides,
            name_style=name_style,
            stored_tables=stored_tables,
        )
        built_candidates.append(c2_raw)

    # C3: 분석·BI용 스키마 (파생 지표 보존 + 시계열 파티셔닝 + 범주/시간 인덱스 확장)
    c3 = _build_candidate(
        "C3_ANALYTICS",
        SchemaPattern.STAR,
        (
            "파생 수치 지표와 문자열 분해 슬롯을 물리 컬럼으로 유지하고 시계열 파티셔닝 및 "
            "범주/FK 인덱스를 강화한 분석·BI 스키마"
        ),
        bundles,
        relations,
        scope,
        decompose_strings=decompose_strings,
        omit_derivations=False,
        analytics_mode=True,
        overrides=overrides,
        name_style=name_style,
        stored_tables=stored_tables,
    )
    built_candidates.append(c3)

    scored: list[tuple[Scorecard, _BuiltCandidate, str, dict[tuple[str, str], exp.DataType]]] = []
    for built in built_candidates:
        sc, ddl, col_types = _score_candidate(
            built,
            purpose,
            bundles,
            relations,
            merged_profiles,
            merged_stats,
            merged_sampling,
            total_derivations,
            sensitivity_by_table,
            mctx,
        )
        scored.append((sc, built, ddl, col_types))

    # DDL 검증 통과 + 가중 총점 최고 후보 선택 (동률 시 candidate_id 길이 짧은 순)
    scored.sort(
        key=lambda item: (
            item[0].validation.ddl_parse_ok,
            item[0].weighted_total,
            -len(item[0].candidate_id),
        ),
        reverse=True,
    )
    best_sc, best_built, best_ddl, best_col_types = scored[0]

    load_order = _topological_order(best_built.candidate, stored_tables)
    table_plans, index_ddl, comment_ddl = _build_table_load_strategies(
        best_built,
        load_order,
        bundles,
        relations,
        purpose,
        best_col_types,
        sensitivity_by_table,
        embedded,
    )
    erd_mermaid = render_mermaid_erd(best_built.candidate, relations, col_types=best_col_types)

    plan = MultiTableLoadPlan(
        purpose=purpose,
        selected_candidate_id=best_sc.candidate_id,
        candidates=[item[1].candidate for item in scored],
        scorecards=[item[0] for item in scored],
        load_order=load_order,
        table_plans=table_plans,
        ddl_sql=best_ddl,
        index_ddl_sql=index_ddl,
        comment_ddl_sql=comment_ddl,
        erd_mermaid=erd_mermaid,
        cycle_warnings=cycle_warnings,
    )
    skipped = best_built.skipped_key_masking
    masking_warnings = [
        f"{_SKIPPED_KEY_MASKING_WARNING} {table!r}.{column!r}. "
        "키를 가리려면 hash 정책을 지정해 주세요."
        for table, columns in skipped.items()
        for column in columns
    ]
    masking_warnings.extend(
        f"연결된 키에 해시 정책을 적용합니다. {table!r}.{column!r}"
        for table, columns in best_built.propagated_key_hashes.items()
        for column in columns
    )
    masking_warnings.extend(
        f"가린 값이 글 속에 든 열도 해시로 저장합니다. {table!r}.{column!r}"
        for table, column in sorted(scope.linked_texts)
    )
    return LoadPlanningResult(
        plan, skipped, [*override_warnings, *masking_warnings], sensitivity_by_table
    )


def _on_one_line(value: str) -> str:
    """보고서의 표와 목록이 깨지지 않게 줄바꿈을 빈칸으로 바꾼다."""
    return value.replace("\r\n", " ").replace("\r", " ").replace("\n", " ")


def render_analysis_report(bundle: MultiTableAnalysisBundle) -> str:
    """다중 테이블 분석·패턴 분해·PK/FK·시험 적재·PII·적재 계획을 Markdown으로 렌더링한다."""
    lp = bundle.load_plan
    rel = bundle.relations
    total_rows = sum(t.source.row_count for t in bundle.tables)
    slot_fk_count = sum(1 for fk in rel.foreign_keys if fk.child_slot_name is not None)
    selected_sc = next(
        (sc for sc in lp.scorecards if sc.candidate_id == lp.selected_candidate_id),
        lp.scorecards[0] if lp.scorecards else None,
    )
    total_pii = sum(len(tp.sensitive_columns) for tp in lp.table_plans)

    trial_summary = "미실행"
    if selected_sc is not None:
        v = selected_sc.validation
        if v.trial_load_executed:
            status_lbl = "통과" if v.trial_load_ok else "실패"
            trial_summary = (
                f"{status_lbl} (캐스팅 실패 {v.cast_failure_count}건, "
                f"PK 위반 {v.pk_violation_count}건, FK 고아 {v.fk_violation_count}건, "
                f"손실률 {v.data_loss_rate:.2%})"
            )
        else:
            trial_summary = f"미실행 (FK 고아 관측 {v.fk_violation_count}건)"

    lines: list[str] = [
        "# AutomaticETL 다중 테이블 결정론적 분석 및 DB 적재 계획 리포트",
        "",
        "## 1. 전체 요약",
        "",
        f"- **분석 목적(`purpose`)**: `{bundle.purpose.value}`",
        f"- **선택된 최적 스키마 후보**: `{lp.selected_candidate_id}`",
        f"- **입력 테이블 수**: {len(bundle.tables)}개 (총 {total_rows:,}행)",
        f"- **탐지된 교차 FK 관계**: {len(rel.foreign_keys)}건 "
        f"(규칙 문자열 숨은 슬롯 FK {slot_fk_count}건 포함)",
        f"- **DuckDB 시험 적재 검증**: {trial_summary}",
        f"- **탐지된 민감(PII) 컬럼**: {total_pii}건",
        "- **AI/LLM 사용 여부**: 미사용 (100% 결정론적 통계·규칙 엔진)",
        "",
    ]

    if lp.cycle_warnings or bundle.warnings:
        lines.append("### 주의 및 경고")
        for w in [*lp.cycle_warnings, *bundle.warnings]:
            lines.append(f"- {w}")
        lines.append("")

    # 후보 점수표
    lines.extend(
        [
            "## 2. 스키마 후보 평가표",
            "",
            (
                "| 순위 | 후보 ID | 패턴 | 무결성 | 중복도 | 용도적합 | "
                "적재단순 | 확장성 | 가중총점 | DDL 검증 | 시험 적재 |"
            ),
            "|---:|---|---|---:|---:|---:|---:|---:|---:|---|---|",
        ]
    )
    cand_by_id = {c.id: c for c in lp.candidates}
    for rank, sc in enumerate(lp.scorecards, start=1):
        cand = cand_by_id[sc.candidate_id]
        mark = " **★**" if sc.candidate_id == lp.selected_candidate_id else ""
        ddl_mark = "통과" if sc.validation.ddl_parse_ok else "실패"
        if not sc.validation.trial_load_executed:
            trial_mark = "미실행"
        elif sc.validation.trial_load_ok:
            trial_mark = "통과"
        else:
            issues = sc.validation.constraint_violation_count + sc.validation.cast_failure_count
            trial_mark = f"실패 ({issues}건)"
        lines.append(
            f"| {rank} | `{sc.candidate_id}`{mark} | `{cand.pattern.value}` | "
            f"{sc.integrity.score:.1f} | {sc.redundancy.score:.1f} | "
            f"{sc.fitness.score:.1f} | {sc.load_simplicity.score:.1f} | "
            f"{sc.extensibility.score:.1f} | **{sc.weighted_total:.2f}** | "
            f"{ddl_mark} | {trial_mark} |"
        )
    lines.append("")

    # Mermaid ERD
    lines.extend(
        [
            "## 3. 엔티티 관계도 (ERD)",
            "",
            "```mermaid",
            lp.erd_mermaid.rstrip(),
            "```",
            "",
        ]
    )

    # 교차 FK 표
    lines.extend(["## 4. 테이블 간 관계(FK) 분석", ""])
    if rel.foreign_keys:
        lines.extend(
            [
                (
                    "| 자식 테이블 | 자식 컬럼(슬롯) | 기수성 | 부모 테이블 | "
                    "부모 컬럼 | 포함률 | 부모커버리지 | 고아행 | 신뢰도 |"
                ),
                "|---|---|---|---|---|---:|---:|---:|---:|",
            ]
        )
        for fk in rel.foreign_keys:
            child_col = ", ".join(fk.child_columns)
            if fk.child_slot_name:
                child_col = f"`{child_col}` → 슬롯 `{fk.child_slot_name}`"
            else:
                child_col = f"`{child_col}`"
            parent_col = f"`{', '.join(fk.parent_columns)}`"
            lines.append(
                f"| `{fk.child_table}` | {child_col} | `{fk.cardinality.value}` | "
                f"`{fk.parent_table}` | {parent_col} | {fk.inclusion_rate:.1%} | "
                f"{fk.parent_coverage:.1%} | {fk.orphan_rows} | {fk.confidence:.2f} |"
            )
    else:
        lines.append("- 탐지된 교차 테이블 외래 키가 없다.")
    lines.append("")

    # 테이블별 칼럼 유형·결측치·문자열 패턴·PK 분석
    plan_by_table = {tp.source_table: tp for tp in lp.table_plans}
    lines.extend(["## 5. 테이블별 칼럼 프로파일 · 문자열 분해 · PK 선정", ""])
    for tb in bundle.tables:
        t_name = tb.source.table_name
        pk = rel.primary_keys.get(t_name)
        tp_info = plan_by_table.get(t_name)
        enc_lbl = tp_info.source_encoding if tp_info is not None else "utf-8"
        lines.append(f"### `{t_name}` ({tb.source.display_name})")
        lines.append(
            f"- **규모**: {tb.source.row_count:,}행 x {tb.source.column_count}컬럼 "
            f"(`{tb.source.source_kind.value}`, 인코딩 `{enc_lbl}`)"
        )
        if pk is not None:
            if pk.recommend_surrogate:
                lines.append(
                    f"- **권고 PK**: 서로게이트 IDENTITY 키 `{pk.surrogate_column_name}` "
                    f"(사유: {'; '.join(pk.reasons)})"
                )
            else:
                pk_label = ", ".join(f"`{c}`" for c in pk.columns)
                lines.append(
                    f"- **권고 PK**: {pk_label} (점수 {pk.score:.1f}, "
                    f"피참조 {pk.referenced_by_count}건 — {'; '.join(pk.reasons)})"
                )
            alt_labels = [", ".join(f"`{c}`" for c in ak) for ak in pk.alternative_keys[:3]]
            if alt_labels:
                lines.append(
                    "- **표본 관측 유일 후보(업무 규칙 확인 후 UNIQUE 검토)**: "
                    + "; ".join(alt_labels)
                )
        lines.extend(
            [
                "",
                "| 컬럼 | 물리 타입 | 분석 유형 | 결측 수(비율) | 고유값 수 | 기수성 | 비고 |",
                "|---|---|---|---:|---:|---:|---|",
            ]
        )
        pattern_cols: list[ColumnClassification] = []
        sensitive_set = set(tp_info.sensitive_columns) if tp_info is not None else set()
        for cls in tb.classifications:
            note_parts: list[str] = []
            if cls.column in sensitive_set:
                note_parts.append("PII 민감 컬럼")
            if cls.index_meta is not None and cls.index_meta.likely_surrogate_index:
                note_parts.append("단조 순번 인덱스")
            if cls.ordinal_order:
                note_parts.append(f"서열: {' < '.join(cls.ordinal_order[:5])}")
            if cls.string_pattern is not None:
                note_parts.append(f"패턴 `{cls.string_pattern.template}`")
                pattern_cols.append(cls)
            lines.append(
                f"| `{cls.column}` | `{cls.physical_type.value}` | `{cls.category.value}` | "
                f"{cls.missing_count} ({cls.missing_rate:.1%}) | {cls.unique_count} | "
                f"{cls.cardinality_ratio:.2f} | {_on_one_line('; '.join(note_parts)) or '-'} |"
            )
        lines.append("")

        if pattern_cols:
            lines.append("#### 규칙성 문자열 내부 구조 분해")
            for pcol in pattern_cols:
                sp = pcol.string_pattern
                assert sp is not None
                lines.append(
                    f"- **`{pcol.column}`**: 템플릿 `{_on_one_line(sp.template)}` "
                    f"(전략 `{sp.strategy}`, 일치율 {sp.coverage:.1%}, "
                    f"정규식 `{_on_one_line(sp.regex_pattern)}`)"
                )
                for seg in sp.segments:
                    if seg.kind is StringSegmentKind.LITERAL:
                        literal = _on_one_line(seg.literal_value or "")
                        lines.append(f"  - [{seg.position}] 고정부: `{literal}`")
                    else:
                        cat_v = seg.slot_category.value if seg.slot_category else "-"
                        lines.append(
                            f"  - [{seg.position}] 가변 슬롯 `{seg.slot_name}`: "
                            f"유형 `{cat_v}`, 고유 {seg.unique_count}개, "
                            f"마스크 `{seg.sample_pattern}`, 추출 `{seg.extract_sql_hint}`"
                        )
            lines.append("")

        trel = rel.table_relations.get(t_name)
        if trel is not None and (trel.derivations or trel.hierarchies or trel.correlations):
            lines.append("#### 테이블 내부 관계")
            for d in trel.derivations:
                lines.append(f"- 파생 컬럼: `{d.target}` ← {d.rule_hint}")
            for h in trel.hierarchies:
                lines.append(f"- 계층 관계: `{' → '.join(h.path)}`")
            for corr in trel.correlations[:5]:
                lines.append(
                    f"- 상관관계: `{corr.a}` ↔ `{corr.b}` ({corr.method.value} r={corr.value:.2f})"
                )
            lines.append("")

    # 개인정보(PII) · 민감 컬럼 탐지 요약
    pii_notes = [
        (tp.target_table, note)
        for tp in lp.table_plans
        for note in tp.notes
        if note.startswith("민감(PII) 컬럼")
    ]
    if pii_notes:
        lines.extend(["### 개인정보(PII) · 민감 컬럼 탐지 및 마스킹 권고", ""])
        for tbl_name, note in pii_notes:
            lines.append(f"- `{tbl_name}` — {note}")
        lines.append("")

    # 위상 적재 계획
    lines.extend(
        [
            "## 6. 최적 DB 위상 적재 계획 (Load Plan)",
            "",
            (
                "| 순서 | 대상 테이블 | 원본 인코딩 | 선행 의존 테이블 | PK | 증분 전략 | "
                "워터마크 | 기대 행수 | 민감 컬럼 | 권고 인덱스 수 |"
            ),
            "|---:|---|---|---|---|---|---|---:|---:|---:|",
        ]
    )
    for tp in lp.table_plans:
        deps = ", ".join(f"`{d}`" for d in tp.depends_on) if tp.depends_on else "-"
        pks = ", ".join(f"`{c}`" for c in tp.primary_key) if tp.primary_key else "-"
        wm = f"`{tp.watermark_column}`" if tp.watermark_column else "-"
        lines.append(
            f"| {tp.load_order_index + 1} | `{tp.target_table}` | `{tp.source_encoding}` | "
            f"{deps} | {pks} | `{tp.increment_mode.value}` | {wm} | "
            f"{tp.expected_row_count:,} | {len(tp.sensitive_columns)} | "
            f"{len(tp.recommended_indexes)} |"
        )
    lines.append("")

    # 비-identity 변환 매핑 요약
    non_id_maps = [
        m for tp in lp.table_plans for m in tp.column_mappings if m.transform != "identity"
    ]
    if non_id_maps:
        lines.extend(
            [
                "### 주요 컬럼 변환·추출 규칙",
                "",
                "| 대상 테이블 | 대상 컬럼 | 원본 컬럼 | 변환식 | 캐스팅 타입 | 결측 정책 |",
                "|---|---|---|---|---|---|",
            ]
        )
        for m in non_id_maps:
            lines.append(
                f"| `{m.target_table}` | `{m.target_column}` | `{m.source_column}` | "
                f"`{m.transform}` | `{m.type_cast}` | `{m.null_handling.value}` |"
            )
        lines.append("")

    # PostgreSQL DDL
    full_ddl = lp.ddl_sql.rstrip()
    if lp.index_ddl_sql.strip():
        full_ddl = f"{full_ddl}\n\n-- Recommended Indexes\n{lp.index_ddl_sql.rstrip()}"
    if lp.comment_ddl_sql.strip():
        full_ddl = f"{full_ddl}\n\n-- Column Comments\n{lp.comment_ddl_sql.rstrip()}"
    lines.extend(
        [
            "## 7. 검증 완료 PostgreSQL DDL (`ddl.sql`)",
            "",
            "```sql",
            full_ddl,
            "```",
            "",
        ]
    )
    return "\n".join(lines)


def personal_columns_by_table(bundle: MultiTableAnalysisBundle) -> dict[str, frozenset[str]]:
    """원본 테이블별 개인정보 컬럼(S7 탐지 컬럼 + 사용자가 마스킹·해시로 확정한 컬럼)을 모은다."""
    personal: dict[str, set[str]] = {}
    for tp in bundle.load_plan.table_plans:
        columns = personal.setdefault(tp.source_table, set())
        columns.update(tp.sensitive_columns)
        columns.update(
            column
            for column, policy in tp.column_masking.items()
            if policy is not MaskingPolicy.NONE
        )
    return {table: frozenset(columns) for table, columns in personal.items()}


_PATTERN_NOTE = " · 패턴: "
_PROTECTION_NOTES = tuple(f" · 개인정보보호: {policy.value}" for policy in MaskingPolicy)


def _without_pattern_note(description: str) -> str:
    """컬럼 설명에서 문자열 패턴 조각(`패턴: …`)을 통째로 뺀다(고정부가 원본 값의 일부일 수 있다).

    설명은 `유형 · 원본 · 패턴 · 개인정보보호` 순서로 만든다. 패턴 템플릿에는 고정부가
    그대로 들어가 ` · `를 담을 수도 있으므로 설명을 구분자로 다시 나누지 않는다. `패턴:`
    표시부터 끝까지를 지우고, 그 뒤에 붙는 `개인정보보호:` 표시만 되살린다.
    """
    start = description.find(_PATTERN_NOTE)
    if start < 0:
        return description
    head, tail = description[:start], description[start:]
    kept: list[str] = []
    while True:
        note = next((n for n in _PROTECTION_NOTES if tail.endswith(n)), None)
        if note is None:
            break
        kept.insert(0, note)
        tail = tail[: -len(note)]
    return head + "".join(kept)


def _redacted_stat(st: ColumnStats) -> ColumnStats:
    """통계 한 건에서 개별 값(상위 범주 값·수치 분위·시점 범위)을 뺀다.

    종류·엔트로피·고유 비율 같은 요약은 남긴다.
    """
    categorical = (
        None if st.categorical is None else st.categorical.model_copy(update={"top_values": []})
    )
    return st.model_copy(update={"numeric": None, "categorical": categorical, "temporal": None})


def _redacted_classification(cls: ColumnClassification) -> ColumnClassification:
    """분류 한 건에서 서열 값·문자열 패턴과, 패턴 템플릿(고정부 포함)을 인용한 사유를 뺀다."""
    template = cls.string_pattern.template if cls.string_pattern is not None else None
    reasons = [reason for reason in cls.reasons if template is None or template not in reason]
    return cls.model_copy(update={"ordinal_order": [], "string_pattern": None, "reasons": reasons})


def _redacted_table(tb: TableProfileBundle, personal: frozenset[str]) -> TableProfileBundle:
    if not personal:
        return tb
    stats = [_redacted_stat(st) if st.column in personal else st for st in tb.stats]
    classifications = [
        _redacted_classification(cls) if cls.column in personal else cls
        for cls in tb.classifications
    ]
    strata = [s for s in tb.sampling.strata if s.column not in personal]
    sampling = (
        tb.sampling
        if len(strata) == len(tb.sampling.strata)
        else tb.sampling.model_copy(update={"strata": strata})
    )
    return tb.model_copy(
        update={"stats": stats, "classifications": classifications, "sampling": sampling}
    )


def _redacted_target_table(table: TargetTable, personal: frozenset[str]) -> TargetTable:
    if not personal:
        return table
    columns = [
        col.model_copy(update={"description": _without_pattern_note(col.description)})
        if any(src in personal for src in col.source_columns)
        else col
        for col in table.columns
    ]
    return table.model_copy(update={"columns": columns})


def _redacted_table_plan(tp: TableLoadStrategy, personal: frozenset[str]) -> TableLoadStrategy:
    """개인정보 컬럼의 패턴에서 슬롯을 뽑는 변환식을 자리 표시로 바꾼다.

    추출 정규식에 원본 값의 고정부가 들어 있을 수 있다. `sensitive_columns`·`column_masking`
    같은 개인정보 표시는 그대로 둔다.
    """
    if not personal:
        return tp
    mappings = [
        m.model_copy(update={"transform": _REDACTED_SLOT_EXTRACT})
        if m.source_column in personal and "regexp_extract(" in m.transform
        else m
        for m in tp.column_mappings
    ]
    return tp.model_copy(update={"column_mappings": mappings})


def _redacted_relations(
    relations: MultiTableRelationAnalysis, personal_by_table: Mapping[str, frozenset[str]]
) -> MultiTableRelationAnalysis:
    if not any(personal_by_table.values()):
        return relations
    foreign_keys = [
        fk.model_copy(update={"child_extract_sql": None})
        if fk.child_extract_sql is not None
        and any(
            col in personal_by_table.get(fk.child_table, frozenset()) for col in fk.child_columns
        )
        else fk
        for fk in relations.foreign_keys
    ]
    return relations.model_copy(update={"foreign_keys": foreign_keys})


def _redacted_load_plan(
    lp: MultiTableLoadPlan, personal_by_table: Mapping[str, frozenset[str]]
) -> MultiTableLoadPlan:
    if not any(personal_by_table.values()):
        return lp
    source_by_target = {tp.target_table: tp.source_table for tp in lp.table_plans}
    candidates = [
        cand.model_copy(
            update={
                "tables": [
                    _redacted_target_table(
                        table,
                        personal_by_table.get(source_by_target.get(table.name, ""), frozenset()),
                    )
                    for table in cand.tables
                ]
            }
        )
        for cand in lp.candidates
    ]
    table_plans = [
        _redacted_table_plan(tp, personal_by_table.get(tp.source_table, frozenset()))
        for tp in lp.table_plans
    ]
    return lp.model_copy(update={"candidates": candidates, "table_plans": table_plans})


def redact_personal_values(bundle: MultiTableAnalysisBundle) -> MultiTableAnalysisBundle:
    """개인정보 컬럼의 개별 값을 뺀 내보내기용 번들 사본을 만든다. 원본 번들은 바꾸지 않는다.

    UI API 응답과 실제 적재는 원본 번들을 그대로 쓰고, 디스크로 내보내는 파일에만 이 사본을
    쓴다. 개인정보 컬럼에서는 상위 범주 값·수치 최솟값/최댓값·분위수·시점 범위·서열 값·
    문자열 패턴(고정부와 그 템플릿을 인용한 사유·컬럼 설명·슬롯 추출식 포함)·층화 값을
    뺀다. 컬럼 이름·분류 라벨·결측·고유값 수·엔트로피·비율 같은 요약은 남긴다.

    적재 계획의 DDL·인덱스·컬럼 코멘트·ERD 문자열(`ddl_sql`·`index_ddl_sql`·`comment_ddl_sql`·
    `erd_mermaid`)은 다시 만들지 않고 그대로 옮긴다. 지금은 테이블·컬럼 이름과 타입만으로
    만들어 값이 들어가지 않기 때문이다. 이 문자열에 설명이나 표본 값이 들어가게 바뀌면
    여기서도 가려야 한다.
    """
    personal_by_table = personal_columns_by_table(bundle)
    tables = [
        _redacted_table(tb, personal_by_table.get(tb.source.table_name, frozenset()))
        for tb in bundle.tables
    ]
    return bundle.model_copy(
        update={
            "tables": tables,
            "relations": _redacted_relations(bundle.relations, personal_by_table),
            "load_plan": _redacted_load_plan(bundle.load_plan, personal_by_table),
        }
    )


def export_multi_table_bundle(
    bundle: MultiTableAnalysisBundle,
    out_dir: str | Path,
) -> dict[str, Path]:
    """분석 번들을 DDL·적재플랜·관계 JSON·Mermaid ERD·Markdown 리포트로 저장한다.

    파일에는 개인정보 컬럼의 개별 값을 쓰지 않는다(`redact_personal_values`). 인자로 받은
    번들 자체는 바꾸지 않는다.
    """
    target = Path(out_dir)
    target.mkdir(parents=True, exist_ok=True)

    export_bundle = redact_personal_values(bundle)
    lp = export_bundle.load_plan
    ddl_content = lp.ddl_sql.rstrip() + "\n"
    if lp.index_ddl_sql.strip():
        ddl_content += "\n-- Recommended Indexes\n" + lp.index_ddl_sql.rstrip() + "\n"
    if lp.comment_ddl_sql.strip():
        ddl_content += "\n-- Column Comments\n" + lp.comment_ddl_sql.rstrip() + "\n"

    report_md = render_analysis_report(export_bundle)

    files: dict[str, tuple[Path, str]] = {
        "ddl.sql": (target / "ddl.sql", ddl_content),
        "load_plan.json": (target / "load_plan.json", lp.model_dump_json(indent=2) + "\n"),
        "relations.json": (
            target / "relations.json",
            export_bundle.relations.model_dump_json(indent=2) + "\n",
        ),
        "analysis_bundle.json": (
            target / "analysis_bundle.json",
            export_bundle.model_dump_json(indent=2) + "\n",
        ),
        "erd.mmd": (target / "erd.mmd", lp.erd_mermaid),
        "analysis_report.md": (target / "analysis_report.md", report_md),
    }

    written: dict[str, Path] = {}
    for key, (path, content) in files.items():
        path.write_text(content, encoding="utf-8")
        written[key] = path
    return written


__all__ = [
    "LoadPlanningResult",
    "build_multi_table_load_plan",
    "canonical_key_value",
    "export_multi_table_bundle",
    "parse_temporal_date",
    "parse_temporal_time",
    "parse_temporal_timestamp",
    "personal_columns_by_table",
    "plan_multi_table_load",
    "redact_personal_values",
    "render_analysis_report",
    "render_mermaid_erd",
    "resolve_column_overrides",
]
