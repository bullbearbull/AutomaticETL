"""Auto Parser 어댑터 인터페이스 — 문서 형식, 시각(OCR/VLM) 파서, 페이지 렌더러.

1차 구현은 PDF 결정론 파싱 + 자동 라우팅 + 크롭 추출까지 완성하되,
- 다음 단계의 PPTX/DOCX/HWPX는 `DocumentFormatAdapter`로,
- 이후 로컬/외부 OCR·VLM 모델은 `VisionParserAdapter`로
핵심 파이프라인을 건드리지 않고 그대로 끼워 넣을 수 있게 경계를 고정한다.
"""

from __future__ import annotations

import importlib
import shutil
import subprocess
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from autoetl.core.errors import InputError
from autoetl.parser.contracts import (
    BBox,
    ElementKind,
    ParsedDocument,
    ParseStrategy,
    RoutingPlan,
    SourceFormat,
)
from autoetl.parser.image_io import EncodedImage, bgra_to_rgba, encode_png


class ParserInputError(InputError):
    """문서 입력 파일 오류(미지원 형식, 손상·암호화 파일, 잘못된 페이지 범위).

    문서 본문 내용은 메시지에 넣지 않는다.
    """


@dataclass(frozen=True)
class ParseOptions:
    """문서 분석·파싱 실행 옵션."""

    pages: tuple[int, ...] | None = None
    extract_crops: bool = True
    crop_dir: Path | None = None
    render_dpi: int = 150
    detect_borderless_tables: bool = True
    detect_running_headers_footers: bool = True
    include_header_footer_in_markdown: bool = False
    layout_detect_all_pages: bool = False
    include_speaker_notes: bool = True
    include_comments: bool = False


@dataclass(frozen=True)
class LayoutDetectionInput:
    """페이지 레이아웃 객체 탐지기(`PageLayoutDetector`)에 전달하는 입력."""

    page: int
    image_bytes: bytes
    image_extension: str
    image_width_px: int
    image_height_px: int
    page_width_pt: float
    page_height_pt: float


@dataclass(frozen=True)
class DetectedLayoutBox:
    """레이아웃 객체 탐지기가 검출한 개별 문서 영역(이미지 픽셀 좌표 기준)."""

    raw_label: str
    element_kind: ElementKind
    recommended_strategy: ParseStrategy
    bbox_px: tuple[float, float, float, float]  # (x0, y0, x1, y1) in image px
    score: float
    reading_order: int = 0
    reason: str = ""


class PageLayoutDetector(Protocol):
    """스캔/이미지 페이지에서 제목·본문·표·차트·수식 영역을 검출하는 플러그인 인터페이스."""

    @property
    def name(self) -> str: ...

    @property
    def available(self) -> bool: ...

    def detect(self, inp: LayoutDetectionInput) -> list[DetectedLayoutBox]: ...


class NoopLayoutDetector:
    """레이아웃 객체 탐지를 쓰지 않는 기본 어댑터(결정론 분석 결과 그대로 유지)."""

    @property
    def name(self) -> str:
        return "none"

    @property
    def available(self) -> bool:
        return True

    def detect(self, inp: LayoutDetectionInput) -> list[DetectedLayoutBox]:
        return []


@dataclass(frozen=True)
class VisionRequest:
    """OCR/VLM 어댑터로 넘기는 시각 영역 요청."""

    region_id: str
    page: int
    element_kind: ElementKind
    recommended_strategy: ParseStrategy
    bbox: BBox
    reason: str
    image_bytes: bytes | None = None
    image_extension: str | None = None
    crop_path: str | None = None
    embedded_text_hints: tuple[str, ...] = ()
    caption: str | None = None
    context_before: str | None = None
    context_after: str | None = None


@dataclass(frozen=True)
class VisionResult:
    """OCR/VLM 어댑터가 돌려주는 시각 영역 해석 결과."""

    adapter_name: str
    succeeded: bool
    text: str = ""
    markdown: str = ""
    metadata: dict[str, str] = field(default_factory=dict)
    error: str | None = None


class VisionParserAdapter(Protocol):
    """OCR 또는 VLM 파서 플러그인 인터페이스."""

    @property
    def name(self) -> str: ...

    def parse_region(self, request: VisionRequest) -> VisionResult: ...


class NoopVisionAdapter:
    """결정론 전용 모드에서 쓰는 기본 어댑터 — 실제 호출 없이 대기 상태로 남긴다."""

    @property
    def name(self) -> str:
        return "noop"

    def parse_region(self, request: VisionRequest) -> VisionResult:
        return VisionResult(
            adapter_name=self.name,
            succeeded=False,
            error="vision_adapter_not_configured",
        )


class ProvidedTextVisionAdapter:
    """밖에서 이미 읽어 온 글자를 시각 영역 ID별로 돌려주는 어댑터.

    브라우저 안 체험판처럼 OCR을 파이썬 밖에서 돌린 뒤, 그 결과를 원래의 시각 해석 자리
    (`vision_text`)에 넣을 때 쓴다. 글자를 받지 않은 영역은 실패로 답하므로, 받은 영역만
    고치려면 `apply_vision_to_document(..., region_ids=adapter.region_ids)`로 쓴다.
    """

    def __init__(self, texts: Mapping[str, str], *, name: str = "provided_text") -> None:
        self._texts = dict(texts)
        self._name = name

    @property
    def name(self) -> str:
        return self._name

    @property
    def region_ids(self) -> frozenset[str]:
        """글자를 받은 시각 영역 ID들."""
        return frozenset(self._texts)

    def parse_region(self, request: VisionRequest) -> VisionResult:
        text = self._texts.get(request.region_id)
        if text is None:
            return VisionResult(adapter_name=self._name, succeeded=False, error="no_provided_text")
        return VisionResult(adapter_name=self._name, succeeded=True, text=text)


class PageRenderer(Protocol):
    """문서 페이지나 지정 영역을 래스터 이미지로 렌더링하는 선택적 어댑터."""

    @property
    def name(self) -> str: ...

    @property
    def available(self) -> bool: ...

    def render_region(
        self,
        source_path: Path,
        page_number: int,
        bbox: BBox | None,
        *,
        dpi: int = 150,
    ) -> EncodedImage | None: ...


class Pypdfium2PageRenderer:
    """선택 의존성 `pypdfium2`가 설치돼 있을 때 사용하는 고화질 PDF 영역 렌더러."""

    def __init__(self) -> None:
        self._pdfium: Any = None
        try:
            self._pdfium = importlib.import_module("pypdfium2")
        except (ImportError, OSError):
            # 네이티브 라이브러리가 깨져 있어도 다른 렌더러로 폴백한다.
            self._pdfium = None

    @property
    def name(self) -> str:
        return "pypdfium2"

    @property
    def available(self) -> bool:
        return self._pdfium is not None

    def render_region(
        self,
        source_path: Path,
        page_number: int,
        bbox: BBox | None,
        *,
        dpi: int = 150,
    ) -> EncodedImage | None:
        if self._pdfium is None or page_number < 1:
            return None
        scale = dpi / 72.0
        doc: Any = None
        try:
            doc = self._pdfium.PdfDocument(str(source_path))
            page = doc[page_number - 1]
            try:
                page_w, page_h = page.get_size()
                if bbox is not None and (
                    bbox.x1 <= 0.0 or bbox.x0 >= page_w or bbox.bottom <= 0.0 or bbox.top >= page_h
                ):
                    # 페이지 밖 영역을 전체 페이지로 바꿔 주지 않는다.
                    return None
                crop = (0.0, 0.0, 0.0, 0.0)
                if bbox is not None:
                    left = max(0.0, min(bbox.x0, page_w))
                    right = max(0.0, min(page_w - bbox.x1, page_w))
                    top = max(0.0, min(bbox.top, page_h))
                    bottom = max(0.0, min(page_h - bbox.bottom, page_h))
                    if left + right < page_w - 2.0 and top + bottom < page_h - 2.0:
                        crop = (left, bottom, right, top)
                bitmap = page.render(scale=scale, crop=crop)
                try:
                    width = int(bitmap.width)
                    height = int(bitmap.height)
                    raw = bytes(bitmap.buffer)
                    if len(raw) == width * height * 4:
                        pixels = bgra_to_rgba(raw)
                        channels = 4
                    elif len(raw) == width * height * 3:
                        pixels = _bgr_to_rgb(raw)
                        channels = 3
                    else:
                        return None
                    png = encode_png(pixels, width, height, channels=channels)
                    return EncodedImage(data=png, extension=".png", width=width, height=height)
                finally:
                    bitmap.close()
            finally:
                page.close()
        except Exception:
            return None
        finally:
            if doc is not None:
                doc.close()


class PdftoppmPageRenderer:
    """시스템 PATH에 `pdftoppm`(Poppler)이 있을 때 쓰는 폴백 PDF 영역 렌더러."""

    def __init__(self) -> None:
        self._binary = shutil.which("pdftoppm")

    @property
    def name(self) -> str:
        return "pdftoppm"

    @property
    def available(self) -> bool:
        return self._binary is not None

    def render_region(
        self,
        source_path: Path,
        page_number: int,
        bbox: BBox | None,
        *,
        dpi: int = 150,
    ) -> EncodedImage | None:
        if self._binary is None or page_number < 1:
            return None
        if bbox is not None and (bbox.x1 <= 0.0 or bbox.bottom <= 0.0):
            # 페이지 왼쪽·위쪽 밖에 있는 영역은 렌더링하지 않는다.
            return None
        scale = dpi / 72.0
        with tempfile.TemporaryDirectory(prefix="autoetl_crop_") as tmp_str:
            prefix = Path(tmp_str) / "crop"
            cmd = [
                self._binary,
                "-png",
                "-r",
                str(dpi),
                "-f",
                str(page_number),
                "-l",
                str(page_number),
                "-singlefile",
            ]
            if bbox is not None and bbox.width >= 4.0 and bbox.height >= 4.0:
                # 페이지 밖으로 나간 만큼 폭·높이를 줄여 반대쪽 경계를 지킨다.
                visible_x0 = max(0.0, bbox.x0)
                visible_top = max(0.0, bbox.top)
                x_px = round(visible_x0 * scale)
                y_px = round(visible_top * scale)
                w_px = max(1, round((bbox.x1 - visible_x0) * scale))
                h_px = max(1, round((bbox.bottom - visible_top) * scale))
                cmd.extend(["-x", str(x_px), "-y", str(y_px), "-W", str(w_px), "-H", str(h_px)])
            cmd.extend([str(source_path), str(prefix)])
            try:
                proc = subprocess.run(
                    cmd,
                    check=False,
                    capture_output=True,
                    timeout=30,
                )
            except (OSError, subprocess.SubprocessError):
                return None
            out_file = Path(f"{prefix}.png")
            if proc.returncode != 0 or not out_file.exists():
                return None
            data = out_file.read_bytes()
            width, height = _read_png_dimensions(data)
            return EncodedImage(data=data, extension=".png", width=width, height=height)


class UnavailablePageRenderer:
    """외부 렌더러가 없을 때 사용하는 널 렌더러."""

    @property
    def name(self) -> str:
        return "none"

    @property
    def available(self) -> bool:
        return False

    def render_region(
        self,
        source_path: Path,
        page_number: int,
        bbox: BBox | None,
        *,
        dpi: int = 150,
    ) -> EncodedImage | None:
        return None


def _bgr_to_rgb(bgr: bytes) -> bytes:
    """pypdfium2의 기본 BGR 바이트 배열을 RGB로 바꾼다."""
    out = bytearray(len(bgr))
    out[0::3] = bgr[2::3]
    out[1::3] = bgr[1::3]
    out[2::3] = bgr[0::3]
    return bytes(out)


def _read_png_dimensions(data: bytes) -> tuple[int | None, int | None]:
    if len(data) < 24 or not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return None, None
    width = int.from_bytes(data[16:20], "big")
    height = int.from_bytes(data[20:24], "big")
    return width, height


def resolve_default_page_renderer() -> PageRenderer:
    """사용 가능한 최적의 페이지 렌더러를 지연 탐색해 반환한다."""
    pdfium = Pypdfium2PageRenderer()
    if pdfium.available:
        return pdfium
    pdftoppm = PdftoppmPageRenderer()
    if pdftoppm.available:
        return pdftoppm
    return UnavailablePageRenderer()


class DocumentFormatAdapter(Protocol):
    """문서 형식별 파서 어댑터 계약(PDF, 향후 PPTX·DOCX·HWPX)."""

    @property
    def format(self) -> SourceFormat: ...

    @property
    def extensions(self) -> tuple[str, ...]: ...

    def inspect(
        self,
        source_path: Path,
        *,
        options: ParseOptions,
        layout_detector: PageLayoutDetector | None = None,
        page_renderer: PageRenderer | None = None,
    ) -> RoutingPlan: ...

    def parse(
        self,
        source_path: Path,
        *,
        options: ParseOptions,
        vision_adapter: VisionParserAdapter | None = None,
        page_renderer: PageRenderer | None = None,
        layout_detector: PageLayoutDetector | None = None,
    ) -> ParsedDocument: ...
