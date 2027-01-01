"""HWP/HWPX 어댑터 8라운드 버그 회귀 테스트."""

from __future__ import annotations

import zipfile
from pathlib import Path
from typing import Any

import pytest

from autoetl.parser.adapters import ParseOptions
from autoetl.parser.hwp import adapter as hwp_adapter
from autoetl.parser.hwp._loader import load_rhwp_nodes
from autoetl.parser.hwp.adapter import HwpxDocumentAdapter, _flatten_block_text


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


def _write_hwpx(path: Path, sections: int = 1) -> Path:
    """합성 HWPX ZIP 파일을 만든다."""
    with zipfile.ZipFile(path, "w") as zf:
        for idx in range(sections):
            zf.writestr(f"Contents/section{idx}.xml", "<sec><p/></sec>")
    return path


def _parse(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    ir: Any,
    page_count: int,
    options: ParseOptions,
) -> Any:
    """가짜 rhwp로 합성 IR을 파싱한다."""
    path = _write_hwpx(tmp_path / "sample.hwpx")
    monkeypatch.setattr(
        hwp_adapter, "load_rhwp", lambda: _FakeRhwp(_FakeDoc(ir, page_count=page_count))
    )
    return HwpxDocumentAdapter().parse(path, options=options)


def test_selected_pages_are_in_document_order_without_duplicates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """쪽을 거꾸로 겹쳐 골라도 문서는 쪽 순서대로 한 번씩만 나온다."""
    nodes = _nodes()
    ir = nodes.HwpDocument(
        sections=[nodes.Section(section_idx=0)],
        body=[
            _para("첫째 쪽 본문", para_idx=0, page=0),
            _para("둘째 쪽 본문", para_idx=1, page=1),
        ],
    )
    parsed = _parse(
        tmp_path,
        monkeypatch,
        ir,
        page_count=2,
        options=ParseOptions(pages=(2, 1, 2), extract_crops=False),
    )
    assert [page.page for page in parsed.pages] == [1, 2]
    assert [page.blocks[0].text for page in parsed.pages] == ["첫째 쪽 본문", "둘째 쪽 본문"]


def test_footnote_and_endnote_pictures_are_collected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """각주와 미주 안 그림도 본문 그림처럼 시각 영역으로 수집된다."""
    nodes = _nodes()
    ir = nodes.HwpDocument(
        sections=[nodes.Section(section_idx=0)],
        body=[_para("본문 문장", para_idx=0, page=0)],
        furniture=nodes.Furniture(
            footnotes=[
                nodes.FootnoteBlock(
                    number=1,
                    blocks=[_para("각주 설명"), nodes.PictureBlock(prov=_prov())],
                    marker_prov=_prov(para_idx=0, page=0),
                    prov=_prov(),
                )
            ],
            endnotes=[
                nodes.EndnoteBlock(
                    number=1,
                    blocks=[nodes.PictureBlock(prov=_prov())],
                    marker_prov=_prov(para_idx=0, page=0),
                    prov=_prov(),
                )
            ],
        ),
    )
    parsed = _parse(
        tmp_path,
        monkeypatch,
        ir,
        page_count=1,
        options=ParseOptions(extract_crops=False),
    )
    assert len(parsed.pages[0].visual_regions) == 2
    assert len(parsed.visual_regions) == 2


def test_nested_table_without_summary_text_keeps_cell_text() -> None:
    """요약 글이 비어 있는 중첩 표도 셀 글이 사라지지 않는다."""
    nodes = _nodes()
    inner = nodes.TableBlock(
        rows=2,
        cols=2,
        text="",
        cells=[
            nodes.TableCell(row=1, col=1, grid_index=3, blocks=[_para("마지막 값")]),
            nodes.TableCell(row=0, col=0, grid_index=0, blocks=[_para("첫 값")]),
            nodes.TableCell(row=0, col=1, grid_index=1, blocks=[_para("둘째 값")]),
            nodes.TableCell(row=1, col=0, grid_index=2, blocks=[_para("셋째 값")]),
        ],
        prov=_prov(),
    )
    assert _flatten_block_text(inner) == "첫 값 둘째 값 셋째 값 마지막 값"


def test_footnote_picture_description_appears_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    nodes = _nodes()
    ir = nodes.HwpDocument(
        sections=[nodes.Section(section_idx=0)],
        body=[_para("본문 문장", para_idx=0, page=0)],
        furniture=nodes.Furniture(
            footnotes=[
                nodes.FootnoteBlock(
                    number=1,
                    blocks=[
                        _para("각주 글"),
                        nodes.PictureBlock(description="그림 설명", prov=_prov()),
                    ],
                    marker_prov=_prov(para_idx=0, page=0),
                    prov=_prov(),
                )
            ],
        ),
    )
    parsed = _parse(
        tmp_path, monkeypatch, ir, page_count=1, options=ParseOptions(extract_crops=False)
    )
    texts = [block.text for block in parsed.pages[0].blocks]
    assert sum(text.count("그림 설명") for text in texts) == 1
    assert parsed.pages[0].visual_regions[0].caption == "그림 설명"
