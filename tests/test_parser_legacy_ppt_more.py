"""구형 MS-PPT 파서 추가 회귀 시험."""

from __future__ import annotations

import struct
from pathlib import Path

from autoetl.parser.legacy.cfb import CfbFile
from autoetl.parser.legacy.ppt import extract_ppt_slides
from tests._parser_test_helpers import _write_cfb_v3
from tests.test_parser_legacy import _ppt_rec


def _build_duplicate_text_ppt(path: Path) -> Path:
    """SLWT에는 하나, 슬라이드 셰이프에는 두 개의 같은 텍스트가 있는 합성 .ppt."""
    text = _ppt_rec(0, 0, 0x0FA0, "Repeat".encode("utf-16le"))
    slide = _ppt_rec(
        0xF,
        0,
        0x03EE,
        _ppt_rec(2, 0, 0x03EF, struct.pack("<5I", 0, 0, 0, 0, 0)) + text + text,
    )
    slwt = _ppt_rec(
        0xF,
        0,
        0x0FF0,
        _ppt_rec(0, 0, 0x03F3, struct.pack("<5I", 2, 0, 0, 256, 0)) + text,
    )
    doc = _ppt_rec(
        0xF,
        0,
        0x03E8,
        _ppt_rec(1, 0, 0x03E9, struct.pack("<ii", 5760, 4320) + b"\x00" * 32) + slwt,
    )
    s_off = len(doc)
    pdir_off = s_off + len(slide)
    pdir = _ppt_rec(0, 0, 0x1772, struct.pack("<I2I", (2 << 20) | 1, 0, s_off))
    edit_off = pdir_off + len(pdir)
    edit = _ppt_rec(0, 0, 0x0FF5, struct.pack("<IIIIIII", 257, 0, 0, pdir_off, 1, 0, 0))
    cu_atom = struct.pack("<IIIIHH", 20, 0xE391C05F, edit_off, 4, 0x03F4, 0) + b"user"
    cu = _ppt_rec(0, 0, 0x0FF6, cu_atom)
    return _write_cfb_v3(
        path,
        {"PowerPoint Document": doc + slide + pdir + edit, "Current User": cu},
    )


def test_duplicate_text_in_distinct_shapes_is_preserved(tmp_path: Path) -> None:
    """같은 글자가 서로 다른 셰이프에 있으면 SLWT 중복 제거 후에도 모두 남아야 한다."""
    path = _build_duplicate_text_ppt(tmp_path / "duplicate.pptx")
    with CfbFile(path) as cfb:
        slides, _summary = extract_ppt_slides(cfb)

    texts = [
        paragraph.text
        for shape in slides[0].shapes
        for paragraph in shape.paragraphs
        if paragraph.text == "Repeat"
    ]
    assert texts == ["Repeat", "Repeat"]
