"""S5 관계 분석·다중 분석 파이프라인 추가 회귀 시험."""

from __future__ import annotations

from pathlib import Path

import pytest

from autoetl.core.multi_analyze import analyze_tables
from autoetl.core.multi_context import NamedTableInput


def test_skipped_inputs_reach_bundle_warnings_without_duplicates(tmp_path: Path) -> None:
    """건너뛴 입력 경고는 번들에 남고, 이미 표 경고에 있는 경고는 겹치지 않는다."""
    csv_path = tmp_path / "data.csv"
    csv_path.write_text("id,name\n1,a\n2,b,c\n3,d\n", encoding="utf-8")
    no_header = NamedTableInput(name="no_header", headers=(), rows=(("x",),))
    no_rows = NamedTableInput(name="no_rows", headers=("id",), rows=())

    bundle = analyze_tables([csv_path], extra_tables=[no_header, no_rows])

    assert "'no_header' 테이블에 헤더가 없어 건너뛰었다." in bundle.warnings
    assert "'no_rows' 테이블에 데이터 행이 없어 건너뛰었다." in bundle.warnings
    assert sum("제목 줄과 칸 수가 맞지 않는" in warning for warning in bundle.warnings) == 1


def test_single_source_string_or_path_is_not_split_into_characters(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """파일 경로 문자열·Path 하나를 넘겨도 글자로 쪼개지 않고 그 파일을 읽는다."""
    data = tmp_path / "data.csv"
    data.write_text("id,name\n1,가\n2,나\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    from_string = analyze_tables("data.csv")
    from_path = analyze_tables(data)

    assert [table.source.table_name for table in from_string.tables] == ["data"]
    assert [table.source.table_name for table in from_path.tables] == ["data"]
    assert from_path.tables[0].ingest.row_count == 2
