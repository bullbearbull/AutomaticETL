"""자리를 옮겨 가며 그린 글자를 그린 자리마다 나눠 읽는지 보는 테스트.

PDF는 한 줄의 여러 칸을 아무 순서로나 그릴 수 있다. pypdf가 이어서 넘긴 글자에서도
칸마다 글자와 가로 위치가 그대로 남아야 표를 복원할 수 있다.
"""

from __future__ import annotations

import io

import pypdf
import pytest

from autoetl.parser.pdf.extractor import extract_page_primitives
from autoetl.parser.pdf.geometry import RawTextSpan

# 2바이트 글꼴(F3)의 코드와 글자. 0003은 코드 하나가 두 글자(fi)인 합자다.
_CMAP = """/CIDInit /ProcSet findresource begin
begincmap
1 begincodespacerange
<0000> <FFFF>
endcodespacerange
6 beginbfchar
<0001> <AC00>
<0002> <B098>
<0003> <00660069>
<0004> <0020>
<0005> <B2E4>
<0006> <B77C>
endbfchar
endcmap
end"""


def _spans(ops: str) -> list[RawTextSpan]:
    """연산자 문자열 하나로 된 한 쪽짜리 PDF를 만들어 글자 조각을 읽는다."""
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R "
        "/Resources << /Font << /F1 5 0 R /F2 6 0 R /F3 7 0 R >> >> >>",
        f"<< /Length {len(ops)} >>\nstream\n{ops}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>",
        "<< /Type /Font /Subtype /Type0 /BaseFont /Sample /Encoding /Identity-H "
        "/ToUnicode 8 0 R /DescendantFonts [<< /Type /Font /Subtype /CIDFontType2 "
        "/BaseFont /Sample /DW 1000 /CIDSystemInfo "
        "<< /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> >>] >>",
        f"<< /Length {len(_CMAP)} >>\nstream\n{_CMAP}\nendstream",
    ]
    data = "%PDF-1.4\n"
    offsets: list[int] = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(data))
        data += f"{number} 0 obj\n{body}\nendobj\n"
    xref = len(data)
    data += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n"
    data += "".join(f"{offset:010d} 00000 n \n" for offset in offsets)
    data += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n"
    reader = pypdf.PdfReader(io.BytesIO(data.encode("latin-1")))
    return extract_page_primitives(reader.pages[0], 1).spans


def _cells(ops: str) -> list[tuple[str, int]]:
    return [(span.text.strip(), round(span.x0)) for span in _spans(ops)]


@pytest.mark.parametrize(
    ("font", "shown", "expected"),
    [
        ("F1", ["(Big model)", "(28.4)", "(41 8)"], ["Big model", "28.4", "41 8"]),
        ("F3", ["<000100040002>", "<0005>", "<00060001>"], ["가 나", "다", "라가"]),
    ],
)
@pytest.mark.parametrize("leave", ["T*", "0 -14 Td", "1 0 0 1 0 0 Tm"])
def test_cells_drawn_after_visiting_another_line_stay_apart(
    font: str, shown: list[str], expected: list[str], leave: str
) -> None:
    """칸을 그릴 때마다 다른 줄에 들렀다 돌아와도 칸마다 나뉘고 제자리에 있다."""
    columns = [60, 200, 300]
    drawn = [
        f"1 0 0 1 {x} 700 Tm {text} Tj {leave}" for x, text in zip(columns, shown, strict=True)
    ]
    ops = f"BT /{font} 10 Tf 14 TL {' '.join(drawn)} ET"

    assert _cells(ops) == list(zip(expected, columns, strict=True))


def test_text_is_kept_when_codes_and_characters_do_not_match() -> None:
    """코드 하나가 두 글자인 합자가 있어 나눌 곳을 모르면 글자를 버리지 않고 이어 둔다."""
    ops = "BT /F3 10 Tf 14 TL 1 0 0 1 60 700 Tm <00030001> Tj T* 1 0 0 1 200 700 Tm <0002> Tj ET"

    assert "".join(span.text for span in _spans(ops)).replace(" ", "") == "fi가나"


def test_gap_hints_of_one_line_do_not_reach_the_next_line() -> None:
    """넓은 TJ 간격으로 나눈 칸의 위치가 다음 줄의 간격과 섞이지 않는다."""
    ops = (
        "BT /F1 10 Tf 1 0 0 1 60 700 Tm [(AB) -9000 (CD)] TJ "
        "0 -20 Td [(EFGH) -9000 (I)] TJ 0 -20 Td (plain text) Tj ET"
    )

    assert [text for text, _ in _cells(ops)] == ["AB", "CD", "EFGH", "I", "plain text"]


def test_space_added_before_a_moved_cell_is_not_part_of_the_cell() -> None:
    """자리를 옮긴 뒤 글꼴을 바꿔 그린 칸은 빈칸 없이 그린 자리에서 시작한다."""
    spans = _spans("BT /F1 10 Tf 1 0 0 1 60 700 Tm (Total) Tj 140 0 Td /F2 10 Tf (28.4) Tj ET")

    assert [span.text for span in spans] == ["Total", "28.4"]
    assert round(spans[1].x0) == 200


def test_width_uses_the_horizontal_scale_of_the_drawn_text() -> None:
    """글자를 그린 뒤 가로 비율을 바꿔도 앞에 그린 글자의 폭은 그대로다."""
    narrow, normal = _spans(
        "BT /F1 10 Tf 50 Tz 1 0 0 1 60 700 Tm (same text) Tj 0 -20 Td 100 Tz (same text) Tj ET"
    )

    assert narrow.width == pytest.approx(normal.width / 2)
