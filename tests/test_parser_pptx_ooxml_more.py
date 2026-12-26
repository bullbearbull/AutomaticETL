"""PPTX OOXML 리더(`autoetl.parser.pptx.ooxml`) 링크·플레이스홀더 상속 경계 테스트."""

from __future__ import annotations

import zipfile
from pathlib import Path

from autoetl.parser.pptx.ooxml import EMU_PER_PT, PptxPackage

_NS_P = "http://schemas.openxmlformats.org/presentationml/2006/main"
_NS_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
_NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_NS_REL = "http://schemas.openxmlformats.org/package/2006/relationships"

_REL_SLIDE = f"{_NS_R}/slide"
_REL_LAYOUT = f"{_NS_R}/slideLayout"
_REL_MASTER = f"{_NS_R}/slideMaster"
_REL_IMAGE = f"{_NS_R}/image"


def _emu(pt: float) -> int:
    return round(pt * EMU_PER_PT)


def _rels_xml(entries: list[tuple[str, str, str]]) -> str:
    items = "".join(
        f'<Relationship Id="{rid}" Type="{rtype}" Target="{target}"/>'
        for rid, rtype, target in entries
    )
    return f'<Relationships xmlns="{_NS_REL}">{items}</Relationships>'


def _xfrm(x: float, y: float, w: float, h: float) -> str:
    return (
        f'<a:xfrm><a:off x="{_emu(x)}" y="{_emu(y)}"/>'
        f'<a:ext cx="{_emu(w)}" cy="{_emu(h)}"/></a:xfrm>'
    )


def _write_deck(
    path: Path,
    *,
    master: str,
    layout: str,
    slide: str,
    slide_rels: list[tuple[str, str, str]],
    extra_parts: dict[str, str | bytes] | None = None,
) -> Path:
    """단일 슬라이드와 마스터·레이아웃을 담은 최소 .pptx를 만든다."""
    presentation = (
        f'<p:presentation xmlns:p="{_NS_P}" xmlns:r="{_NS_R}">'
        '<p:sldIdLst><p:sldId id="256" r:id="rIdSlide1"/></p:sldIdLst>'
        f'<p:sldSz cx="{_emu(960)}" cy="{_emu(540)}"/></p:presentation>'
    )
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("ppt/presentation.xml", presentation)
        zf.writestr(
            "ppt/_rels/presentation.xml.rels",
            _rels_xml([("rIdSlide1", _REL_SLIDE, "slides/slide1.xml")]),
        )
        zf.writestr("ppt/slides/slide1.xml", slide)
        zf.writestr(
            "ppt/slides/_rels/slide1.xml.rels",
            _rels_xml(
                [("rIdLayout1", _REL_LAYOUT, "../slideLayouts/slideLayout1.xml"), *slide_rels]
            ),
        )
        zf.writestr("ppt/slideLayouts/slideLayout1.xml", layout)
        zf.writestr(
            "ppt/slideLayouts/_rels/slideLayout1.xml.rels",
            _rels_xml([("rIdMaster1", _REL_MASTER, "../slideMasters/slideMaster1.xml")]),
        )
        zf.writestr("ppt/slideMasters/slideMaster1.xml", master)
        for name, payload in (extra_parts or {}).items():
            zf.writestr(name, payload)
    return path


def _placeholder_sp(ph_attrs: str, *, xfrm_pt: tuple[float, float, float, float] | None) -> str:
    sp_pr = f"<p:spPr>{_xfrm(*xfrm_pt)}</p:spPr>" if xfrm_pt is not None else "<p:spPr/>"
    return (
        f'<p:sp><p:nvSpPr><p:cNvPr id="2" name="Placeholder"/><p:cNvSpPr/>'
        f"<p:nvPr><p:ph {ph_attrs}/></p:nvPr></p:nvSpPr>"
        f"{sp_pr}<p:txBody><a:bodyPr/><a:lstStyle/><a:p/></p:txBody></p:sp>"
    )


def _master_with_body_style(*, body_sp: str) -> str:
    return (
        f'<p:sldMaster xmlns:p="{_NS_P}" xmlns:a="{_NS_A}">'
        f"<p:cSld><p:spTree>{body_sp}</p:spTree></p:cSld>"
        "<p:txStyles>"
        '<p:titleStyle><a:lvl1pPr><a:defRPr sz="3200"/></a:lvl1pPr></p:titleStyle>'
        '<p:bodyStyle><a:lvl1pPr><a:defRPr sz="1600"/></a:lvl1pPr></p:bodyStyle>'
        "</p:txStyles></p:sldMaster>"
    )


def _layout_with_sp(sp: str) -> str:
    return (
        f'<p:sldLayout xmlns:p="{_NS_P}" xmlns:a="{_NS_A}">'
        f"<p:cSld><p:spTree>{sp}</p:spTree></p:cSld></p:sldLayout>"
    )


def _slide_with_sp(sp: str) -> str:
    return (
        f'<p:sld xmlns:p="{_NS_P}" xmlns:a="{_NS_A}">'
        f"<p:cSld><p:spTree>{sp}</p:spTree></p:cSld></p:sld>"
    )


def test_percent_encoded_relationship_target_resolves_to_zip_member(tmp_path: Path) -> None:
    """공백·한글 파일 이름을 퍼센트 인코딩한 내부 관계 링크도 실제 파트로 해석한다."""
    media_name = "매출 차트.png"
    media_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
    encoded_target = "../media/%EB%A7%A4%EC%B6%9C%20%EC%B0%A8%ED%8A%B8.png"
    deck = _write_deck(
        tmp_path / "encoded_link.pptx",
        master=_master_with_body_style(body_sp=""),
        layout=_layout_with_sp(""),
        slide=_slide_with_sp(""),
        slide_rels=[("rIdImg1", _REL_IMAGE, encoded_target)],
        extra_parts={f"ppt/media/{media_name}": media_bytes},
    )

    with PptxPackage(deck) as pkg:
        rels = pkg.read_rels("ppt/slides/slide1.xml")
        assert rels["rIdImg1"].target == f"ppt/media/{media_name}"
        assert pkg.read_bytes(rels["rIdImg1"].target) == media_bytes


def test_untyped_content_placeholder_inherits_master_body_font_size(tmp_path: Path) -> None:
    """type 속성을 생략한 콘텐츠 placeholder는 기본 obj로 보고 마스터 body 글자 크기를 쓴다."""
    master = _master_with_body_style(
        body_sp=_placeholder_sp('type="body" idx="1"', xfrm_pt=(60, 120, 860, 420))
    )
    layout = _layout_with_sp(_placeholder_sp('idx="1"', xfrm_pt=(40, 100, 920, 450)))
    slide = _slide_with_sp(_placeholder_sp('idx="1"', xfrm_pt=None))
    deck = _write_deck(
        tmp_path / "content_placeholder_font.pptx",
        master=master,
        layout=layout,
        slide=slide,
        slide_rels=[],
    )

    with PptxPackage(deck) as pkg:
        lookup = pkg.resolve_placeholder_lookup("ppt/slides/slide1.xml")
        rect, font = lookup.resolve(None, "1")
    assert rect == (40.0, 100.0, 960.0, 550.0)
    assert font == 16.0


def test_typed_placeholder_uses_layout_position_over_master(tmp_path: Path) -> None:
    """슬라이드 placeholder에 type이 있어도 레이아웃의 같은 idx 위치가 마스터보다 우선한다."""
    master = _master_with_body_style(
        body_sp=_placeholder_sp('type="body" idx="1"', xfrm_pt=(60, 120, 860, 420))
    )
    layout = _layout_with_sp(_placeholder_sp('idx="1"', xfrm_pt=(40, 100, 920, 450)))
    slide = _slide_with_sp(_placeholder_sp('type="body" idx="1"', xfrm_pt=None))
    deck = _write_deck(
        tmp_path / "typed_placeholder_rect.pptx",
        master=master,
        layout=layout,
        slide=slide,
        slide_rels=[],
    )

    with PptxPackage(deck) as pkg:
        lookup = pkg.resolve_placeholder_lookup("ppt/slides/slide1.xml")
        rect, font = lookup.resolve("body", "1")
    assert rect == (40.0, 100.0, 960.0, 550.0)
    assert font == 16.0
