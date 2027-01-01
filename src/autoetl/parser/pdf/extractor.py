"""pypdf 기반 PDF 저수준 기하·텍스트·벡터·이미지·메타데이터 추출기.

PDF 콘텐츠 스트림의 연산자(`m`, `l`, `re`, `c`, `v`, `y`, `S`, `f`, `B`, `Do`, `q`, `Q`)와
텍스트 콜백(`visitor_text`)을 함께 추적해 다음을 정확히 추출한다:
- Form XObject 중첩 CTM 스택까지 보정한 텍스트 스팬(위치·글꼴·크기·굵기)
- 표 테두리·구분선·음영 사각형·벡터 도식 경로
- 이미지 XObject 배치 위치와 원시 스트림(스캔·그림 크롭 직접 추출용)
- 문서 메타데이터 및 북마크(Outline/TOC)
"""

from __future__ import annotations

import contextlib
import hashlib
import math
import re
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import pypdf
from pypdf.errors import PdfReadError

from autoetl.parser.adapters import ParserInputError
from autoetl.parser.contracts import DocumentMetadata, OutlineEntry, SourceFormat
from autoetl.parser.pdf.geometry import (
    IDENTITY_MATRIX,
    Matrix6,
    PageCoordTransform,
    RawImagePlacement,
    RawPageData,
    RawTextSpan,
    RawVectorCurve,
    RawVectorLine,
    RawVectorRect,
    apply_matrix,
    compose_matrix,
    detect_font_style,
    estimate_text_width,
    to_matrix6,
)

# 글자를 그리는 연산자.
_TEXT_SHOW_OPS = frozenset({b"TJ", b"Tj", b"'", b'"'})
# 다음 글자를 그릴 자리를 옮기는 연산자.
_TEXT_MOVE_OPS = frozenset({b"Td", b"TD", b"Tm", b"T*"})
# pypdf가 그때까지 모은 글자를 visitor_text로 넘기는 연산자.
_TEXT_FLUSH_OPS = frozenset({b"BT", b"ET", b"Tf", b"cm"})


@dataclass
class _FormFrame:
    ctm: Matrix6
    resources: Any
    active: bool = False


@dataclass
class _ShownRun:
    """한자리에서 이어 그린 글자의 수와, 그 글자를 칸으로 나눌 때 쓰는 힌트."""

    # 글자를 그린 자리. pypdf가 알려 주는 자리를 쓰면 되는 첫 묶음은 None.
    origin: tuple[Any, Any] | None = None
    # 자리를 옮긴 뒤 플러시가 있고 나서 그리기 시작했는지
    after_flush: bool = False
    byte_count: int = 0
    nonspace_count: int = 0
    space_count: int = 0
    ascii_exact: bool = True
    tj_kern_em: float = 0.0
    # 대간격 TJ/Tc 점프 힌트: (nonspace_idx 또는 nonleading_space_idx, jump_em)
    glyph_cuts: list[tuple[int, float]] = field(default_factory=list)
    space_cuts: list[tuple[int, float]] = field(default_factory=list)
    td_lead: tuple[float, float] | None = None
    # Td/Tm 점프: (점프 전까지 그린 공백 아닌 글자 수, 새 x, 새 y)
    td_jumps: list[tuple[int, float, float]] = field(default_factory=list)


def _uses_two_byte_codes(font_dict: Any) -> bool:
    """글자 하나를 늘 2바이트로 적는 Type0 글꼴인지 본다."""
    if font_dict is None or not hasattr(font_dict, "get"):
        return False
    if font_dict.get("/Subtype") != "/Type0":
        return False
    encoding = str(_resolve_obj(font_dict.get("/Encoding")))
    return any(name in encoding for name in ("Identity", "UCS2", "UTF16"))


def _split_by_code_count(body: str, runs: list[_ShownRun]) -> list[str] | None:
    """한 글자가 늘 2바이트인 글꼴의 글자를, 묶음마다 그린 코드 수만큼 나눈다."""
    # 그린 글자보다 많은 글자는 pypdf가 묶음 사이에 넣은 공백이다.
    added = len(body) - sum(run.byte_count // 2 for run in runs)
    pieces: list[str] = []
    pos = 0
    for run in runs:
        if pieces and added > 0 and body[pos : pos + 1] == " ":
            pos += 1
            added -= 1
        end = pos + run.byte_count // 2
        pieces.append(body[pos:end])
        pos = end
    return pieces if added == 0 else None


def _split_by_nonspace_count(body: str, runs: list[_ShownRun]) -> list[str] | None:
    """한 글자가 1바이트인 글꼴의 글자를, 묶음마다 그린 공백 아닌 글자 수만큼 나눈다."""
    ends = [0] + [i + 1 for i, ch in enumerate(body) if ch != " "]
    if len(ends) - 1 != sum(run.nonspace_count for run in runs):
        return None
    pieces: list[str] = []
    shown = 0
    for run in runs:
        piece = body[ends[shown] : ends[shown + run.nonspace_count]]
        # 뒤 묶음 앞의 공백은 pypdf가 묶음 사이에 넣은 것일 수 있어 뺀다.
        pieces.append(piece.lstrip(" ") if pieces else piece)
        shown += run.nonspace_count
    return pieces


def _split_text_by_runs(text: str, runs: list[_ShownRun], font_dict: Any) -> list[str]:
    """pypdf가 한 번에 넘긴 글자를 그린 자리마다 나눈다. 글자 수가 맞지 않으면 그대로 둔다."""
    if len(runs) < 2:
        return [text]
    split = _split_by_code_count if _uses_two_byte_codes(font_dict) else _split_by_nonspace_count
    return split(text.rstrip("\n"), runs) or [text]


@dataclass(frozen=True)
class ExtractedPdfDocument:
    """PDF 전체에서 추출한 메타·목차·페이지별 원시 기하 데이터."""

    metadata: DocumentMetadata
    outline: list[OutlineEntry]
    pages: list[RawPageData]
    # 내용을 읽지 못해 건너뛴 페이지의 경고(사용자에게 표시).
    warnings: list[str] = field(default_factory=list)


# 페이지 내용 스트림이 손상됐을 때 pypdf가 올리는 예외.
# PdfReadError 하위 예외(PdfStreamError 등)와 잘못된 자료 구조를 가리키는
# 내장 예외만 잡고, 프로그래밍 오류나 자원 오류는 그대로 전파한다.
_PAGE_READ_ERRORS: tuple[type[BaseException], ...] = (
    PdfReadError,
    ValueError,
    KeyError,
    TypeError,
)


def _page_skip_warning(page_num: int) -> str:
    return f"{page_num}쪽 내용을 읽지 못해 건너뜀"


_SKIPPED_PAGE_WARNING_RE = re.compile(r"^\d+쪽 내용을 읽지 못해 건너뜀$")


def skipped_page_warnings(warnings: Iterable[str]) -> list[str]:
    """경고 목록에서 페이지 내용을 읽지 못해 건너뛴 경고만 원래 순서대로 골라낸다."""
    return [warning for warning in warnings if _SKIPPED_PAGE_WARNING_RE.match(warning)]


def _all_pages_failed_error(exc: BaseException) -> ParserInputError:
    return ParserInputError(
        f"PDF 내용을 읽을 수 없다(모든 페이지의 내용 스트림이 손상됨): {type(exc).__name__}"
    )


def _extract_pages_tolerating_errors(
    reader: pypdf.PdfReader, target_pages: list[int]
) -> tuple[list[RawPageData], list[str]]:
    """페이지마다 추출을 시도하고, 읽지 못한 페이지만 경고와 함께 건너뛴다."""
    raw_pages: list[RawPageData] = []
    skipped_warnings: list[str] = []
    last_error: BaseException | None = None
    for page_num in target_pages:
        try:
            raw_pages.append(extract_page_primitives(reader.pages[page_num - 1], page_num))
        except ParserInputError:
            # ParserInputError는 ValueError 하위라 페이지 오류 처리에 먼저 잡히므로,
            # 입력 오류는 페이지를 건너뛰지 않고 그대로 전파한다.
            raise
        except _PAGE_READ_ERRORS as exc:
            last_error = exc
            skipped_warnings.append(_page_skip_warning(page_num))

    # 선택한 페이지가 원래 없었던 경우가 아니라 모두 읽기 실패한 경우만 입력 오류로 본다.
    if not raw_pages and skipped_warnings and last_error is not None:
        raise _all_pages_failed_error(last_error)
    return raw_pages, skipped_warnings


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _extract_outline(reader: pypdf.PdfReader) -> list[OutlineEntry]:
    entries: list[OutlineEntry] = []
    try:
        raw_outline = reader.outline
    except Exception:
        return entries

    def walk(items: Any, level: int) -> None:
        if not isinstance(items, list):
            return
        for item in items:
            if isinstance(item, list):
                walk(item, level + 1)
                continue
            title = _safe_str(getattr(item, "title", None))
            if not title:
                continue
            page_num: int | None = None
            try:
                idx = reader.get_destination_page_number(item)
                if idx is not None and idx >= 0:
                    page_num = idx + 1
            except Exception:
                page_num = None
            entries.append(OutlineEntry(level=max(1, level), title=title, page=page_num))

    walk(raw_outline, 1)
    return entries


def _resolve_obj(obj: Any) -> Any:
    if obj is not None and hasattr(obj, "get_object"):
        return obj.get_object()
    return obj


def _lookup_xobject(resources: Any, name: str) -> Any | None:
    res = _resolve_obj(resources)
    if res is None or not hasattr(res, "get"):
        return None
    xobjs = _resolve_obj(res.get("/XObject"))
    if xobjs is None or not hasattr(xobjs, "get"):
        return None
    obj = xobjs.get(name)
    return _resolve_obj(obj) if obj is not None else None


def _extract_image_stream_info(
    xobj: Any,
) -> tuple[int, int, tuple[str, ...], str | None, int, bytes | None, bytes | None]:
    width = int(xobj.get("/Width", 0) or 0)
    height = int(xobj.get("/Height", 0) or 0)
    bpc = int(xobj.get("/BitsPerComponent", 8) or 8)

    raw_filter = _resolve_obj(xobj.get("/Filter"))
    filters: list[str] = []
    if isinstance(raw_filter, list):
        filters = [str(f) for f in raw_filter]
    elif raw_filter is not None:
        filters = [str(raw_filter)]

    cs_obj = _resolve_obj(xobj.get("/ColorSpace"))
    color_space: str | None = None
    if isinstance(cs_obj, list) and cs_obj:
        color_space = str(cs_obj[0])
    elif cs_obj is not None:
        color_space = str(cs_obj)

    raw_bytes: bytes | None = None
    decoded_bytes: bytes | None = None
    try:
        raw_bytes = bytes(xobj._data) if hasattr(xobj, "_data") else None
    except Exception:
        raw_bytes = None
    try:
        if not filters or filters[-1] not in ("/DCTDecode", "/DCT", "/JPXDecode"):
            decoded_bytes = bytes(xobj.get_data())
    except Exception:
        decoded_bytes = None

    return (width, height, tuple(filters), color_space, bpc, raw_bytes, decoded_bytes)


def _float_operand(val: Any) -> float:
    return float(val)


def _try_segments_as_axis_rect(
    segments: list[tuple[tuple[float, float], tuple[float, float]]],
    coord: PageCoordTransform,
) -> tuple[float, float, float, float] | None:
    """닫힌 4변 축 정렬 다각형(`m l l l [l] h`)이면 정규화 사각형 좌표를 반환한다."""
    transformed: list[tuple[float, float, float, float]] = []
    for p1, p2 in segments:
        nx0, ny0 = coord.point(p1[0], p1[1])
        nx1, ny1 = coord.point(p2[0], p2[1])
        if math.hypot(nx1 - nx0, ny1 - ny0) >= 0.05:
            transformed.append((nx0, ny0, nx1, ny1))
    if len(transformed) != 4:
        return None

    h_edges: list[tuple[float, float, float]] = []  # (y, x0, x1)
    v_edges: list[tuple[float, float, float]] = []  # (x, y0, y1)
    for nx0, ny0, nx1, ny1 in transformed:
        if abs(ny1 - ny0) <= 1.0 and abs(nx1 - nx0) >= 0.5:
            h_edges.append(((ny0 + ny1) / 2.0, min(nx0, nx1), max(nx0, nx1)))
        elif abs(nx1 - nx0) <= 1.0 and abs(ny1 - ny0) >= 0.5:
            v_edges.append(((nx0 + nx1) / 2.0, min(ny0, ny1), max(ny0, ny1)))
        else:
            return None

    if len(h_edges) != 2 or len(v_edges) != 2:
        return None

    h_edges.sort(key=lambda e: e[0])
    v_edges.sort(key=lambda e: e[0])
    top_y, hx0_a, hx1_a = h_edges[0]
    bot_y, hx0_b, hx1_b = h_edges[1]
    left_x, vy0_a, vy1_a = v_edges[0]
    right_x, vy0_b, vy1_b = v_edges[1]

    if bot_y - top_y < 0.5 or right_x - left_x < 0.5:
        return None
    if (
        abs(hx0_a - left_x) > 1.5
        or abs(hx0_b - left_x) > 1.5
        or abs(hx1_a - right_x) > 1.5
        or abs(hx1_b - right_x) > 1.5
        or abs(vy0_a - top_y) > 1.5
        or abs(vy0_b - top_y) > 1.5
        or abs(vy1_a - bot_y) > 1.5
        or abs(vy1_b - bot_y) > 1.5
    ):
        return None
    return (left_x, top_y, right_x, bot_y)


def _stitch_dotted_lines(
    dots: list[tuple[float, float, float, float]],
    *,
    is_horizontal: bool,
) -> list[RawVectorLine]:
    """동일 축 위에 반복 배치된 점선·파선 조각(`0.05~8pt`)을 연속 직선으로 복원한다."""
    if len(dots) < 3:
        return []

    ordered = sorted(dots, key=lambda d: (d[0], d[1]))
    buckets: list[list[tuple[float, float, float, float]]] = []
    for item in ordered:
        if not buckets or item[0] - buckets[-1][0][0] > 0.8:
            buckets.append([item])
        else:
            buckets[-1].append(item)

    reconstructed: list[RawVectorLine] = []

    def emit_run(
        run_count: int,
        run_axis_sum: float,
        run_w_sum: float,
        start: float,
        end: float,
    ) -> None:
        if run_count >= 3 and (end - start) >= 8.0:
            axis_val = run_axis_sum / run_count
            avg_w = run_w_sum / run_count
            if is_horizontal:
                reconstructed.append(
                    RawVectorLine(
                        x0=start,
                        top=axis_val,
                        x1=end,
                        bottom=axis_val,
                        stroke_width=avg_w,
                        is_stroked=True,
                    )
                )
            else:
                reconstructed.append(
                    RawVectorLine(
                        x0=axis_val,
                        top=start,
                        x1=axis_val,
                        bottom=end,
                        stroke_width=avg_w,
                        is_stroked=True,
                    )
                )

    for bucket in buckets:
        if len(bucket) < 3:
            continue
        bucket.sort(key=lambda d: d[1])
        axis_sum = bucket[0][0]
        run_start = bucket[0][1]
        run_end = bucket[0][2]
        max_dot = max(0.1, run_end - run_start)
        w_sum = bucket[0][3]
        count = 1

        for axis_v, a0, a1, sw in bucket[1:]:
            dot_len = max(0.1, a1 - a0)
            gap_limit = min(5.0, max(2.8, max(max_dot, dot_len) * 4.5))
            if a0 <= run_end + gap_limit:
                run_end = max(run_end, a1)
                axis_sum += axis_v
                w_sum += sw
                max_dot = max(max_dot, dot_len)
                count += 1
            else:
                emit_run(count, axis_sum, w_sum, run_start, run_end)
                axis_sum = axis_v
                run_start = a0
                run_end = a1
                max_dot = dot_len
                w_sum = sw
                count = 1
        emit_run(count, axis_sum, w_sum, run_start, run_end)
    return reconstructed


def _line_is_covered_by_stitched(
    line: RawVectorLine,
    stitched: list[RawVectorLine],
    *,
    horizontal: bool,
) -> bool:
    """짧은 원래 선분이 복원된 점선 안에 포함되는지 본다."""
    for full in stitched:
        if horizontal:
            if (
                abs(line.top - line.bottom) <= 0.6
                and abs(line.top - full.top) <= 0.8
                and line.x0 >= full.x0 - 0.1
                and line.x1 <= full.x1 + 0.1
                and line.x1 - line.x0 < 8.0
            ):
                return True
        elif (
            abs(line.x0 - line.x1) <= 0.6
            and abs(line.x0 - full.x0) <= 0.8
            and line.top >= full.top - 0.1
            and line.bottom <= full.bottom + 0.1
            and line.bottom - line.top < 8.0
        ):
            return True
    return False


def _deduplicate_shadow_spans(spans: list[RawTextSpan]) -> list[RawTextSpan]:
    """그림자·의사 볼드(faux-bold)로 동일 좌표에 중복 출력된 텍스트 스팬을 1개로 정리한다."""
    if len(spans) < 2:
        return spans

    kept: list[RawTextSpan] = []
    seen_by_text: dict[str, list[int]] = {}

    for sp in spans:
        key = sp.text.strip()
        if not key:
            kept.append(sp)
            continue

        dup_idx: int | None = None
        for prev_idx in reversed(seen_by_text.get(key, ())):
            prev = kept[prev_idx]
            if prev.orientation != sp.orientation:
                continue
            min_fs = max(1.0, min(prev.font_size, sp.font_size))
            if abs(prev.font_size - sp.font_size) > max(0.5, min_fs * 0.08):
                continue
            pos_tol = max(2.2, min_fs * 0.22)
            if abs(prev.top - sp.top) > pos_tol or abs(prev.x0 - sp.x0) > pos_tol:
                continue
            x_ov = min(prev.x1, sp.x1) - max(prev.x0, sp.x0)
            min_w = max(0.5, min(prev.width, sp.width))
            if x_ov >= min_w * 0.45:
                dup_idx = prev_idx
                break

        if dup_idx is not None:
            prev = kept[dup_idx]
            kept[dup_idx] = RawTextSpan(
                text=sp.text,
                x0=sp.x0,
                top=sp.top,
                x1=sp.x1,
                bottom=sp.bottom,
                font_name=sp.font_name,
                font_size=sp.font_size,
                is_bold=prev.is_bold or sp.is_bold,
                is_italic=prev.is_italic or sp.is_italic,
                orientation=sp.orientation,
            )
        else:
            seen_by_text.setdefault(key, []).append(len(kept))
            kept.append(sp)

    return kept


def extract_page_primitives(page: pypdf.PageObject, page_number: int) -> RawPageData:
    """단일 PDF 페이지에서 텍스트 스팬, 벡터 선·사각형·곡선, 배치 이미지를 추출한다."""
    crop = page.cropbox if page.cropbox is not None else page.mediabox
    rotation = int(page.get("/Rotate", 0) or 0)
    coord = PageCoordTransform(
        crop_x0=float(crop.left),
        crop_y0=float(crop.bottom),
        crop_x1=float(crop.right),
        crop_y1=float(crop.top),
        rotation=rotation,
    )

    spans: list[RawTextSpan] = []
    lines: list[RawVectorLine] = []
    rects: list[RawVectorRect] = []
    curves: list[RawVectorCurve] = []
    images: list[RawImagePlacement] = []
    tiny_h_dots: list[tuple[float, float, float, float]] = []
    tiny_v_dots: list[tuple[float, float, float, float]] = []
    font_width_cache: dict[int, dict[str, float] | None] = {}

    root_resources = _resolve_obj(page.get("/Resources"))
    form_stack: list[_FormFrame] = []
    do_opened_form: list[bool] = []
    line_width_stack: list[float] = [1.0]
    char_spacing_stack: list[float] = [0.0]
    h_scale_stack: list[float] = [100.0]
    fill_color_stack: list[tuple[float, float, float] | None] = [None]

    # 현재 visitor_text 플러시 사이클 동안 그린 글자(그린 자리마다 한 묶음, 마지막이 지금 묶음)
    shown_runs: list[_ShownRun] = []
    last_draw_tm: Matrix6 | None = None
    last_draw_cm: Matrix6 | None = None
    last_draw_fs: float = 10.0
    last_draw_h_scale: float = 100.0
    moved_since_draw = False  # 마지막으로 글자를 그린 뒤 자리를 옮겼는지
    left_line_since_draw = False  # 그 사이에 다른 줄에 들렀는지
    flushed_after_move = False  # 자리를 옮긴 뒤에 플러시가 있었는지

    # 현재 구성 중인 벡터 경로 버퍼(각 항목은 (op_kind, points_in_pdf_space))
    cur_point: tuple[float, float] | None = None
    subpath_start: tuple[float, float] | None = None
    pending_segments: list[tuple[tuple[float, float], tuple[float, float]]] = []
    pending_rects: list[tuple[float, float, float, float]] = []
    pending_curve_pts: list[tuple[float, float]] = []
    pending_curve_count = 0

    def active_form_ctm() -> Matrix6:
        for frame in reversed(form_stack):
            if frame.active:
                return frame.ctm
        return IDENTITY_MATRIX

    def active_resources() -> Any:
        for frame in reversed(form_stack):
            if frame.active and frame.resources is not None:
                return frame.resources
        return root_resources

    def effective_cm(local_cm: Any) -> Matrix6:
        local = to_matrix6(local_cm)
        form_ctm = active_form_ctm()
        if form_ctm == IDENTITY_MATRIX:
            return local
        return compose_matrix(local, form_ctm)

    def clear_path() -> None:
        nonlocal cur_point, subpath_start, pending_curve_count
        cur_point = None
        subpath_start = None
        pending_segments.clear()
        pending_rects.clear()
        pending_curve_pts.clear()
        pending_curve_count = 0

    def flush_path(*, stroked: bool, filled: bool) -> None:
        stroke_w = line_width_stack[-1] if line_width_stack else 1.0
        fill_rgb = fill_color_stack[-1] if (filled and fill_color_stack) else None

        # `m l l l h f*` 채움 다각형은 4개 선분 대신 RawVectorRect로 복원한다.
        poly_rect = (
            _try_segments_as_axis_rect(pending_segments, coord)
            if (filled and pending_segments and not pending_rects)
            else None
        )
        if poly_rect is not None:
            rx0, ry0, rx1, ry1 = poly_rect
            rects.append(
                RawVectorRect(
                    x0=rx0,
                    top=ry0,
                    x1=rx1,
                    bottom=ry1,
                    is_stroked=stroked,
                    is_filled=filled,
                    stroke_width=stroke_w,
                    fill_color=fill_rgb,
                )
            )
        else:
            for p1, p2 in pending_segments:
                nx0, ny0 = coord.point(p1[0], p1[1])
                nx1, ny1 = coord.point(p2[0], p2[1])
                seg_len = math.hypot(nx1 - nx0, ny1 - ny0)
                if stroked and 0.05 <= seg_len < 8.0:
                    if abs(ny1 - ny0) <= 0.6 and abs(nx1 - nx0) >= 0.05:
                        tiny_h_dots.append(
                            ((ny0 + ny1) / 2.0, min(nx0, nx1), max(nx0, nx1), stroke_w)
                        )
                    elif abs(nx1 - nx0) <= 0.6 and abs(ny1 - ny0) >= 0.05:
                        tiny_v_dots.append(
                            ((nx0 + nx1) / 2.0, min(ny0, ny1), max(ny0, ny1), stroke_w)
                        )
                if seg_len < 1.0:
                    continue
                if abs(ny1 - ny0) <= 2.0 or abs(nx1 - nx0) <= 2.0:
                    lines.append(
                        RawVectorLine(
                            x0=min(nx0, nx1),
                            top=min(ny0, ny1),
                            x1=max(nx0, nx1),
                            bottom=max(ny0, ny1),
                            stroke_width=stroke_w,
                            is_stroked=stroked,
                        )
                    )
                else:
                    curves.append(
                        RawVectorCurve(
                            x0=min(nx0, nx1),
                            top=min(ny0, ny1),
                            x1=max(nx0, nx1),
                            bottom=max(ny0, ny1),
                            segment_count=1,
                        )
                    )

        for rx0, ry0, rx1, ry1 in pending_rects:
            if rx1 - rx0 < 0.5 and ry1 - ry0 < 0.5:
                continue
            rects.append(
                RawVectorRect(
                    x0=rx0,
                    top=ry0,
                    x1=rx1,
                    bottom=ry1,
                    is_stroked=stroked,
                    is_filled=filled,
                    stroke_width=stroke_w,
                    fill_color=fill_rgb,
                )
            )

        if pending_curve_pts:
            cx0, ctop, cx1, cbot = coord.rect_from_points(pending_curve_pts)
            if cx1 - cx0 >= 2.0 or cbot - ctop >= 2.0:
                curves.append(
                    RawVectorCurve(
                        x0=cx0,
                        top=ctop,
                        x1=cx1,
                        bottom=cbot,
                        segment_count=max(1, pending_curve_count),
                    )
                )
        clear_path()

    def _record_text_show_splits(run: _ShownRun, elems: list[Any]) -> None:
        cur_tc = char_spacing_stack[-1] if char_spacing_stack else 0.0
        cur_fs = last_draw_fs if last_draw_fs > 1e-4 else 1.0
        tc_em = cur_tc / cur_fs
        tj_num = 0.0
        for elem in elems:
            if isinstance(elem, (int, float)):
                tj_num += float(elem)
                continue
            if not isinstance(elem, (bytes, str)):
                continue
            if isinstance(elem, bytes):
                if all(0x20 <= b <= 0x7E for b in elem):
                    txt_s = elem.decode("ascii")
                else:
                    run.ascii_exact = False
                    txt_s = elem.decode("latin-1")
            else:
                txt_s = str(elem)
                if not all(0x20 <= ord(ch) <= 0x7E for ch in txt_s):
                    run.ascii_exact = False

            run.byte_count += len(elem)

            # PDF 명세(ISO 32000-1 9.4.4): 글자 간 추가 전진 = Tc - TJ/1000 (em 환산)
            if run.nonspace_count > 0:
                if abs(tj_num) < 150.0 and tj_num != 0.0:
                    run.tj_kern_em += -tj_num / 1000.0
                if txt_s.strip():
                    extra_em = tc_em - (tj_num / 1000.0)
                    if extra_em >= 0.95:
                        run.glyph_cuts.append((run.nonspace_count, extra_em))
                if -tj_num >= 190.0:
                    if -tj_num >= 950.0 and txt_s.strip():
                        run.space_cuts.append((run.space_count, -tj_num / 1000.0))
                    run.space_count += 1
            tj_num = 0.0

            prev_in_str_nonspace = False
            for ch in txt_s:
                if ch == " ":
                    if run.nonspace_count > 0:
                        run.space_count += 1
                    prev_in_str_nonspace = False
                    continue
                if prev_in_str_nonspace and tc_em >= 0.95:
                    run.glyph_cuts.append((run.nonspace_count, tc_em))
                run.nonspace_count += 1
                prev_in_str_nonspace = True

    def on_op_before(op: Any, args: Any, cm: Any, tm: Any) -> None:
        nonlocal cur_point, subpath_start, pending_curve_count
        nonlocal last_draw_fs

        # 이전 Do가 Form XObject를 열었다면, Form 내부 첫 연산자 진입 시점에 스택 활성화
        if form_stack and not form_stack[-1].active:
            form_stack[-1].active = True

        if op == b"q":
            line_width_stack.append(line_width_stack[-1] if line_width_stack else 1.0)
            char_spacing_stack.append(char_spacing_stack[-1] if char_spacing_stack else 0.0)
            h_scale_stack.append(h_scale_stack[-1] if h_scale_stack else 100.0)
            fill_color_stack.append(fill_color_stack[-1] if fill_color_stack else None)
            return
        if op == b"Q":
            if len(line_width_stack) > 1:
                line_width_stack.pop()
            if len(char_spacing_stack) > 1:
                char_spacing_stack.pop()
            if len(h_scale_stack) > 1:
                h_scale_stack.pop()
            if len(fill_color_stack) > 1:
                fill_color_stack.pop()
            return
        if op == b"g" and args:
            with contextlib.suppress(TypeError, ValueError):
                gv = max(0.0, min(1.0, _float_operand(args[0])))
                fill_color_stack[-1] = (gv, gv, gv)
            return
        if op == b"rg" and len(args) >= 3:
            with contextlib.suppress(TypeError, ValueError):
                fill_color_stack[-1] = (
                    max(0.0, min(1.0, _float_operand(args[0]))),
                    max(0.0, min(1.0, _float_operand(args[1]))),
                    max(0.0, min(1.0, _float_operand(args[2]))),
                )
            return
        if op == b"k" and len(args) >= 4:
            with contextlib.suppress(TypeError, ValueError):
                c_v = max(0.0, min(1.0, _float_operand(args[0])))
                m_v = max(0.0, min(1.0, _float_operand(args[1])))
                y_v = max(0.0, min(1.0, _float_operand(args[2])))
                k_v = max(0.0, min(1.0, _float_operand(args[3])))
                fill_color_stack[-1] = (
                    (1.0 - c_v) * (1.0 - k_v),
                    (1.0 - m_v) * (1.0 - k_v),
                    (1.0 - y_v) * (1.0 - k_v),
                )
            return
        if op == b"w" and args:
            with contextlib.suppress(TypeError, ValueError):
                line_width_stack[-1] = max(0.2, _float_operand(args[0]))
            return
        if op == b"Tc" and args:
            with contextlib.suppress(TypeError, ValueError):
                char_spacing_stack[-1] = _float_operand(args[0])
            return
        if op == b"Tz" and args:
            with contextlib.suppress(TypeError, ValueError):
                tz_val = abs(_float_operand(args[0]))
                if 10.0 <= tz_val <= 500.0:
                    h_scale_stack[-1] = tz_val
            return
        if op == b"Tf" and len(args) >= 2:
            with contextlib.suppress(TypeError, ValueError):
                last_draw_fs = abs(_float_operand(args[1])) or last_draw_fs
            return

        if op == b"Do":
            do_opened_form.append(False)
            if not args:
                return
            name = str(args[0])
            xobj = _lookup_xobject(active_resources(), name)
            if xobj is None or not hasattr(xobj, "get"):
                return
            subtype = str(xobj.get("/Subtype", ""))
            eff_cm = effective_cm(cm)
            if subtype == "/Form":
                form_mat = to_matrix6(xobj.get("/Matrix", IDENTITY_MATRIX))
                nested_ctm = compose_matrix(form_mat, eff_cm)
                form_res = _resolve_obj(xobj.get("/Resources")) or active_resources()
                form_stack.append(_FormFrame(ctm=nested_ctm, resources=form_res, active=False))
                do_opened_form[-1] = True
            elif subtype == "/Image":
                corners = [
                    apply_matrix(eff_cm, 0.0, 0.0),
                    apply_matrix(eff_cm, 1.0, 0.0),
                    apply_matrix(eff_cm, 0.0, 1.0),
                    apply_matrix(eff_cm, 1.0, 1.0),
                ]
                ix0, itop, ix1, ibot = coord.rect_from_points(corners)
                pw, ph, filters, cs, bpc, raw_d, dec_d = _extract_image_stream_info(xobj)
                images.append(
                    RawImagePlacement(
                        image_key=f"p{page_number}_{name.lstrip('/')}_{len(images) + 1}",
                        x0=ix0,
                        top=itop,
                        x1=ix1,
                        bottom=ibot,
                        pixel_width=pw,
                        pixel_height=ph,
                        filters=filters,
                        color_space=cs,
                        bits_per_component=bpc,
                        raw_data=raw_d,
                        decoded_data=dec_d,
                    )
                )
            return

        eff_cm = effective_cm(cm)
        try:
            if op == b"m" and len(args) >= 2:
                pt = apply_matrix(eff_cm, _float_operand(args[0]), _float_operand(args[1]))
                cur_point = pt
                subpath_start = pt
            elif op == b"l" and len(args) >= 2:
                pt = apply_matrix(eff_cm, _float_operand(args[0]), _float_operand(args[1]))
                if cur_point is not None:
                    pending_segments.append((cur_point, pt))
                cur_point = pt
            elif op == b"h":
                if cur_point is not None and subpath_start is not None:
                    pending_segments.append((cur_point, subpath_start))
                    cur_point = subpath_start
            elif op == b"re" and len(args) >= 4:
                rx = _float_operand(args[0])
                ry = _float_operand(args[1])
                rw = _float_operand(args[2])
                rh = _float_operand(args[3])
                corners = [
                    apply_matrix(eff_cm, rx, ry),
                    apply_matrix(eff_cm, rx + rw, ry),
                    apply_matrix(eff_cm, rx, ry + rh),
                    apply_matrix(eff_cm, rx + rw, ry + rh),
                ]
                pending_rects.append(coord.rect_from_points(corners))
                cur_point = corners[0]
                subpath_start = corners[0]
            elif op in (b"c", b"v", b"y") and len(args) >= 4:
                if cur_point is not None:
                    pending_curve_pts.append(cur_point)
                for idx in range(0, len(args) - 1, 2):
                    pt = apply_matrix(
                        eff_cm, _float_operand(args[idx]), _float_operand(args[idx + 1])
                    )
                    pending_curve_pts.append(pt)
                cur_point = pending_curve_pts[-1]
                pending_curve_count += 1
            elif op == b"S":
                flush_path(stroked=True, filled=False)
            elif op == b"s":
                if cur_point is not None and subpath_start is not None:
                    pending_segments.append((cur_point, subpath_start))
                flush_path(stroked=True, filled=False)
            elif op in (b"f", b"F", b"f*"):
                flush_path(stroked=False, filled=True)
            elif op in (b"B", b"B*"):
                flush_path(stroked=True, filled=True)
            elif op in (b"b", b"b*"):
                if cur_point is not None and subpath_start is not None:
                    pending_segments.append((cur_point, subpath_start))
                flush_path(stroked=True, filled=True)
            elif op == b"n":
                clear_path()
        except (TypeError, ValueError):
            clear_path()

    def on_op_after(op: Any, args: Any, cm: Any, tm: Any) -> None:
        nonlocal last_draw_tm, last_draw_cm, last_draw_h_scale
        nonlocal moved_since_draw, left_line_since_draw, flushed_after_move
        if op == b"Do" and do_opened_form:
            # 그림의 Do까지 폼을 닫으면, 폼 안에서 그림 뒤에 나온 글자의 자리가 어긋난다.
            if do_opened_form.pop():
                form_stack.pop()
            return
        # pypdf는 줄을 옮긴 뒤 다음 글자를 그릴 때에야 앞줄을 visitor_text로 넘긴다. 새로 그린
        # 글자를 그리기 전에 기록하면 앞줄의 분할 힌트와 섞이므로, 다 그린 뒤에 기록한다.
        if op in _TEXT_SHOW_OPS and args:
            if not shown_runs:
                shown_runs.append(_ShownRun(after_flush=flushed_after_move))
            elif left_line_since_draw:
                # 다른 줄에 들렀다가 같은 줄로 돌아오면 pypdf는 두 자리의 글자를 이어서 넘긴다.
                shown_runs.append(_ShownRun(origin=(cm.copy(), tm.copy())))
            moved_since_draw = left_line_since_draw = flushed_after_move = False
            last_draw_tm = to_matrix6(tm)
            last_draw_cm = effective_cm(cm)
            last_draw_h_scale = h_scale_stack[-1] if h_scale_stack else 100.0
            shown = args[0] if op == b"TJ" else [args[-1]]
            if isinstance(shown, list):
                _record_text_show_splits(shown_runs[-1], shown)
            return
        if op in _TEXT_MOVE_OPS:
            moved_since_draw = True
        elif op in _TEXT_FLUSH_OPS and moved_since_draw:
            flushed_after_move = True
        # 같은 줄에서 Td/TD/Tm이 크게 수평 이동했는데 pypdf가 visitor_text를 플러시하지
        # 않았을 때(예: Word 표 셀 경계 점프), 새 절대 좌표를 분할/이동 힌트로 기록한다.
        if (
            op in _TEXT_MOVE_OPS
            and shown_runs
            and last_draw_tm is not None
            and last_draw_cm is not None
        ):
            new_tm = to_matrix6(tm)
            eff_cm = effective_cm(cm)
            old_trm = compose_matrix(last_draw_tm, last_draw_cm)
            new_trm = compose_matrix(new_tm, eff_cm)
            scale_y = math.hypot(new_trm[2], new_trm[3]) or 1.0
            eff_fs = max(4.0, last_draw_fs * scale_y)
            dx = new_trm[4] - old_trm[4]
            dy = abs(new_trm[5] - old_trm[5])
            if dy > last_draw_fs * scale_y * 0.8:
                left_line_since_draw = True
            elif not left_line_since_draw and op != b"T*" and dy <= max(2.5, eff_fs * 0.25):
                run = shown_runs[-1]
                if not run.nonspace_count and dx >= max(12.0, eff_fs * 1.1):
                    run.td_lead = (new_trm[4], new_trm[5])
                elif run.nonspace_count and dx >= max(24.0, eff_fs * 2.2):
                    run.td_jumps.append((run.nonspace_count, new_trm[4], new_trm[5]))

    _WINGDING_BULLETS = frozenset({"n", "l", "u", "v", "q", "p", "Ÿ", "Ø", "§", "¨", "ü", "þ", "w"})

    def _sanitize_pdf_text(raw_text: str, font_name: str) -> str:
        # NUL(\x00) 제거, 기타 비공백 제어문자는 U+FFFD(깨진 OCR 감지 유지),
        # HWP/Word PUA 불릿(\uf000~\uf0ff) 및 Wingdings 불릿 문자를 '• '로 정규화한다.
        lower_font = font_name.lower()
        is_dingbat = any(tok in lower_font for tok in ("wingding", "webding", "zapfdingbat"))
        if is_dingbat and len(raw_text.strip()) <= 2:
            stripped = raw_text.strip()
            if stripped in _WINGDING_BULLETS or any(0xF000 <= ord(c) <= 0xF0FF for c in stripped):
                return "• "

        out_chars: list[str] = []
        for ch in raw_text:
            code = ord(ch)
            if ch in ("\r", "\n"):
                continue
            if code == 0:
                continue
            if code < 32:
                if ch == "\t":
                    out_chars.append(" ")
                else:
                    out_chars.append("\ufffd")
                continue
            if 0xF000 <= code <= 0xF0FF:
                out_chars.append("• ")
                continue
            out_chars.append(ch)
        return "".join(out_chars)

    def _emit_single_span(
        piece: str,
        base_x: float,
        base_y: float,
        eff_size: float,
        scale_x: float,
        scale_y: float,
        orientation: int,
        font_name: str,
        font_dict: Any,
        is_bold: bool,
        is_italic: bool,
        *,
        allow_pen_advance: bool = True,
        tj_kern_em: float = 0.0,
    ) -> float:
        text_w = estimate_text_width(piece, eff_size, font_dict, width_cache=font_width_cache)
        if tj_kern_em != 0.0:
            text_w = max(eff_size * 0.25, text_w + tj_kern_em * eff_size)
        h_scale = last_draw_h_scale / 100.0
        if 0.1 <= h_scale <= 5.0 and abs(h_scale - 1.0) > 1e-4:
            text_w *= h_scale
        if scale_x > 1e-4 and scale_y > 1e-4:
            aspect = scale_x / scale_y
            if 0.2 <= aspect <= 5.0:
                text_w *= aspect

        ascent = eff_size * 0.82
        descent = eff_size * 0.18
        if orientation == 0:
            pdf_corners = [
                (base_x, base_y - descent),
                (base_x + text_w, base_y - descent),
                (base_x, base_y + ascent),
                (base_x + text_w, base_y + ascent),
            ]
        elif orientation == 90:
            pdf_corners = [
                (base_x - ascent, base_y),
                (base_x + descent, base_y),
                (base_x - ascent, base_y + text_w),
                (base_x + descent, base_y + text_w),
            ]
        elif orientation == 180:
            pdf_corners = [
                (base_x - text_w, base_y - ascent),
                (base_x, base_y - ascent),
                (base_x - text_w, base_y + descent),
                (base_x, base_y + descent),
            ]
        else:
            pdf_corners = [
                (base_x - descent, base_y - text_w),
                (base_x + ascent, base_y - text_w),
                (base_x - descent, base_y),
                (base_x + ascent, base_y),
            ]

        sx0, stop, sx1, sbot = coord.rect_from_points(pdf_corners)
        eff_orientation = (orientation + coord.rotation) % 360

        # 그림자·의사 볼드(미세 오프셋 중복 출력)는 펜 전진 보정 대신 즉시 교체
        is_faux_duplicate = (
            eff_orientation == 0
            and spans
            and spans[-1].orientation == 0
            and piece.strip()
            and spans[-1].text.strip() == piece.strip()
            and abs(eff_size - spans[-1].font_size)
            <= max(0.5, min(eff_size, spans[-1].font_size) * 0.08)
            and abs(stop - spans[-1].top) <= max(2.2, eff_size * 0.22)
            and abs(sx0 - spans[-1].x0) <= max(2.2, eff_size * 0.22)
        )
        if is_faux_duplicate:
            prev = spans[-1]
            spans[-1] = RawTextSpan(
                text=piece,
                x0=sx0,
                top=stop,
                x1=sx1,
                bottom=sbot,
                font_name=font_name,
                font_size=round(eff_size, 2),
                is_bold=prev.is_bold or is_bold,
                is_italic=prev.is_italic or is_italic,
                orientation=eff_orientation,
            )
            return text_w

        # pypdf는 같은 BT..ET 안에서 Tf(글꼴 전환)만 일어날 때 tm을 앞 스팬 폭만큼
        # 전진시키지 않아 같은 (x0, top)으로 보고한다. 직전 스팬과 좌표가 겹치면 펜 전진 보정.
        if (
            allow_pen_advance
            and eff_orientation == 0
            and spans
            and spans[-1].orientation == 0
            and abs(stop - spans[-1].top) <= max(2.5, eff_size * 0.25)
            and abs(sx0 - spans[-1].x0) <= 0.75
            and spans[-1].x1 > sx0
        ):
            span_w = max(0.5, sx1 - sx0)
            sx0 = spans[-1].x1
            sx1 = sx0 + span_w

        spans.append(
            RawTextSpan(
                text=piece,
                x0=sx0,
                top=stop,
                x1=sx1,
                bottom=sbot,
                font_name=font_name,
                font_size=round(eff_size, 2),
                is_bold=is_bold,
                is_italic=is_italic,
                orientation=eff_orientation,
            )
        )
        return text_w

    def _text_origin(cm: Any, tm: Any, font_size: float) -> tuple[float, float, float]:
        """글자를 그리기 시작한 자리의 (x, top, 글자 크기)를 구한다."""
        trm = compose_matrix(to_matrix6(tm), effective_cm(cm))
        scale_y = math.hypot(trm[2], trm[3])
        eff_fs = float(font_size) * (scale_y if scale_y > 1e-4 else 1.0)
        if eff_fs <= 0.5:
            eff_fs = max(1.0, float(font_size) if font_size else 10.0)
        x, top = coord.point(trm[4], trm[5] + eff_fs * 0.82)
        return x, top, eff_fs

    def _starts_after_gap(cm: Any, tm: Any, font_size: float) -> bool:
        """직전 스팬과 같은 줄에서, 그 끝과 떨어진 자리에 그리기 시작했는지 본다."""
        if not spans or spans[-1].orientation != 0 or spans[-1].text.endswith(" "):
            return False
        x, top, eff_fs = _text_origin(cm, tm, font_size)
        prev = spans[-1]
        return abs(top - prev.top) <= max(2.5, eff_fs * 0.3) and x > prev.x1 + eff_fs * 0.1

    def _keep_space_on_previous_span(cm: Any, tm: Any, font_size: float) -> None:
        """직전 스팬 바로 뒤의 공백을 그 스팬 글자 끝에 남긴다."""
        if not spans or spans[-1].orientation != 0 or spans[-1].text.endswith(" "):
            return
        x, top, eff_fs = _text_origin(cm, tm, font_size)
        prev = spans[-1]
        if abs(top - prev.top) <= max(2.5, eff_fs * 0.3) and (
            prev.x0 <= x <= prev.x1 + eff_fs * 0.8
        ):
            spans[-1] = replace(prev, text=prev.text + " ")

    def on_text(text: str, cm: Any, tm: Any, font_dict: Any, font_size: float) -> None:
        runs = shown_runs.copy() or [_ShownRun()]
        shown_runs.clear()
        if not text:
            return

        for piece, run in zip(_split_text_by_runs(text, runs, font_dict), runs, strict=False):
            run_cm, run_tm = run.origin or (cm, tm)
            _emit_run(piece, run, run_cm, run_tm, font_dict, font_size)

    def _emit_run(
        text: str, run: _ShownRun, cm: Any, tm: Any, font_dict: Any, font_size: float
    ) -> None:
        font_name = ""
        if font_dict is not None and hasattr(font_dict, "get"):
            bf = font_dict.get("/BaseFont")
            if bf is not None:
                font_name = str(bf).lstrip("/")

        cleaned = _sanitize_pdf_text(text, font_name)
        if not cleaned.strip():
            # 글꼴·굵기 전환 직전에 단독 공백(' ')만 분리 플러시된 경우 직전 스팬에 공백 힌트 보존
            if " " in cleaned:
                _keep_space_on_previous_span(cm, tm, font_size)
            return

        # pypdf는 같은 줄에서 떨어진 자리에 그린 글자 앞에 공백을 하나 붙인다. 그려지지 않은
        # 공백이라 폭에 넣지 않고, 단독 공백처럼 직전 스팬의 힌트로만 남긴다.
        if run.after_flush and cleaned.startswith(" ") and _starts_after_gap(cm, tm, font_size):
            _keep_space_on_previous_span(cm, tm, font_size)
            cleaned = cleaned[1:]

        eff_cm = effective_cm(cm)
        tm_mat = to_matrix6(tm)
        trm = compose_matrix(tm_mat, eff_cm)

        scale_y = math.hypot(trm[2], trm[3])
        scale_x = math.hypot(trm[0], trm[1])
        eff_size = float(font_size) * (scale_y if scale_y > 1e-4 else 1.0)
        if eff_size <= 0.5:
            eff_size = max(1.0, float(font_size) if font_size else 10.0)

        angle = math.degrees(math.atan2(trm[1], trm[0])) % 360.0
        orientation = int(round(angle / 90.0) * 90) % 360
        is_bold, is_italic = detect_font_style(font_name, font_dict)

        base_x, base_y = trm[4], trm[5]
        allow_pen = True

        # 0) 공백만 먼저 그린 뒤 Td로 다음 셀까지 점프해 실제 단어를 그린 경우(예: Word ' AI ')
        if orientation == 0 and run.td_lead is not None and run.td_lead[0] > base_x + 10.0:
            base_x, base_y = run.td_lead
            cleaned = cleaned.lstrip(" ")
            allow_pen = False

        # 1) Tc + TJ 대간격 점프로 합쳐진 다중 셀 문자열을 각 셀의 정확한 x 좌표로 분할
        body = cleaned.lstrip(" ")
        if orientation == 0 and (run.glyph_cuts or run.space_cuts) and body:
            valid_cuts: list[tuple[int, float]] = []
            nonspace_pos = [i for i, ch in enumerate(body) if ch != " "]
            if run.glyph_cuts and run.ascii_exact and len(nonspace_pos) == run.nonspace_count:
                for ns_idx, jump_em in run.glyph_cuts:
                    if 1 <= ns_idx < len(nonspace_pos):
                        valid_cuts.append((nonspace_pos[ns_idx - 1] + 1, jump_em))
            elif run.space_cuts and " " in body:
                space_positions = [i for i, ch in enumerate(body) if ch == " "]
                for sp_idx, jump_em in run.space_cuts:
                    if 0 <= sp_idx < len(space_positions):
                        valid_cuts.append((space_positions[sp_idx], jump_em))

            if valid_cuts:
                valid_cuts.sort(key=lambda item: item[0])
                cur_x = base_x
                start_i = 0
                # Tz 수평 축척은 글자 폭처럼 TJ 점프 거리에도 곱해진다.
                tc_scale = last_draw_h_scale / 100.0
                if not 0.1 <= tc_scale <= 5.0:
                    tc_scale = 1.0
                em_scale = (
                    eff_size
                    * (scale_x / scale_y if scale_x > 1e-4 and scale_y > 1e-4 else 1.0)
                    * tc_scale
                )
                for pos, jump_em in valid_cuts:
                    if pos < start_i:
                        continue
                    chunk = body[start_i:pos]
                    if chunk.strip():
                        w = _emit_single_span(
                            chunk,
                            cur_x,
                            base_y,
                            eff_size,
                            scale_x,
                            scale_y,
                            orientation,
                            font_name,
                            font_dict,
                            is_bold,
                            is_italic,
                            allow_pen_advance=(allow_pen and start_i == 0),
                        )
                        cur_x += w
                    cur_x += jump_em * em_scale
                    start_i = pos
                    while start_i < len(body) and body[start_i] == " ":
                        start_i += 1
                tail = body[start_i:]
                if tail.strip():
                    _emit_single_span(
                        tail,
                        cur_x,
                        base_y,
                        eff_size,
                        scale_x,
                        scale_y,
                        orientation,
                        font_name,
                        font_dict,
                        is_bold,
                        is_italic,
                        allow_pen_advance=False,
                    )
                return

        # 2) 같은 글꼴에서 Td/Tm 수평 대점프로 합쳐진 셀 문자열 분할(예: ' (1) AI ')
        td_jumps = [(cut, jx, jy) for cut, jx, jy in run.td_jumps if jx > base_x + 12.0]
        if orientation == 0 and td_jumps and len(cleaned.strip().split()) >= 2:
            body_td = cleaned.strip()
            nonspace_pos = [i for i, ch in enumerate(body_td) if ch != " "]
            # 점프한 자리까지 그린 글자 수로 나누면 여러 낱말인 셀도 제자리에 놓인다.
            if len(nonspace_pos) == run.nonspace_count:
                cuts: list[tuple[int, float, float]] = []
                for cut, jump_x, jump_y in td_jumps:
                    if 1 <= cut < len(nonspace_pos):
                        cuts.append((nonspace_pos[cut - 1] + 1, jump_x, jump_y))
                if cuts:
                    cuts.sort(key=lambda item: item[0])
                    cur_x, cur_y = base_x, base_y
                    start_i = 0
                    for pos, jump_x, jump_y in cuts:
                        if pos < start_i:
                            continue
                        chunk = body_td[start_i:pos].strip()
                        if chunk:
                            _emit_single_span(
                                chunk,
                                cur_x,
                                cur_y,
                                eff_size,
                                scale_x,
                                scale_y,
                                orientation,
                                font_name,
                                font_dict,
                                is_bold,
                                is_italic,
                                allow_pen_advance=(allow_pen and start_i == 0),
                            )
                        cur_x, cur_y = jump_x, jump_y
                        start_i = pos
                        while start_i < len(body_td) and body_td[start_i] == " ":
                            start_i += 1
                    tail = body_td[start_i:].strip()
                    if tail:
                        _emit_single_span(
                            tail,
                            cur_x,
                            cur_y,
                            eff_size,
                            scale_x,
                            scale_y,
                            orientation,
                            font_name,
                            font_dict,
                            is_bold,
                            is_italic,
                            allow_pen_advance=False,
                        )
                    return
            if len(td_jumps) == 1:
                jump_x, jump_y = td_jumps[0][1], td_jumps[0][2]
                tokens = body_td.split()
                left_txt = " ".join(tokens[:-1])
                right_txt = tokens[-1]
                _emit_single_span(
                    left_txt,
                    base_x,
                    base_y,
                    eff_size,
                    scale_x,
                    scale_y,
                    orientation,
                    font_name,
                    font_dict,
                    is_bold,
                    is_italic,
                    allow_pen_advance=allow_pen,
                )
                _emit_single_span(
                    right_txt,
                    jump_x,
                    jump_y,
                    eff_size,
                    scale_x,
                    scale_y,
                    orientation,
                    font_name,
                    font_dict,
                    is_bold,
                    is_italic,
                    allow_pen_advance=False,
                )
                return

        _emit_single_span(
            cleaned,
            base_x,
            base_y,
            eff_size,
            scale_x,
            scale_y,
            orientation,
            font_name,
            font_dict,
            is_bold,
            is_italic,
            allow_pen_advance=allow_pen,
            tj_kern_em=run.tj_kern_em,
        )

    page.extract_text(
        visitor_text=on_text,
        visitor_operand_before=on_op_before,
        visitor_operand_after=on_op_after,
    )

    if tiny_h_dots:
        stitched_h = _stitch_dotted_lines(tiny_h_dots, is_horizontal=True)
        if stitched_h:
            lines = [
                line
                for line in lines
                if not _line_is_covered_by_stitched(line, stitched_h, horizontal=True)
            ]
            lines.extend(stitched_h)
    if tiny_v_dots:
        stitched_v = _stitch_dotted_lines(tiny_v_dots, is_horizontal=False)
        if stitched_v:
            lines = [
                line
                for line in lines
                if not _line_is_covered_by_stitched(line, stitched_v, horizontal=False)
            ]
            lines.extend(stitched_v)
    spans = _deduplicate_shadow_spans(spans)

    return RawPageData(
        page=page_number,
        width=coord.page_w,
        height=coord.page_h,
        rotation=coord.rotation,
        spans=spans,
        lines=lines,
        rects=rects,
        curves=curves,
        images=images,
    )


def extract_pdf_document(
    source_path: Path,
    *,
    selected_pages: tuple[int, ...] | None = None,
) -> ExtractedPdfDocument:
    """PDF 파일을 열고 지정 페이지(기본 전체)의 원시 기하 데이터를 추출한다."""
    if not source_path.exists():
        raise ParserInputError(f"입력 PDF 파일을 찾을 수 없다: {source_path.name}")
    if not source_path.is_file():
        raise ParserInputError(f"입력 경로가 일반 파일이 아니다: {source_path.name}")

    size_bytes = source_path.stat().st_size
    if size_bytes == 0:
        raise ParserInputError("빈 PDF 파일이다(0바이트).")

    sha256 = _sha256_file(source_path)

    try:
        reader = pypdf.PdfReader(str(source_path), strict=False)
    except (PdfReadError, OSError, ValueError) as exc:
        raise ParserInputError(
            f"PDF 파일을 열 수 없다(손상되었거나 올바른 PDF가 아님): {type(exc).__name__}"
        ) from exc

    is_encrypted = bool(reader.is_encrypted)
    if is_encrypted:
        # 빈 암호(권한 잠금만 있는 PDF)는 자동 해제 시도
        try:
            decrypted = reader.decrypt("")
        except Exception as exc:
            raise ParserInputError(
                "암호화된 PDF 파일이다. 암호를 해제한 뒤 다시 입력해 달라."
            ) from exc
        if not decrypted:
            raise ParserInputError("암호로 보호된 PDF 파일이다. 암호를 해제한 뒤 다시 입력해 달라.")

    try:
        total_pages = len(reader.pages)
    except Exception as exc:
        raise ParserInputError("PDF 페이지 트리를 읽을 수 없다.") from exc

    if total_pages <= 0:
        raise ParserInputError("페이지가 없는 PDF 파일이다.")

    if selected_pages is not None:
        invalid = [p for p in selected_pages if p < 1 or p > total_pages]
        if invalid:
            raise ParserInputError(
                f"요청한 페이지 번호가 범위를 벗어났다(총 {total_pages}페이지): {invalid}"
            )
        target_pages = list(dict.fromkeys(selected_pages))
    else:
        target_pages = list(range(1, total_pages + 1))

    meta_raw = reader.metadata
    outline = _extract_outline(reader)
    metadata = DocumentMetadata(
        source_path=source_path.name,
        format=SourceFormat.PDF,
        file_size_bytes=size_bytes,
        sha256=sha256,
        page_count=total_pages,
        title=_safe_str(getattr(meta_raw, "title", None)) if meta_raw else None,
        author=_safe_str(getattr(meta_raw, "author", None)) if meta_raw else None,
        creator=_safe_str(getattr(meta_raw, "creator", None)) if meta_raw else None,
        producer=_safe_str(getattr(meta_raw, "producer", None)) if meta_raw else None,
        has_outline=bool(outline),
        is_encrypted=is_encrypted,
    )

    raw_pages, page_warnings = _extract_pages_tolerating_errors(reader, target_pages)

    return ExtractedPdfDocument(
        metadata=metadata,
        outline=outline,
        pages=raw_pages,
        warnings=page_warnings,
    )
