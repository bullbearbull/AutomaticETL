"""내보내는 분석 번들·CLI 출력·UI 다운로드에서 개인정보 컬럼의 개별 값을 제거하는 회귀 테스트.

수정 전에는 `export_multi_table_bundle`과 `autoetl analyze --out x.json`이 번들을 그대로
직렬화해 `stats[].categorical.top_values`, `temporal.minimum/maximum`, 문자열 패턴 고정부에
고객 이름·전화번호·생년월일이 그대로 들어갔다. 컬럼 이름·분류 라벨·개수·비율 같은 요약과
UI API 응답의 형태는 바뀌지 않아야 한다. 모든 값은 지어낸 합성 값이다.
"""

from __future__ import annotations

import base64
import io
import json
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

import pytest

from autoetl.cli import main
from autoetl.contracts import (
    CategoricalStats,
    ColumnClassification,
    ColumnMapping,
    ColumnOverride,
    ColumnRoleCategory,
    ColumnStats,
    CrossTableForeignKey,
    DeduplicationRule,
    GapSummary,
    IncrementMode,
    IngestFormat,
    IngestManifest,
    MaskingPolicy,
    MultiTableAnalysisBundle,
    MultiTableLoadPlan,
    MultiTableRelationAnalysis,
    NullHandling,
    NumericStats,
    OutlierMethod,
    OutlierSummary,
    PhysicalType,
    Purpose,
    RelationshipCardinality,
    SamplingMethod,
    SamplingPlan,
    SchemaOverrideSpec,
    SchemaPattern,
    SeasonalitySummary,
    SemanticType,
    SourceColumn,
    SourceFile,
    StatsKind,
    Stratum,
    StringPatternDecomposition,
    StringSegment,
    StringSegmentKind,
    TableLoadStrategy,
    TableProfileBundle,
    TableSourceInfo,
    TableSourceKind,
    TemporalStats,
)
from autoetl.contracts.schema import SchemaCandidate, TargetColumn, TargetTable
from autoetl.contracts.stats import CategoryValue
from autoetl.core.load_planner import export_multi_table_bundle
from autoetl.core.multi_analyze import analyze_tables
from autoetl.parser.ui import create_ui_server

_NAMES = ("가상인물1", "가상인물2", "가상인물3", "가상인물4")
_PHONES = ("010-0000-0001", "010-0000-0002", "010-0000-0003", "010-0000-0004")
_BACKUP_PHONES = tuple(str(10000000000 + idx) for idx in range(1, 5))
_EMAILS = tuple(f"person{idx}@example.invalid" for idx in range(1, 5))
_BIRTHDAYS = ("1990-01-01", "1985-02-02", "2000-03-03", "1975-04-04")
_ADDRESSES = (
    "서울특별시 가상구 예시동 1",
    "부산광역시 가상구 예시동 2",
    "대구광역시 가상구 예시동 3",
    "인천광역시 가상구 예시동 4",
)
_NICKNAMES = ("가상별명1", "가상별명2")
# 값 전체와 함께, 문자열 패턴 고정부로 새 나갈 수 있는 공통 접두사도 함께 검사한다
_PERSONAL_VALUES = (
    *_NAMES,
    *_PHONES,
    *_BACKUP_PHONES,
    *_EMAILS,
    *_BIRTHDAYS,
    *_ADDRESSES,
    "가상인물",
)
_BUNDLE_FILES = {
    "ddl.sql",
    "load_plan.json",
    "relations.json",
    "analysis_bundle.json",
    "erd.mmd",
    "analysis_report.md",
}


def _write_dataset(data_dir: Path) -> Path:
    """고객(개인정보 5종)과 상담 이력(이름·전화번호가 반복되는 비정규화 테이블) CSV를 만든다."""
    data_dir.mkdir(parents=True)
    lines = ["customer_id,customer_name,nickname,phone,email,birth_date,address,grade"]
    for idx in range(4):
        lines.append(
            f"C{idx + 1:03d},{_NAMES[idx]},{_NICKNAMES[idx % 2]},{_PHONES[idx]},"
            f'{_EMAILS[idx]},{_BIRTHDAYS[idx]},"{_ADDRESSES[idx]}",'
            f"{'VIP' if idx % 2 == 0 else 'GOLD'}"
        )
    (data_dir / "customers.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")

    lines = ["inquiry_id,customer_name,phone,backup_phone,channel,inquiry_date"]
    for idx in range(12):
        k = idx % 4
        lines.append(
            f"{idx + 1},{_NAMES[k]},{_PHONES[k]},{_BACKUP_PHONES[k]},"
            f"{'APP' if idx % 2 == 0 else 'WEB'},2026-01-{idx + 1:02d}"
        )
    (data_dir / "inquiries.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return data_dir


def _assert_no_personal_values(text: str, where: str) -> None:
    for value in _PERSONAL_VALUES:
        assert value not in text, f"{where}에 개인정보 컬럼 값이 들어 있다: {value!r}"


def _stat(exported_table: dict[str, Any], column: str) -> dict[str, Any]:
    return next(st for st in exported_table["stats"] if st["column"] == column)


def _classification(exported_table: dict[str, Any], column: str) -> dict[str, Any]:
    return next(cls for cls in exported_table["classifications"] if cls["column"] == column)


def _inquiries_plan(plan: dict[str, Any]) -> dict[str, Any]:
    return next(tp for tp in plan["table_plans"] if tp["source_table"] == "inquiries")


def test_exported_bundle_files_omit_personal_values_and_keep_summaries(tmp_path: Path) -> None:
    data_dir = _write_dataset(tmp_path / "data")
    bundle = analyze_tables(sources=[data_dir], purpose=Purpose.OLTP)

    # 전제: 분석 번들(UI 응답·적재 계획의 원본)에는 개인정보 컬럼의 개별 값이 들어 있다
    source_tables = {tb.source.table_name: tb for tb in bundle.tables}
    assert list(source_tables) == ["customers", "inquiries"]
    source_name_stat = next(
        st for st in source_tables["inquiries"].stats if st.column == "customer_name"
    )
    source_categorical = source_name_stat.categorical
    assert source_categorical is not None
    assert [v.value for v in source_categorical.top_values] == list(_NAMES)
    source_birth_stat = next(
        st for st in source_tables["customers"].stats if st.column == "birth_date"
    )
    source_temporal = source_birth_stat.temporal
    assert source_temporal is not None
    assert source_temporal.minimum == min(_BIRTHDAYS)
    source_name_cls = next(
        cls for cls in source_tables["inquiries"].classifications if cls.column == "customer_name"
    )
    assert source_name_cls.string_pattern is not None
    source_backup_stat = next(
        st for st in source_tables["inquiries"].stats if st.column == "backup_phone"
    )
    assert source_backup_stat.numeric is not None
    assert source_backup_stat.numeric.minimum == float(_BACKUP_PHONES[0])

    written = export_multi_table_bundle(bundle, tmp_path / "out")
    assert set(written) == _BUNDLE_FILES
    # 수정 전에는 analysis_bundle.json의 stats[].categorical.top_values에
    # 이름·전화번호가 그대로 있었다
    bundle_json = written["analysis_bundle.json"].read_text(encoding="utf-8")
    _assert_no_personal_values(bundle_json, "analysis_bundle.json")
    for fname, path in written.items():
        _assert_no_personal_values(path.read_text(encoding="utf-8"), fname)

    exported = json.loads(bundle_json)
    exported_tables = {tb["source"]["table_name"]: tb for tb in exported["tables"]}
    assert list(exported_tables) == ["customers", "inquiries"]

    # 컬럼 이름·통계 종류·엔트로피·고유 비율 같은 요약은 남고 개별 값만 빠진다
    name_stat = _stat(exported_tables["inquiries"], "customer_name")
    assert name_stat["kind"] == "categorical"
    assert name_stat["categorical"]["top_values"] == []
    assert name_stat["categorical"]["entropy"] == source_categorical.entropy
    assert name_stat["categorical"]["distinct_ratio"] == source_categorical.distinct_ratio
    backup_stat = _stat(exported_tables["inquiries"], "backup_phone")
    assert backup_stat["kind"] == "numeric"
    assert backup_stat["numeric"] is None
    birth_stat = _stat(exported_tables["customers"], "birth_date")
    assert birth_stat["kind"] == "datetime"
    assert birth_stat["temporal"] is None
    name_cls = _classification(exported_tables["inquiries"], "customer_name")
    assert name_cls["column"] == "customer_name"
    assert name_cls["category"] == source_name_cls.category.value
    assert name_cls["unique_count"] == source_name_cls.unique_count
    assert name_cls["ordinal_order"] == []
    assert name_cls["string_pattern"] is None

    # 개인정보로 분류되지 않은 컬럼의 값·통계는 그대로 내보내진다
    channel_stat = _stat(exported_tables["inquiries"], "channel")
    assert channel_stat["categorical"]["top_values"] == [
        {"value": "APP", "count": 6, "rate": 0.5},
        {"value": "WEB", "count": 6, "rate": 0.5},
    ]
    date_stat = _stat(exported_tables["inquiries"], "inquiry_date")
    assert date_stat["temporal"]["minimum"] == "2026-01-01"
    nickname_stat = _stat(exported_tables["customers"], "nickname")
    assert [v["value"] for v in nickname_stat["categorical"]["top_values"]] == list(_NICKNAMES)
    report = written["analysis_report.md"].read_text(encoding="utf-8")
    assert "VIP" in report
    assert "개인정보(PII)" in report

    # 적재 계획의 개인정보 표시(컬럼 목록·안내)는 유지된다
    plan = json.loads(written["load_plan.json"].read_text(encoding="utf-8"))
    inquiries_plan = _inquiries_plan(plan)
    assert inquiries_plan["sensitive_columns"] == ["customer_name", "phone", "backup_phone"]
    assert "민감(PII) 컬럼 `customer_name`" in "\n".join(inquiries_plan["notes"])
    personal_targets = [
        col["description"]
        for cand in plan["candidates"]
        for tgt in cand["tables"]
        if tgt["name"] == "inquiries"
        for col in tgt["columns"]
        if col["name"] in {"customer_name", "phone", "backup_phone"}
    ]
    assert personal_targets
    assert all("패턴:" not in desc for desc in personal_targets)

    # 원본 번들은 바뀌지 않는다(UI API 응답·실제 적재는 이 객체를 그대로 쓴다)
    assert [v.value for v in source_categorical.top_values] == list(_NAMES)
    assert source_temporal.minimum == min(_BIRTHDAYS)
    assert source_name_cls.string_pattern is not None
    original_text = bundle.model_dump_json()
    assert all(value in original_text for value in (*_NAMES, *_PHONES, *_BACKUP_PHONES))


def test_export_also_omits_values_of_user_masked_columns(tmp_path: Path) -> None:
    """S7이 탐지하지 못한 열도 사용자가 마스킹으로 확정했으면 내보내기에서 값을 뺀다."""
    data_dir = _write_dataset(tmp_path / "data")
    overrides = SchemaOverrideSpec(
        columns=[
            ColumnOverride(table="customers", source_column="nickname", masking=MaskingPolicy.MASK)
        ]
    )
    bundle = analyze_tables(sources=[data_dir], purpose=Purpose.OLTP, overrides=overrides)
    customers_plan = next(
        tp for tp in bundle.load_plan.table_plans if tp.source_table == "customers"
    )
    assert dict(customers_plan.column_masking) == {"nickname": MaskingPolicy.MASK}
    assert "nickname" not in customers_plan.sensitive_columns
    (customers_table,) = [tb for tb in bundle.tables if tb.source.table_name == "customers"]
    nickname_stat = next(st for st in customers_table.stats if st.column == "nickname")
    assert nickname_stat.categorical is not None
    assert [v.value for v in nickname_stat.categorical.top_values] == list(_NICKNAMES)

    written = export_multi_table_bundle(bundle, tmp_path / "out")

    for fname, path in written.items():
        text = path.read_text(encoding="utf-8")
        _assert_no_personal_values(text, fname)
        assert "가상별명" not in text, f"{fname}에 사용자가 가리기로 한 열의 값이 들어 있다"
    # 사용자 확정 마스킹 정책 표시는 그대로 남는다
    plan = json.loads(written["load_plan.json"].read_text(encoding="utf-8"))
    exported_plan = next(tp for tp in plan["table_plans"] if tp["source_table"] == "customers")
    assert exported_plan["column_masking"] == {"nickname": "mask"}


def test_cli_json_outputs_omit_personal_values(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """`analyze`의 단일 테이블 `--out x.json`, `--format json`, 번들 폴더 출력 모두 값이 없다."""
    data_dir = _write_dataset(tmp_path / "data")
    customers = data_dir / "customers.csv"

    # 1. 단일 테이블 --out bundle.json
    json_out = tmp_path / "bundle.json"
    assert main(["analyze", str(customers), "--no-llm", "--out", str(json_out)]) == 0
    assert "분석 번들 JSON 저장 완료" in capsys.readouterr().out
    text = json_out.read_text(encoding="utf-8")
    _assert_no_personal_values(text, "--out bundle.json")
    parsed = json.loads(text)
    assert [tb["source"]["table_name"] for tb in parsed["tables"]] == ["customers"]
    birth_stat = _stat(parsed["tables"][0], "birth_date")
    assert birth_stat["kind"] == "datetime"
    assert birth_stat["temporal"] is None
    assert set(parsed) == {
        "contract_version",
        "purpose",
        "tables",
        "relations",
        "load_plan",
        "warnings",
    }

    # 2. --format json (stdout)
    assert main(["analyze", str(data_dir), "--format", "json"]) == 0
    stdout_json = capsys.readouterr().out
    _assert_no_personal_values(stdout_json, "--format json")
    assert [tb["source"]["table_name"] for tb in json.loads(stdout_json)["tables"]] == [
        "customers",
        "inquiries",
    ]

    # 3. 다중 테이블 번들 폴더
    out_dir = tmp_path / "etl_plan"
    assert main(["analyze", str(data_dir), "--out", str(out_dir)]) == 0
    assert "테이블 2개" in capsys.readouterr().out
    assert {path.name for path in out_dir.iterdir()} == _BUNDLE_FILES
    for path in sorted(out_dir.iterdir()):
        _assert_no_personal_values(path.read_text(encoding="utf-8"), path.name)

    # 4. 그 밖의 stdout 형식(ddl·erd·report)도 값을 출력하지 않는다
    for fmt in ("ddl", "erd", "report"):
        assert main(["analyze", str(data_dir), "--format", fmt]) == 0
        _assert_no_personal_values(capsys.readouterr().out, f"--format {fmt}")


def test_ui_bundle_zip_omits_personal_values_and_keeps_response_shape(tmp_path: Path) -> None:
    """UI `/api/analyze-tables` 응답은 그대로이고, 다운로드 ZIP 안 파일에만 값을 뺀다."""
    data_dir = _write_dataset(tmp_path / "ui_data")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    with create_ui_server(host="127.0.0.1", port=0) as srv:
        files_payload = [
            {
                "filename": path.name,
                "content_base64": base64.b64encode(path.read_bytes()).decode("ascii"),
            }
            for path in sorted(data_dir.glob("*.csv"))
        ]
        req = urllib.request.Request(
            f"{srv.url}/api/analyze-tables",
            data=json.dumps({"files": files_payload, "options": {"purpose": "oltp"}}).encode(
                "utf-8"
            ),
            headers={"Content-Type": "application/json", "X-AutoETL-Token": srv.access_token},
            method="POST",
        )
        with opener.open(req) as resp:
            assert resp.status == 200
            body = json.loads(resp.read().decode("utf-8"))
        with opener.open(
            urllib.request.Request(
                f"{srv.url}/api/download/{body['bundle_id']}",
                headers={"X-AutoETL-Token": srv.access_token},
            )
        ) as resp:
            assert resp.status == 200
            zbytes = resp.read()

    # 응답 형태(키 구성)·개인정보 열 표시·요약 통계는 바뀌지 않는다
    assert set(body) == {
        "session_id",
        "bundle_id",
        "elapsed_seconds",
        "purpose",
        "selected_candidate_id",
        "tables",
        "relations",
        "load_plan",
        "management_ddl_sql",
        "analysis_report_markdown",
        "warnings",
    }
    response_tables = {tb["source"]["table_name"]: tb for tb in body["tables"]}
    assert list(response_tables) == ["customers", "inquiries"]
    response_name_stat = _stat(response_tables["inquiries"], "customer_name")
    assert len(response_name_stat["categorical"]["top_values"]) == len(_NAMES)
    assert response_name_stat["categorical"]["distinct_ratio"] == pytest.approx(4 / 12)
    assert _inquiries_plan(body["load_plan"])["sensitive_columns"] == [
        "customer_name",
        "phone",
        "backup_phone",
    ]

    with zipfile.ZipFile(io.BytesIO(zbytes), "r") as zf:
        names = zf.namelist()
        assert set(names) >= _BUNDLE_FILES
        for name in names:
            _assert_no_personal_values(zf.read(name).decode("utf-8"), f"zip:{name}")


def _handmade_bundle() -> MultiTableAnalysisBundle:
    """값을 담을 수 있는 모든 필드를 채운 합성 번들(S7 탐지 열 `code` + 사용자 마스킹 열 `memo`)."""
    personal_stat = ColumnStats(
        column="code",
        kind=StatsKind.NUMERIC,
        numeric=NumericStats(
            mean=5.0,
            std=1.0,
            minimum=10000000001.0,
            maximum=10000000004.0,
            p25=10000000001.0,
            p50=10000000002.0,
            p75=10000000003.0,
            skew=0.0,
            max_decimal_digits=0,
            outliers=OutlierSummary(
                method=OutlierMethod.IQR, count=0, rate=0.0, bounds="IQR 1.5배: [0.0, 10.0]"
            ),
        ),
        categorical=CategoricalStats(
            entropy=0.0,
            top_values=[CategoryValue(value="cat-a", count=1, rate=1.0)],
            distinct_ratio=1.0,
        ),
        temporal=TemporalStats(
            minimum="2020-01-01",
            maximum="2020-01-02",
            dominant_frequency=None,
            gaps=GapSummary(count=1, longest="2020-01-01 ~ 2020-01-02"),
            seasonality=SeasonalitySummary(detected=False),
        ),
    )
    public_stat = ColumnStats(
        column="grade",
        kind=StatsKind.CATEGORICAL,
        categorical=CategoricalStats(
            entropy=0.0,
            top_values=[CategoryValue(value="VIP", count=1, rate=1.0)],
            distinct_ratio=1.0,
        ),
    )
    table = TableProfileBundle(
        source=TableSourceInfo(
            table_id="t0",
            table_name="synthetic",
            display_name="synthetic.csv",
            source_path="synthetic.csv",
            source_kind=TableSourceKind.CSV,
            row_count=1,
            column_count=3,
        ),
        ingest=IngestManifest(
            files=[
                SourceFile(
                    path="synthetic.csv", format=IngestFormat.CSV, encoding="utf-8", size_bytes=10
                )
            ],
            columns=[SourceColumn(name="code", index=0), SourceColumn(name="grade", index=1)],
            row_count=1,
        ),
        sampling=SamplingPlan(
            strategy="sample",
            method=SamplingMethod.STRATIFIED,
            total_rows=10,
            sample_rows=5,
            seed=7,
            strata=[
                Stratum(column="code", value="stratum-code-value", weight=0.5),
                Stratum(column="grade", value="VIP", weight=0.5),
            ],
            rationale="synthetic",
        ),
        stats=[personal_stat, public_stat],
        classifications=[
            ColumnClassification(
                column="code",
                physical_type=PhysicalType.STRING,
                semantic_type=SemanticType.FREE_TEXT,
                category=ColumnRoleCategory.CATEGORICAL_ORDINAL,
                missing_count=0,
                missing_rate=0.0,
                unique_count=2,
                cardinality_ratio=1.0,
                ordinal_order=["zz-second", "zz-first"],
                reasons=[
                    "서열 범주 순서 감지(2단계)",
                    "내부 규칙 문자열(delimiter: `zz-lit-{slot}`, 일치율 100%)",
                ],
                string_pattern=StringPatternDecomposition(
                    strategy="delimiter",
                    delimiter="-",
                    template="zz-lit-{slot}",
                    regex_pattern="^(zz-lit)-(.+)$",
                    coverage=1.0,
                    segments=[
                        StringSegment(
                            position=0, kind=StringSegmentKind.LITERAL, literal_value="zz-lit"
                        )
                    ],
                    variable_slot_count=1,
                ),
            ),
            ColumnClassification(
                column="grade",
                physical_type=PhysicalType.STRING,
                semantic_type=SemanticType.FREE_TEXT,
                category=ColumnRoleCategory.CATEGORICAL_ORDINAL,
                missing_count=0,
                missing_rate=0.0,
                unique_count=2,
                cardinality_ratio=1.0,
                ordinal_order=["NORMAL", "VIP"],
            ),
        ],
    )
    plan = MultiTableLoadPlan(
        purpose=Purpose.OLTP,
        selected_candidate_id="C1",
        candidates=[
            SchemaCandidate(
                id="C1",
                pattern=SchemaPattern.THIRD_NORMAL_FORM,
                rationale="synthetic",
                tables=[
                    TargetTable(
                        name="synthetic",
                        columns=[
                            TargetColumn(
                                name="code",
                                physical_type=PhysicalType.STRING,
                                source_columns=["code"],
                                nullable=True,
                                description="유형: categorical_ordinal · 패턴: zz-lit-{slot}",
                            ),
                            TargetColumn(
                                name="code_slot",
                                physical_type=PhysicalType.STRING,
                                source_columns=["code"],
                                nullable=True,
                                description="`code` 규칙 문자열의 가변 슬롯 `slot` 파싱 컬럼",
                            ),
                            TargetColumn(
                                name="grade",
                                physical_type=PhysicalType.STRING,
                                source_columns=["grade"],
                                nullable=True,
                                description="유형: categorical_ordinal · 패턴: VIP",
                            ),
                        ],
                    )
                ],
            )
        ],
        table_plans=[
            TableLoadStrategy(
                source_table="synthetic",
                target_table="synthetic",
                load_order_index=0,
                increment_mode=IncrementMode.APPEND,
                deduplication=DeduplicationRule(enabled=False),
                column_mappings=[
                    ColumnMapping(
                        source_column="code",
                        target_table="synthetic",
                        target_column="code",
                        transform="identity",
                        type_cast="varchar",
                        null_handling=NullHandling.NULL,
                    ),
                    ColumnMapping(
                        source_column="code",
                        target_table="synthetic",
                        target_column="code_slot",
                        transform="NULLIF(regexp_extract(code, '^(zz-lit)-(.+)$', 2), '')",
                        type_cast="varchar",
                        null_handling=NullHandling.NULL,
                    ),
                    ColumnMapping(
                        source_column="grade",
                        target_table="synthetic",
                        target_column="grade",
                        transform="identity",
                        type_cast="varchar",
                        null_handling=NullHandling.NULL,
                    ),
                ],
                sensitive_columns=["code"],
                column_masking={"memo": MaskingPolicy.MASK},
                expected_row_count=1,
            )
        ],
    )
    return MultiTableAnalysisBundle(
        purpose=Purpose.OLTP,
        tables=[table],
        relations=MultiTableRelationAnalysis(
            foreign_keys=[
                CrossTableForeignKey(
                    child_table="synthetic",
                    child_columns=["code"],
                    child_slot_name="slot",
                    child_extract_sql="NULLIF(regexp_extract(code, '^(zz-lit)-(.+)$', 2), '')",
                    parent_table="synthetic",
                    parent_columns=["grade"],
                    cardinality=RelationshipCardinality.MANY_TO_ONE,
                    inclusion_rate=1.0,
                    parent_coverage=1.0,
                    matched_rows=1,
                    confidence=0.9,
                )
            ]
        ),
        load_plan=plan,
    )


def test_redact_personal_values_strips_each_value_field_without_touching_the_original() -> None:
    from autoetl.core.load_planner import redact_personal_values

    leaked = ("10000000001", "cat-a", "2020-01-01", "zz-second", "zz-lit", "stratum-code-value")
    bundle = _handmade_bundle()
    original_text = bundle.model_dump_json()
    assert all(value in original_text for value in leaked)  # 전제: 원본 번들에는 값이 있다

    redacted = redact_personal_values(bundle)

    (table,) = redacted.tables
    stats = {st.column: st for st in table.stats}
    assert stats["code"] == ColumnStats(
        column="code",
        kind=StatsKind.NUMERIC,
        categorical=CategoricalStats(entropy=0.0, top_values=[], distinct_ratio=1.0),
    )
    assert stats["grade"] == bundle.tables[0].stats[1]
    classifications = {cls.column: cls for cls in table.classifications}
    assert classifications["code"].category is ColumnRoleCategory.CATEGORICAL_ORDINAL
    assert classifications["code"].ordinal_order == []
    assert classifications["code"].string_pattern is None
    assert classifications["code"].reasons == ["서열 범주 순서 감지(2단계)"]
    assert classifications["grade"] == bundle.tables[0].classifications[1]
    assert [stratum.column for stratum in table.sampling.strata] == ["grade"]
    assert table.sampling.seed == 7

    candidate_columns = {
        col.name: col.description
        for cand in redacted.load_plan.candidates
        for tgt in cand.tables
        for col in tgt.columns
    }
    assert candidate_columns == {
        "code": "유형: categorical_ordinal",
        "code_slot": "`code` 규칙 문자열의 가변 슬롯 `slot` 파싱 컬럼",
        "grade": "유형: categorical_ordinal · 패턴: VIP",
    }
    (exported_plan,) = redacted.load_plan.table_plans
    assert [(m.target_column, m.transform) for m in exported_plan.column_mappings] == [
        ("code", "identity"),
        ("code_slot", "pii_pattern_redacted"),
        ("grade", "identity"),
    ]
    assert exported_plan.sensitive_columns == ["code"]
    assert dict(exported_plan.column_masking) == {"memo": MaskingPolicy.MASK}
    (exported_fk,) = redacted.relations.foreign_keys
    assert exported_fk.child_slot_name == "slot"
    assert exported_fk.child_extract_sql is None

    exported_text = redacted.model_dump_json(indent=2)
    assert all(value not in exported_text for value in leaked)
    for kept in (
        '"column": "code"',
        '"kind": "numeric"',
        '"category": "categorical_ordinal"',
        "VIP",
    ):
        assert kept in exported_text

    # 원본 번들은 바뀌지 않는다
    assert bundle.model_dump_json() == original_text
    assert bundle.tables is not redacted.tables
    assert bundle.tables[0].stats[0] is not redacted.tables[0].stats[0]


@pytest.mark.parametrize(
    ("description", "expected"),
    [
        (
            "유형: categorical_ordinal · 패턴: 1 · 가상고정-{slot}",
            "유형: categorical_ordinal",
        ),
        (
            "유형: structured_string · 원본: 코드 · 패턴: {a} · 가상고정 · 개인정보보호: mask",
            "유형: structured_string · 원본: 코드 · 개인정보보호: mask",
        ),
        (
            "유형: identifier · 패턴: 가상고정 · {n} · 개인정보보호: mask · 개인정보보호: hash",
            "유형: identifier · 개인정보보호: mask · 개인정보보호: hash",
        ),
        ("유형: categorical_ordinal · 원본: 코드", "유형: categorical_ordinal · 원본: 코드"),
    ],
)
def test_redaction_drops_whole_pattern_note_even_when_template_contains_separator(
    description: str, expected: str
) -> None:
    """패턴 템플릿 고정부에 구분자 ` · `가 있어도 그 뒷부분이 설명에 남지 않는다."""
    from autoetl.core.load_planner import redact_personal_values

    bundle = _handmade_bundle()
    (candidate,) = bundle.load_plan.candidates
    (target,) = candidate.tables
    target.columns[0] = target.columns[0].model_copy(update={"description": description})

    redacted = redact_personal_values(bundle)

    (exported_candidate,) = redacted.load_plan.candidates
    (exported_target,) = exported_candidate.tables
    assert exported_target.columns[0].name == "code"
    assert exported_target.columns[0].description == expected
    assert "가상고정" not in redacted.model_dump_json()
