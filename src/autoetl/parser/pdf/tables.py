"""PDF 표 탐지 및 구조 보존 추출 엔진(3모드).

1. 격자형 표 (`ruled_table`): 가로·세로 테두리 선/사각형(얇은 채움 사각형 포함)에서
   교차 격자를 복원하고 내부 경계선 유무로 병합 셀(`row_span`/`col_span`)까지 판별한다.
2. 가로선 표 (`horizontal_ruled_table`): 세로선 없이 상단·헤더·하단 가로선만 있는
   재무제표·보고서·논문(booktabs) 양식에서 텍스트 열 정렬을 추론해 표를 복원한다.
3. 무선 표 (`borderless_table`): 선이 전혀 없지만 일관된 열 간격으로 정렬된 표를
   탐지하되, 2단 본문(다단 산문)과 혼동하지 않도록 밀도·셀 길이·수치 비율을 검증한다.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from dataclasses import dataclass
from itertools import pairwise

from autoetl.parser.contracts import ExtractedTable, ParseStrategy, TableCell
from autoetl.parser.pdf.geometry import (
    RawPageData,
    RawTextSpan,
    RawVectorRect,
    bbox_iou,
    make_bbox,
    rect_contains_center,
)
from autoetl.parser.pdf.layout import in_top_page_number_zone

# 전각 기호도 반각과 같은 수치 표기로 본다.
_NUMERIC_CELL_PREFIX_CHARS = frozenset("₩$€¥£+-±~≈(\uff0d\uff0b\uff04\uffe5\uffe1\uff5e\uff08")
_NUMERIC_CELL_BODY_CHARS = frozenset(",./:-%\uff0c\uff0e\uff0f\uff1a\uff0d\uff05")
_NUMERIC_CELL_TAIL_CHARS = frozenset("원개명건회배조억만천%)\uff05\uff09")
_CODE_CELL_RE = re.compile(r"^[A-Z0-9][A-Z0-9_\-./]{1,15}$")


def _numeric_cell_match_end(text: str) -> int | None:
    """Mirror the numeric-cell regex with a linear scan over disjoint character sets."""
    position = 0
    while position < len(text) and (
        text[position].isspace() or text[position] in _NUMERIC_CELL_PREFIX_CHARS
    ):
        position += 1
    if position == len(text) or not text[position].isdecimal():
        return None

    position += 1
    in_tail = False
    while position < len(text):
        char = text[position]
        if not in_tail and (char.isdecimal() or char.isspace() or char in _NUMERIC_CELL_BODY_CHARS):
            position += 1
            continue
        if char in _NUMERIC_CELL_TAIL_CHARS:
            in_tail = True
            position += 1
            continue
        # `$` accepts one final newline after the matched text.
        if in_tail and char == "\n" and position == len(text) - 1:
            return position
        return None
    return position


def _is_numeric_cell(text: str) -> bool:
    return _numeric_cell_match_end(text) is not None


# 첫 가로선 위 헤더 위치에서 쪽번호 후보로 제외된 칸 중 보호할 대상은 맨숫자(정수)뿐이다.
# `Page 1`·`- 1 -`·`1/5` 같은 꾸민 쪽번호 표기는 보호하지 않는다.
_HEADER_DIGIT_RE = re.compile(r"^\s*[0-9]+\s*$")
# 다른 표 가로선을 표 영역으로 소비했다고 보는 여유(pt). 보호 상자는 선 중심에서 이만큼
# 떨어진 경계까지만 덮어, 선 중심을 덮는 상자로 끼인 표의 줄이 사라지지 않게 한다.
_CONSUMED_LINE_MARGIN = 4.0


@dataclass(frozen=True)
class _HSeg:
    y: float
    x0: float
    x1: float
    # 테두리 사각형의 위/아래 변에서 나온 선분인지(같은 사각형의 두 변 쌍 판정용)
    from_rect: bool = False
    # 이 선분에 합쳐진 테두리 사각형의 위·아래 변 (위, 아래, x0, x1) 출처 목록.
    # 병합 뒤에도 어느 사각형의 변인지 남겨, 한 사각형의 두 변 쌍만 예외로 둔다.
    rect_edges: tuple[tuple[float, float, float, float], ...] = ()

    @property
    def length(self) -> float:
        return self.x1 - self.x0


@dataclass(frozen=True)
class _VSeg:
    x: float
    y0: float
    y1: float

    @property
    def length(self) -> float:
        return self.y1 - self.y0


@dataclass(frozen=True)
class TableDetectionResult:
    """한 페이지의 표 추출 결과와 점유 영역 정보."""

    tables: list[ExtractedTable]
    consumed_span_indices: frozenset[int]
    consumed_table_boxes: tuple[tuple[float, float, float, float], ...]


def _cluster_coords(values: list[float], tol: float = 2.5) -> list[float]:
    """허용 오차 안의 좌표를 평균값으로 군집화한다."""
    if not values:
        return []
    ordered = sorted(values)
    clusters: list[list[float]] = [[ordered[0]]]
    for val in ordered[1:]:
        if val - clusters[-1][-1] <= tol:
            clusters[-1].append(val)
        else:
            clusters.append([val])
    return [sum(c) / len(c) for c in clusters]


def _collapse_close_boundaries(values: list[float], min_gap: float = 6.0) -> list[float]:
    """글자가 들어갈 수 없을 만큼 가까운 격자 경계를 하나로 합친다.

    이중선 테두리는 두 선이 몇 pt 간격으로 나란히 그어지는데, 이를 각각 행·열 경계로
    삼으면 빈 행·빈 열이 하나씩 생긴다. 간격이 `min_gap`보다 작은 경계 묶음은 평균
    위치의 경계 하나로 합친다.
    """
    if not values:
        return []
    ordered = sorted(values)
    groups: list[list[float]] = [[ordered[0]]]
    for val in ordered[1:]:
        if val - groups[-1][-1] < min_gap:
            groups[-1].append(val)
        else:
            groups.append([val])
    return [sum(g) / len(g) for g in groups]


def _rect_edge_segments(rect: RawVectorRect) -> tuple[_HSeg, _HSeg]:
    """테두리 사각형의 위·아래 변을 원점 표시가 붙은 선분 쌍으로 만든다."""
    origin = (rect.top, rect.bottom, rect.x0, rect.x1)
    return (
        _HSeg(y=rect.top, x0=rect.x0, x1=rect.x1, from_rect=True, rect_edges=(origin,)),
        _HSeg(y=rect.bottom, x0=rect.x0, x1=rect.x1, from_rect=True, rect_edges=(origin,)),
    )


def _merge_h_segments_pass(
    raw_segs: list[_HSeg], y_tol: float, x_gap: float
) -> list[tuple[_HSeg, bool]]:
    """허용 오차로 y 군집을 만들고 같은 군집 안에서 x 간격으로 선분을 이어 붙인다.

    반환값의 불리언은 나온 선분이 테두리 사각형의 변을 포함하는지(사각형 출처 구분용)다.
    """
    if not raw_segs:
        return []
    ys = _cluster_coords([s.y for s in raw_segs], tol=y_tol)
    buckets: dict[int, list[_HSeg]] = {i: [] for i in range(len(ys))}
    for seg in raw_segs:
        best_i = min(range(len(ys)), key=lambda i: abs(ys[i] - seg.y))
        buckets[best_i].append(seg)

    merged: list[tuple[_HSeg, bool]] = []
    for i, group in buckets.items():
        if not group:
            continue
        group.sort(key=lambda s: s.x0)
        cur_x0, cur_x1 = group[0].x0, group[0].x1
        cur_from_rect = group[0].from_rect
        cur_edges = list(group[0].rect_edges)
        for seg in group[1:]:
            if seg.x0 <= cur_x1 + x_gap:
                cur_x1 = max(cur_x1, seg.x1)
                cur_from_rect = cur_from_rect or seg.from_rect
                cur_edges.extend(e for e in seg.rect_edges if e not in cur_edges)
            else:
                if cur_x1 - cur_x0 >= 10.0:
                    merged.append(
                        (
                            _HSeg(
                                y=ys[i],
                                x0=cur_x0,
                                x1=cur_x1,
                                from_rect=cur_from_rect,
                                rect_edges=tuple(cur_edges),
                            ),
                            cur_from_rect,
                        )
                    )
                cur_x0, cur_x1 = seg.x0, seg.x1
                cur_from_rect = seg.from_rect
                cur_edges = list(seg.rect_edges)
        if cur_x1 - cur_x0 >= 10.0:
            merged.append(
                (
                    _HSeg(
                        y=ys[i],
                        x0=cur_x0,
                        x1=cur_x1,
                        from_rect=cur_from_rect,
                        rect_edges=tuple(cur_edges),
                    ),
                    cur_from_rect,
                )
            )
    return merged


def _merge_h_segments(raw_segs: list[_HSeg], y_tol: float = 2.5, x_gap: float = 3.0) -> list[_HSeg]:
    return [seg for seg, _ in _merge_h_segments_pass(raw_segs, y_tol, x_gap)]


def _merge_v_segments(raw_segs: list[_VSeg], x_tol: float = 2.5, y_gap: float = 3.0) -> list[_VSeg]:
    if not raw_segs:
        return []
    xs = _cluster_coords([s.x for s in raw_segs], tol=x_tol)
    buckets: dict[int, list[_VSeg]] = {i: [] for i in range(len(xs))}
    for seg in raw_segs:
        best_i = min(range(len(xs)), key=lambda i: abs(xs[i] - seg.x))
        buckets[best_i].append(seg)

    merged: list[_VSeg] = []
    for i, group in buckets.items():
        if not group:
            continue
        group.sort(key=lambda s: s.y0)
        cur_y0, cur_y1 = group[0].y0, group[0].y1
        for seg in group[1:]:
            if seg.y0 <= cur_y1 + y_gap:
                cur_y1 = max(cur_y1, seg.y1)
            else:
                if cur_y1 - cur_y0 >= 8.0:
                    merged.append(_VSeg(x=xs[i], y0=cur_y0, y1=cur_y1))
                cur_y0, cur_y1 = seg.y0, seg.y1
        if cur_y1 - cur_y0 >= 8.0:
            merged.append(_VSeg(x=xs[i], y0=cur_y0, y1=cur_y1))
    return merged


def _collect_axis_segments(
    page: RawPageData,
) -> tuple[list[_HSeg], list[_VSeg], list[_HSeg]]:
    """페이지의 직선·사각형(얇은 채움 선 포함)에서 수평·수직 선분을 수집한다.

    세 번째 반환값은 테두리 사각형의 위·아래 변 전체를 합친 `from_rect` 선분으로, 사각형
    하나가 만든 가로선 쌍을 다른 표의 선 군집과 구분하는 데 쓴다.
    """
    h_raw: list[_HSeg] = []
    v_raw: list[_VSeg] = []
    rect_edges_raw: list[_HSeg] = []

    for ln in page.lines:
        if ln.is_horizontal:
            y_mid = (ln.top + ln.bottom) / 2.0
            h_raw.append(_HSeg(y=y_mid, x0=ln.x0, x1=ln.x1))
        elif ln.is_vertical:
            x_mid = (ln.x0 + ln.x1) / 2.0
            v_raw.append(_VSeg(x=x_mid, y0=ln.top, y1=ln.bottom))

    page_area = page.width * page.height
    for rect in page.rects:
        # 페이지 전체를 덮는 외곽 프레임은 제외
        if rect.area > page_area * 0.85:
            continue
        # 얇은 채움 사각형은 테두리 선으로 취급(Word/Excel/Chrome PDF 흔한 패턴)
        if rect.is_filled and rect.height <= 3.2 and rect.width >= 12.0:
            h_raw.append(_HSeg(y=(rect.top + rect.bottom) / 2.0, x0=rect.x0, x1=rect.x1))
            continue
        if rect.is_filled and rect.width <= 3.2 and rect.height >= 10.0:
            v_raw.append(_VSeg(x=(rect.x0 + rect.x1) / 2.0, y0=rect.top, y1=rect.bottom))
            continue
        if rect.is_stroked and rect.width >= 8.0 and rect.height >= 8.0:
            top_edge, bottom_edge = _rect_edge_segments(rect)
            h_raw.extend((top_edge, bottom_edge))
            rect_edges_raw.extend((top_edge, bottom_edge))
            v_raw.append(_VSeg(x=rect.x0, y0=rect.top, y1=rect.bottom))
            v_raw.append(_VSeg(x=rect.x1, y0=rect.top, y1=rect.bottom))

    rect_edges = _merge_h_segments(rect_edges_raw)
    return _merge_h_segments(h_raw), _merge_v_segments(v_raw), rect_edges


def _segments_intersect(h: _HSeg, v: _VSeg, tol: float = 3.5) -> bool:
    return (h.x0 - tol <= v.x <= h.x1 + tol) and (v.y0 - tol <= h.y <= v.y1 + tol)


def _join_spans_text(spans: list[RawTextSpan]) -> str:
    """셀 안의 텍스트 스팬들을 줄 단위로 정렬해 읽기 자연스럽게 합친다."""
    if not spans:
        return ""
    ordered = sorted(spans, key=lambda s: (round(s.y_center / 3.0), s.x0))
    lines: list[list[RawTextSpan]] = []
    for sp in ordered:
        if not lines:
            lines.append([sp])
            continue
        prev = lines[-1]
        ref_y = sum(s.y_center for s in prev) / len(prev)
        ref_h = max(s.font_size for s in prev)
        if abs(sp.y_center - ref_y) <= max(3.5, ref_h * 0.55):
            prev.append(sp)
        else:
            lines.append([sp])

    rendered_lines: list[str] = []
    for line in lines:
        line.sort(key=lambda s: s.x0)
        parts: list[str] = [line[0].text.strip()]
        for prev_sp, cur_sp in pairwise(line):
            gap = cur_sp.x0 - prev_sp.x1
            cur_txt = cur_sp.text.strip()
            if not cur_txt:
                continue
            # 줄바꿈 없는 공백·전각 공백 같은 특수 공백도 낱말 사이 띄움으로 본다.
            has_explicit_space = prev_sp.text[-1:].isspace() or cur_sp.text[:1].isspace()
            if has_explicit_space or gap > max(1.5, cur_sp.font_size * 0.18):
                parts.append(" " + cur_txt)
            else:
                parts.append(cur_txt)
        joined = "".join(parts).strip()
        if joined:
            rendered_lines.append(joined)
    return " ".join(rendered_lines).strip()


def _has_v_border(
    v_segs: list[_VSeg], x: float, y0: float, y1: float, *, x_tol: float = 3.5
) -> bool:
    span = max(1.0, y1 - y0)
    covered = 0.0
    for v in v_segs:
        if abs(v.x - x) <= x_tol:
            ov = min(v.y1, y1) - max(v.y0, y0)
            if ov > 0.0:
                covered += ov
    return covered >= span * 0.55


def _has_h_border(
    h_segs: list[_HSeg], y: float, x0: float, x1: float, *, y_tol: float = 3.5
) -> bool:
    span = max(1.0, x1 - x0)
    covered = 0.0
    for h in h_segs:
        if abs(h.y - y) <= y_tol:
            ov = min(h.x1, x1) - max(h.x0, x0)
            if ov > 0.0:
                covered += ov
    return covered >= span * 0.55


def _is_near_white(rgb: tuple[float, float, float] | None) -> bool:
    if rgb is None:
        return False
    return rgb[0] >= 0.96 and rgb[1] >= 0.96 and rgb[2] >= 0.96


def _same_fill_color(
    c0: tuple[float, float, float] | None,
    c1: tuple[float, float, float] | None,
) -> bool:
    if c0 is None or c1 is None:
        return True
    return all(abs(a - b) <= 0.05 for a, b in zip(c0, c1, strict=True))


def _infer_header_row_count(
    rows: list[list[str]],
    row_bold_ratios: list[float],
    row_shaded: list[bool],
    row_fill_colors: list[tuple[float, float, float] | None] | None = None,
) -> int:
    """표의 상단 헤더 행 수(0~2)를 굵기·음영·색상 일관성·수치 패턴 변화로 추론한다."""
    if len(rows) <= 1:
        return 0

    first_non_empty = [c for c in rows[0] if c.strip()]
    second_non_empty = [c for c in rows[1] if c.strip()]
    first_num = sum(1 for c in first_non_empty if _is_numeric_cell(c.strip()))
    second_num = sum(1 for c in second_non_empty if _is_numeric_cell(c.strip()))

    if row_shaded and row_shaded[0]:
        if len(rows) > 2 and row_shaded[1]:
            # 2행 헤더 승격은 아래 4가지 안전 조건을 모두 통과할 때만 허용한다(첫 행 누락 차단):
            # 1) 본문(3행 이후)에 교대 음영(zebra)/배경 채움이 없어야 함
            # 2) 1행과 2행의 배경색이 서로 다른 색(예: 진한 헤더 vs 연한 데이터 줄)이 아니어야 함
            # 3) 1행은 순수 텍스트인데 2행에 수치 데이터(매출·건수 등)가 나오면 2행은 데이터 행
            # 4) 1행만 굵게(>=0.6) 강조되고 2행은 일반체(<0.5)이면 2행은 데이터 행
            body_shaded = any(row_shaded[2:])
            same_color = True
            if row_fill_colors is not None and len(row_fill_colors) >= 2:
                same_color = _same_fill_color(row_fill_colors[0], row_fill_colors[1])
            second_looks_numeric = first_num == 0 and second_num >= 1
            bold_drops_to_body = (
                len(row_bold_ratios) >= 2 and row_bold_ratios[0] >= 0.6 and row_bold_ratios[1] < 0.5
            )
            if (
                not body_shaded
                and same_color
                and not second_looks_numeric
                and not bold_drops_to_body
            ):
                return 2
        return 1
    if (
        row_bold_ratios
        and row_bold_ratios[0] >= 0.6
        and (len(row_bold_ratios) == 1 or row_bold_ratios[1] < 0.5)
    ):
        return 1

    # 첫 행은 비수치(레이블)이고 둘째 행부터 수치/코드가 나오면 1행 헤더
    if first_non_empty and second_non_empty and first_num == 0 and second_num >= 1:
        return 1
    return 1 if first_non_empty else 0


def _is_rect_box_pair(a: _HSeg, b: _HSeg, v_segs: list[_VSeg]) -> bool:
    """두 가로선이 한 테두리 사각형의 위·아래 변 쌍인지 판정한다.

    두 선이 같은 테두리 사각형의 위·아래 변이고 x 범위가 같은데, 그 사이 두 끝을 잇는
    세로선이 있으면 같은 사각형의 위·아래 변이다. 테두리 상자 하나(서명란·체크박스 등)는
    다른 표의 선 군집이 아니다. 서로 다른 사각형의 변끼리 짝지어지면(세로로 맞붙은 안쪽
    표의 위·아래 변 등) 사각형으로 보지 않는다.

    같은 사각형인지는 병합 y 값이 아니라 두 선이 공유하는 사각형 출처(`rect_edges`)로
    판정한다. 선 병합이 y 군집의 평균을 쓰면 사각형 위 변(예: 260)이 다른 선(262·264 등)과
    합쳐져 264가 될 수 있어, y 허용 오차(2.5pt)로만 보면 한 사각형의 두 변 쌍을 놓친다.
    """
    tol = 2.5
    if abs(a.x0 - b.x0) > tol or abs(a.x1 - b.x1) > tol:
        return False
    y0, y1 = min(a.y, b.y), max(a.y, b.y)
    origins = {
        r
        for r in a.rect_edges
        if max(r[0], r[1]) - min(r[0], r[1]) >= 8.0
        and abs(r[2] - a.x0) <= tol
        and abs(r[3] - a.x1) <= tol
    } & set(b.rect_edges)
    if not origins:
        return False
    return all(_has_v_border(v_segs, x, y0, y1, x_tol=4.0) for x in (a.x0, a.x1))


def _is_other_table_cluster(lines: list[_HSeg], *, v_segs: list[_VSeg] | None = None) -> bool:
    """격자 소속이 아닌 가로선 묶음이 다른 표의 선 군집으로 볼 만한지 판정한다.

    x 범위가 (짧은 선의 70% 이상) 겹치고 8pt 이상 떨어진 가로선 2개 이상이어야 한다.
    외톨이 구분선이나 테두리 상자 가장자리 하나(같은 사각형의 위·아래 변 쌍)만으로는 보호
    영역 좁히기를 촉발하지 않는다(그렇게 하면 가운데 열의 제외 칸이 보호를 잃는다). 맞붙은
    사각형의 경계선이 하나로 합쳐진 경우처럼 한 사각형이 두 선의 사이를 채우면 두 선은
    그 사각형 하나로 묶이지 않는다.
    """
    if len(lines) < 2:
        return False
    ordered = sorted(lines, key=lambda h: h.y)
    for i, a in enumerate(ordered):
        for j in range(i + 1, len(ordered)):
            b = ordered[j]
            if b.y - a.y < 8.0:
                continue
            ov = min(a.x1, b.x1) - max(a.x0, b.x0)
            if ov < min(a.length, b.length) * 0.7:
                continue
            if not _is_rect_box_pair(a, b, v_segs or []):
                return True
            # 사이에 끼었으면서 a·b의 x 범위와 겹치는 선이 있으면 a·b가 인접하지 않아
            # 한 사각형의 위·아래 변 쌍이 아니다. x 범위 밖의 선은 사각형 사이를 채우지
            # 않으므로 두 변의 인접성은 유지된다.
            ov_x0 = max(a.x0, b.x0)
            ov_x1 = min(a.x1, b.x1)
            if ov_x1 > ov_x0 and any(
                a.y < m.y < b.y and min(m.x1, ov_x1) - max(m.x0, ov_x0) > 0.0
                for m in ordered[i + 1 : j]
            ):
                return True
    return False


def _grid_cell_box_for_span(
    sp: RawTextSpan,
    boundaries_x: list[float],
    ys: list[float],
) -> tuple[float, float, float, float] | None:
    """스팬이 속한 격자 행 띠x열 구간 상자를 찾는다(좁은 날개·가운데 열 제외 칸 보호용)."""
    cx = sp.x_center
    col: tuple[float, float] | None = None
    for x0, x1 in pairwise(boundaries_x):
        if x1 > x0 and x0 - 2.0 <= cx <= x1 + 2.0:
            col = (x0, x1)
            break
    if col is None:
        return None
    cy = sp.y_center
    for y0, y1 in pairwise(ys):
        if y0 - 2.0 <= cy <= y1 + 2.0:
            return (col[0], y0, col[1], y1)
    return None


def _clipped_cell_guard_box(
    sp: RawTextSpan,
    cell_box: tuple[float, float, float, float],
    other_lines: list[_HSeg],
    same_row_spans: list[RawTextSpan] | None = None,
) -> tuple[float, float, float, float]:
    """칸 상자 안의 다른 표 가로선을 피해 칸 중심만 덮는 작은 보호 상자를 만든다.

    칸 중심 아래·위에서 가장 가까운 가로선(칸을 가로지르는 선은 제외) 사이로 행 띠를
    자른다. 띠의 위·아래 경계는 가로선 중심에서 소비 판정 여유(_CONSUMED_LINE_MARGIN)만큼
    안쪽으로 두어, 경계가 선 y와 같아 `covers_line_center`가 늘 참이 되는 일을 없앤다.
    `same_row_spans`가 있으면 칸과 한 줄로 합쳐지는 이웃까지 상자를 가로로 넓혀, 합쳐진
    줄 중심이 칸 밖에 있어도 보호를 잃지 않게 한다. 자를 가로선이 없으면 칸 자기 영역만
    보호한다.
    """
    cy = sp.y_center
    spans_line = [
        h.x0 - 2.0 <= sp.x_center <= h.x1 + 2.0 and sp.top - 2.0 <= h.y <= sp.bottom + 2.0
        for h in other_lines
    ]
    crossing = [h for h, hit in zip(other_lines, spans_line, strict=True) if hit]
    above = [h.y for h in other_lines if h.y <= cy and h not in crossing]
    below = [h.y for h in other_lines if h.y >= cy and h not in crossing]
    top_limit = max(above) + _CONSUMED_LINE_MARGIN if above else sp.top
    bottom_limit = min(below) - _CONSUMED_LINE_MARGIN if below else sp.bottom
    inset = (cell_box[0], top_limit, cell_box[2], bottom_limit)
    fits_band = (
        inset[1] <= inset[3]
        and inset[1] - 1.0 <= cy <= inset[3] + 1.0
        and not any(inset[1] - 1.0 <= h.y <= inset[3] + 1.0 for h in other_lines)
    )
    if fits_band:
        # 띠가 너무 낮아 칸이 한 줄로 합쳐진 이웃까지 덮지 못하면, 칸과 같은 줄 이웃의 가로
        # 범위로 상자를 넓혀 합쳐진 줄 중심을 덮되 세로로는 다른 표 가로선을 피한다.
        line_x0, line_x1 = _same_row_extent(sp, sp.x0, sp.x1, same_row_spans)
        widened = (line_x0, inset[1], line_x1, inset[3])
        line_center = (line_x0 + line_x1) / 2.0
        # 세로 중심(cy)은 `fits_band`에서 이미 띠 안(`inset[1]-1.0 <= cy <= inset[3]+1.0`)으로
        # 확인했고 띠 위·아래 경계는 넓히기 전후가 같으므로 다시 비교하지 않는다.
        if widened[0] - 1.0 <= line_center <= widened[2] + 1.0:
            return widened
        return inset
    # 띠를 자를 수 없으면 칸 상자 그대로 다른 표 가로선의 중심을 덮지 않을 때만 칸 상자를 쓴다.
    if not any(
        cell_box[0] <= (h.x0 + h.x1) / 2.0 <= cell_box[2]
        and cell_box[1] - 1.0 <= h.y <= cell_box[3] + 1.0
        for h in other_lines
    ):
        return cell_box
    return (sp.x0, sp.top, sp.x1, sp.bottom)


def _detect_ruled_grid_tables(
    page: RawPageData,
    h_segs: list[_HSeg],
    v_segs: list[_VSeg],
    excluded_span_indices: set[int],
    next_index: int,
) -> tuple[
    list[ExtractedTable],
    set[int],
    list[tuple[float, float, float, float]],
    set[_HSeg],
    list[tuple[float, float, float, float]],
    dict[_HSeg, int],
]:
    """교차하는 가로·세로 선분 연결 요소에서 격자형 표(병합 셀 포함)를 추출한다.

    세 번째 반환값은 글자 보호 상자, 다섯 번째는 그중 실제 표 영역만 모은 목록이다.
    가로선 표 탐지는 표 영역만 점유 영역으로 보고, 보호 상자는 자기 표 선 중심을 덮지
    않아 안쪽 표 선 후보를 걸러내지 않는다. 네 번째 반환값은 보호 영역으로 남긴 거절된
    열린 격자 자신의 가로선 집합으로, 가로선 표 탐지에서 이 선들이 안쪽 표 선과 묶이지
    않도록 후보에서 제외하는 데 쓴다. 여섯 번째는 다른 표 선이 없어 가로선 표 후보로
    남겨 둔 거절된 두 선 격자의 가로선을 격자(연결 요소) 식별자에 대응시킨 사전이다.
    가로선 표 탐지에서 복원 후보선이 다른 격자나 일반 표 선과 한 그룹으로 묶이지 않게
    하는 데 쓴다.
    """
    if len(h_segs) < 2 or len(v_segs) < 2:
        return [], set(), [], set(), [], {}

    n_h = len(h_segs)
    n_total = n_h + len(v_segs)
    parent = list(range(n_total))

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for hi, h in enumerate(h_segs):
        for vi, v in enumerate(v_segs):
            if _segments_intersect(h, v):
                union(hi, n_h + vi)

    comp_h: dict[int, list[_HSeg]] = {}
    comp_v: dict[int, list[_VSeg]] = {}
    for hi, h in enumerate(h_segs):
        comp_h.setdefault(find(hi), []).append(h)
    for vi, v in enumerate(v_segs):
        comp_v.setdefault(find(n_h + vi), []).append(v)

    tables: list[ExtractedTable] = []
    used_spans: set[int] = set()
    used_boxes: list[tuple[float, float, float, float]] = []
    rejected_h_lines: set[_HSeg] = set()
    # 복원 후보선 -> 격자 식별자. 같은 두 선 격자의 선끼리만 한 표로 묶기 위해 출처를 남긴다.
    recoverable_h_lines: dict[_HSeg, int] = {}
    next_recoverable_grid = 0
    occupied_table_boxes: list[tuple[float, float, float, float]] = []

    components: list[tuple[float, float, list[_HSeg], list[_VSeg]]] = []
    for root, hs in comp_h.items():
        vs = comp_v.get(root, [])
        if len(hs) < 2 or len(vs) < 1:
            continue
        ys = _cluster_coords([s.y for s in hs], tol=3.0)
        xs = _cluster_coords([s.x for s in vs], tol=3.0)
        # 2행 미만이면 표로 만들지 않지만, 격자 소속이 아닌 선이 들어 있을 수 있어 보호
        # 영역 좁히기 판정을 위해 컴포넌트는 남긴다.
        components.append((ys[0], xs[0], hs, vs))

    components.sort(key=lambda c: (c[0], c[1]))
    shaded_rects = [
        r
        for r in page.rects
        if r.is_filled and r.width >= 15.0 and r.height >= 8.0 and not _is_near_white(r.fill_color)
    ]

    for _, _, hs, vs in components:
        ys = _collapse_close_boundaries(_cluster_coords([s.y for s in hs], tol=3.0))
        xs = _collapse_close_boundaries(_cluster_coords([s.x for s in vs], tol=3.0))

        # 세로 외곽선이 생략된 좌·우 끝 열(열린 표: 가로선이 세로선 바깥까지 뻗음) 복원
        min_hx0 = min(h.x0 for h in hs)
        max_hx1 = max(h.x1 for h in hs)
        if xs[0] - min_hx0 >= 25.0:
            left_wing = (min_hx0, ys[0], xs[0], ys[-1])
            if any(
                idx not in excluded_span_indices
                and idx not in used_spans
                and rect_contains_center(left_wing, (sp.x0, sp.top, sp.x1, sp.bottom), margin=2.0)
                for idx, sp in enumerate(page.spans)
            ):
                xs = [min_hx0, *xs]
        if max_hx1 - xs[-1] >= 25.0:
            right_wing = (xs[-1], ys[0], max_hx1, ys[-1])
            if any(
                idx not in excluded_span_indices
                and idx not in used_spans
                and rect_contains_center(right_wing, (sp.x0, sp.top, sp.x1, sp.bottom), margin=2.0)
                for idx, sp in enumerate(page.spans)
            ):
                xs = [*xs, max_hx1]

        n_rows = len(ys) - 1
        n_cols = len(xs) - 1
        if n_rows < 2 or n_cols < 2:
            # 열린 격자(세로 외곽선 생략)의 좌·우 끝 열 복원이 그 열 스팬 전부의 확실한
            # 머리글/바닥글(쪽번호성) 제외로 실패한 경우에만 영역을 보호에 남긴다. 영역이
            # 사라지면 그 안의 쪽번호성 숫자 행이 머리글/바닥글 판정에서 삭제된다. 제외된
            # 스팬이 없는(복원 실패가 아닌) 영역은 기존처럼 건너뛴다.
            left_guard = (min_hx0, ys[0], xs[0], ys[-1]) if xs[0] - min_hx0 >= 25.0 else None
            right_guard = (xs[-1], ys[0], max_hx1, ys[-1]) if max_hx1 - xs[-1] >= 25.0 else None

            def wing_excluded(wing: tuple[float, float, float, float] | None) -> bool:
                return wing is not None and any(
                    idx in excluded_span_indices
                    and rect_contains_center(wing, (sp.x0, sp.top, sp.x1, sp.bottom), margin=2.0)
                    for idx, sp in enumerate(page.spans)
                )

            left_failed = wing_excluded(left_guard)
            right_failed = wing_excluded(right_guard)
            if left_failed or right_failed:
                wing_box = (min_hx0, ys[0], max_hx1, ys[-1])
                # 이 격자 소속이 아닌 가로선 중 격자 영역 안에 세로로 끼인 것들.
                other_lines = [
                    h
                    for h in h_segs
                    if h not in hs
                    and wing_box[0] - 4.0 <= (h.x0 + h.x1) / 2.0 <= wing_box[2] + 4.0
                    and wing_box[1] - 4.0 <= h.y <= wing_box[3] + 4.0
                ]
                # 다른 표의 선 묶음으로 볼 만할 때만(겹치는 x 범위의 2개 이상 가로선)
                # 보호 영역을 좁힌다. 외톨이 구분선·테두리 상자 하나로는 좁히지
                # 않아, 가운데 열의 제외 칸이 보호를 잃고 삭제되는 일을 막는다.
                # 세로로 맞붙은 테두리 사각형 두 개(안쪽 표)는 사각형 출처가 달라 한 사각형의
                # 변 쌍으로 걸러지지 않으므로 선 군집으로 판정된다.
                other_cluster = _is_other_table_cluster(other_lines, v_segs=v_segs)
                if other_cluster:
                    wing_guards = [
                        g
                        for g, failed in ((left_guard, left_failed), (right_guard, right_failed))
                        if failed and g is not None
                    ]
                    used_boxes.extend(wing_guards)
                    # 날개 보호 상자로 덮이지 않는 제외 칸(가운데 열·25pt 미만 좁은 날개)도
                    # 행 띠x열 구간 상자로 보호한다. 칸 상자가 끼인 표 가로선의 중심을
                    # 덮으면 끼인 표 탐지를 가로막으므로, 그 경우 상자를 가로선 사이로 잘라
                    # 칸 중심을 덮게 한다(칸이 지워지는 일을 막는다).
                    boundaries_x = sorted({min_hx0, *xs, max_hx1})
                    for idx, sp in enumerate(page.spans):
                        if idx not in excluded_span_indices:
                            continue
                        sp_box = (sp.x0, sp.top, sp.x1, sp.bottom)
                        if not rect_contains_center(wing_box, sp_box, margin=2.0):
                            continue
                        if any(rect_contains_center(g, sp_box, margin=2.0) for g in wing_guards):
                            continue
                        cell_box = _grid_cell_box_for_span(sp, boundaries_x, ys)
                        if cell_box is None:
                            continue
                        if any(
                            rect_contains_center(cell_box, (h.x0, h.y, h.x1, h.y), margin=2.0)
                            for h in other_lines
                        ):
                            cell_box = _clipped_cell_guard_box(
                                sp, cell_box, other_lines, same_row_spans=page.spans
                            )
                        used_boxes.append(cell_box)
                else:
                    used_boxes.append(wing_box)
                # 거절된 격자 자신의 가로선은 보호 영역을 좁혔는지와 무관하게 가로선 표
                # 후보에서 제외해, 안쪽 표 선과 묶여 안쪽 표 영역이 너무 넓어지지 않게 한다.
                # 다만 다른 표 선이 전혀 없고 행이 하나뿐인 두 선 격자는 그 두 선 자체가
                # 가로선 표의 경계이므로 후보로 남겨 두어 두 본문 행을 잃지 않게 한다. 이때도
                # 전체 폭 날개 보호 상자는 글자 보호용으로만 쓰고 점유 IoU에는 넘기지 않는다.
                if other_cluster or n_rows >= 2:
                    rejected_h_lines.update(hs)
                else:
                    next_recoverable_grid += 1
                    for h in hs:
                        recoverable_h_lines[h] = next_recoverable_grid
            continue

        tx0, ttop, tx1, tbot = xs[0], ys[0], xs[-1], ys[-1]
        table_width = max(1.0, tx1 - tx0)
        table_height = max(1.0, tbot - ttop)

        # 배경색이 다른 행 밴드(예: 흰 행과 연녹색 소계 행 사이에 테두리선이 생략된 한컴/엑셀 표)의
        # 수평 경계를 복원해 행 경계와 음영 판정을 정확히 맞춘다.
        eff_hs = list(hs)
        table_shaded = [
            sr
            for sr in shaded_rects
            if sr.height < table_height * 0.75
            and sr.x0 >= tx0 - 4.0
            and sr.x1 <= tx1 + 4.0
            and sr.top >= ttop - 4.0
            and sr.bottom <= tbot + 4.0
        ]
        if table_shaded:
            edge_ys = _cluster_coords(
                [val for sr in table_shaded for val in (sr.top, sr.bottom)],
                tol=2.5,
            )
            added_shaded_h = False
            for cy in edge_ys:
                if any(abs(cy - existing_y) <= 3.0 for existing_y in ys):
                    continue
                ivs = sorted(
                    (max(tx0, sr.x0), min(tx1, sr.x1))
                    for sr in table_shaded
                    if (abs(sr.top - cy) <= 2.5 or abs(sr.bottom - cy) <= 2.5)
                    and min(tx1, sr.x1) > max(tx0, sr.x0)
                )
                if not ivs:
                    continue
                merged_ivs: list[tuple[float, float]] = [ivs[0]]
                for ix0, ix1 in ivs[1:]:
                    px0, px1 = merged_ivs[-1]
                    if ix0 <= px1 + 3.0:
                        merged_ivs[-1] = (px0, max(px1, ix1))
                    else:
                        merged_ivs.append((ix0, ix1))
                covered = sum(ix1 - ix0 for ix0, ix1 in merged_ivs)
                if covered >= table_width * 0.60:
                    for ix0, ix1 in merged_ivs:
                        if ix1 - ix0 >= 10.0:
                            eff_hs.append(_HSeg(y=cy, x0=ix0, x1=ix1))
                            added_shaded_h = True
            if added_shaded_h:
                ys = _collapse_close_boundaries(_cluster_coords([s.y for s in eff_hs], tol=3.0))
                n_rows = len(ys) - 1
                ttop, tbot = ys[0], ys[-1]
                table_height = max(1.0, tbot - ttop)

        tbox = (tx0, ttop, tx1, tbot)

        # 이 표 영역 안의 텍스트 스팬 수집
        in_table_indices = [
            idx
            for idx, sp in enumerate(page.spans)
            if idx not in excluded_span_indices
            and idx not in used_spans
            and rect_contains_center(tbox, (sp.x0, sp.top, sp.x1, sp.bottom), margin=2.0)
        ]
        if not in_table_indices:
            # 표 안 텍스트가 전부 확실한 머리글/바닥글로 제외됐더라도 격자 영역 자체는 남긴다.
            # 영역이 사라지면 그 안의 쪽번호성 숫자 행이 머리글/바닥글 판정에서 삭제된다.
            if any(
                idx in excluded_span_indices
                and rect_contains_center(tbox, (sp.x0, sp.top, sp.x1, sp.bottom), margin=2.0)
                for idx, sp in enumerate(page.spans)
            ):
                used_boxes.append(tbox)
            continue

        # 스팬마다 중심이 속한 격자 칸 하나만 정해, 경계에 중심이 걸친 글자가
        # 양쪽 셀에 겹쳐 들어가지 않게 한다. 병합 셀은 그 칸들을 품은 만큼 가져간다.
        span_units: dict[int, tuple[int, int]] = {}
        for idx in in_table_indices:
            sp = page.spans[idx]
            unit_r = min(max(bisect_right(ys, sp.y_center) - 1, 0), n_rows - 1)
            unit_c = min(max(bisect_right(xs, sp.x_center) - 1, 0), n_cols - 1)
            span_units[idx] = (unit_r, unit_c)

        # 병합 셀 탐지: 점유 배열을 돌며 오른쪽/아래쪽 내부 경계선 부재를 확인
        visited = [[False] * n_cols for _ in range(n_rows)]
        raw_cells: list[tuple[TableCell, list[RawTextSpan]]] = []
        row_has_vmerge = [False] * n_rows
        row_bold_hits = [0] * n_rows
        row_span_totals = [0] * n_rows
        has_merged = False

        for r in range(n_rows):
            for c in range(n_cols):
                if visited[r][c]:
                    continue
                c_end = c
                while c_end + 1 < n_cols and not _has_v_border(vs, xs[c_end + 1], ys[r], ys[r + 1]):
                    c_end += 1
                r_end = r
                while r_end + 1 < n_rows:
                    # 가로 병합 폭 전체에서 아래 경계선이 없어야 세로 병합 인정
                    if all(
                        not _has_h_border(eff_hs, ys[r_end + 1], xs[cc], xs[cc + 1])
                        for cc in range(c, c_end + 1)
                    ):
                        r_end += 1
                    else:
                        break

                row_span = r_end - r + 1
                col_span = c_end - c + 1
                if row_span > 1 or col_span > 1:
                    has_merged = True
                if row_span > 1:
                    for rr in range(r, r_end + 1):
                        row_has_vmerge[rr] = True

                for rr in range(r, r_end + 1):
                    for cc in range(c, c_end + 1):
                        visited[rr][cc] = True

                cell_rect = (xs[c], ys[r], xs[c_end + 1], ys[r_end + 1])
                cell_spans = [
                    page.spans[idx]
                    for idx in in_table_indices
                    if r <= span_units[idx][0] <= r_end and c <= span_units[idx][1] <= c_end
                ]
                cell_text = _join_spans_text(cell_spans)
                for sp in cell_spans:
                    row_span_totals[r] += 1
                    if sp.is_bold:
                        row_bold_hits[r] += 1

                raw_cells.append(
                    (
                        TableCell(
                            row=r,
                            col=c,
                            row_span=row_span,
                            col_span=col_span,
                            text=cell_text,
                            is_header=False,
                            bbox=make_bbox(
                                cell_rect[0],
                                cell_rect[1],
                                cell_rect[2],
                                cell_rect[3],
                                page.width,
                                page.height,
                            ),
                        ),
                        cell_spans,
                    )
                )

        # 묶음 행(예: 5행마다만 가로선을 그리는 통계표·강조 박스 내부 2행) 분할:
        # 세로 병합 없는 격자 행에서 여러 열이 공통 다중 열 기준선(anchor) k(>=2)개를 공유하면 전개
        expanded_grid: list[list[str]] = []
        expanded_cells: list[TableCell] = []
        expanded_bold: list[float] = []
        expanded_shaded: list[bool] = []
        expanded_fill_colors: list[tuple[float, float, float] | None] = []
        split_subrows_used = False

        cells_by_row: dict[int, list[tuple[TableCell, list[RawTextSpan]]]] = {
            r: [] for r in range(n_rows)
        }
        for cell, c_spans in raw_cells:
            cells_by_row[cell.row].append((cell, c_spans))

        for r in range(n_rows):
            row_entries = cells_by_row[r]
            row_h = max(1.0, ys[r + 1] - ys[r])
            # 행 중심을 덮고 표 전체 배경(>=75%)이 아닌 채움 사각형(셀 단위 분할 채움 포함) 집계
            row_y_mid = (ys[r] + ys[r + 1]) / 2.0
            row_shade_hits = [
                sr
                for sr in shaded_rects
                if sr.height < table_height * 0.75
                and sr.top <= row_y_mid <= sr.bottom
                and (min(sr.bottom, ys[r + 1]) - max(sr.top, ys[r])) >= row_h * 0.55
                and min(sr.x1, tx1) > max(sr.x0, tx0)
            ]
            is_shaded_r = False
            fill_color_r: tuple[float, float, float] | None = None
            if row_shade_hits:
                shade_ivs = sorted((max(tx0, sr.x0), min(tx1, sr.x1)) for sr in row_shade_hits)
                merged_sh: list[tuple[float, float]] = [shade_ivs[0]]
                for sx0, sx1 in shade_ivs[1:]:
                    px0, px1 = merged_sh[-1]
                    if sx0 <= px1 + 3.0:
                        merged_sh[-1] = (px0, max(px1, sx1))
                    else:
                        merged_sh.append((sx0, sx1))
                shade_cov = sum(sx1 - sx0 for sx0, sx1 in merged_sh)
                if shade_cov >= table_width * 0.70:
                    is_shaded_r = True
                    best_sr = max(
                        row_shade_hits,
                        key=lambda sr: min(sr.x1, tx1) - max(sr.x0, tx0),
                    )
                    fill_color_r = best_sr.fill_color
            bold_r = (row_bold_hits[r] / row_span_totals[r]) if row_span_totals[r] > 0 else 0.0

            can_split = not row_has_vmerge[r] and len(row_entries) >= 3
            anchor_centers: list[float] = []
            if can_split:
                all_r_spans = [sp for _, sps in row_entries for sp in sps]
                cand_bands = _group_spans_into_rows(all_r_spans)
                if len(cand_bands) >= 2:
                    raw_centers = [
                        sum(sp.y_center for sp in band) / len(band) for band in cand_bands
                    ]
                    # 다중 열(>=2열)이 실제로 정렬된 밴드만 유효 앵커 행으로 채택해
                    # 1개 열의 줄바꿈(예: 2줄 비고 셀)이 3개 빈 행으로 찢어지는 현상을 차단한다.
                    band_col_counts = [0] * len(raw_centers)
                    for _, sps in row_entries:
                        if not sps:
                            continue
                        hit_b = {
                            min(
                                range(len(raw_centers)),
                                key=lambda bi: abs(raw_centers[bi] - sp.y_center),
                            )
                            for sp in sps
                        }
                        for bi in hit_b:
                            band_col_counts[bi] += 1
                    cand_anchors = [
                        raw_centers[bi] for bi, cnt in enumerate(band_col_counts) if cnt >= 2
                    ]
                    if len(cand_anchors) >= 2:
                        multi_line_cols = 0
                        non_empty_cols = 0
                        for _, sps in row_entries:
                            if not sps:
                                continue
                            non_empty_cols += 1
                            hit_anchors = {
                                min(
                                    range(len(cand_anchors)),
                                    key=lambda ai: abs(cand_anchors[ai] - sp.y_center),
                                )
                                for sp in sps
                            }
                            if len(hit_anchors) >= 2:
                                multi_line_cols += 1
                        if non_empty_cols >= 3 and multi_line_cols >= max(
                            2, int(non_empty_cols * 0.5)
                        ):
                            anchor_centers = cand_anchors

            if anchor_centers:
                split_subrows_used = True
                for ai in range(len(anchor_centers)):
                    out_r = len(expanded_grid)
                    row_vals = [""] * n_cols
                    for cell, sps in row_entries:
                        sub_sps = [
                            sp
                            for sp in sps
                            if min(
                                range(len(anchor_centers)),
                                key=lambda k: abs(anchor_centers[k] - sp.y_center),
                            )
                            == ai
                        ]
                        txt = _join_spans_text(sub_sps)
                        row_vals[cell.col] = txt
                        expanded_cells.append(cell.model_copy(update={"row": out_r, "text": txt}))
                    expanded_grid.append(row_vals)
                    expanded_bold.append(bold_r)
                    expanded_shaded.append(is_shaded_r)
                    expanded_fill_colors.append(fill_color_r)
            else:
                out_r = len(expanded_grid)
                row_vals = [""] * n_cols
                for cell, _ in row_entries:
                    row_vals[cell.col] = cell.text
                    expanded_cells.append(cell.model_copy(update={"row": out_r}))
                expanded_grid.append(row_vals)
                expanded_bold.append(bold_r)
                expanded_shaded.append(is_shaded_r)
                expanded_fill_colors.append(fill_color_r)

        non_empty_cells = sum(1 for cell in expanded_cells if cell.text.strip())
        if non_empty_cells < 2:
            # 일부 스팬만 확실한 머리글/바닥글로 제외돼 남은 텍스트 셀이 2개 미만이어도 격자
            # 영역 자체는 보호에 남긴다(전부 제외된 경우의 복원 경로와 같은 이유). 영역이
            # 사라지면 그 안의 쪽번호성 숫자 행이 머리글/바닥글 판정에서 삭제된다. 제외된
            # 스팬이 없는 영역은 기존처럼 건너뛴다.
            if any(
                idx in excluded_span_indices
                and rect_contains_center(tbox, (sp.x0, sp.top, sp.x1, sp.bottom), margin=2.0)
                for idx, sp in enumerate(page.spans)
            ):
                used_boxes.append(tbox)
            continue

        out_n_rows = len(expanded_grid)
        header_rows = _infer_header_row_count(
            expanded_grid, expanded_bold, expanded_shaded, expanded_fill_colors
        )
        final_cells = [
            cell.model_copy(update={"is_header": cell.row < header_rows}) for cell in expanded_cells
        ]
        headers = expanded_grid[0] if header_rows >= 1 else [f"col_{i + 1}" for i in range(n_cols)]
        body_rows = expanded_grid[header_rows:] if header_rows > 0 else expanded_grid

        table_id = f"p{page.page:03d}_t{next_index + len(tables):02d}"
        tables.append(
            ExtractedTable(
                table_id=table_id,
                page=page.page,
                bbox=make_bbox(tx0, ttop, tx1, tbot, page.width, page.height),
                strategy=ParseStrategy.RULED_TABLE,
                confidence=0.95 if non_empty_cells >= n_cols else 0.85,
                row_count=out_n_rows,
                col_count=n_cols,
                header_row_count=header_rows,
                headers=headers,
                rows=body_rows,
                cells=final_cells,
                has_merged_cells=has_merged,
                reason=(
                    f"교차 격자 선분(가로 {len(ys)}개 x 세로 {len(xs)}개)으로 "
                    f"{out_n_rows}행x{n_cols}열 격자 표를 복원함"
                    + (" (병합 셀 감지)" if has_merged else "")
                    + (" (묶음 행 자동 분할)" if split_subrows_used else "")
                ),
            )
        )
        used_spans.update(in_table_indices)
        used_boxes.append(tbox)
        occupied_table_boxes.append(tbox)

    # 가로선 표 후보 검사에서 걸러내는 점유 영역은 표 영역만 쓴다. 글자 보호 상자는 다른
    # 표 선의 중심을 덮지 않아 안쪽 표 탐지를 막지 않으므로, 그 상자로 안쪽 표 선 후보를
    # 걸러내지 않도록 표 영역과 분리해 돌려준다.
    return (
        tables,
        used_spans,
        used_boxes,
        rejected_h_lines,
        occupied_table_boxes,
        recoverable_h_lines,
    )


def _group_spans_into_rows(spans: list[RawTextSpan]) -> list[list[RawTextSpan]]:
    """스팬들을 y 중심 기준으로 시각적 행 단위로 묶는다."""
    if not spans:
        return []
    ordered = sorted(spans, key=lambda s: (s.y_center, s.x0))
    rows: list[list[RawTextSpan]] = []
    for sp in ordered:
        if not rows:
            rows.append([sp])
            continue
        cur = rows[-1]
        ref_y = sum(s.y_center for s in cur) / len(cur)
        ref_h = sum(s.font_size for s in cur) / len(cur)
        if abs(sp.y_center - ref_y) <= max(4.0, ref_h * 0.55):
            cur.append(sp)
        else:
            rows.append([sp])
    for row in rows:
        row.sort(key=lambda s: s.x0)
    return rows


def _extract_intervals_from_occ(
    occ: list[int], x_min: float, *, max_bridge: int = 0, min_gap: int = 5
) -> list[tuple[float, float]]:
    width = len(occ)
    col_intervals: list[tuple[float, float]] = []
    in_col = False
    col_start = 0
    low_run = 0
    for i, val in enumerate(occ):
        if val > max_bridge:
            if not in_col:
                in_col = True
                col_start = i
            low_run = 0
        else:
            if in_col:
                low_run += 1
                if low_run >= min_gap:
                    col_end = i - low_run + 1
                    if col_end > col_start + 2:
                        col_intervals.append((x_min + col_start, x_min + col_end))
                    in_col = False
                    low_run = 0
    if in_col:
        col_end = width - low_run
        if col_end > col_start + 2:
            col_intervals.append((x_min + col_start, x_min + col_end))
    return col_intervals


def _infer_columns_from_rows(
    rows: list[list[RawTextSpan]], x_min: float, x_max: float
) -> list[tuple[float, float]]:
    """여러 행의 텍스트 스팬 x 투영(빈 세로 골짜기)에서 열 구간을 추론한다.

    LaTeX booktabs 등의 병합 슈퍼 헤더(1~2행)가 열 간격을 가로질러도 본문 행의
    깨끗한 열 경계를 놓치지 않도록 상위 헤더를 제외한 본문 투영과 브리지 완화를 병행한다.
    """
    width = int(max(1.0, x_max - x_min)) + 1
    if width <= 20:
        return []

    def build_occ(row_slice: list[list[RawTextSpan]]) -> list[int]:
        occ_buf = [0] * width
        for row in row_slice:
            # 한 행 안에서 가까운 스팬(단어 간격)은 이어서 투영해 단어 공백이 열 경계가 되지 않게 함
            merged_segs: list[tuple[float, float]] = []
            for sp in row:
                if not merged_segs:
                    merged_segs.append((sp.x0, sp.x1))
                    continue
                px0, px1 = merged_segs[-1]
                if sp.x0 - px1 <= max(6.0, sp.font_size * 0.7):
                    merged_segs[-1] = (px0, max(px1, sp.x1))
                else:
                    merged_segs.append((sp.x0, sp.x1))
            for sx0, sx1 in merged_segs:
                i0 = max(0, int(sx0 - x_min))
                i1 = min(width - 1, int(sx1 - x_min))
                for i in range(i0, i1 + 1):
                    occ_buf[i] += 1
        return occ_buf

    def all_cols_supported(
        cand_cols: list[tuple[float, float]],
        body_rows: list[list[RawTextSpan]],
        *,
        min_ratio: float = 0.25,
        min_abs: int = 2,
    ) -> bool:
        min_support = max(min_abs, int(len(body_rows) * min_ratio))
        for cx0, cx1 in cand_cols:
            hits = sum(
                1 for row in body_rows if any(cx0 - 2.0 <= sp.x_center <= cx1 + 2.0 for sp in row)
            )
            if hits < min_support:
                return False
        return True

    occ = build_occ(rows)
    cols = _extract_intervals_from_occ(occ, x_min, max_bridge=0, min_gap=5)

    # 상위 1~2행의 병합 슈퍼 헤더('BLEU', 'Training Cost' 등)가 하위 열 간격을 덮은 경우,
    # 본문 행만의 투영에서 깨끗하게 드러나는 하위 열을 우선 복원한다.
    for skip in (1, 2):
        if len(rows) >= 4 + skip:
            body_rows = rows[skip:]
            body_occ = build_occ(body_rows)
            body_cols = _extract_intervals_from_occ(body_occ, x_min, max_bridge=0, min_gap=6)
            if len(body_cols) > len(cols) and all_cols_supported(body_cols, body_rows):
                cols = body_cols
            # 본문 일부 행(예: 하단 요약/병합 1~2행)만 넓은 열 골짜기(>=8pt)를 가로지르는 경우,
            # 모든 하위 열이 본문 행의 40% 이상에서 독립 지지되면 하위 열을 복원한다.
            if len(body_rows) >= 8:
                max_br = min(2, max(1, len(body_rows) // 5))
                valley_cols = _extract_intervals_from_occ(
                    body_occ, x_min, max_bridge=max_br, min_gap=8
                )
                if len(valley_cols) > len(cols) and all_cols_supported(
                    valley_cols, body_rows, min_ratio=0.40, min_abs=3
                ):
                    cols = valley_cols

    # 그래도 5행 이상 표가 1~2열로 뭉개진 경우 브리지 허용치를 단계적으로 완화해 재탐색
    if len(rows) >= 5:
        max_col_w = max((b - a for a, b in cols), default=0.0)
        if len(cols) <= 2 or max_col_w > width * 0.48:
            relaxed = _extract_intervals_from_occ(occ, x_min, max_bridge=1, min_gap=5)
            if len(relaxed) > len(cols):
                cols = relaxed
        if len(rows) >= 8:
            max_col_w = max((b - a for a, b in cols), default=0.0)
            if len(cols) <= 2 or max_col_w > width * 0.45:
                relaxed2 = _extract_intervals_from_occ(occ, x_min, max_bridge=2, min_gap=6)
                if len(relaxed2) > len(cols):
                    cols = relaxed2
    return cols


def _build_table_from_rows_and_cols(
    page: RawPageData,
    rows: list[list[RawTextSpan]],
    col_intervals: list[tuple[float, float]],
    bbox_tuple: tuple[float, float, float, float],
    *,
    table_id: str,
    strategy: ParseStrategy,
    confidence: float,
    reason: str,
    skip_span_ids: frozenset[int] = frozenset(),
) -> ExtractedTable:
    """행·열 구간으로 표를 만든다.

    `skip_span_ids`의 스팬은 행 구조(행 띠)에는 남기되 셀 텍스트에는 넣지 않는다. 쪽번호
    후보로 제외된 칸을 표 구조는 유지하면서 본문 셀로 새지 않게 할 때 쓴다.
    """
    n_rows = len(rows)
    n_cols = len(col_intervals)
    col_centers = [(a + b) / 2.0 for a, b in col_intervals]

    grid_text = [[""] * n_cols for _ in range(n_rows)]
    cells: list[TableCell] = []
    row_bold_ratios: list[float] = []

    for r, row_spans in enumerate(rows):
        buckets: list[list[RawTextSpan]] = [[] for _ in range(n_cols)]
        visible_row = [sp for sp in row_spans if id(sp) not in skip_span_ids]
        bold_cnt = sum(1 for sp in visible_row if sp.is_bold)
        row_bold_ratios.append(bold_cnt / max(1, len(visible_row)))
        # 같은 행 안에서 밀접하게 이어진 인라인 스팬(예: '3.3 · 10^18')은 한 단위로 묶어
        # 열 경계에서 수식·어절이 반으로 찢어지지 않게 한다.
        ordered_row = sorted(visible_row, key=lambda s: s.x0)
        phrases: list[list[RawTextSpan]] = []
        for sp in ordered_row:
            if not phrases:
                phrases.append([sp])
                continue
            prev_x1 = max(s.x1 for s in phrases[-1])
            if sp.x0 - prev_x1 <= max(5.0, sp.font_size * 0.55):
                phrases[-1].append(sp)
            else:
                phrases.append([sp])

        for phrase in phrases:
            px0 = min(s.x0 for s in phrase)
            px1 = max(s.x1 for s in phrase)
            pcx = (px0 + px1) / 2.0
            # 겹치는 열 구간 우선, 없으면 가장 가까운 열 중심
            best_col = -1
            best_overlap = 0.0
            for ci, (cx0, cx1) in enumerate(col_intervals):
                ov = min(px1, cx1) - max(px0, cx0)
                if ov > best_overlap:
                    best_overlap = ov
                    best_col = ci
            if best_col < 0:
                best_col = min(range(n_cols), key=lambda ci: abs(col_centers[ci] - pcx))
            buckets[best_col].extend(phrase)

        r_top = min(sp.top for sp in row_spans)
        r_bot = max(sp.bottom for sp in row_spans)
        for c in range(n_cols):
            text = _join_spans_text(buckets[c])
            grid_text[r][c] = text
            cells.append(
                TableCell(
                    row=r,
                    col=c,
                    text=text,
                    is_header=False,
                    bbox=make_bbox(
                        col_intervals[c][0],
                        r_top,
                        col_intervals[c][1],
                        r_bot,
                        page.width,
                        page.height,
                    ),
                )
            )

    header_rows = _infer_header_row_count(grid_text, row_bold_ratios, [])
    final_cells = [cell.model_copy(update={"is_header": cell.row < header_rows}) for cell in cells]
    headers = grid_text[0] if header_rows >= 1 else [f"col_{i + 1}" for i in range(n_cols)]
    body_rows = grid_text[header_rows:] if header_rows > 0 else grid_text

    return ExtractedTable(
        table_id=table_id,
        page=page.page,
        bbox=make_bbox(
            bbox_tuple[0], bbox_tuple[1], bbox_tuple[2], bbox_tuple[3], page.width, page.height
        ),
        strategy=strategy,
        confidence=confidence,
        row_count=n_rows,
        col_count=n_cols,
        header_row_count=header_rows,
        headers=headers,
        rows=body_rows,
        cells=final_cells,
        has_merged_cells=False,
        reason=reason,
    )


def _evaluate_horizontal_ruled_band(
    page: RawPageData,
    grp: list[_HSeg],
    band_indices: list[int],
    occupied_boxes: list[tuple[float, float, float, float]],
) -> (
    tuple[list[list[RawTextSpan]], list[tuple[float, float]], tuple[float, float, float, float]]
    | None
):
    """가로선 그룹 밴드의 텍스트 행·열 구조를 검증해 (행, 열 구간, 영역)을 반환한다."""
    if len(band_indices) < 4:
        return None
    gx0 = min(s.x0 for s in grp)
    gx1 = max(s.x1 for s in grp)
    gtop = grp[0].y
    gbot = grp[-1].y
    rows = _group_spans_into_rows([page.spans[i] for i in band_indices])
    if len(rows) < 2:
        return None
    col_intervals = _infer_columns_from_rows(rows, gx0 - 4.0, gx1 + 4.0)
    if len(col_intervals) < 2:
        return None

    # 최소 행의 절반 이상이 2개 이상의 열에 걸친 스팬을 가져야 표로 인정
    col_centers = [(a + b) / 2.0 for a, b in col_intervals]
    multi_col_rows = 0
    for row in rows:
        hit_cols = {
            min(range(len(col_centers)), key=lambda ci: abs(col_centers[ci] - sp.x_center))
            for sp in row
        }
        if len(hit_cols) >= 2:
            multi_col_rows += 1
    if multi_col_rows < max(2, int(len(rows) * 0.6)):
        return None

    actual_top = min(gtop, min(sp.top for sp in rows[0]))
    actual_bot = max(gbot, max(sp.bottom for sp in rows[-1]))
    tbox = (gx0, actual_top, gx1, actual_bot)
    if any(bbox_iou(tbox, b) > 0.3 for b in occupied_boxes):
        return None
    return rows, col_intervals, tbox


def _aligned_column_interval(
    sp: RawTextSpan, col_intervals: list[tuple[float, float]], *, tol: float = 6.0
) -> tuple[float, float] | None:
    """스팬의 가로 중심이 맞는 표 열 구간을 찾는다(쪽번호와 헤더 셀 구분용)."""
    for cx0, cx1 in col_intervals:
        if cx0 - tol <= sp.x_center <= cx1 + tol:
            return (cx0, cx1)
    return None


def _header_digit_guard_boxes(
    guarded: list[RawTextSpan],
    col_intervals: list[tuple[float, float]],
    gtop: float,
    row_spans: list[RawTextSpan] | None = None,
) -> list[tuple[float, float, float, float]]:
    """첫 가로선 위 보호할 맨숫자 헤더 칸들의 보호 상자를 행 띠 단위로 만든다.

    상자를 칸 하나 크기가 아니라 그 칸이 정렬된 열 구간 전체(세로는 첫 가로선까지)로
    넓혀, 이웃 칸과 한 줄로 합쳐져 줄 중심이 칸 밖으로 나가도 보호되게 한다. 같은 행의
    가까운 보호 칸들은 하나의 행 띠 상자로 합친다. `row_spans`(같은 행의 모든 스팬)가
    있으면 한 줄로 합쳐질 수 있는 이웃 칸의 가로 범위까지 상자를 넓힌다. 이웃 확장은
    쪽번호 고유 위치(가운데 정렬 부근)나 보호 칸과 30pt 넘게 떨어진 이웃까지 닿지 않아,
    표 열과 무관한 실제 쪽번호는 계속 보호 밖에 남는다.
    """
    if not guarded:
        return []
    neighbors = row_spans or []
    widened: list[tuple[float, float, float, float]] = []
    for sp in guarded:
        col = _aligned_column_interval(sp, col_intervals)
        x0 = min(sp.x0, col[0]) if col is not None else sp.x0
        x1 = max(sp.x1, col[1]) if col is not None else sp.x1
        x0, x1 = _merged_line_extent(sp, x0, x1, neighbors)
        widened.append((x0, sp.top, x1, gtop))
    boxes: list[tuple[float, float, float, float]] = []
    for box in sorted(widened, key=lambda b: ((b[1] + b[3]) / 2.0, b[0])):
        cy = (box[1] + box[3]) / 2.0
        if boxes:
            prev = boxes[-1]
            prev_cy = (prev[1] + prev[3]) / 2.0
            gap = max(box[0], prev[0]) - min(box[2], prev[2])
            if abs(cy - prev_cy) <= 6.0 and gap <= 30.0:
                boxes[-1] = (
                    min(prev[0], box[0]),
                    min(prev[1], box[1]),
                    max(prev[2], box[2]),
                    max(prev[3], box[3]),
                )
                continue
        boxes.append(box)
    return boxes


def _merged_line_extent(
    sp: RawTextSpan,
    x0: float,
    x1: float,
    neighbors: list[RawTextSpan],
) -> tuple[float, float]:
    """보호 칸과 한 줄로 합쳐질 수 있는 같은 행 이웃 칸까지 가로 범위를 넓힌다.

    이웃은 보호 칸과 같은 행(y 중심 ±3pt)이면서 한 줄로 합쳐질 수 있는 가로 간격(넓힌
    범위 기준 30pt 안)이어야 하고, 한 줄로 합쳐진 줄의 중심이 넓힌 범위 안에 들어오도록
    이웃의 반대쪽 끝까지 덮는다. 이웃은 넓힌 범위에 닿는 간격(30pt 안)일 때 하나씩
    차례로 넓혀 가며 받아들여, 이어지는 여러 레이블로 이루어진 넓은 헤더 줄도 꼬리까지
    포함한다. 멀리 떨어진 같은 행 스팬(한 줄로 합쳐질 수 있는 간격 `max(16pt, 글꼴*1.45)`를
    넘는 위치의 꾸민 쪽번호 등)은 차례로 넓혀도 간격이 30pt를 넘어 줄 범위·줄 중심 계산에
    들어오지 않아, 보호 상자가 그 스팬까지 늘어나지 않는다. 넓힌 범위에 정수 전용
    이웃(쪽번호성)이 들어오면 넓히지 않아, 가운데 정렬 쪽번호가 표 머리글 보호에 섞여
    표로 새어 들어오는 일을 막는다.
    """
    line_cy = sp.y_center
    same_row = [n for n in neighbors if abs(n.y_center - line_cy) <= 3.0 and n is not sp]
    # 이웃은 넓힌 범위에 닿는 간격(30pt 안)일 때 하나씩 차례로 넓혀, 이어지는 넓은
    # 레이블의 꼬리(예: 256~300, 301~390)도 다음 차례에 포함한다. 처음 범위만으로 한 번
    # 거르면 첫 레이블 뒤쪽 레이블이 빠져 합쳐진 줄 중심이 상자 밖으로 나간다. 줄 범위와
    # 줄 중심도 같은 이웃 집합으로 계산해 상자와 일치시킨다.
    chosen: list[RawTextSpan] = []
    line_x0, line_x1 = x0, x1
    pending = list(same_row)
    while True:
        next_nb = next((n for n in pending if _line_merge_gap(n, line_x0, line_x1) <= 30.0), None)
        if next_nb is None:
            break
        pending.remove(next_nb)
        chosen.append(next_nb)
        line_x0 = min(line_x0, next_nb.x0)
        line_x1 = max(line_x1, next_nb.x1)
    line_center = (line_x0 + line_x1) / 2.0
    out_x0, out_x1 = x0, x1
    for n in chosen:
        if out_x0 <= n.x_center <= out_x1:
            continue
        cand = (min(out_x0, n.x0), max(out_x1, n.x1))
        if not (cand[0] <= line_center <= cand[1]):
            continue
        if any(_digit_like_span_near_center(nb, cand) for nb in chosen):
            continue
        out_x0, out_x1 = cand
    return out_x0, out_x1


def _line_merge_gap(nb: RawTextSpan, x0: float, x1: float) -> float:
    """보호 칸(넓힌 범위 포함)과 이웃 스팬 사이의, 겹치면 0인 가로 간격."""
    if nb.x0 >= x1:
        return nb.x0 - x1
    if nb.x1 <= x0:
        return x0 - nb.x1
    return 0.0


def _same_row_extent(
    sp: RawTextSpan,
    x0: float,
    x1: float,
    neighbors: list[RawTextSpan] | None,
) -> tuple[float, float]:
    """칸과 한 줄로 합쳐지는 같은 행 이웃까지 가로 범위를 넓힌다(멀리 떨어진 이웃 제외).

    이웃은 넓힌 범위에 닿는 간격(30pt 안)일 때 하나씩 받아들여, 범위가 더 넓어지지 않을
    때까지 반복한다. 한 번만 훑으면 먼저 만난 먼 이웃이 걸러지고 그 뒤 가까운 이웃이 범위를
    넓혀 결과가 이웃 순서에 따라 달라진다(예: x 400~411 → 400~450 또는 400~700). 같은 행은
    세로 중심 ±3pt로 판정한다.
    """
    line_x0, line_x1 = x0, x1
    pending = [
        nb for nb in (neighbors or []) if nb is not sp and abs(nb.y_center - sp.y_center) <= 3.0
    ]
    widened = True
    while widened:
        widened = False
        for nb in list(pending):
            if _line_merge_gap(nb, line_x0, line_x1) > 30.0:
                continue
            pending.remove(nb)
            line_x0, line_x1 = min(line_x0, nb.x0), max(line_x1, nb.x1)
            widened = True
    return line_x0, line_x1


def _digit_like_span_near_center(nb: RawTextSpan, box: tuple[float, float]) -> bool:
    """넓힌 범위 안에 들어오는 정수 전용 이웃(쪽번호성)이 있는지 판정한다."""
    return box[0] <= nb.x_center <= box[1] and bool(_HEADER_DIGIT_RE.match(nb.text))


def _split_rule_group_by_provenance(
    grp: list[_HSeg], recoverable: dict[_HSeg, int]
) -> list[tuple[list[_HSeg], int | None]]:
    """가로선 그룹을 복원 후보의 격자 출처별 부분 그룹으로 나눈다.

    복원 후보선은 같은 격자(연결 요소)의 선끼리, 일반 표 선(`None`)은 사이에 낀 복원
    후보선과 무관하게 하나로 묶는다. 일반 표 경계선은 복원 후보선이 그 사이를 가로질러도
    한 표 영역으로 검증돼야 하기 때문이다. 반환한 부분 그룹은 첫 선의 y 순서를 따르며,
    둘째 값이 `None`이 아니면 그 부분 그룹 전체가 한 격자에서 나온 복원 후보선이다.
    """
    if not recoverable:
        return [(grp, None)]
    by_source: dict[int | None, list[_HSeg]] = {}
    for seg in grp:
        by_source.setdefault(recoverable.get(seg), []).append(seg)
    return sorted(((segs, gid) for gid, segs in by_source.items()), key=lambda item: item[0][0].y)


def _is_blank_break(
    group: list[_HSeg],
    ref: _HSeg,
    seg: _HSeg,
    spans: list[RawTextSpan] | None,
    cand_lines: list[_HSeg],
) -> bool:
    """`ref`와 `seg` 사이가 그룹의 보통 행 간격보다 크게 벌어지고 표 폭 안에 글자가 없는지 본다.

    `seg` 아래에 선이 더 있어 다음 표가 될 수 있으면, `seg` 바로 위 24pt(머리글 탐색 범위)
    안에서 윗선보다 `seg`에 훨씬 가까운 글자는 다음 표의 머리글로 보아 빈 간격을 막지 않는다.
    """
    if len(group) < 2:
        return False
    gaps = sorted(below.y - above.y for above, below in pairwise(group))
    if seg.y - ref.y <= max(36.0, gaps[len(gaps) // 2] * 1.8):
        return False
    x0 = max(ref.x0, seg.x0) - 6.0
    x1 = min(ref.x1, seg.x1) + 6.0
    has_next_rule = any(
        line.y > seg.y and min(line.x1, seg.x1) > max(line.x0, seg.x0) for line in cand_lines
    )
    band = 24.0 if has_next_rule else 0.0
    return not any(
        x0 <= span.x_center <= x1
        and ref.y < span.y_center < seg.y
        and not (
            seg.y - span.y_center <= band and seg.y - span.y_center < (span.y_center - ref.y) / 2.0
        )
        for span in spans or ()
    )


def _group_horizontal_rules(
    cand_lines: list[_HSeg],
    recoverable: dict[_HSeg, int],
    page_height: float,
    spans: list[RawTextSpan] | None = None,
) -> list[list[_HSeg]]:
    """x 범위가 70% 이상 겹치고 수직 간격이 합리적인 가로선들을 y 순서대로 묶는다.

    일반 표 선은 같은 그룹의 마지막 일반 표 선과 간격·겹침을 비교한다. 복원 후보선은 같은
    격자 출처의 마지막 복원 후보선과만 비교해, 후보선이 일반 표 선의 묶음 기준(`grp[-1]`)을
    바꾸지 않게 한다. 후보선이 기준을 바꾸면 그 뒤의 일반 선이 후보선과 8pt 안쪽으로
    붙어 새 그룹으로 갈라지고, 일반 표의 첫 선 위 밴드가 24pt로 넓어져 영역이 달라진다.
    일반 표 선만 있는 그룹에서는 마지막 선이 곧 마지막 일반 표 선이라 기존과 같다.
    일반 표 선 사이에 텍스트가 없는 간격이 그룹의 일반적인 행 간격보다 크게 벌어지면 그룹을
    닫아, 빈 간격으로 떨어진 두 표가 하나로 합쳐지지 않게 한다.
    각 그룹의 선은 y 오름차순을 유지한다.
    """
    max_gap = page_height * 0.45
    groups: list[list[_HSeg]] = []
    closed_groups: set[int] = set()
    for seg in cand_lines:
        seg_source = recoverable.get(seg)
        placed = False
        for group_idx, grp in enumerate(groups):
            if group_idx in closed_groups:
                continue
            ref: _HSeg | None
            if seg_source is None:
                # 일반 표 선은 마지막 일반 표 선과 비교한다. 그룹에 일반 표 선이 없으면
                # (복원 후보선만 있으면) 기존처럼 마지막 선과 비교한다.
                ref = next(
                    (prev for prev in reversed(grp) if recoverable.get(prev) is None),
                    grp[-1],
                )
            else:
                # 복원 후보선은 같은 격자 출처의 복원 후보선에만 이어 붙인다.
                ref = next(
                    (prev for prev in reversed(grp) if recoverable.get(prev) == seg_source),
                    None,
                )
                if ref is None:
                    continue
            ov = min(seg.x1, ref.x1) - max(seg.x0, ref.x0)
            min_len = min(seg.length, ref.length)
            if ov >= min_len * 0.7 and 8.0 <= seg.y - ref.y <= max_gap:
                both_ruled = seg_source is None and recoverable.get(ref) is None
                if both_ruled and _is_blank_break(grp, ref, seg, spans, cand_lines):
                    closed_groups.add(group_idx)
                    break
                grp.append(seg)
                placed = True
                break
        if not placed:
            groups.append([seg])
    return groups


def _detect_horizontal_ruled_tables(
    page: RawPageData,
    h_segs: list[_HSeg],
    excluded_span_indices: set[int],
    existing_boxes: list[tuple[float, float, float, float]],
    next_index: int,
    rejected_h_lines: set[_HSeg] | None = None,
    recoverable_h_lines: dict[_HSeg, int] | None = None,
    consumed_span_indices: set[int] | None = None,
) -> tuple[list[ExtractedTable], set[int], list[tuple[float, float, float, float]]]:
    """세로선 없는 가로선 표(재무제표·보고서·booktabs)를 탐지한다.

    `rejected_h_lines`(거절된 열린 격자 자신의 가로선)는 보호 영역과 별개로 후보에서
    제외해, 그 선들이 안쪽 표 선과 묶여 안쪽 표 영역이 너무 넓어지는 것을 막는다.
    `recoverable_h_lines`는 다른 표 선이 없어 후보로 남긴 거절된 두 선 격자의 가로선을
    격자 식별자에 대응시킨 사전이다. 복원 후보선은 같은 격자의 선끼리만 묶고, 일반 표
    선과 섞인 그룹에서는 복원하지 않는다. 복원한 표는 제외 스팬을 행 구조에만 쓰고 셀
    텍스트에서는 빼서 두 본문 행을 되살린다. `consumed_span_indices`(앞선 격자 표가 이미
    쓴 스팬)는 밴드 수집에서 빼, 아래 격자의 첫 선 위 쪽번호 후보로 잘못 세지 않게 한다.
    """
    rejected = rejected_h_lines or set()
    recoverable = recoverable_h_lines or {}
    consumed = consumed_span_indices or set()
    cand_lines = [
        h
        for h in h_segs
        if h.length >= max(100.0, page.width * 0.25)
        and h not in rejected
        and not any(
            box[0] - 4.0 <= (h.x0 + h.x1) / 2.0 <= box[2] + 4.0
            and box[1] - 4.0 <= h.y <= box[3] + 4.0
            for box in existing_boxes
        )
    ]
    if len(cand_lines) < 2:
        return [], set(), []

    cand_lines.sort(key=lambda h: h.y)
    # x 범위가 70% 이상 겹치고 수직 간격이 합리적인 가로선들을 그룹으로 묶음
    groups = _group_horizontal_rules(cand_lines, recoverable, page.height, page.spans)

    tables: list[ExtractedTable] = []
    used_spans: set[int] = set()
    consumed_spans: set[int] = set()
    used_boxes: list[tuple[float, float, float, float]] = []

    for group in groups:
        if len(group) < 2:
            continue
        # 출처별 부분 그룹을 일반 표 선부터 검증한다. 일반 표 선이 실제 표로 검증되면
        # 복원 후보선은 복원하지 않고, 표를 만들지 못하면(홀로 남은 구분선 등) 복원한다.
        # 이렇게 해야 복원 후보선이 다른 표의 선과 한 영역으로 합쳐지지 않으면서도,
        # 표가 되지 못하는 구분선 하나가 격자 복원을 막지 않는다.
        sub_groups = _split_rule_group_by_provenance(group, recoverable)
        ordered_groups = [sub for sub in sub_groups if sub[1] is None]
        ordered_groups += [sub for sub in sub_groups if sub[1] is not None]
        regular_table_found = False
        for grp, grid_id in ordered_groups:
            if grid_id is not None and regular_table_found:
                continue
            if len(grp) < 2:
                continue
            gx0 = min(s.x0 for s in grp)
            gx1 = max(s.x1 for s in grp)
            gtop = grp[0].y
            gbot = grp[-1].y
            if gbot - gtop < 20.0:
                continue

            # 2선(헤더 아래선 + 하단선)만 있는 경우도 위쪽 1행 헤더를 포함해 확인
            search_top = gtop - 24.0 if len(grp) == 2 else gtop - 2.0
            band_spans = [
                (idx, sp)
                for idx, sp in enumerate(page.spans)
                if idx not in used_spans
                and idx not in consumed_spans
                and idx not in consumed
                and gx0 - 6.0 <= sp.x_center <= gx1 + 6.0
                and search_top <= sp.y_center <= gbot + 2.0
            ]
            band_indices = [idx for idx, _ in band_spans if idx not in excluded_span_indices]
            evaluated = _evaluate_horizontal_ruled_band(
                page, grp, band_indices, existing_boxes + used_boxes
            )
            if evaluated is None:
                # 정수 셀이 확실한 머리글/바닥글(쪽번호성) 스팬으로 제외돼 검증에 실패한 소형
                # 가로선 표는 제외 스팬을 포함해 재검증한다. 영역이 사라지면 그 안의 셀이
                # 쪽번호로 삭제된다. 선 밖의 실제 쪽번호는 밴드(y <= gbot + 2) 밖이라 재검증에
                # 포함되지 않아 그대로 제거된다. 다만 첫 가로선 위(gtop 위)의 제외 스팬은
                # 격자 밖의 실제 쪽번호·머리글이므로 재검증 밴드와 표 영역에서 뺀다. 같은
                # 격자의 복원 후보선으로 이루어진 그룹은 재검증에 통과하면 표로 복원하되,
                # 제외 스팬은 행 구조에만 쓰고 셀 텍스트에서는 빼서 쪽번호성 숫자 칸이 본문
                # 셀로 새지 않게 한다. 그 밖에는 기존처럼 보호 영역만 남긴다.
                if any(idx in excluded_span_indices for idx, _ in band_spans):
                    relaxed_band = [
                        (idx, sp)
                        for idx, sp in band_spans
                        if not (idx in excluded_span_indices and sp.y_center < gtop)
                    ]
                    dropped_above = len(relaxed_band) != len(band_spans)
                    relaxed = _evaluate_horizontal_ruled_band(
                        page,
                        grp,
                        [idx for idx, _ in relaxed_band],
                        existing_boxes + used_boxes,
                    )
                    if relaxed is not None:
                        if grid_id is not None and not dropped_above:
                            rows, col_intervals, tbox = relaxed
                            skipped = frozenset(
                                id(sp) for idx, sp in relaxed_band if idx in excluded_span_indices
                            )
                            table_id = f"p{page.page:03d}_t{next_index + len(tables):02d}"
                            tables.append(
                                _build_table_from_rows_and_cols(
                                    page,
                                    rows,
                                    col_intervals,
                                    tbox,
                                    table_id=table_id,
                                    strategy=ParseStrategy.HORIZONTAL_RULED_TABLE,
                                    confidence=0.88,
                                    reason=(
                                        f"평행 가로선 {len(grp)}개와 제외 칸의 행 구조로 "
                                        f"{len(rows)}행x{len(col_intervals)}열 가로선 표를 복원함"
                                    ),
                                    skip_span_ids=skipped,
                                )
                            )
                            used_spans.update(
                                idx for idx, _ in relaxed_band if idx not in excluded_span_indices
                            )
                            consumed_spans.update(idx for idx, _ in relaxed_band)
                            used_boxes.append(tbox)
                        elif grid_id is None:
                            used_boxes.append(relaxed[2])
                        # grid_id가 있는데 dropped_above이면 첫 선 위 제외 스팬이 밴드에
                        # 섞여 있으므로 복원하지 않는다. 격자 자신의 보호 상자가 이미 선
                        # 범위를 덮으므로 새 상자를 더하지 않는다.
                continue

            rows, col_intervals, tbox = evaluated
            # 첫 가로선 바로 위(헤더 위치)의 맨숫자 전용 셀이 쪽번호로 제외됐더라도, 표 열
            # 위치와 정렬된 칸은 보호 영역으로 남겨 삭제되지 않게 한다. 꾸민 쪽번호 표기
            # (`Page 1` 등)는 맨숫자가 아니라 보호하지 않고, 표 열과 무관한(가운데 정렬)
            # 실제 쪽번호도 열 정렬 조건에서 걸러져 그대로 제거된다. 선에서 멀리 떨어진
            # 쪽번호는 밴드(첫 선 위 24pt 안) 밖이라 애초에 보호되지 않는다.
            guarded = [
                sp
                for idx, sp in band_spans
                if idx in excluded_span_indices
                and sp.y_center < gtop
                and in_top_page_number_zone(sp.top, page.height)
                and _HEADER_DIGIT_RE.match(sp.text)
                and _aligned_column_interval(sp, col_intervals) is not None
            ]
            used_boxes.extend(
                _header_digit_guard_boxes(
                    guarded,
                    col_intervals,
                    gtop,
                    row_spans=[sp for _, sp in band_spans],
                )
            )
            table_id = f"p{page.page:03d}_t{next_index + len(tables):02d}"
            tables.append(
                _build_table_from_rows_and_cols(
                    page,
                    rows,
                    col_intervals,
                    tbox,
                    table_id=table_id,
                    strategy=ParseStrategy.HORIZONTAL_RULED_TABLE,
                    confidence=0.88,
                    reason=(
                        f"평행 가로선 {len(grp)}개 내부의 텍스트 열 정렬로 "
                        f"{len(rows)}행x{len(col_intervals)}열 가로선 표를 복원함"
                    ),
                )
            )
            used_spans.update(band_indices)
            consumed_spans.update(idx for idx, _ in band_spans)
            if grid_id is None:
                regular_table_found = True
            used_boxes.append(tbox)

    return tables, used_spans, used_boxes


def _split_row_segments(row: list[RawTextSpan]) -> list[tuple[float, float, str]]:
    """한 행의 스팬들을 큰 가로 간격 기준으로 세그먼트(잠재적 셀)로 나눈다."""
    if not row:
        return []
    segs: list[list[RawTextSpan]] = [[row[0]]]
    for sp in row[1:]:
        prev = segs[-1][-1]
        gap = sp.x0 - prev.x1
        if gap > max(14.0, sp.font_size * 1.4):
            segs.append([sp])
        else:
            segs[-1].append(sp)
    return [(min(s.x0 for s in seg), max(s.x1 for s in seg), _join_spans_text(seg)) for seg in segs]


def _display_width_len(text: str) -> float:
    """한글·한자(W/F)는 2칸, 영문·숫자는 1칸으로 계산한 표시 폭."""
    import unicodedata

    return sum(2.0 if unicodedata.east_asian_width(ch) in ("W", "F") else 1.0 for ch in text)


def _is_likely_multi_column_prose(
    rows: list[list[RawTextSpan]],
    col_intervals: list[tuple[float, float]],
    page_width: float,
) -> bool:
    """2단 산문(논문/한국어 보고서)을 무선 표로 오인하지 않도록 판별한다."""
    n_cols = len(col_intervals)
    if n_cols > 3:
        return False

    col_widths = [b - a for a, b in col_intervals]
    wide_cols = sum(1 for w in col_widths if w >= page_width * 0.28)

    cell_texts: list[str] = []
    for row in rows:
        for _, _, txt in _split_row_segments(row):
            if txt.strip():
                cell_texts.append(txt.strip())

    if not cell_texts:
        return True

    avg_disp_len = sum(_display_width_len(t) for t in cell_texts) / len(cell_texts)
    numeric_or_code = sum(1 for t in cell_texts if _is_numeric_cell(t) or _CODE_CELL_RE.match(t))
    num_ratio = numeric_or_code / len(cell_texts)

    # 문장 어미·구두점이 나타나는 산문 셀 비율
    prose_markers = ("다.", "요.", "는다", "한다", "있다", "였다", "으로 ", "에서 ", "의 ", ". ")
    prose_hits = sum(1 for t in cell_texts if any(m in t for m in prose_markers))
    prose_ratio = prose_hits / len(cell_texts)

    # 2열이고 양쪽 모두 본문 폭이며 표시 폭이 길거나 산문 어미가 많고 수치/코드가 드물면 2단 본문
    if n_cols == 2 and wide_cols >= 2 and avg_disp_len >= 26.0 and num_ratio < 0.25:
        return True
    if n_cols == 2 and wide_cols >= 2 and prose_ratio >= 0.30 and num_ratio < 0.20:
        return True
    # 2열인데 셀 평균 표시 폭이 매우 길면(문장) 본문으로 판단
    if n_cols == 2 and avg_disp_len >= 36.0 and num_ratio < 0.25:
        return True
    # 저자·소속·이메일 그리드나 수치/코드가 전혀 없는 2열 짧은 텍스트 나열은 무선 표에서 제외
    email_hits = sum(1 for t in cell_texts if "@" in t)
    if email_hits >= 2 and num_ratio < 0.2:
        return True
    return n_cols == 2 and num_ratio == 0.0 and len(rows) <= 6


def _detect_borderless_tables(
    page: RawPageData,
    excluded_span_indices: set[int],
    existing_boxes: list[tuple[float, float, float, float]],
    next_index: int,
) -> tuple[list[ExtractedTable], set[int], list[tuple[float, float, float, float]]]:
    """테두리 선 없이 공백 정렬로 구성된 무선 표를 탐지한다."""
    remaining_indices = [i for i in range(len(page.spans)) if i not in excluded_span_indices]
    if len(remaining_indices) < 6:
        return [], set(), []

    # 인덱스 매핑을 보존하며 시각적 행 구성
    indexed_spans = sorted(
        [(i, page.spans[i]) for i in remaining_indices],
        key=lambda pair: (pair[1].y_center, pair[1].x0),
    )
    row_groups: list[list[tuple[int, RawTextSpan]]] = []
    for idx, sp in indexed_spans:
        if not row_groups:
            row_groups.append([(idx, sp)])
            continue
        cur = row_groups[-1]
        ref_y = sum(s.y_center for _, s in cur) / len(cur)
        ref_h = sum(s.font_size for _, s in cur) / len(cur)
        if abs(sp.y_center - ref_y) <= max(4.0, ref_h * 0.55):
            cur.append((idx, sp))
        else:
            row_groups.append([(idx, sp)])
    for grp in row_groups:
        grp.sort(key=lambda pair: pair[1].x0)

    # 연속된 다중 세그먼트(>=2열) 행 구간 추출
    runs: list[list[list[tuple[int, RawTextSpan]]]] = []
    cur_run: list[list[tuple[int, RawTextSpan]]] = []
    for grp in row_groups:
        spans_only = [sp for _, sp in grp]
        segs = _split_row_segments(spans_only)
        if len(segs) >= 2:
            if cur_run:
                prev_bot = max(sp.bottom for _, sp in cur_run[-1])
                cur_top = min(sp.top for _, sp in grp)
                avg_h = sum(sp.font_size for _, sp in grp) / len(grp)
                if cur_top - prev_bot > max(28.0, avg_h * 2.8):
                    if len(cur_run) >= 3:
                        runs.append(cur_run)
                    cur_run = [grp]
                    continue
            cur_run.append(grp)
        else:
            if len(cur_run) >= 3:
                runs.append(cur_run)
            cur_run = []
    if len(cur_run) >= 3:
        runs.append(cur_run)

    tables: list[ExtractedTable] = []
    used_spans: set[int] = set()
    used_boxes: list[tuple[float, float, float, float]] = []

    for run in runs:
        rows_spans = [[sp for _, sp in grp] for grp in run]
        all_spans = [sp for row in rows_spans for sp in row]
        x0 = min(sp.x0 for sp in all_spans)
        x1 = max(sp.x1 for sp in all_spans)
        top = min(sp.top for sp in all_spans)
        bot = max(sp.bottom for sp in all_spans)

        col_intervals = _infer_columns_from_rows(rows_spans, x0, x1)
        if len(col_intervals) < 2:
            continue
        if _is_likely_multi_column_prose(rows_spans, col_intervals, page.width):
            continue

        # 채움률 검증(빈 셀이 과반이면 우연한 정렬일 가능성이 큼)
        total_slots = len(rows_spans) * len(col_intervals)
        filled_slots = 0
        for row in rows_spans:
            hit_cols = {
                min(
                    range(len(col_intervals)),
                    key=lambda ci: abs(
                        (col_intervals[ci][0] + col_intervals[ci][1]) / 2.0 - sp.x_center
                    ),
                )
                for sp in row
            }
            filled_slots += len(hit_cols)
        fill_ratio = filled_slots / max(1, total_slots)
        if fill_ratio < 0.6:
            continue

        tbox = (x0, top, x1, bot)
        if any(bbox_iou(tbox, b) > 0.25 for b in existing_boxes + used_boxes):
            continue

        table_id = f"p{page.page:03d}_t{next_index + len(tables):02d}"
        tables.append(
            _build_table_from_rows_and_cols(
                page,
                rows_spans,
                col_intervals,
                tbox,
                table_id=table_id,
                strategy=ParseStrategy.BORDERLESS_TABLE,
                confidence=round(min(0.86, 0.68 + fill_ratio * 0.2), 2),
                reason=(
                    f"테두리선 없이 {len(rows_spans)}행x{len(col_intervals)}열 "
                    f"공백 정렬 패턴(셀 채움률 {fill_ratio:.0%})을 감지해 무선 표로 추출함"
                ),
            )
        )
        for grp in run:
            for idx, _ in grp:
                used_spans.add(idx)
        used_boxes.append(tbox)

    return tables, used_spans, used_boxes


def extract_ruled_tables(
    page: RawPageData,
    *,
    excluded_span_indices: set[int] | None = None,
) -> TableDetectionResult:
    """한 페이지에서 명시적 선 기반 표(격자형 + 가로선형)만 우선 추출한다."""
    excluded = set(excluded_span_indices or set())
    h_segs, v_segs, _ = _collect_axis_segments(page)

    all_tables: list[ExtractedTable] = []
    consumed_spans: set[int] = set()
    consumed_boxes: list[tuple[float, float, float, float]] = []
    # 가로선 표 탐지에는 표 영역만 점유 영역으로 넘긴다. 격자가 넘긴 글자 보호 상자는
    # 표 영역이 아니므로 뺀다(보호 상자는 자기 표 선 중심을 덮지 않아 안쪽 표 선 후보를
    # 막지 않는다). 거절된 열린 격자의 날개 보호 상자 등은 후보 선 자체를
    # rejected_h_lines로 걸러 처리하고, 다른 표 선이 없는 두 선 격자의 선은 후보로 남긴다.

    (
        ruled_tables,
        ruled_spans,
        ruled_boxes,
        rejected_h_lines,
        occupied_boxes,
        recoverable_h_lines,
    ) = _detect_ruled_grid_tables(page, h_segs, v_segs, excluded, next_index=1)
    all_tables.extend(ruled_tables)
    consumed_spans.update(ruled_spans)
    consumed_boxes.extend(ruled_boxes)

    h_tables, h_spans, h_boxes = _detect_horizontal_ruled_tables(
        page,
        h_segs,
        excluded | consumed_spans,
        occupied_boxes,
        next_index=len(all_tables) + 1,
        rejected_h_lines=rejected_h_lines,
        recoverable_h_lines=recoverable_h_lines,
        consumed_span_indices=set(consumed_spans),
    )
    all_tables.extend(h_tables)
    consumed_spans.update(h_spans)
    consumed_boxes.extend(h_boxes)

    all_tables.sort(key=lambda t: (t.bbox.top, t.bbox.x0))
    return TableDetectionResult(
        tables=all_tables,
        consumed_span_indices=frozenset(consumed_spans),
        consumed_table_boxes=tuple(consumed_boxes),
    )


def extract_borderless_tables(
    page: RawPageData,
    *,
    excluded_span_indices: set[int] | None = None,
    existing_boxes: tuple[tuple[float, float, float, float], ...] = (),
    next_index: int = 1,
) -> TableDetectionResult:
    """선 기반 표·시각 영역이 점유하지 않은 스팬에서 무선(공백 정렬) 표를 탐지한다."""
    b_tables, b_spans, b_boxes = _detect_borderless_tables(
        page,
        set(excluded_span_indices or set()),
        list(existing_boxes),
        next_index=next_index,
    )
    b_tables.sort(key=lambda t: (t.bbox.top, t.bbox.x0))
    return TableDetectionResult(
        tables=b_tables,
        consumed_span_indices=frozenset(b_spans),
        consumed_table_boxes=tuple(b_boxes),
    )


def extract_page_tables(
    page: RawPageData,
    *,
    excluded_span_indices: set[int] | None = None,
    detect_borderless: bool = True,
) -> TableDetectionResult:
    """한 페이지에서 격자형 → 가로선형 → 무선형 순으로 표를 탐지·추출한다."""
    ruled = extract_ruled_tables(page, excluded_span_indices=excluded_span_indices)
    if not detect_borderless:
        return ruled
    borderless = extract_borderless_tables(
        page,
        excluded_span_indices=set(excluded_span_indices or set())
        | set(ruled.consumed_span_indices),
        existing_boxes=ruled.consumed_table_boxes,
        next_index=len(ruled.tables) + 1,
    )
    combined = sorted([*ruled.tables, *borderless.tables], key=lambda t: (t.bbox.top, t.bbox.x0))
    return TableDetectionResult(
        tables=combined,
        consumed_span_indices=ruled.consumed_span_indices | borderless.consumed_span_indices,
        consumed_table_boxes=ruled.consumed_table_boxes + borderless.consumed_table_boxes,
    )
