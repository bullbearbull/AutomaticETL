"""PPTX 어댑터 5차 회귀 테스트 — 숨김 슬라이드 렌더 페이지·스캔 세분화 보존·합성 스캔."""

from __future__ import annotations

import zipfile
from pathlib import Path

from autoetl.parser import (
    BBox,
    CropStatus,
    DetectedLayoutBox,
    ElementKind,
    LayoutDetectionInput,
    ParseOptions,
    ParseStrategy,
    parse_document,
)
from autoetl.parser.image_io import EncodedImage, encode_png
from autoetl.parser.pptx.ooxml import EMU_PER_PT

_REL_SLIDE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide"
_REL_IMAGE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image"
_REL_CHART = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/chart"


def _emu(pt: float) -> int:
    return round(pt * EMU_PER_PT)


def _solid_png(width: int, height: int, rgb: tuple[int, int, int]) -> bytes:
    return encode_png(bytes(rgb) * (width * height), width, height, channels=3)


def _rels_xml(entries: list[tuple[str, str, str]]) -> str:
    items = "\n".join(
        f'  <Relationship Id="{rid}" Type="{rtype}" Target="{target}"/>'
        for rid, rtype, target in entries
    )
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'
        f"{items}\n"
        "</Relationships>"
    )


def _wrap_slide(inner: str, *, show: str | None = None) -> str:
    show_attr = f' show="{show}"' if show is not None else ""
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
        'xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart"'
        f"{show_attr}>\n"
        "  <p:cSld><p:spTree>\n"
        '    <p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>\n'
        "    <p:grpSpPr/>\n"
        f"{inner}\n"
        "  </p:spTree></p:cSld>\n"
        "</p:sld>"
    )


def _xfrm(x: float, y: float, w: float, h: float) -> str:
    return (
        f'<a:xfrm><a:off x="{_emu(x)}" y="{_emu(y)}"/>'
        f'<a:ext cx="{_emu(w)}" cy="{_emu(h)}"/></a:xfrm>'
    )


def _pic_xml(
    sid: int,
    name: str,
    rid: str,
    x: float,
    y: float,
    w: float,
    h: float,
) -> str:
    return (
        f'<p:pic><p:nvPicPr><p:cNvPr id="{sid}" name="{name}"/>'
        "<p:cNvPicPr/><p:nvPr/></p:nvPicPr>"
        f'<p:blipFill><a:blip r:embed="{rid}"/></p:blipFill>'
        f"<p:spPr>{_xfrm(x, y, w, h)}</p:spPr></p:pic>"
    )


def _write_deck(
    path: Path,
    *,
    slides: list[str],
    slide_rels: list[list[tuple[str, str, str]]],
    media: dict[str, bytes],
    charts: dict[str, bytes] | None = None,
) -> Path:
    slide_entries = "\n".join(
        f'<p:sldId id="{256 + idx}" r:id="rIdS{idx}"/>' for idx in range(1, len(slides) + 1)
    )
    pres_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<p:presentation xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">\n'
        f'  <p:sldSz cx="{_emu(960)}" cy="{_emu(540)}"/>\n'
        f"  <p:sldIdLst>\n{slide_entries}\n  </p:sldIdLst>\n"
        "</p:presentation>"
    )
    pres_rels = [
        (f"rIdS{idx}", _REL_SLIDE, f"slides/slide{idx}.xml") for idx in range(1, len(slides) + 1)
    ]
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("ppt/presentation.xml", pres_xml)
        zf.writestr("ppt/_rels/presentation.xml.rels", _rels_xml(pres_rels))
        for name, data in media.items():
            zf.writestr(name, data)
        for name, data in (charts or {}).items():
            zf.writestr(name, data)
        for idx, (xml, rels) in enumerate(zip(slides, slide_rels, strict=True), 1):
            zf.writestr(f"ppt/slides/slide{idx}.xml", xml)
            if rels:
                zf.writestr(f"ppt/slides/_rels/slide{idx}.xml.rels", _rels_xml(rels))
    return path


class _RecordingRenderer:
    """요청한 페이지 번호와 크롭 영역을 기록하는 테스트용 렌더러."""

    def __init__(self, png_bytes: bytes, width: int, height: int) -> None:
        self._png = png_bytes
        self._width = width
        self._height = height
        self.calls: list[tuple[int, BBox | None]] = []

    @property
    def name(self) -> str:
        return "recording-renderer"

    @property
    def available(self) -> bool:
        return True

    def render_region(
        self,
        source_path: Path,
        page_number: int,
        bbox: BBox | None,
        *,
        dpi: int = 150,
    ) -> EncodedImage | None:
        _ = source_path, dpi
        self.calls.append((page_number, bbox))
        return EncodedImage(
            data=self._png, extension=".png", width=self._width, height=self._height
        )


class _StubDetector:
    """고정 레이아웃 박스를 돌려주는 테스트용 탐지기."""

    def __init__(self, boxes: list[DetectedLayoutBox]) -> None:
        self._boxes = boxes
        self.calls: list[LayoutDetectionInput] = []

    @property
    def name(self) -> str:
        return "stub-layout"

    @property
    def available(self) -> bool:
        return True

    def detect(self, inp: LayoutDetectionInput) -> list[DetectedLayoutBox]:
        self.calls.append(inp)
        return list(self._boxes)


def _box(
    kind: ElementKind,
    strategy: ParseStrategy,
    bbox_px: tuple[float, float, float, float],
) -> DetectedLayoutBox:
    return DetectedLayoutBox(
        raw_label="stub",
        element_kind=kind,
        recommended_strategy=strategy,
        bbox_px=bbox_px,
        score=0.9,
    )


def test_layout_detection_keeps_existing_data_less_chart_visual(tmp_path: Path) -> None:
    """스캔 슬라이드 레이아웃 세분화는 기존 캐시 없는 차트 영역을 지우지 않는다."""
    chart_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<c:chartSpace xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
        "<c:chart><c:plotArea><c:barChart/></c:plotArea></c:chart></c:chartSpace>"
    )
    chart_frame = (
        '<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="20" name="빈차트"/>'
        "<p:cNvGraphicFramePr/><p:nvPr/></p:nvGraphicFramePr>"
        f'<p:xfrm><a:off x="{_emu(60)}" y="{_emu(60)}"/>'
        f'<a:ext cx="{_emu(300)}" cy="{_emu(180)}"/></p:xfrm>'
        '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/chart">'
        '<c:chart r:id="rIdChart"/></a:graphicData></a:graphic></p:graphicFrame>'
    )
    deck = _write_deck(
        tmp_path / "chart_scan.pptx",
        slides=[_wrap_slide(chart_frame + _pic_xml(21, "전체스캔", "rIdScan", 0, 0, 960, 540))],
        slide_rels=[
            [
                ("rIdChart", _REL_CHART, "../charts/chart1.xml"),
                ("rIdScan", _REL_IMAGE, "../media/scan.png"),
            ]
        ],
        media={"ppt/media/scan.png": _solid_png(640, 360, (240, 240, 235))},
        charts={"ppt/charts/chart1.xml": chart_xml.encode("utf-8")},
    )
    detector = _StubDetector(
        [_box(ElementKind.TABLE, ParseStrategy.RULED_TABLE, (40, 40, 400, 240))]
    )
    doc = parse_document(
        deck,
        options=ParseOptions(extract_crops=False),
        layout_detector=detector,
    )
    page = doc.pages[0]
    by_id = {v.region_id: v.element_kind for v in page.visual_regions}
    assert by_id == {
        "p001_v01": ElementKind.VECTOR_DIAGRAM,
        "p001_v02": ElementKind.TABLE,
    }
    assert any(
        blk.visual_region_id == "p001_v01" and blk.kind == ElementKind.VECTOR_DIAGRAM
        for blk in page.blocks
    )
    assert page.route.metrics.visual_region_count == 2


def test_composite_full_slide_scan_is_not_treated_as_largest_embedded_image(
    tmp_path: Path,
) -> None:
    """두 그림으로 나뉜 전체 스캔은 한 그림만 잘라 쓰지 않고 전체 렌더링을 사용한다."""
    renderer = _RecordingRenderer(_solid_png(640, 360, (30, 90, 60)), 640, 360)
    detector = _StubDetector([_box(ElementKind.TABLE, ParseStrategy.RULED_TABLE, (0, 0, 320, 360))])
    deck = _write_deck(
        tmp_path / "split_scan.pptx",
        slides=[
            _wrap_slide(
                _pic_xml(30, "왼쪽스캔", "rIdL", 0, 0, 480, 540)
                + _pic_xml(31, "오른쪽스캔", "rIdR", 480, 0, 480, 540)
            )
        ],
        slide_rels=[
            [
                ("rIdL", _REL_IMAGE, "../media/left.png"),
                ("rIdR", _REL_IMAGE, "../media/right.png"),
            ]
        ],
        media={
            "ppt/media/left.png": _solid_png(320, 360, (250, 250, 250)),
            "ppt/media/right.png": _solid_png(320, 360, (220, 220, 220)),
        },
    )
    doc = parse_document(
        deck,
        options=ParseOptions(extract_crops=True, crop_dir=tmp_path / "crops"),
        page_renderer=renderer,
        layout_detector=detector,
    )
    page = doc.pages[0]
    assert len(page.visual_regions) == 1
    vis = page.visual_regions[0]
    assert vis.element_kind == ElementKind.SCANNED_PAGE
    assert vis.recommended_strategy == ParseStrategy.VLM_FULL_PAGE
    assert detector.calls == []
    assert renderer.calls == [(1, None)]
    assert vis.crop_status == CropStatus.SAVED
    assert (vis.image_width_px, vis.image_height_px) == (640, 360)
