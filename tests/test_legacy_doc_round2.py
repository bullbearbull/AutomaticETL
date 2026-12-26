"""구형 MS-DOC 파서 2차 회귀 시험: 비BMP 문자·머리글/바닥글·여러 문단 주석."""

from __future__ import annotations

import struct
from pathlib import Path

from autoetl.parser.legacy.cfb import CfbFile
from autoetl.parser.legacy.doc import extract_doc_pages
from tests._parser_test_helpers import _write_cfb_v3


def _units(text: str) -> int:
    """문자열 길이를 UTF-16 코드 단위(ccp)로 센다."""
    return len(text.encode("utf-16le")) // 2


def _build_doc_streams(
    body: str = "",
    *,
    ftn: str = "",
    hdd: str = "",
    atn: str = "",
    plcf_hdd: tuple[int, ...] = (),
    plcf_and_txt: tuple[int, ...] = (),
) -> dict[str, bytes]:
    """ccp를 UTF-16 단위로 기록하고 선택적 PlcfHdd·PlcfandTxt를 붙인 MS-DOC 스트림을 만든다."""
    full = body + ftn + hdd + atn
    text_offset = 1024
    word_doc = bytearray(text_offset)
    struct.pack_into("<H", word_doc, 0, 0xA5EC)
    struct.pack_into("<H", word_doc, 10, 0x0200)
    struct.pack_into("<H", word_doc, 32, 14)
    cslw_off = 34 + 14 * 2
    struct.pack_into("<H", word_doc, cslw_off, 22)
    lw_base = cslw_off + 2
    ccps = (_units(body), _units(ftn), _units(hdd), _units(atn))
    for idx, val in zip((3, 4, 5, 7), ccps, strict=True):
        struct.pack_into("<i", word_doc, lw_base + idx * 4, val)
    fclcb_cnt_off = lw_base + 22 * 4
    struct.pack_into("<H", word_doc, fclcb_cnt_off, 93)
    fclcb_base = fclcb_cnt_off + 2

    word_doc.extend(full.encode("utf-16le"))
    cp_arr = struct.pack("<2I", 0, _units(full))
    pcd = struct.pack("<HIH", 0, text_offset, 0)
    plc_pcd = cp_arr + pcd
    clx = b"\x02" + struct.pack("<I", len(plc_pcd)) + plc_pcd
    table = bytearray(clx)
    for pair_idx, cps in ((11, plcf_hdd), (5, plcf_and_txt)):
        if not cps:
            continue
        blob = struct.pack(f"<{len(cps)}I", *cps)
        struct.pack_into("<II", word_doc, fclcb_base + pair_idx * 8, len(table), len(blob))
        table.extend(blob)
    struct.pack_into("<II", word_doc, fclcb_base + 33 * 8, 0, len(clx))
    return {"WordDocument": bytes(word_doc), "1Table": bytes(table)}


def test_non_bmp_body_keeps_footnote_and_header_whole(tmp_path: Path) -> None:
    """본문의 비BMP 문자(😀)가 각주·머리글 경계를 밀어 글자를 자르면 안 된다."""
    streams = _build_doc_streams(
        "본문 😀 끝\r",
        ftn="각주 하나\r",
        hdd="머리글 예시\r",
    )
    path = _write_cfb_v3(tmp_path / "nonbmp_subdocs.doc", streams)

    with CfbFile(path) as cfb:
        pages, _summary = extract_doc_pages(cfb)

    assert [it.text for it in pages[0].items] == ["본문 😀 끝"]  # type: ignore[union-attr]
    assert pages[0].footnotes == [("1", "각주 하나")]
    assert pages[0].headers == ["머리글 예시"]


def test_header_and_footer_stories_are_separated(tmp_path: Path) -> None:
    """PlcfHdd의 스토리 구분을 따라 머리글과 바닥글을 따로 담아야 한다."""
    hdd = "머리글 예시\r\r" + "바닥글 예시\r\r" + "\r\r\r\r\r"
    # 앞 6개 구분선 스토리 뒤: 홀수 머리글 [0,8), 홀수 바닥글 [8,16)
    plcf_hdd = (0, 0, 0, 0, 0, 0, 0, 0, 8, 8, 16, 18, 20, 22)
    streams = _build_doc_streams("본문\r", hdd=hdd, plcf_hdd=plcf_hdd)
    path = _write_cfb_v3(tmp_path / "header_footer.doc", streams)

    with CfbFile(path) as cfb:
        pages, _summary = extract_doc_pages(cfb)

    assert pages[0].headers == ["머리글 예시"]
    assert pages[0].footers == ["바닥글 예시"]


def test_multi_paragraph_comment_stays_one_comment(tmp_path: Path) -> None:
    """PlcfandTxt 구간 하나에 든 여러 문단은 주석 하나로 묶여야 한다."""
    atn = "\x05첫째 주석\r둘째 주석\r\r\x05셋째 주석\r\r"
    plcf_and_txt = (0, 14, _units(atn) - 1, _units(atn))
    streams = _build_doc_streams("본문\r", atn=atn, plcf_and_txt=plcf_and_txt)
    path = _write_cfb_v3(tmp_path / "comment_paras.doc", streams)

    with CfbFile(path) as cfb:
        pages, _summary = extract_doc_pages(cfb)

    assert [(c.comment_id, c.text) for c in pages[-1].comments] == [
        ("1", "첫째 주석\n둘째 주석"),
        ("2", "셋째 주석"),
    ]
