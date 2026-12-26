"""엑셀 스레드 주석(threaded comment) 추출 테스트."""

from __future__ import annotations

import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pytest

from autoetl.parser import ParseOptions, parse_document

_NS_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_NS_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
_NS_TC = "http://schemas.microsoft.com/office/spreadsheetml/2018/threadedcomments"
_TC_REL = "http://schemas.microsoft.com/office/2017/10/relationships/threadedComment"
_PERSON_REL = "http://schemas.microsoft.com/office/2017/10/relationships/person"


def _build_xlsx(
    path: Path,
    *,
    comments_xml: str | None = None,
    threaded_xml: str | None = None,
    persons_xml: str | None = None,
    include_threaded_rel: bool = True,
) -> Path:
    """주석·스레드 주석·사람 정보를 골라 담은 작은 `.xlsx` 파일을 만든다."""
    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<workbook xmlns="{_NS_MAIN}" xmlns:r="{_NS_R}">'
        "<sheets>"
        '<sheet name="검토" sheetId="1" r:id="rId1"/>'
        "</sheets></workbook>"
    )
    wb_rel_items = [
        f'<Relationship Id="rId1" Type="{_NS_R}/worksheet" Target="worksheets/sheet1.xml"/>'
    ]
    if persons_xml is not None:
        wb_rel_items.append(
            f'<Relationship Id="rId2" Type="{_PERSON_REL}" Target="persons/person.xml"/>'
        )
    wb_rels = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<Relationships xmlns="{_NS_REL}">' + "".join(wb_rel_items) + "</Relationships>"
    )

    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<worksheet xmlns="{_NS_MAIN}" xmlns:r="{_NS_R}">'
        "<sheetData>"
        '<row r="1">'
        '<c r="A1" t="inlineStr"><is><t>항목</t></is></c>'
        '<c r="B1" t="inlineStr"><is><t>확인</t></is></c>'
        "</row>"
        '<row r="2">'
        '<c r="A2" t="inlineStr"><is><t>계약서</t></is></c>'
        '<c r="B2" t="inlineStr"><is><t>대기</t></is></c>'
        '<c r="C2" t="inlineStr"><is><t>비고</t></is></c>'
        "</row>"
        "</sheetData></worksheet>"
    )

    sheet_rel_items: list[str] = []
    if comments_xml is not None:
        sheet_rel_items.append(
            f'<Relationship Id="rId1" Type="{_NS_R}/comments" Target="../comments1.xml"/>'
        )
    if include_threaded_rel:
        sheet_rel_items.append(
            '<Relationship Id="rId2" Type="'
            f'{_TC_REL}" Target="../threadedComments/threadedComment1.xml"/>'
        )
    sheet_rels = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<Relationships xmlns="{_NS_REL}">' + "".join(sheet_rel_items) + "</Relationships>"
    )

    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("xl/workbook.xml", workbook_xml)
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)
        zf.writestr("xl/worksheets/_rels/sheet1.xml.rels", sheet_rels)
        if comments_xml is not None:
            zf.writestr("xl/comments1.xml", comments_xml)
        if threaded_xml is not None:
            zf.writestr("xl/threadedComments/threadedComment1.xml", threaded_xml)
        if persons_xml is not None:
            zf.writestr("xl/persons/person.xml", persons_xml)
    return path


def _comment_lines(path: Path) -> list[str]:
    """`include_comments`로 파싱한 문서의 주석 블록 줄 목록을 돌려준다."""
    doc = parse_document(path, options=ParseOptions(include_comments=True))
    blocks = [b for b in doc.pages[0].blocks if "[문서 주석]" in b.text]
    assert len(blocks) == 1
    return blocks[0].text.splitlines()[1:]


def _persons_xml() -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<personList xmlns="{_NS_TC}">'
        '<person displayName="김검토" id="{P-1}" userId="kim" providerId="None"/>'
        '<person displayName="이승인" id="{P-2}" userId="lee" providerId="None"/>'
        "</personList>"
    )


def _threaded_comments_xml() -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<ThreadedComments xmlns="{_NS_TC}">'
        '<threadedComment ref="B2" dT="2025-02-03T09:15:00.000" '
        'personId="{P-1}" id="{C-1}" text="확인 부탁드립니다"/>'
        '<threadedComment ref="B2" dT="2025-02-03T10:40:00.000" '
        'personId="{P-2}" id="{C-2}" parentId="{C-1}" text="확인했습니다"/>'
        "</ThreadedComments>"
    )


def _old_comments_with_notice() -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<comments xmlns="{_NS_MAIN}">'
        "<authors><author>tc={P-1}</author><author>박기존</author></authors>"
        "<commentList>"
        '<comment ref="B2" authorId="0"><text><t>'
        "[Threaded comment]\n\n"
        "Your version of Excel allows you to read this threaded comment; "
        "however, any changes you make to it will be lost if you open it "
        "in an older version of Excel.\n\nComment:\n확인 부탁드립니다"
        "</t></text></comment>"
        '<comment ref="C2" authorId="1"><text><t>기존 메모</t></text></comment>'
        "</commentList></comments>"
    )


def test_thread_replaces_old_copy_and_keeps_other_comments(tmp_path: Path) -> None:
    """스레드가 있는 셀은 스레드로 바꾸고 옛 사본만 빼며 다른 주석은 남긴다."""
    xlsx = _build_xlsx(
        tmp_path / "thread.xlsx",
        comments_xml=_old_comments_with_notice(),
        threaded_xml=_threaded_comments_xml(),
        persons_xml=_persons_xml(),
    )
    assert _comment_lines(xlsx) == [
        "김검토 (2025-02-03): [B2] 확인 부탁드립니다",
        "이승인 (2025-02-03): [B2] (답글) 확인했습니다",
        "박기존: [C2] 기존 메모",
    ]


def test_thread_order_groups_replies_and_uses_fallback_author(tmp_path: Path) -> None:
    """답글은 부모 바로 뒤에 오고, 모르는 사람은 'Excel 주석'으로 표시한다."""
    threaded_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<ThreadedComments xmlns="{_NS_TC}">'
        '<threadedComment ref="B2" dT="2025-03-01T08:00:00.000" '
        'personId="{P-1}" id="{C-1}" text="첫 번째"/>'
        '<threadedComment ref="C2" dT="2025-03-01T09:00:00.000" '
        'personId="{MISSING}" id="{C-2}"><text>두 번째</text></threadedComment>'
        '<threadedComment ref="B2" dT="2025-03-01T10:00:00.000" '
        'personId="{P-2}" id="{C-3}" parentId="{C-1}" text="첫 답글"/>'
        "</ThreadedComments>"
    )
    xlsx = _build_xlsx(
        tmp_path / "order.xlsx",
        threaded_xml=threaded_xml,
        persons_xml=_persons_xml(),
    )
    assert _comment_lines(xlsx) == [
        "김검토 (2025-03-01): [B2] 첫 번째",
        "이승인 (2025-03-01): [B2] (답글) 첫 답글",
        "Excel 주석 (2025-03-01): [C2] 두 번째",
    ]


@pytest.mark.parametrize("mode", ["missing", "broken"])
def test_missing_or_broken_thread_file_falls_back_to_old_copy(tmp_path: Path, mode: str) -> None:
    """스레드 파일이 없거나 망가졌으면 안내문을 걷어낸 옛 사본을 쓴다."""
    xlsx = _build_xlsx(
        tmp_path / "fallback.xlsx",
        comments_xml=_old_comments_with_notice(),
        threaded_xml=(None if mode == "missing" else "<ThreadedComments><broken"),
        persons_xml=_persons_xml(),
    )
    lines = _comment_lines(xlsx)
    assert lines == [
        "tc={P-1}: [B2] 확인 부탁드립니다",
        "박기존: [C2] 기존 메모",
    ]


def test_old_comment_with_comment_word_is_unchanged(tmp_path: Path) -> None:
    """안내문으로 시작하지 않는 옛 주석의 'Comment:' 글자는 그대로 둔다."""
    comments_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<comments xmlns="{_NS_MAIN}">'
        "<authors><author>박기존</author></authors>"
        "<commentList>"
        '<comment ref="C2" authorId="0">'
        "<text><t>Comment: 금액을 다시 확인</t></text></comment>"
        "</commentList></comments>"
    )
    xlsx = _build_xlsx(
        tmp_path / "plain_comment.xlsx",
        comments_xml=comments_xml,
        include_threaded_rel=False,
    )
    assert _comment_lines(xlsx) == ["박기존: [C2] Comment: 금액을 다시 확인"]


def test_comments_hidden_when_include_comments_is_off(tmp_path: Path) -> None:
    """`include_comments`가 꺼져 있으면 스레드 주석도 문서 블록에 나오지 않는다."""
    xlsx = _build_xlsx(
        tmp_path / "off.xlsx",
        comments_xml=_old_comments_with_notice(),
        threaded_xml=_threaded_comments_xml(),
        persons_xml=_persons_xml(),
    )
    doc = parse_document(xlsx, options=ParseOptions(include_comments=False))
    all_text = "\n".join(b.text for b in doc.pages[0].blocks)
    assert "확인 부탁드립니다" not in all_text
    assert "확인했습니다" not in all_text
    assert "[문서 주석]" not in all_text


def _corrupt_member(path: Path, member: str) -> None:
    """ZIP 멤버의 압축 데이터 첫 바이트를 깨뜨린다."""
    with zipfile.ZipFile(path) as zf:
        offset = zf.getinfo(member).header_offset
    raw = bytearray(path.read_bytes())
    name_len = int.from_bytes(raw[offset + 26 : offset + 28], "little")
    extra_len = int.from_bytes(raw[offset + 28 : offset + 30], "little")
    raw[offset + 30 + name_len + extra_len] ^= 0xFF
    path.write_bytes(raw)


def _thread_xlsx(path: Path) -> Path:
    return _build_xlsx(
        path,
        comments_xml=_old_comments_with_notice(),
        threaded_xml=_threaded_comments_xml(),
        persons_xml=_persons_xml(),
    )


def test_unreadable_thread_part_falls_back_to_old_copy(tmp_path: Path) -> None:
    """압축이 깨진 스레드 파트 때문에 파일 전체를 못 읽으면 안 된다."""
    xlsx = _thread_xlsx(tmp_path / "bad-thread.xlsx")
    _corrupt_member(xlsx, "xl/threadedComments/threadedComment1.xml")

    assert _comment_lines(xlsx) == [
        "tc={P-1}: [B2] 확인 부탁드립니다",
        "박기존: [C2] 기존 메모",
    ]
    doc = parse_document(xlsx, options=ParseOptions(include_comments=False))
    assert doc.pages[0].tables[0].cells


def test_unreadable_person_part_uses_the_fallback_author(tmp_path: Path) -> None:
    xlsx = _thread_xlsx(tmp_path / "bad-person.xlsx")
    _corrupt_member(xlsx, "xl/persons/person.xml")

    assert _comment_lines(xlsx) == [
        "Excel 주석 (2025-02-03): [B2] 확인 부탁드립니다",
        "Excel 주석 (2025-02-03): [B2] (답글) 확인했습니다",
        "박기존: [C2] 기존 메모",
    ]


def _add_second_thread_part(path: Path, xml: str) -> None:
    with zipfile.ZipFile(path) as zf:
        parts = {name: zf.read(name) for name in zf.namelist()}
    rels_name = "xl/worksheets/_rels/sheet1.xml.rels"
    root = ET.fromstring(parts[rels_name])
    ET.SubElement(
        root,
        f"{{{_NS_REL}}}Relationship",
        {"Id": "rId3", "Type": _TC_REL, "Target": "../threadedComments/threadedComment2.xml"},
    )
    parts[rels_name] = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    parts["xl/threadedComments/threadedComment2.xml"] = xml.encode("utf-8")
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in parts.items():
            zf.writestr(name, data)


def test_reply_in_another_part_follows_its_parent(tmp_path: Path) -> None:
    second = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<ThreadedComments xmlns="{_NS_TC}">'
        '<threadedComment ref="C2" dT="2025-02-04T10:00:00.000" '
        'personId="{P-2}" id="{D-1}" text="다른 글"/>'
        '<threadedComment ref="B2" dT="2025-02-04T10:40:00.000" '
        'personId="{P-2}" id="{D-2}" parentId="{C-1}" text="늦은 답글"/>'
        "</ThreadedComments>"
    )
    xlsx = _build_xlsx(
        tmp_path / "two-parts.xlsx",
        threaded_xml=_threaded_comments_xml(),
        persons_xml=_persons_xml(),
    )
    _add_second_thread_part(xlsx, second)

    assert _comment_lines(xlsx) == [
        "김검토 (2025-02-03): [B2] 확인 부탁드립니다",
        "이승인 (2025-02-03): [B2] (답글) 확인했습니다",
        "이승인 (2025-02-04): [B2] (답글) 늦은 답글",
        "이승인 (2025-02-04): [C2] 다른 글",
    ]
