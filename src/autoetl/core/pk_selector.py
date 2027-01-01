"""테이블별 최적 Primary Key 선정기(Milestone E3).

후보 키(유일성 100% + 결측 0건)를 결정론적 점수표로 평가해
최적의 PK를 확정하고, 적합한 자연/비즈니스 키가 없으면 서로게이트 키를 권고한다.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence

from autoetl.contracts import (
    CandidateKey,
    ColumnClassification,
    ColumnProfile,
    ColumnRoleCategory,
    CrossTableForeignKey,
    PrimaryKeyRecommendation,
    TableProfileBundle,
)
from autoetl.core.stages.s02_profile import APPROX_NOTE, PADDED_MARKER_NOTE

_CAMEL_RE = re.compile(r"([a-z0-9])([A-Z])")
_SEPARATOR_RE = re.compile(r"[\W_]+")
_KEY_NAME_RE = re.compile(
    r"(^|_)(id|pk|key|code|cd|no|num|seq|uuid|guid|번호|코드|식별자)$",
    re.IGNORECASE,
)
_SEQ_DISCRIMINATOR_RE = re.compile(
    r"((^|_)(line_?no|item_?no|detail_?no|sub_?no|row_?no|seq|seq_?no|line)$"
    # `행번호`는 은행번호·발행번호처럼 다른 낱말 끝에도 나오므로 앞말을 정해 둔다.
    r"|(^|_|상세|주문|품목|항목|명세|전표)(행번호|라인번호)$"
    r"|(순번|항번)$)",
    re.IGNORECASE,
)

_MIN_ACCEPTABLE_PK_SCORE = 40.0
_SINGULAR_FORMS = {
    "aches": "ache",
    "alias": "alias",
    "aliases": "alias",
    "analyses": "analysis",
    "analysis": "analysis",
    "apaches": "apache",
    "appendices": "appendix",
    "avalanches": "avalanche",
    "axes": "axe",
    "axis": "axis",
    "backaches": "backache",
    "basis": "basis",
    "bonus": "bonus",
    "buses": "bus",
    "caches": "cache",
    "campus": "campus",
    "census": "census",
    "cliches": "cliche",
    "cookies": "cookie",
    "corpus": "corpus",
    "crises": "crisis",
    "crisis": "crisis",
    "diagnoses": "diagnosis",
    "diagnosis": "diagnosis",
    "dies": "die",
    "earaches": "earache",
    "focus": "focus",
    "gases": "gas",
    "headaches": "headache",
    "heartaches": "heartache",
    "hypotheses": "hypothesis",
    "hypothesis": "hypothesis",
    "indices": "index",
    "lenses": "lens",
    "lies": "lie",
    "matrices": "matrix",
    "moustaches": "moustache",
    "movies": "movie",
    "mustaches": "mustache",
    "news": "news",
    "niches": "niche",
    "oases": "oasis",
    "oasis": "oasis",
    "panaches": "panache",
    "parentheses": "parenthesis",
    "parenthesis": "parenthesis",
    "pies": "pie",
    "quiches": "quiche",
    "quizzes": "quiz",
    "radius": "radius",
    "series": "series",
    "species": "species",
    "status": "status",
    "statuses": "status",
    "stomachaches": "stomachache",
    "syntheses": "synthesis",
    "synthesis": "synthesis",
    "theses": "thesis",
    "thesis": "thesis",
    "ties": "tie",
    "toothaches": "toothache",
    "tranches": "tranche",
    "vertices": "vertex",
    "virus": "virus",
    "zombies": "zombie",
}


def _split_camel(name: str) -> str:
    return _CAMEL_RE.sub(r"\1_\2", name.strip()).lower()


def _to_snake(name: str) -> str:
    """띄어쓰기·기호까지 `_`로 모은다. 테이블 이름과 맞춰 볼 때만 쓴다."""
    return _SEPARATOR_RE.sub("_", _split_camel(name)).strip("_")


def singularize(word: str) -> str:
    w = _to_snake(word)
    prefix, separator, last_word = w.rpartition("_")
    if last_word in _SINGULAR_FORMS:
        return prefix + separator + _SINGULAR_FORMS[last_word]
    # analysis, basis처럼 `sis`로 끝나는 말은 단수다. apis, uris는 여기 걸리지 않는다.
    if w.endswith("sis"):
        return w
    if w.endswith("ies") and len(w) > 4:
        return w[:-3] + "y"
    if w.endswith(("sses", "xes", "ches", "shes", "zzes")):
        return w[:-2]
    if w.endswith("s") and not w.endswith("ss") and len(w) > 3:
        return w[:-1]
    return w


def _score_candidate_key(
    table_name: str,
    candidate: CandidateKey,
    cls_by_col: Mapping[str, ColumnClassification],
    prof_by_col: Mapping[str, ColumnProfile],
    referenced_by_count: int,
    col_positions: Mapping[str, int],
    outgoing_fk_cols: set[str],
) -> tuple[float, list[str]]:
    """후보 키 하나의 PK 적합도(0~100)와 선정 근거 목록을 계산한다."""
    if not candidate.unique or candidate.violation_count > 0:
        return 0.0, ["유일성 위반이 있어 PK 후보에서 제외"]

    score = 0.0
    reasons: list[str] = ["전수 유일성 100% · 결측 0건"]

    # 1. 타 테이블 FK 피참조 횟수(가장 강력한 실전 PK 근거)
    if referenced_by_count > 0:
        ref_bonus = min(45.0, 30.0 + (referenced_by_count - 1) * 7.5)
        score += ref_bonus
        reasons.append(f"타 테이블 {referenced_by_count}곳에서 외래 키로 참조됨")

    # 2. 최소 컬럼 수 보너스 (단일 키 > 2컬럼 복합 > 3컬럼 복합)
    n_cols = len(candidate.columns)
    if n_cols == 1:
        score += 25.0
        reasons.append("단일 칼럼 키")
    elif n_cols == 2:
        score += 14.0
        reasons.append("2칼럼 복합 키")
        c0, c1 = candidate.columns[0], candidate.columns[1]
        is_weak_entity = (
            c0 in outgoing_fk_cols and _SEQ_DISCRIMINATOR_RE.search(_split_camel(c1)) is not None
        ) or (c1 in outgoing_fk_cols and _SEQ_DISCRIMINATOR_RE.search(_split_camel(c0)) is not None)
        if is_weak_entity:
            score += 12.0
            reasons.append("상세(약한 개체) 테이블의 FK + 순번 복합 키")
        elif all(c in outgoing_fk_cols for c in candidate.columns):
            score += 10.0
            reasons.append("연결(매핑/상세) 테이블의 복합 FK 키")
    else:
        score += 6.0
        reasons.append(f"{n_cols}칼럼 복합 키")

    # 3. 타입 안정성 · 길이 평가 (구성 컬럼 평균)
    type_scores: list[float] = []
    has_bad_type = False
    for col in candidate.columns:
        c = cls_by_col.get(col)
        p = prof_by_col.get(col)
        if c is None:
            type_scores.append(5.0)
            continue
        if c.category is ColumnRoleCategory.INDEX:
            type_scores.append(25.0)
        elif c.category in {
            ColumnRoleCategory.CODE_IDENTIFIER,
            ColumnRoleCategory.STRUCTURED_STRING,
        }:
            type_scores.append(22.0)
        elif c.category is ColumnRoleCategory.DISCRETE_NUMERIC:
            type_scores.append(14.0)
        elif c.category is ColumnRoleCategory.TEMPORAL:
            type_scores.append(8.0)
        elif c.category in {
            ColumnRoleCategory.CATEGORICAL_NOMINAL,
            ColumnRoleCategory.CATEGORICAL_ORDINAL,
        }:
            type_scores.append(10.0)
        else:
            # 연속 수치(float/decimal)·자유 텍스트·불리언은 PK로 부적합
            type_scores.append(-20.0)
            has_bad_type = True

        if p is not None and p.length.maximum > 64:
            type_scores[-1] -= 15.0
            has_bad_type = True

    avg_type_score = sum(type_scores) / len(type_scores)
    score += avg_type_score
    if not has_bad_type:
        cats = ", ".join(cls_by_col[c].category.value for c in candidate.columns if c in cls_by_col)
        reasons.append(f"안정적인 키 유형({cats})")
    else:
        reasons.append("연속 수치·장문 텍스트 포함으로 감점")

    # 4. 이름 신호 및 선두 컬럼 보너스(camelCase 포함 동률 판결)
    table_singular = singularize(table_name)
    name_hits = 0
    for col in candidate.columns:
        snake = _to_snake(col)
        if snake in {
            f"{table_singular}_id",
            f"{table_singular}_code",
            f"{table_singular}_no",
            "id",
        }:
            name_hits += 2
        # 여기에 띄어쓰기나 한글 뒤 `번호`까지 받으면 전화번호가 이름 대신 키가 되어
        # 가려지는 열이 달라진다.
        elif _KEY_NAME_RE.search(_split_camel(col)) is not None:
            name_hits += 1
    if name_hits > 0:
        bonus = min(15.0, name_hits * 6.0)
        score += bonus
        reasons.append("식별자 명명 신호 일치")

    # 테이블 첫 번째 칼럼(position 0)에 위치하면 소폭 가산
    if n_cols == 1 and col_positions.get(candidate.columns[0], 99) == 0:
        score += 3.0

    clamped = round(max(0.0, min(100.0, score)), 2)
    return clamped, reasons


def _is_usable(
    ck: CandidateKey,
    col_positions: Mapping[str, int],
    cls_by_col: Mapping[str, ColumnClassification],
    prof_by_col: Mapping[str, ColumnProfile],
) -> bool:
    """테이블에 없거나 결측이 있는 칼럼은 유일성 주장과 무관하게 PK가 될 수 없다."""
    if len(set(ck.columns)) != len(ck.columns):
        return False
    for col in ck.columns:
        if col not in col_positions:
            return False
        if _has_gaps(cls_by_col.get(col), prof_by_col.get(col)):
            return False
    return not _too_few_values(ck.columns, prof_by_col)


def _has_gaps(cls: ColumnClassification | None, prof: ColumnProfile | None) -> bool:
    """결측이 있는 칼럼인지 본다."""
    if cls is not None and cls.missing_count > 0:
        return True
    # 빈칸이 붙은 `-`·`N/A`는 결측 수에 안 잡혀도 결측 표기다.
    return prof is not None and (prof.missing_count > 0 or PADDED_MARKER_NOTE in prof.notes)


def _too_few_values(columns: Sequence[str], prof_by_col: Mapping[str, ColumnProfile]) -> bool:
    """고유값 수의 곱이 행 수에 못 미쳐 유일할 수 없는지 본다."""
    # 프로파일의 고유값 수 곱이 행 수에 못 미치면 유일할 수 없다.
    # 메모리가 모자라 어림한 고유값 수는 실제보다 작을 수 있어 쓰지 않는다.
    if not columns or any(
        col not in prof_by_col or APPROX_NOTE in prof_by_col[col].notes for col in columns
    ):
        return False
    profiles = [prof_by_col[col] for col in columns]
    return math.prod(prof.unique_count for prof in profiles) < profiles[0].count


def _foreign_key_use(
    table_name: str, foreign_keys: Sequence[CrossTableForeignKey]
) -> tuple[dict[frozenset[str], int], set[str]]:
    """키 조합마다 타 테이블 FK가 참조하는 수와, 이 테이블이 내보내는 FK 칼럼을 모은다."""
    # 복합 키는 칼럼 순서가 달라도 같은 키이므로 집합으로 센다.
    ref_counts: dict[frozenset[str], int] = {}
    outgoing_fk_cols: set[str] = set()
    for fk in foreign_keys:
        if fk.parent_table == table_name:
            key_set = frozenset(fk.parent_columns)
            ref_counts[key_set] = ref_counts.get(key_set, 0) + 1
        if fk.child_table == table_name and fk.child_slot_name is None:
            outgoing_fk_cols.update(fk.child_columns)
    return ref_counts, outgoing_fk_cols


def select_primary_key(
    bundle: TableProfileBundle,
    candidate_keys: Sequence[CandidateKey],
    foreign_keys: Sequence[CrossTableForeignKey],
) -> PrimaryKeyRecommendation:
    """단일 테이블의 후보 키 목록과 타 테이블 FK 피참조 횟수를 종합해 최적 PK를 선정한다."""
    table_name = bundle.source.table_name
    cls_by_col = {c.column: c for c in bundle.classifications}
    prof_by_col = {p.column: p for p in bundle.profiles}
    col_positions = {c.name: c.index for c in bundle.ingest.columns}

    # 이 테이블의 각 키 조합을 참조하는 타 테이블 FK 개수 및 이 테이블의 발신 FK 컬럼 집계
    ref_counts, outgoing_fk_cols = _foreign_key_use(table_name, foreign_keys)

    valid_candidates = [
        ck
        for ck in candidate_keys
        if ck.unique
        and ck.violation_count == 0
        and _is_usable(ck, col_positions, cls_by_col, prof_by_col)
    ]
    if not valid_candidates:
        return PrimaryKeyRecommendation(
            table_name=table_name,
            columns=[],
            is_composite=False,
            recommend_surrogate=True,
            surrogate_column_name=f"{singularize(table_name)}_id",
            score=0.0,
            referenced_by_count=0,
            alternative_keys=[],
            reasons=[
                "유일성 100%·결측 0건을 만족하는 후보 키가 없어 서로게이트 키(IDENTITY) 추가를 권장"
            ],
        )

    # 연결 테이블의 복합 FK 키가 있으면, 이름 신호도 피참조도 없는 단일
    # 칼럼의 유일성은 작은 테이블의 우연일 수 있어 감점한다.
    has_mapping_key = any(
        len(ck.columns) == 2 and all(c in outgoing_fk_cols for c in ck.columns)
        for ck in valid_candidates
    )
    scored: list[tuple[float, tuple[int, int], CandidateKey, list[str], int]] = []
    for ck in valid_candidates:
        ref_cnt = ref_counts.get(frozenset(ck.columns), 0)
        sc, reasons = _score_candidate_key(
            table_name,
            ck,
            cls_by_col,
            prof_by_col,
            ref_cnt,
            col_positions,
            outgoing_fk_cols,
        )
        if has_mapping_key and len(ck.columns) == 1 and ref_cnt == 0:
            col = ck.columns[0]
            has_name_signal = (
                _KEY_NAME_RE.search(_split_camel(col)) is not None
                or _SEQ_DISCRIMINATOR_RE.search(_split_camel(col)) is not None
                or _to_snake(col) == f"{singularize(table_name)}_id"
            )
            if not has_name_signal:
                sc = round(max(0.0, sc - 12.0), 2)
                reasons = [*reasons, "복합 FK 키가 있어 우연한 유일성으로 보고 감점"]
        pos_sum = sum(col_positions.get(c, 999) for c in ck.columns)
        # 동률 시: 컬럼 수 적을수록, 선두에 가까운 컬럼 조합일수록 우선
        tie_key = (-len(ck.columns), -pos_sum)
        scored.append((sc, tie_key, ck, reasons, ref_cnt))

    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    best_score, _, best_ck, best_reasons, best_ref = scored[0]

    if best_score < _MIN_ACCEPTABLE_PK_SCORE:
        return PrimaryKeyRecommendation(
            table_name=table_name,
            columns=[],
            is_composite=False,
            recommend_surrogate=True,
            surrogate_column_name=f"{singularize(table_name)}_id",
            score=best_score,
            referenced_by_count=best_ref,
            alternative_keys=[item[2].columns for item in scored[:3]],
            reasons=[
                "유일 칼럼이 있으나 장문 텍스트·실수 등 불안정 유형이라 서로게이트 키 추가를 권장",
                *best_reasons,
            ],
        )

    return PrimaryKeyRecommendation(
        table_name=table_name,
        columns=list(best_ck.columns),
        is_composite=len(best_ck.columns) > 1,
        recommend_surrogate=False,
        surrogate_column_name=None,
        score=best_score,
        referenced_by_count=best_ref,
        alternative_keys=[item[2].columns for item in scored[1:4]],
        reasons=best_reasons,
    )


__all__ = ["select_primary_key", "singularize"]
