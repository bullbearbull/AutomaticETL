"""단일 표 처리(파이프라인·CSV 1개)도 원본(유니코드) 이름을 기본으로 쓴다.

이전 3/6 작업은 다중 표 경로의 기본 이름을 원본 이름으로 바꿨다. 단일 표 경로는
`sanitize_names`가 ASCII 이름을 만들어 DDL·적재 플랜·보고서에 `col_1` 같은 이름이
나왔다. 이 테스트는 단일 표 경로도 같은 원본 이름 규칙(`core.naming.original_ident`)을
쓰고, 큰따옴표로 인용해 SQLite·DuckDB에 그대로 적재되는지 확인한다.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from autoetl.contracts import validate_name
from autoetl.core.db_loader import inspect_db_catalog, load_tables
from autoetl.core.ddl.postgres import generate_ddl, verify_ddl
from autoetl.core.load_planner import render_analysis_report
from autoetl.core.multi_analyze import analyze_tables
from autoetl.core.pipeline import run_pipeline
from autoetl.core.stages.s00_ingest import sanitize_names

KOREAN_HEADERS = ["고객번호", "고객명", "이메일"]
KOREAN_CSV = "고객번호,고객명,이메일\n1001,홍길동,hong@example.test\n1002,김철수,kim@example.test\n"


def _write_korean_csv(tmp_path: Path) -> Path:
    path = tmp_path / "고객목록.csv"
    path.write_text(KOREAN_CSV, encoding="utf-8")
    return path


def test_single_table_pipeline_uses_original_column_names(tmp_path: Path) -> None:
    source = _write_korean_csv(tmp_path)
    result = run_pipeline(source)

    (candidate,) = result.candidates
    assert [column.name for column in candidate.tables[0].columns] == KOREAN_HEADERS
    assert [mapping.target_column for mapping in result.load_plan.mappings] == KOREAN_HEADERS

    ddl = generate_ddl(candidate)
    for name in KOREAN_HEADERS:
        assert f'"{name}"' in ddl
    assert verify_ddl(ddl, candidate)

    # S8의 `column`은 원본 이름을 그대로 남긴다. `standard_name`은 계약이 요구하는
    # ASCII 표준 영문 이름이라 별도 규칙(`english_ident`)을 쓴다.
    assert result.semantic.column_meanings[0].column == KOREAN_HEADERS[0]
    assert result.semantic.unresolved_columns == KOREAN_HEADERS[1:]


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
def test_single_csv_loads_original_names_with_double_quotes(tmp_path: Path, engine: str) -> None:
    source = _write_korean_csv(tmp_path)
    database = tmp_path / f"single.{engine}"
    bundle, result = load_tables([source], db_path=database, engine=engine)

    assert result.status == "succeeded"
    assert result.total_rows_loaded == 2
    for name in KOREAN_HEADERS:
        assert f'"{name}"' in bundle.load_plan.ddl_sql

    catalog = inspect_db_catalog(database, engine=engine)
    target_columns = {
        column["target_column"]
        for column in catalog["columns"]
        if column["target_table"] == "고객목록"
    }
    assert set(KOREAN_HEADERS) <= target_columns

    report = render_analysis_report(bundle)
    for name in KOREAN_HEADERS:
        assert name in report


def test_sanitize_names_keeps_unicode_and_ascii_case_collisions() -> None:
    long_korean = "가" * 30  # 90바이트
    names = sanitize_names(["Email", "email", "Å", "å", "123", long_korean])

    assert names[0] == "email"
    assert names[1] == "email_2"
    # SQLite·DuckDB는 ASCII 대문자만 대소문자를 구분하지 않으므로 Å/å는 그대로 둔다.
    assert names[2] == "Å"
    assert names[3] == "å"
    assert names[4] == "c_123"
    assert len(names[5].encode("utf-8")) <= 63
    assert names[5] == "가" * 21
    for name in names:
        assert validate_name(name) == name


def test_single_table_analysis_report_uses_original_names(tmp_path: Path) -> None:
    source = _write_korean_csv(tmp_path)
    bundle = analyze_tables([source])
    report = render_analysis_report(bundle)

    assert "고객목록" in report
    for name in KOREAN_HEADERS:
        assert name in report
