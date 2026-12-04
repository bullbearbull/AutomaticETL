"""Cover less common choices in the parser and capability report."""

import pytest

from autoetl.contracts import ValidationSummary
from autoetl.core.load_planner import _trial_load_detail
from autoetl.doctor import _pdf_renderer_detail
from autoetl.parser.contracts import BBox, ExtractedTable, ParseStrategy
from autoetl.parser.docx.elements import RawDocxVectorDiagram, _resolve_paragraph_emphasis
from autoetl.parser.legacy.doc import _estimate_doc_item_height
from autoetl.parser.legacy.ppt import _slide_text_placeholder
from autoetl.parser.pdf.adapter import _first_table_row
from autoetl.parser.pdf.layout import _outline_heading_level


@pytest.mark.parametrize(
    ("has_renderer", "tool", "expected"),
    [
        (True, "example-pdftoppm", "pypdfium2 활성"),
        (False, "", "미설치 (내장 이미지 추출 폴백 사용)"),
        (False, None, "미설치 (내장 이미지 추출 폴백 사용)"),
    ],
)
def test_pdf_renderer_description_prefers_native_and_rejects_empty_paths(
    has_renderer: bool, tool: str | None, expected: str
) -> None:
    assert _pdf_renderer_detail(has_renderer, tool) == expected


def test_unexecuted_trial_reports_only_foreign_key_violations() -> None:
    summary = ValidationSummary(
        ddl_parse_ok=True,
        trial_load_ok=False,
        constraint_violation_count=2,
        fk_violation_count=2,
        data_loss_rate=0.0,
    )

    assert _trial_load_detail(summary) == "시험적재 미실행(FK고아 2)"


def test_paragraph_emphasis_without_formatting_or_style_defaults_to_false() -> None:
    assert _resolve_paragraph_emphasis(None, None) is False


def test_legacy_doc_non_text_item_uses_default_height() -> None:
    item = RawDocxVectorDiagram("figure-1", "종이모형", 10.0, 20.0, 1)

    assert _estimate_doc_item_height(item) == 140.0


def test_legacy_ppt_subtitle_keeps_its_size_and_role() -> None:
    assert _slide_text_placeholder(is_title=False, is_subtitle=True) == (16.0, "subTitle")


@pytest.mark.parametrize(("ratio", "expected"), [(1.15, 2), (1.14, 3)])
def test_outline_heading_respects_lower_size_boundary(ratio: float, expected: int) -> None:
    assert _outline_heading_level(ratio) == expected


@pytest.mark.parametrize(("rows", "expected"), [([["  모형  "]], ["모형"]), ([], [])])
def test_headerless_table_uses_first_data_row_if_present(
    rows: list[list[str]], expected: list[str]
) -> None:
    table = ExtractedTable(
        table_id="sample",
        page=1,
        bbox=BBox(x0=0, top=0, x1=1, bottom=1, norm_x0=0, norm_top=0, norm_x1=1, norm_bottom=1),
        strategy=ParseStrategy.RULED_TABLE,
        confidence=1.0,
        row_count=1,
        col_count=1,
        header_row_count=0,
        rows=rows,
    )

    assert _first_table_row(table) == expected
