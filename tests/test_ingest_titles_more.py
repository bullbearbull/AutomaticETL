"""CSV 구분자·제목 추론의 추가 회귀 테스트."""

from __future__ import annotations

from pathlib import Path

from autoetl.core.stages.s00_ingest import probe_source


def test_delimiter_does_not_split_a_quoted_field_for_a_lookalike_separator(
    tmp_path: Path,
) -> None:
    source = tmp_path / "quoted.csv"
    source.write_text(
        'co;de,"no;te"\na;b,"c;d"\ne;f,"g;h"\n',
        encoding="utf-8",
    )

    spec = probe_source(source)

    # 세미콜론 후보가 더 많은 칸으로 일관되게 보여도 인용부호가 필드 경계에 있다.
    assert spec.delimiter == ","
    assert spec.header == ["co;de", "no;te"]
    assert spec.row_count == 2
