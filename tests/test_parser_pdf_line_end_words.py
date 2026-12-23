"""PDF에서 낱말 가운데서 줄이 넘어간 한글을 다시 붙이는지 보는 테스트.

한글 문서는 낱말 가운데서도 줄을 넘긴다. 줄 끝 공백을 글자로 남기는 PDF라면 공백 없이 끝난
줄이 낱말 가운데서 넘어간 줄이다. 공백을 남기지 않는 PDF에서는 둘을 가를 수 없으므로
지금처럼 모두 띄어 쓴다.
"""

from __future__ import annotations

from pathlib import Path

from autoetl.parser.adapters import ParseOptions
from autoetl.parser.contracts import ElementKind
from autoetl.parser.pdf.adapter import PdfDocumentAdapter

_SIZE = 12
_LEFT = 72
_LINE_CHARS = 24
_BODY = (
    "상담 기록은 접수한 날부터 정해진 기간 동안 보관하며 기간이 끝나면 담당자가 확인한 뒤 "
    "지운다 보관하는 동안에는 권한이 있는 사람만 열어 볼 수 있고 열어 본 기록도 함께 남긴다 "
    "기록을 밖으로 내보낼 때는 이름과 전화번호를 가리고 내보낸 까닭을 적어 두어야 한다 "
    "담당자가 바뀌면 새 담당자에게 남은 일과 보관 기간을 빠짐없이 알려 주어야 한다"
)


def _wrap(text: str, *, keep_spaces: bool) -> list[str]:
    """글자 수로 줄을 넘긴다. 넘어가는 자리의 공백은 앞줄 끝에 남기거나 버린다."""
    lines: list[str] = []
    rest = text
    while rest:
        line, rest = rest[:_LINE_CHARS], rest[_LINE_CHARS:]
        if rest.startswith(" "):
            line, rest = line + " ", rest[1:]
        lines.append(line if keep_spaces else line.rstrip())
    return lines


def _write_pdf(path: Path, blocks: list[list[str]]) -> Path:
    """문단(줄 목록)들을 한 쪽에 그린 PDF를 만든다. 글자는 모두 폭이 같은 2바이트 글꼴이다."""
    chars = sorted({ch for lines in blocks for line in lines for ch in line})
    code = {ch: number for number, ch in enumerate(chars, 1)}
    ops = [f"BT /F1 {_SIZE} Tf"]
    y = 780
    for lines in blocks:
        for line in lines:
            shown = "".join(f"{code[ch]:04X}" for ch in line)
            ops.append(f"1 0 0 1 {_LEFT} {y} Tm <{shown}> Tj")
            y -= 18
        y -= 30
    ops.append("ET")
    content = "\n".join(ops)
    pairs = "\n".join(f"<{number:04X}> <{ord(ch):04X}>" for ch, number in code.items())
    cmap = (
        "/CIDInit /ProcSet findresource begin\nbegincmap\n"
        "1 begincodespacerange\n<0000> <FFFF>\nendcodespacerange\n"
        f"{len(code)} beginbfchar\n{pairs}\nendbfchar\nendcmap\nend"
    )
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R "
        "/Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(content)} >>\nstream\n{content}\nendstream",
        "<< /Type /Font /Subtype /Type0 /BaseFont /Sample /Encoding /Identity-H "
        "/ToUnicode 6 0 R /DescendantFonts [<< /Type /Font /Subtype /CIDFontType2 "
        "/BaseFont /Sample /DW 1000 /CIDSystemInfo "
        "<< /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> >>] >>",
        f"<< /Length {len(cmap)} >>\nstream\n{cmap}\nendstream",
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
    path.write_bytes(data.encode("latin-1"))
    return path


def _texts(path: Path) -> list[tuple[ElementKind, str]]:
    document = PdfDocumentAdapter().parse(path, options=ParseOptions(extract_crops=False))
    return [(block.kind, block.text) for page in document.pages for block in page.blocks]


def test_words_split_at_line_ends_are_joined_when_spaces_are_kept(tmp_path: Path) -> None:
    lines = _wrap(_BODY, keep_spaces=True)
    ends = [line.endswith(" ") for line in lines[:-1]]
    assert (ends.count(True), ends.count(False)) == (4, 3)

    assert _texts(_write_pdf(tmp_path / "kept.pdf", [lines])) == [(ElementKind.PARAGRAPH, _BODY)]


def test_list_item_lines_are_joined_too(tmp_path: Path) -> None:
    item = f"- {_BODY}"
    path = _write_pdf(tmp_path / "list.pdf", [_wrap(item, keep_spaces=True)])

    assert _texts(path) == [(ElementKind.LIST_ITEM, item)]


def test_space_drawn_at_the_start_of_the_next_line_is_kept(tmp_path: Path) -> None:
    """넘어간 자리의 공백이 다음 줄 앞에 그려져 있으면 낱말 사이이므로 붙이지 않는다."""
    lines = _wrap(_BODY, keep_spaces=True)
    moved = next(i for i, line in enumerate(lines) if line.endswith(" "))
    lines[moved] = lines[moved].rstrip()
    lines[moved + 1] = " " + lines[moved + 1]

    assert _texts(_write_pdf(tmp_path / "moved.pdf", [lines])) == [(ElementKind.PARAGRAPH, _BODY)]


def test_lines_stay_spaced_when_the_pdf_drops_line_end_spaces(tmp_path: Path) -> None:
    lines = _wrap(_BODY, keep_spaces=False)
    path = _write_pdf(tmp_path / "dropped.pdf", [lines])

    assert _texts(path) == [(ElementKind.PARAGRAPH, " ".join(lines))]


def test_lines_stay_spaced_when_spaces_are_missing_after_commas(tmp_path: Path) -> None:
    """공백이 꼭 있어야 하는 쉼표 뒤에서도 빠지는 PDF는 줄 끝 공백을 믿지 않는다."""
    kept = _wrap(_BODY, keep_spaces=True)
    listed = [("가나다라마바사아자차카타파하" * 3)[: _LINE_CHARS - 1] + ","] * 2
    path = _write_pdf(tmp_path / "mixed.pdf", [kept, [*listed, "끝"]])

    assert _texts(path)[0] == (ElementKind.PARAGRAPH, " ".join(line.strip() for line in kept))


def test_short_lines_broken_by_hand_stay_spaced(tmp_path: Path) -> None:
    """오른쪽 끝까지 차지 않은 줄은 사람이 줄을 바꾼 것으로 보고 붙이지 않는다."""
    kept = _wrap(_BODY, keep_spaces=True)
    by_hand = ["보관 담당", "고객 지원 부서에서 맡음"]
    path = _write_pdf(tmp_path / "short.pdf", [kept, by_hand])

    assert _texts(path) == [
        (ElementKind.PARAGRAPH, _BODY),
        (ElementKind.PARAGRAPH, "보관 담당 고객 지원 부서에서 맡음"),
    ]
