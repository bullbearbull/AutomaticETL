"""Delimiter regressions for multiline quoted fields near the CSV field limit."""

from pathlib import Path

import pytest

from autoetl.core.context import AnalysisContext
from autoetl.core.errors import InputError
from autoetl.core.stages.s00_ingest import probe_source


def test_semicolon_dialect_preserves_multiline_field_after_report_title(tmp_path: Path) -> None:
    source = tmp_path / "report.csv"
    line = ("x" * 3_900) + ", east, west"
    cell = "\n".join(line for _ in range(18))
    note = "b" * (3_900 * 18)
    source.write_text(f'Report Title\ncode;note\n"{cell}";{note}\n', encoding="utf-8", newline="")

    spec = probe_source(source)

    assert spec.delimiter == ";"
    assert spec.row_count == 2


@pytest.mark.parametrize(
    ("delimiter", "lookalike"),
    [
        pytest.param(",", ";", id="comma-with-semicolons"),
        pytest.param(",", "|", id="comma-with-pipes"),
        pytest.param(";", ",", id="semicolon-with-commas"),
    ],
)
def test_oversized_field_rejects_even_with_lookalike_delimiter(
    tmp_path: Path, delimiter: str, lookalike: str
) -> None:
    source = tmp_path / "oversized.csv"
    text = "x" * 70_000
    separator = f" {lookalike}" if lookalike == "|" else lookalike
    source.write_text(
        f"code{delimiter}note\n"
        f'001{delimiter}"{text}{separator} a\n{text}{delimiter} b{separator} c"\n'
        f"002{delimiter}plain{separator} text\n",
        encoding="utf-8",
        newline="",
    )

    with pytest.raises(InputError, match="입력 CSV를 끝까지 읽지 못했다"):
        probe_source(source)


def test_quoted_field_alignment_wins_over_modal_field_count_after_fallback(tmp_path: Path) -> None:
    source = tmp_path / "oversized.csv"
    line = ("x" * 27_000) + "; tag"
    cell = "\n".join([line] * 5)
    source.write_text(
        f'code,note;tag\n001,"{cell}"\n002,plain; text\n', encoding="utf-8", newline=""
    )

    with pytest.raises(InputError, match="입력 CSV를 끝까지 읽지 못했다"):
        probe_source(source)


@pytest.mark.parametrize("lookalike", [";y;z", ",y;z"], ids=["semicolons", "comma-semicolon"])
@pytest.mark.parametrize("field_size", [131_060, 131_072], ids=["near-limit", "at-limit"])
def test_sample_boundary_does_not_extend_open_quoted_field(
    tmp_path: Path, lookalike: str, field_size: int
) -> None:
    source = tmp_path / "notes.csv"
    # The header uses line 1. The quoted field fills lines 2 through 50 and closes on line 51.
    line_length, padding = divmod(field_size, 49)
    line = ("x" * (line_length - len(lookalike) - 1)) + lookalike + "\n"
    cell = ("x" * padding) + (line * 49)
    source.write_text(
        f'code,note,qty\n001,"{cell}",05\n002,plain,06\n', encoding="utf-8", newline=""
    )

    spec = probe_source(source)

    assert spec.delimiter == ","
    assert spec.header == ["code", "note", "qty"]
    assert spec.row_count == 2
    with AnalysisContext(source, spec=spec, threads=1) as context:
        assert context.connection.execute(
            "SELECT length(c1), c2 FROM raw WHERE c0 = '001'"
        ).fetchone() == (field_size, "05")
