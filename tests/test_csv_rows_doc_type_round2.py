"""CSV row alignment and document type regression tests with invented files."""

from __future__ import annotations

import csv
from pathlib import Path

import pytest

from autoetl.core.csv_rows import write_aligned_rows
from autoetl.core.stages.s00_ingest import probe_source
from autoetl.docindex.doc_type import detect_document_type


@pytest.mark.parametrize(
    "note",
    [
        pytest.param('그가, "안녕"이라고 말했다', id="comma-and-quote"),
        pytest.param('첫 줄\n"둘째" 줄', id="line-break-and-quote"),
    ],
)
def test_double_quotes_inside_a_single_quoted_cell_keep_that_reading(
    tmp_path: Path, note: str
) -> None:
    lines = ["제목1,제목2,제목3"]
    for number in range(1, 13):
        text = note if number == 5 else f"메모{number}"
        lines.append(f"'{number}','{text}','비고{number}'")
    path = tmp_path / "가상.csv"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="")
    spec = probe_source(path)
    target = tmp_path / "정리.csv"

    checked = write_aligned_rows(spec, target, name=path.name)
    with target.open(encoding="utf-8", newline="") as source:
        rows = list(csv.reader(source))

    assert checked.misaligned == ()
    assert checked.kept == 12
    assert rows[4] == ["5", note, "비고5"]


@pytest.mark.parametrize(
    "line",
    [
        "이 안내는 '시행한다.'라는 말의 뜻을 풀어 쓴 글이다.",
        '이 안내는 "시행한다."라는 문구를 인용해 설명한다.',
    ],
)
def test_a_quoted_enforcement_phrase_is_not_a_provision_cue(line: str) -> None:
    result = detect_document_type(("제1조(목적)", "제2조(정의)", "제3조(적용)", line))

    assert result.doc_type == "general"
    assert not result.has_enforcement_cue


@pytest.mark.parametrize(
    "tail",
    [
        pytest.param("<개정 2020. 1. 1.>", id="revision-note"),
        pytest.param("다만, 제3조는 예외로 한다.", id="proviso-without-space"),
    ],
)
def test_text_glued_after_the_period_keeps_the_enforcement_cue(tail: str) -> None:
    result = detect_document_type(("제1조(목적)", f"이 규정은 공포한 날부터 시행한다.{tail}"))

    assert result.has_enforcement_cue
