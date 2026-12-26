"""HWP 어댑터 자동 번호·표 머리행·그림 열 회귀 테스트."""

from __future__ import annotations

from typing import Any

from autoetl.parser.contracts import BBox
from autoetl.parser.hwp._loader import load_rhwp_nodes
from autoetl.parser.hwp.adapter import _convert_table_block, _flatten_block_text
from autoetl.parser.pptx.ooxml import make_bbox


def _nodes() -> Any:
    """rhwp IR 노드 모듈을 돌려준다."""
    return load_rhwp_nodes()


def _prov() -> Any:
    """첫 섹션 첫 문단의 출처를 만든다."""
    return _nodes().Provenance(section_idx=0, para_idx=0)


def _para(text: str) -> Any:
    """글만 있는 문단 블록을 만든다."""
    return _nodes().ParagraphBlock(text=text, prov=_prov())


def _bbox() -> BBox:
    """표 변환에 쓸 경계 상자를 만든다."""
    return make_bbox(0, 0, 100, 50, 595.28, 841.89)


def test_list_marker_kept_before_decimal_text() -> None:
    """소수로 시작하는 번호 항목도 자동 번호를 잃지 않는다."""
    item = _nodes().ListItemBlock(text="3.5배 늘었다", marker="1.", prov=_prov())
    assert _flatten_block_text(item) == "1. 3.5배 늘었다"
    already = _nodes().ListItemBlock(text="1. 이미번호", marker="•", prov=_prov())
    assert _flatten_block_text(already) == "1. 이미번호"


def test_row_header_cells_do_not_extend_header_rows() -> None:
    """행 머리 셀은 표 머리행 수를 늘리지 않는다."""
    cells = []
    for row, (label, value) in enumerate([("구분", "값"), ("가", "10"), ("나", "20")]):
        cells.append(
            _nodes().TableCell(
                row=row,
                col=0,
                grid_index=row * 2,
                role="column_header" if row == 0 else "row_header",
                blocks=[_para(label)],
            )
        )
        cells.append(
            _nodes().TableCell(
                row=row,
                col=1,
                grid_index=row * 2 + 1,
                role="column_header" if row == 0 else "data",
                blocks=[_para(value)],
            )
        )
    table = _nodes().TableBlock(rows=3, cols=2, cells=cells, prov=_prov())
    extracted, _pics = _convert_table_block(table, table_id="t1", page=1, bbox=_bbox())
    assert extracted.header_row_count == 1
    assert extracted.headers == ["구분", "값"]
    assert extracted.rows == [["가", "10"], ["나", "20"]]


def test_picture_only_last_column_is_not_trimmed() -> None:
    """글 없이 그림만 있는 마지막 열도 표에서 사라지지 않는다."""
    picture = _nodes().PictureBlock(prov=_prov())
    cells = [
        _nodes().TableCell(row=0, col=0, grid_index=0, blocks=[_para("이름")]),
        _nodes().TableCell(row=0, col=1, grid_index=1, blocks=[_para("")]),
        _nodes().TableCell(row=1, col=0, grid_index=2, blocks=[_para("항목")]),
        _nodes().TableCell(row=1, col=1, grid_index=3, blocks=[picture]),
    ]
    table = _nodes().TableBlock(rows=2, cols=2, cells=cells, prov=_prov())
    extracted, pics = _convert_table_block(table, table_id="t2", page=1, bbox=_bbox())
    assert pics == [picture]
    assert extracted.col_count == 2
    assert extracted.headers == ["이름", ""]
    assert extracted.rows == [["항목", ""]]
    assert (1, 1) in [(cell.row, cell.col) for cell in extracted.cells]
