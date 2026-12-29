"""HWP/HWPX 어댑터 7라운드 버그 회귀 테스트."""

from __future__ import annotations

import zipfile
from pathlib import Path
from typing import Any

import pytest

from autoetl.parser.adapters import ParseOptions
from autoetl.parser.hwp import adapter as hwp_adapter
from autoetl.parser.hwp._loader import load_rhwp_nodes
from autoetl.parser.hwp.adapter import (
    HwpxDocumentAdapter,
    _ContainerMetadata,
    _convert_table_block,
    _flatten_block_text,
    _page_section_layout,
)
from autoetl.parser.pptx.ooxml import make_bbox


def _nodes() -> Any:
    """rhwp IR 노드 모듈을 돌려준다."""
    return load_rhwp_nodes()


def _prov(section_idx: int = 0, para_idx: int = 0, page: int | None = None) -> Any:
    """합성 출처 정보를 만든다."""
    return _nodes().Provenance(
        section_idx=section_idx,
        para_idx=para_idx,
        page_range=(page, page) if page is not None else None,
    )


def _para(text: str, section_idx: int = 0, para_idx: int = 0, page: int | None = None) -> Any:
    """합성 문단 블록을 만든다."""
    return _nodes().ParagraphBlock(text=text, prov=_prov(section_idx, para_idx, page))


class _FakeDoc:
    """IR과 페이지 수만 제공하는 가짜 rhwp 문서다."""

    def __init__(self, ir: Any, page_count: int) -> None:
        self._ir = ir
        self.page_count = page_count

    def to_ir(self) -> Any:
        """합성 IR을 돌려준다."""
        return self._ir

    def render_png(self, page_idx: int, *, scale: float, dpi: float) -> bytes:
        """렌더링은 이 테스트에서 쓰지 않는다."""
        raise RuntimeError("렌더링 없음")

    def bytes_for_image(self, pic: Any) -> bytes:
        """이미지 바이트는 이 테스트에서 쓰지 않는다."""
        return b""


class _FakeRhwp:
    """가짜 rhwp 모듈이다."""

    def __init__(self, doc: _FakeDoc) -> None:
        self._doc = doc

    def parse(self, path: str) -> _FakeDoc:
        """가짜 문서를 돌려준다."""
        return self._doc

    def rhwp_core_version(self) -> str:
        """가짜 코어 버전을 돌려준다."""
        return "0.0-test"

    def version(self) -> str:
        """가짜 버전을 돌려준다."""
        return "0.0-test"


def _write_hwpx(path: Path, parts: dict[str, str]) -> Path:
    """합성 HWPX ZIP 파일을 만든다."""
    with zipfile.ZipFile(path, "w") as zf:
        for name, payload in parts.items():
            zf.writestr(name, payload)
    return path


def test_layout_page_beyond_container_scan_keeps_section_header(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """조판으로 늘어난 쪽도 그 구역의 머리글과 용지 크기를 유지한다."""
    # 구역 0은 1쪽, 구역 1은 2쪽에서 시작하지만 본문이 길어 3쪽까지 이어진다.
    # 컨테이너 스캔은 명시적 쪽 나눔만 알아 3쪽의 구역을 모른다.
    section1 = (
        "<sec><p><run><secPr>"
        '<pagePr landscape="WIDELY" width="42000" height="59400"/>'
        "</secPr></run></p></sec>"
    )
    path = _write_hwpx(
        tmp_path / "flow.hwpx",
        {"Contents/section0.xml": "<sec><p/></sec>", "Contents/section1.xml": section1},
    )
    nodes = _nodes()
    ir = nodes.HwpDocument(
        sections=[nodes.Section(section_idx=0), nodes.Section(section_idx=1)],
        body=[
            _para("첫 구역 본문", section_idx=0, page=0),
            _para("둘째 구역 본문", section_idx=1, page=1),
            _para("둘째 구역 이어지는 본문", section_idx=1, para_idx=1, page=2),
        ],
        furniture=nodes.Furniture(
            page_headers=[
                _para("첫 구역 머리글", section_idx=0),
                _para("둘째 구역 머리글", section_idx=1),
            ]
        ),
    )
    monkeypatch.setattr(hwp_adapter, "load_rhwp", lambda: _FakeRhwp(_FakeDoc(ir, page_count=3)))
    parsed = HwpxDocumentAdapter().parse(path, options=ParseOptions(extract_crops=False))
    assert [b.text for b in parsed.pages[2].header_footer_blocks] == ["둘째 구역 머리글"]
    assert parsed.pages[2].route.metrics.width_pt == 420.0
    assert parsed.pages[2].route.metrics.height_pt == 594.0


def test_table_caption_picture_is_collected() -> None:
    """표 캡션 안 그림도 셀 안 그림처럼 수집된다."""
    nodes = _nodes()
    cell_pic = nodes.PictureBlock(prov=_prov())
    caption_pic = nodes.PictureBlock(prov=_prov())
    tbl = nodes.TableBlock(
        rows=1,
        cols=1,
        cells=[nodes.TableCell(row=0, col=0, grid_index=0, blocks=[cell_pic])],
        caption_block=nodes.CaptionBlock(blocks=[caption_pic], prov=_prov()),
        prov=_prov(),
    )
    _ext, pics = _convert_table_block(
        tbl, table_id="t1", page=1, bbox=make_bbox(0, 0, 100, 50, 595.28, 841.89)
    )
    assert pics == [cell_pic, caption_pic]


def test_nested_table_caption_text_is_kept() -> None:
    """셀 안 표를 글자로 펼칠 때 그 표의 캡션도 사라지지 않는다."""
    nodes = _nodes()
    inner = nodes.TableBlock(
        rows=1,
        cols=1,
        text="안쪽 셀 값",
        caption="표 9. 안쪽 표 설명",
        caption_block=nodes.CaptionBlock(blocks=[_para("표 9. 안쪽 표 설명")], prov=_prov()),
        prov=_prov(),
    )
    assert _flatten_block_text(inner) == "안쪽 셀 값 표 9. 안쪽 표 설명"


def test_picture_caption_distinct_from_description_is_kept() -> None:
    """그림 설명과 다른 캡션은 둘 다 남는다."""
    nodes = _nodes()
    pic = nodes.PictureBlock(
        description="막대그래프 대체 설명",
        caption=nodes.CaptionBlock(blocks=[_para("그림 3. 연도별 현황")], prov=_prov()),
        prov=_prov(),
    )
    assert _flatten_block_text(pic) == "막대그래프 대체 설명 그림 3. 연도별 현황"


def test_picture_caption_with_several_paragraphs_is_not_repeated() -> None:
    """여러 문단 캡션이 설명에 줄바꿈으로 들어 있으면 한 번만 남는다."""
    nodes = _nodes()
    pic = nodes.PictureBlock(
        description="<그림 1> 목표 구조\n자료: 자체 설계",
        caption=nodes.CaptionBlock(
            blocks=[_para("<그림 1> 목표 구조"), _para("자료: 자체 설계")], prov=_prov()
        ),
        prov=_prov(),
    )
    assert _flatten_block_text(pic) == "<그림 1> 목표 구조\n자료: 자체 설계"


def test_page_follows_the_section_of_its_blocks() -> None:
    """스캔이 다음 구역의 시작을 앞당겨 봐도 쪽에 실린 블록의 구역을 따른다."""
    meta = _ContainerMetadata(
        total_pages=2,
        page_to_section={1: 0, 2: 1},
        page_size_pt={1: (595.0, 842.0), 2: (420.0, 594.0)},
        page_columns={2: 2},
    )
    first, second = [_para("본문")], [_para("본문", section_idx=1)]

    assert _page_section_layout(meta, 2, first) == (595.0, 842.0, 1, 0)
    assert _page_section_layout(meta, 3, first) == (595.0, 842.0, 1, 0)
    assert _page_section_layout(meta, 4, second) == (420.0, 594.0, 2, 1)
    assert _page_section_layout(meta, 4, []) == (420.0, 594.0, 2, 1)
