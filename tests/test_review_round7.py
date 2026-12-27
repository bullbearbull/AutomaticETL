"""병합 전 살펴보기에서 찾은 값 손실의 회귀 시험."""

from __future__ import annotations

from pathlib import Path

import pytest

from autoetl.core.context import AnalysisContext
from autoetl.core.csv_rows import write_aligned_rows
from autoetl.core.errors import InputError
from autoetl.core.stages.s00_ingest import probe_source
from autoetl.parser import CropStatus, ParseOptions, parse_document
from autoetl.parser.pdf.geometry import RawPageData, RawTextSpan, RawVectorLine
from autoetl.parser.pdf.router import _usable_text_char_count
from autoetl.parser.pdf.tables import extract_ruled_tables
from tests.test_parser_pdf import _build_pdf_bytes, _PdfPageSpec
from tests.test_pdf_adapter_round6 import _add_table
from tests.test_pptx_adapter_round5 import (
    _REL_IMAGE,
    _pic_xml,
    _solid_png,
    _wrap_slide,
    _write_deck,
)


def _write(tmp_path: Path, data: str) -> Path:
    path = tmp_path / "입력.csv"
    path.write_bytes(data.encode())
    return path


def _raw_rows(path: Path) -> list[tuple[str | None, ...]]:
    with AnalysisContext(path) as ctx:
        return ctx.connection.execute("SELECT * FROM raw").fetchall()


def test_late_extra_field_stops_the_load_instead_of_being_dropped(tmp_path: Path) -> None:
    """감지 표본 뒤의 남는 칸을 말없이 버리지 않는다."""
    body = "".join(f"{index:05d},{index + 1:06d}\n" for index in range(2500))
    path = _write(tmp_path, "a,b\n" + body + "99999,88888,77777\n")
    with pytest.raises(InputError):
        _raw_rows(path)


def test_lone_carriage_return_after_crlf_header_is_not_loaded_short(tmp_path: Path) -> None:
    """`\\r`만 쓴 줄 뒤의 글자가 빠진 채 적재하지 않는다."""
    path = _write(tmp_path, "a,b\r\n1,2\r33,44\r\n55,66\n")
    with pytest.raises(InputError):
        _raw_rows(path)


def test_mixed_crlf_and_lf_still_loads(tmp_path: Path) -> None:
    rows = _raw_rows(_write(tmp_path, 'a,b\r\n1,"2,0"\n3,4\r\n5,\n'))
    assert rows == [("1", "2,0"), ("3", "4"), ("5", None)]


def test_numbering_row_above_two_title_lines_stays_a_title_row(tmp_path: Path) -> None:
    rows = "".join(f"가상{i},010-0000-000{i},1990-01-0{i},{i}\n" for i in range(1, 6))
    spec = probe_source(
        _write(
            tmp_path,
            "1,2,3,4\n성명,이메일,방문일,방문횟수\n이름,전화번호,생년월일,방문횟수\n" + rows,
        )
    )
    assert spec.header_row_count == 3
    assert spec.row_count == 5


@pytest.mark.parametrize("space", [" ", "\t"])
def test_space_after_closing_quote_of_two_line_cell_loads(tmp_path: Path, space: str) -> None:
    text = f'번호,메모\n1,"첫 줄\n"{space}\n2,보통\n3,보통\n'
    checked = write_aligned_rows(
        probe_source(_write(tmp_path, text)), tmp_path / "out.csv", name="입력"
    )
    assert checked.kept == 3


def test_continued_caption_keeps_the_table_linked(tmp_path: Path) -> None:
    first, second = _PdfPageSpec(), _PdfPageSpec()
    first.add_text("Table 1. Sessions", 60, 585, font="F2", size=11.0)
    _add_table(
        first,
        600,
        ["Session", "Topic", "Details"],
        [["S1", "Intro", "Overview"], ["S2", "Prompting", "Design"], ["S3", "Writing", "Drafts"]],
    )
    second.add_text("Table 1. Sessions (continued)", 60, 45, font="F2", size=11.0)
    _add_table(second, 60, ["S4", "Review", "Final"], [["S5", "Closing", "Done"]])
    path = tmp_path / "continued.pdf"
    path.write_bytes(_build_pdf_bytes([first, second]))

    table = parse_document(path, options=ParseOptions(extract_crops=False)).pages[1].tables[0]

    assert table.continued_from_table_id is not None
    assert table.headers == ["Session", "Topic", "Details"]
    assert [row[0] for row in table.rows] == ["S4", "S5"]


def _span(text: str, x0: float, top: float) -> RawTextSpan:
    return RawTextSpan(
        text=text,
        x0=x0,
        top=top,
        x1=x0 + 35,
        bottom=top + 10,
        font_name="Helvetica",
        font_size=10.0,
        is_bold=False,
        is_italic=False,
    )


def test_tall_last_row_stays_in_the_table() -> None:
    """마지막 행이 높아 선 간격이 벌어져도 표에서 빠지지 않는다."""
    cells = [("Item", "Count", 105), ("Pen", "5", 125), ("Book", "7", 145), ("Bag", "9", 175)]
    page = RawPageData(
        page=1,
        width=595.0,
        height=842.0,
        rotation=0,
        spans=[
            span
            for name, count, top in cells
            for span in (_span(name, 70, top), _span(count, 250, top))
        ],
        lines=[RawVectorLine(60, y, 340, y) for y in (100, 120, 140, 160, 200)],
        rects=[],
        curves=[],
        images=[],
    )

    tables = extract_ruled_tables(page).tables

    assert [row[0] for row in tables[0].rows][-1] == "Bag"


def test_broken_characters_are_not_counted_as_header_text() -> None:
    assert _usable_text_char_count("AB\ufffd") == 2


def test_composite_scan_without_renderer_still_keeps_an_image(tmp_path: Path) -> None:
    deck = _write_deck(
        tmp_path / "split_scan.pptx",
        slides=[
            _wrap_slide(
                _pic_xml(30, "왼쪽스캔", "rIdL", 0, 0, 480, 540)
                + _pic_xml(31, "오른쪽스캔", "rIdR", 480, 0, 480, 540)
            )
        ],
        slide_rels=[
            [
                ("rIdL", _REL_IMAGE, "../media/left.png"),
                ("rIdR", _REL_IMAGE, "../media/right.png"),
            ]
        ],
        media={
            "ppt/media/left.png": _solid_png(320, 360, (250, 250, 250)),
            "ppt/media/right.png": _solid_png(320, 360, (220, 220, 220)),
        },
    )

    doc = parse_document(
        deck, options=ParseOptions(extract_crops=True, crop_dir=tmp_path / "crops")
    )

    visual = doc.pages[0].visual_regions[0]
    assert visual.crop_status == CropStatus.SAVED
    assert visual.crop_path is not None
