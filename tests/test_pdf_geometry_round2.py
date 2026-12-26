"""PDF 기하 2차 점검: bfrange 배열의 빈 16진수 원소가 뒤 매핑 자리를 밀지 않는다."""

from __future__ import annotations

import pytest

from autoetl.parser.pdf.geometry import _extract_type0_unicode_widths, estimate_text_width


class _CmapStream:
    """ToUnicode CMap 스트림을 흉내 내는 가짜 객체."""

    def __init__(self, data: bytes) -> None:
        self._data = data

    def get_data(self) -> bytes:
        return self._data


def _type0_font(cmap: str, widths: list[object]) -> dict[str, object]:
    return {
        "/DescendantFonts": [{"/DW": 500, "/W": widths}],
        "/ToUnicode": _CmapStream(cmap.encode("latin-1")),
    }


@pytest.mark.parametrize("empty_token", ["< >", "<>"])
def test_extract_type0_widths_bfrange_array_keeps_empty_slot_offset(empty_token: str) -> None:
    # CID 16→A(250), 17은 빈 목적지, 18→C(900) 순서를 유지해야 한다.
    cmap = f"beginbfrange\n<0010> <0012> [<0041> {empty_token} <0043>]\nendbfrange\n"
    font = _type0_font(cmap, widths=[16, [250, 750, 900]])

    widths = _extract_type0_unicode_widths(font)

    assert widths == {"A": 0.25, "C": 0.9}
    assert estimate_text_width("AC", 10.0, font) == pytest.approx(11.5)
