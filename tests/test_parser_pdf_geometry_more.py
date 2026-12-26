"""PDF CMap 주석과 16진수 문자열 공백 처리 회귀 테스트."""

from __future__ import annotations

from autoetl.parser.pdf.geometry import _extract_type0_unicode_widths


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


def test_extract_type0_widths_ignores_comment_text_and_markers() -> None:
    cmap = (
        "begincmap\n"
        "% beginbfchar <0001> <0041> endbfchar\n"
        "1 beginbfchar\n"
        "% <0001> <0041>\n"
        "<0001> <0042>\n"
        "endbfchar\n"
        "endcmap\n"
    )
    font = _type0_font(cmap, [1, [250]])

    # 주석의 A는 실제 글꼴에 없고, 실제 매핑은 B뿐이어야 한다.
    assert _extract_type0_unicode_widths(font) == {"B": 0.25}


def test_extract_type0_widths_allows_whitespace_inside_hex_strings() -> None:
    cmap = (
        "begincmap\n"
        "2 beginbfchar\n"
        "<00 01> <00 41>\n"
        "<0002> <0042>\n"
        "endbfchar\n"
        "1 beginbfrange\n"
        "<00 03> <00 04> <00 43>\n"
        "endbfrange\n"
        "endcmap\n"
    )
    font = _type0_font(cmap, [1, [250, 750, 900]])

    # PDF 16진수 문자열의 공백은 무시되고 A·B·C·D의 실측 폭을 찾아야 한다.
    assert _extract_type0_unicode_widths(font) == {
        "A": 0.25,
        "B": 0.75,
        "C": 0.9,
        "D": 0.5,
    }


def test_extract_type0_widths_skips_hex_strings_without_digits() -> None:
    cmap = "1 beginbfchar\n< > < >\n<0001> <0042>\nendbfchar\n"
    font = _type0_font(cmap, [1, [250]])

    # 숫자가 없는 `< >` 하나 때문에 글꼴의 폭 전체를 버리지 않는다.
    assert _extract_type0_unicode_widths(font) == {"B": 0.25}
