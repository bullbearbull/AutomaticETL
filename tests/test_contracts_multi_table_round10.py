"""계약 모양 교차 검증: 십진 자릿수, 컬럼 확정 중복, 권고 순위."""

import pytest
from pydantic import ValidationError

from autoetl.contracts import (
    ColumnOverride,
    Evidence,
    MaskingPolicy,
    PhysicalType,
    RankedCandidate,
    Recommendation,
    SchemaOverrideSpec,
    TargetColumn,
)


def _decimal(precision: int | None, scale: int | None) -> TargetColumn:
    return TargetColumn(
        name="금액",
        physical_type=PhysicalType.DECIMAL,
        precision=precision,
        scale=scale,
        source_columns=["금액"],
        nullable=True,
    )


def test_decimal_scale_must_not_exceed_precision() -> None:
    # scale이 precision보다 크면 DDL이 정수부를 0자리로 줄여 값이 넘친다.
    with pytest.raises(ValidationError):
        _decimal(2, 5)
    # 한쪽만 적으면 다른 쪽이 조용히 무시된다.
    with pytest.raises(ValidationError):
        _decimal(None, 2)
    with pytest.raises(ValidationError):
        _decimal(5, None)
    assert _decimal(5, 2).scale == 2
    assert _decimal(None, None).precision is None


def test_duplicate_column_overrides_are_rejected() -> None:
    # 같은 컬럼을 두 번 확정하면 뒤엣것만 남아 해시 확정이 조용히 풀린다.
    twice = [
        ColumnOverride(table="주문", source_column="전화", masking=MaskingPolicy.HASH),
        ColumnOverride(table="주문", source_column="전화", masking=MaskingPolicy.NONE),
    ]
    with pytest.raises(ValidationError):
        SchemaOverrideSpec(columns=twice)
    # 같은 표에서 두 원본 컬럼이 같은 저장 이름을 고르면 하나가 접미로 바뀐다.
    same_name = [
        ColumnOverride(table="주문", source_column="전화", target_column="연락처"),
        ColumnOverride(table="주문", source_column="휴대폰", target_column="연락처"),
    ]
    with pytest.raises(ValidationError):
        SchemaOverrideSpec(columns=same_name)
    spec = SchemaOverrideSpec(
        columns=[
            ColumnOverride(table="주문", source_column="전화", target_column="연락처"),
            ColumnOverride(table="고객", source_column="전화", target_column="연락처"),
        ]
    )
    assert len(spec.columns) == 2


def _ranked(candidate_id: str, rank: int) -> RankedCandidate:
    return RankedCandidate(
        candidate_id=candidate_id,
        rank=rank,
        reasons=[Evidence(ref=f"Scorecard:{candidate_id}", reason="점수")],
    )


def test_recommendation_ranking_must_be_coherent() -> None:
    # 순위에 없는 후보를 권고하면 선택 단계가 없는 후보를 고르게 된다.
    only = [_ranked("C1", 1)]
    with pytest.raises(ValidationError):
        Recommendation(
            ranking=only,
            recommended_id="C9",
            tradeoffs="비교",
        )
    # 같은 후보·같은 순위가 두 번 나오면 순위가 정해지지 않는다.
    same_id = [_ranked("C1", 1), _ranked("C1", 2)]
    with pytest.raises(ValidationError):
        Recommendation(
            ranking=same_id,
            recommended_id="C1",
            tradeoffs="비교",
        )
    same_rank = [_ranked("C1", 1), _ranked("C2", 1)]
    with pytest.raises(ValidationError):
        Recommendation(
            ranking=same_rank,
            recommended_id="C1",
            tradeoffs="비교",
        )
    # 순위는 1부터다.
    with pytest.raises(ValidationError):
        _ranked("C1", 0)
    ok = Recommendation(
        ranking=[_ranked("C1", 1), _ranked("C2", 2)],
        recommended_id="C1",
        tradeoffs="비교",
    )
    assert ok.recommended_id == "C1"
