"""PPTX 그룹 변환·차트 빈 값·주석 답글 추출을 검증한다."""

from __future__ import annotations

import zipfile
from pathlib import Path

from autoetl.parser.pptx.elements import RawSlideData, extract_slide_data
from autoetl.parser.pptx.ooxml import EMU_PER_PT, PptxPackage

_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
_P = "http://schemas.openxmlformats.org/presentationml/2006/main"
_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_C = "http://schemas.openxmlformats.org/drawingml/2006/chart"
_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
_P15 = "http://schemas.microsoft.com/office/powerpoint/2012/main"


def _emu(pt: float) -> int:
    return round(pt * EMU_PER_PT)


def _shape(shape_id: int, text: str) -> str:
    """그룹 자식 좌표계 왼쪽 위에 놓인 작은 도형을 만든다."""
    return (
        f'<p:sp><p:nvSpPr><p:cNvPr id="{shape_id}" name="Shape {shape_id}"/>'
        '<p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>'
        f'<p:spPr><a:xfrm><a:off x="0" y="0"/>'
        f'<a:ext cx="{_emu(50)}" cy="{_emu(50)}"/></a:xfrm></p:spPr>'
        f"<p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:t>{text}</a:t></a:r></a:p>"
        "</p:txBody></p:sp>"
    )


def _group(group_id: int, children: str, *, attrs: str = "") -> str:
    """슬라이드 (100,100)에 200x100 크기로 놓인 그룹을 만든다."""
    return (
        f'<p:grpSp><p:nvGrpSpPr><p:cNvPr id="{group_id}" name="Group {group_id}"/>'
        "<p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>"
        f"<p:grpSpPr><a:xfrm{attrs}>"
        f'<a:off x="{_emu(100)}" y="{_emu(100)}"/>'
        f'<a:ext cx="{_emu(200)}" cy="{_emu(100)}"/>'
        '<a:chOff x="0" y="0"/>'
        f'<a:chExt cx="{_emu(200)}" cy="{_emu(100)}"/>'
        f"</a:xfrm></p:grpSpPr>{children}</p:grpSp>"
    )


def _write_deck(
    path: Path,
    slide_inner: str,
    *,
    extra_parts: dict[str, str] | None = None,
    slide_rels: str = "",
) -> Path:
    """슬라이드 한 장짜리 PPTX를 테스트 안에서 만든다."""
    slide = (
        f'<p:sld xmlns:a="{_A}" xmlns:p="{_P}" xmlns:r="{_R}" xmlns:c="{_C}">'
        f"<p:cSld><p:spTree>{slide_inner}</p:spTree></p:cSld></p:sld>"
    )
    presentation = (
        f'<p:presentation xmlns:p="{_P}" xmlns:r="{_R}">'
        '<p:sldIdLst><p:sldId id="256" r:id="rId1"/></p:sldIdLst>'
        f'<p:sldSz cx="{_emu(960)}" cy="{_emu(540)}"/></p:presentation>'
    )
    rels = (
        f'<Relationships xmlns="{_REL}">'
        f'<Relationship Id="rId1" Type="{_R}/officeDocument" Target="ppt/presentation.xml"/>'
        "</Relationships>"
    )
    pres_rels = (
        f'<Relationships xmlns="{_REL}">'
        f'<Relationship Id="rId1" Type="{_R}/slide" Target="slides/slide1.xml"/>'
        "</Relationships>"
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("_rels/.rels", rels)
        zf.writestr("ppt/presentation.xml", presentation)
        zf.writestr("ppt/_rels/presentation.xml.rels", pres_rels)
        zf.writestr("ppt/slides/slide1.xml", slide)
        if slide_rels:
            zf.writestr(
                "ppt/slides/_rels/slide1.xml.rels",
                f'<Relationships xmlns="{_REL}">{slide_rels}</Relationships>',
            )
        for part, content in (extra_parts or {}).items():
            zf.writestr(part, content)
    return path


def _extract(path: Path) -> RawSlideData:
    with PptxPackage(path) as pkg:
        return extract_slide_data(
            pkg,
            slide_number=1,
            slide_id="256",
            part_path="ppt/slides/slide1.xml",
            width_pt=960.0,
            height_pt=540.0,
        )


def test_flipped_group_mirrors_child_shape(tmp_path: Path) -> None:
    """가로로 뒤집힌 그룹의 자식은 그룹 오른쪽에 놓여야 한다."""
    deck = _write_deck(
        tmp_path / "flipped.pptx",
        _group(2, _shape(3, "뒤집힌 도형"), attrs=' flipH="1"'),
    )

    slide = _extract(deck)

    assert [shape.rect_pt for shape in slide.shapes] == [(250.0, 100.0, 300.0, 150.0)]


def test_rotated_group_rotates_child_shape(tmp_path: Path) -> None:
    """90도 회전한 그룹의 자식은 그룹 중심을 기준으로 돌아야 한다."""
    deck = _write_deck(
        tmp_path / "rotated.pptx",
        _group(2, _shape(3, "회전한 도형"), attrs=' rot="5400000"'),
    )

    slide = _extract(deck)

    assert [shape.rect_pt for shape in slide.shapes] == [(200.0, 50.0, 250.0, 100.0)]


def test_chart_keeps_series_and_points_with_missing_values(tmp_path: Path) -> None:
    """값이 비어 있는 시리즈와 뒤쪽 빈 항목도 차트 표에서 사라지면 안 된다."""
    chart = (
        f'<c:chartSpace xmlns:c="{_C}" xmlns:a="{_A}"><c:chart><c:plotArea>'
        "<c:barChart>"
        "<c:ser><c:tx><c:v>실적</c:v></c:tx>"
        '<c:cat><c:strRef><c:strCache><c:ptCount val="3"/>'
        '<c:pt idx="0"><c:v>1분기</c:v></c:pt>'
        "</c:strCache></c:strRef></c:cat>"
        '<c:val><c:numRef><c:numCache><c:ptCount val="3"/>'
        '<c:pt idx="0"><c:v>10</c:v></c:pt>'
        '<c:pt idx="2"><c:v>30</c:v></c:pt>'
        "</c:numCache></c:numRef></c:val></c:ser>"
        "<c:ser><c:tx><c:v>예측</c:v></c:tx>"
        '<c:val><c:numRef><c:numCache><c:ptCount val="3"/>'
        "</c:numCache></c:numRef></c:val></c:ser>"
        "</c:barChart></c:plotArea></c:chart></c:chartSpace>"
    )
    frame = (
        '<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="2" name="Chart"/>'
        "<p:cNvGraphicFramePr/><p:nvPr/></p:nvGraphicFramePr>"
        f'<p:xfrm><a:off x="{_emu(40)}" y="{_emu(40)}"/>'
        f'<a:ext cx="{_emu(400)}" cy="{_emu(200)}"/></p:xfrm>'
        '<a:graphic><a:graphicData><c:chart r:id="rIdChart"/></a:graphicData></a:graphic>'
        "</p:graphicFrame>"
    )
    deck = _write_deck(
        tmp_path / "chart.pptx",
        frame,
        extra_parts={"ppt/charts/chart1.xml": chart},
        slide_rels=(
            f'<Relationship Id="rIdChart" Type="{_R}/chart" Target="../charts/chart1.xml"/>'
        ),
    )

    slide = _extract(deck)

    assert len(slide.charts) == 1
    assert slide.charts[0].headers == ("항목", "실적", "예측")
    assert slide.charts[0].rows == (
        ("1분기", "10", ""),
        ("", "", ""),
        ("", "30", ""),
    )


def test_comment_reply_to_reply_is_kept(tmp_path: Path) -> None:
    """답글에 달린 답글도 주석 목록에서 사라지면 안 된다."""
    comments = (
        f'<p:cmLst xmlns:p="{_P}" xmlns:p15="{_P15}">'
        '<p:cm authorId="0" idx="1"><p:text>첫 의견</p:text></p:cm>'
        '<p:cm authorId="0" idx="2"><p:text>답글</p:text>'
        "<p:extLst><p:ext><p15:threadingInfo>"
        '<p15:parentCm authorId="0" idx="1"/>'
        "</p15:threadingInfo></p:ext></p:extLst></p:cm>"
        '<p:cm authorId="0" idx="3"><p:text>답글의 답글</p:text>'
        "<p:extLst><p:ext><p15:threadingInfo>"
        '<p15:parentCm authorId="0" idx="2"/>'
        "</p15:threadingInfo></p:ext></p:extLst></p:cm>"
        "</p:cmLst>"
    )
    deck = _write_deck(
        tmp_path / "comments.pptx",
        _shape(2, "본문"),
        extra_parts={"ppt/comments/comment1.xml": comments},
        slide_rels=(
            f'<Relationship Id="rIdCm" Type="{_R}/comments" Target="../comments/comment1.xml"/>'
        ),
    )

    slide = _extract(deck)

    assert [comment.text for comment in slide.comments] == [
        "첫 의견",
        "답글",
        "답글의 답글",
    ]
    assert [comment.is_reply for comment in slide.comments] == [False, True, True]
