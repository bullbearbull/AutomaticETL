"""PDF 레이아웃 분석 — 머리글/바닥글 제거, 다단(XY-Cut) 감지, 읽기 순서, 제목/목록/캡션 분류.

표(`tables.py`)와 시각 영역(`visuals.py`)이 점유한 스팬을 제외한 텍스트 스팬을 대상으로:
1. 문서 전체 본문 글꼴 크기 추정
2. 페이지 간 반복 머리글·바닥글 및 쪽번호 분리(탐지된 표 영역 안의 줄은 제외)
3. 스팬 → 시각적 텍스트 줄(가로 큰 간격은 다단 분리를 위해 유지)
4. 전폭 배너 + 다단 본문이 섞인 혼합 레이아웃까지 지원하는 밴드-컬럼 XY-Cut 다단 탐지
5. 읽기 순서 재구성 및 제목(H1~H4)·목록·캡션·코드/수식·본문 문단 분류
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from itertools import pairwise

from autoetl.parser.contracts import (
    BBox,
    ElementKind,
    ExtractedTable,
    OutlineEntry,
    ParseStrategy,
    VisualRegion,
)
from autoetl.parser.pdf.geometry import RawPageData, RawTextSpan, make_bbox, rect_contains_center

_PAGE_NUM_ONLY_RE = re.compile(
    r"^\s*(?:[-\u2013—]\s*\d{1,4}\s*[-\u2013—]|"
    r"page\s*\d{1,4}(?:\s*(?:/|of)\s*\d{1,4})?|"
    r"\d{1,4}\s*/\s*\d{1,4}|\d{1,4}\s*쪽|\d{1,4})\s*$",
    re.IGNORECASE,
)
_DIGIT_NORM_RE = re.compile(r"\d+")
_HEADING_PREFIX_RE = re.compile(
    r"^(?:제\s*\d+\s*[장절관편부조]|(?:참고|별첨|붙임)\s*\d+|"
    r"(?:chapter|section|part)\s+\d+|"
    r"\[[❶❷❸❹❺❻❼❽❾❿➊➋➌➍➎➏➐➑➒➓①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮]\s*|"
    r"\d+(?:\.\d+){0,3}\.?\s+\S|[IVXLCDM]+\.\s+\S|[가-힣]\.\s+\S)",
    re.IGNORECASE,
)
_LIST_ITEM_RE = re.compile(
    r"^\s*(?:[•▪▫■□●○◦◆◇※·\-\u2013—\*]\s+|"
    r"[▶▷▸▹►]\s*|"
    r"\(?[0-9a-zA-Z가-하]\)\s+|[0-9]{1,2}\)\s+|"
    r"[①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮❶❷❸❹❺❻❼❽❾❿➊➋➌➍➎➏➐➑➒➓]\s*)"
)
_CAPTION_TABLE_RE = re.compile(
    r"^\s*(?:[<\[]\s*)?(?:표|table|tbl\.?)\s*\d+(?:[-.]\d+)*\s*[>\]:.]?",
    re.IGNORECASE,
)
_CAPTION_FIGURE_RE = re.compile(
    r"^\s*(?:[<\[]\s*)?(?:그림|도표|차트|figure|fig\.?)\s*\d+(?:[-.]\d+)*\s*[>\]:.]?",
    re.IGNORECASE,
)
# 줄 끝 공백을 남기는 PDF인지 가릴 때: 표 칸처럼 짧은 줄은 빼고 볼 최소 줄 폭(글자 크기 배수)
_WRAP_MIN_WIDTH_EM = 10.0
# 줄 끝에 공백이 남은 자리가 이만큼은 있어야 공백을 남기는 PDF로 본다
_LINE_END_SPACE_MIN_KEPT = 3
# 앞줄 마지막 글자와 다음 줄 첫 글자가 이러면 그 사이에는 공백이 있었어야 한다
_SPACE_REQUIRED_WRAP_RE = re.compile(r",.|[A-Za-z]{2}", re.DOTALL)
# 그 자리들 가운데 공백이 빠진 비율이 이보다 크면 줄 끝 공백을 믿지 않는다. 글쓴이가 쉼표 뒤를
# 띄지 않았거나 표 칸에서 줄을 바꾼 자리도 섞이므로 조금은 봐준다.
_LINE_END_SPACE_MAX_DROPPED_RATIO = 0.2
# 다음 글자가 들어갈 자리가 없어 넘어간 줄인지 볼 때 오른쪽 끝에서 허용하는 거리(글자 크기 배수).
# 영문이나 숫자 덩어리가 통째로 넘어가면 줄 끝이 몇 글자 비므로 조금 넉넉하게 둔다.
_WRAP_BLOCK_EDGE_EM = 3.0
_WRAP_COLUMN_EDGE_EM = 6.0
_MONOSPACE_HINTS = ("courier", "consolas", "mono", "menlo", "inconsolata", "fira code", "d2coding")


@dataclass(frozen=True)
class TextLine:
    """같은 기준선에 놓인 인접 스팬을 합친 텍스트 줄 조각."""

    text: str
    x0: float
    top: float
    x1: float
    bottom: float
    font_size: float
    is_bold: bool
    is_monospace: bool
    span_indices: tuple[int, ...]
    # 줄 앞과 뒤에 공백이 그려져 있었는지. text는 앞뒤 공백을 뗀 글자라 따로 남긴다.
    starts_with_space: bool = False
    ends_with_space: bool = False

    @property
    def width(self) -> float:
        return max(0.0, self.x1 - self.x0)

    @property
    def height(self) -> float:
        return max(0.0, self.bottom - self.top)

    @property
    def y_center(self) -> float:
        return (self.top + self.bottom) / 2.0


@dataclass(frozen=True)
class LayoutTextBlock:
    """분류와 컬럼·읽기 순서가 부여된 텍스트 블록."""

    kind: ElementKind
    strategy: ParseStrategy
    column_index: int
    bbox: BBox
    text: str
    heading_level: int | None
    font_size: float
    is_bold: bool
    confidence: float


_SUPERSCRIPT_REF_RE = re.compile(r"^\s*(?:\d{1,2}\s*[)\]｣」]|[\u2217*]{1,3}|[†‡§※])\s*$")


@dataclass(frozen=True)
class PageLayoutResult:
    """한 페이지의 레이아웃 분석 결과."""

    text_blocks: list[LayoutTextBlock]
    header_footer_blocks: list[LayoutTextBlock]
    column_count: int
    column_gutters_x: list[float]
    line_count: int
    median_font_size: float | None
    max_font_size: float | None
    multi_column_char_ratio: float = 0.0


def estimate_document_body_font_size(pages: list[RawPageData]) -> float | None:
    """문서 전체에서 문자 수 가중 최빈값으로 본문 기준 글꼴 크기를 추정한다."""
    weights: Counter[float] = Counter()
    for page in pages:
        for sp in page.spans:
            n_chars = len(sp.text.strip())
            if n_chars == 0 or sp.font_size <= 3.0:
                continue
            bucket = round(sp.font_size * 2.0) / 2.0
            weights[bucket] += n_chars
    if not weights:
        return None
    return weights.most_common(1)[0][0]


def _is_hangul_syllable(ch: str) -> bool:
    return "가" <= ch <= "힣"


def _is_line_right_below(line: TextLine, below: TextLine) -> bool:
    """같은 문단의 바로 다음 줄로 볼 수 있는 자리인지(시작 위치·글자 크기·줄 간격)."""
    size = line.font_size
    return (
        abs(below.x0 - line.x0) <= size * 2.2
        and abs(below.font_size - size) <= 1.2
        and -size * 0.3 <= below.top - line.bottom <= size * 0.95
    )


def _iter_wrapped_line_pairs(lines: list[TextLine]) -> Iterable[tuple[TextLine, TextLine]]:
    """한 문단에서 이어진 것으로 보이는 위아래 줄 쌍을 돌려준다(짧은 줄은 표 칸일 수 있어 뺀다)."""
    for i, line in enumerate(lines):
        if line.width < line.font_size * _WRAP_MIN_WIDTH_EM:
            continue
        for below in lines[i + 1 : i + 6]:
            if _is_line_right_below(line, below):
                yield line, below
                break


def keeps_line_end_spaces(pages: list[RawPageData]) -> bool:
    """줄이 넘어간 자리의 공백을 글자로 남긴 PDF인지 문서 전체를 보고 판단한다.

    한글·워드·LibreOffice가 만든 PDF는 줄 끝 공백을 남기고, 크롬이 만든 PDF는 남기지 않는다.
    공백을 남기는 PDF에서만 "공백 없이 끝난 줄은 낱말 가운데서 넘어간 줄"이라고 말할 수 있다.
    쉼표 뒤와 영어 낱말 사이는 공백이 꼭 있어야 하는 자리이므로, 여기서 공백이 자주 빠지면
    믿지 않는다.
    """
    kept = 0
    required = 0
    dropped = 0
    for page in pages:
        horizontal = [i for i, sp in enumerate(page.spans) if sp.orientation == 0]
        for line, below in _iter_wrapped_line_pairs(_build_lines_from_spans(page, horizontal)):
            kept += line.ends_with_space
            if _SPACE_REQUIRED_WRAP_RE.fullmatch(line.text[-1] + below.text[0]):
                required += 1
                dropped += not (line.ends_with_space or below.starts_with_space)
    return (
        kept >= _LINE_END_SPACE_MIN_KEPT and dropped <= required * _LINE_END_SPACE_MAX_DROPPED_RATIO
    )


def _normalize_hf_text(text: str) -> str:
    return re.sub(r"\s+", " ", _DIGIT_NORM_RE.sub("#", text.strip())).lower()


def _build_lines_from_spans(
    page: RawPageData,
    span_indices: list[int],
) -> list[TextLine]:
    """스팬들을 y 기준선으로 묶되, 큰 가로 간격(다단/열 경계)은 별도 줄 조각으로 유지한다."""
    if not span_indices:
        return []

    ordered = sorted(
        [(i, page.spans[i]) for i in span_indices if page.spans[i].text.strip()],
        key=lambda pair: (pair[1].y_center, pair[1].x0),
    )
    if not ordered:
        return []

    y_bands: list[list[tuple[int, RawTextSpan]]] = []
    for idx, sp in ordered:
        if not y_bands:
            y_bands.append([(idx, sp)])
            continue
        cur = y_bands[-1]
        ref_y = sum(s.y_center for _, s in cur) / len(cur)
        ref_h = min(s.font_size for _, s in cur)
        if abs(sp.y_center - ref_y) <= max(3.5, ref_h * 0.5):
            cur.append((idx, sp))
        else:
            y_bands.append([(idx, sp)])

    lines: list[TextLine] = []
    for band in y_bands:
        band.sort(key=lambda pair: pair[1].x0)
        # 같은 줄이라도 가로 간격이 크면 다단/별도 블록으로 분리하되,
        # 단독 불릿 문자('•', 'o', '▪' 등) 뒤의 들여쓰기는 같은 줄로 유지한다.
        segments: list[list[tuple[int, RawTextSpan]]] = [[band[0]]]
        for idx, sp in band[1:]:
            prev_seg = segments[-1]
            prev_sp = prev_seg[-1][1]
            gap = sp.x0 - prev_sp.x1
            prev_txt = prev_sp.text.strip()
            is_bullet_lead = len(prev_seg) == 1 and prev_txt in (
                "•",
                "o",
                "O",
                "ㅇ",
                "▪",
                "▫",
                "■",
                "□",
                "●",
                "○",
                "◦",
                "▸",
                "▹",
                "►",
                "·",
                "-",
                "※",
            )
            split_threshold = (
                max(28.0, max(prev_sp.font_size, sp.font_size) * 2.5)
                if is_bullet_lead
                else max(16.0, max(prev_sp.font_size, sp.font_size) * 1.45)
            )
            if gap > split_threshold:
                segments.append([(idx, sp)])
            else:
                prev_seg.append((idx, sp))

        for seg in segments:
            joined = _join_line_spans(seg)
            if not joined:
                continue

            total_chars = sum(max(1, len(s.text.strip())) for _, s in seg)
            avg_size = sum(s.font_size * max(1, len(s.text.strip())) for _, s in seg) / total_chars
            bold_chars = sum(len(s.text.strip()) for _, s in seg if s.is_bold)
            mono_chars = sum(
                len(s.text.strip())
                for _, s in seg
                if any(hint in s.font_name.lower() for hint in _MONOSPACE_HINTS)
            )
            lines.append(
                TextLine(
                    text=joined,
                    x0=min(s.x0 for _, s in seg),
                    top=min(s.top for _, s in seg),
                    x1=max(s.x1 for _, s in seg),
                    bottom=max(s.bottom for _, s in seg),
                    font_size=round(avg_size, 2),
                    is_bold=(bold_chars / max(1, total_chars)) >= 0.6,
                    is_monospace=(mono_chars / max(1, total_chars)) >= 0.6,
                    span_indices=tuple(i for i, _ in seg),
                    starts_with_space=seg[0][1].text.startswith(" "),
                    ends_with_space=seg[-1][1].text.endswith(" "),
                )
            )
    return lines


# 머리글/바닥글 후보 영역(페이지 상단 11%·하단 11%)과 쪽번호만 인정하는 가장자리(8%·92%)
_HF_TOP_ZONE_RATIO = 0.11
_HF_BOTTOM_ZONE_RATIO = 0.89
_HF_PAGE_NUM_TOP_RATIO = 0.08
_HF_PAGE_NUM_BOTTOM_RATIO = 0.92
# 같은 서명이 페이지마다 같은 위치에 있을 때만 "확실한" 머리글/바닥글로 본다
# (허용 오차: 페이지 높이 비율·최소 pt)
_HF_SAME_POSITION_RATIO = 0.01
_HF_SAME_POSITION_MIN_PT = 4.0
# 같은 행의 셀 조각(작은 세로 어긋남)을 다른 행으로 세지 않는 최소 세로 간격
_HF_ROW_GAP_PT = 6.0
# 숫자만 다른 표 행 패턴으로 볼 최소 반복 횟수
_HF_ROW_PATTERN_MIN_LINES = 2
# 이 이상의 행이 같은 영역에서 겹치면 본문 재반복 없이도 표 행 패턴으로 인정
_HF_ROW_PATTERN_STRONG_ROWS = 3
# 사전 탐지 영역을 표 행 보호 근거로 인정하려면 영역 안에 겹쳐야 하는 최소 행 수
# (같은 기준선의 줄 조각은 한 행으로 센다)
_HF_REGION_MIN_OVERLAP_ROWS = 2
# 표 행으로 인정할 인접 행 사이의 최대 세로 간격. 머리글 한 줄 + 바닥글 한 줄처럼
# 페이지 양 끝에만 떨어진 줄 쌍은 표 행이 아니므로 보호 근거에서 제외한다.
_HF_REGION_MAX_ROW_PITCH = 120.0

Region = tuple[float, float, float, float]


@dataclass(frozen=True)
class _HfZoneIndex:
    """문서 전체 페이지의 상·하단 영역 줄과 정규화 서명 집계(머리글/바닥글 판정 공용)."""

    threshold: int
    top_lines: dict[int, list[TextLine]]
    bottom_lines: dict[int, list[TextLine]]
    # 서명 → {페이지: {페이지 가장자리로부터의 거리}}
    header_positions: dict[str, dict[int, set[float]]]
    footer_positions: dict[str, dict[int, set[float]]]
    alternating_headers: frozenset[str]
    alternating_footers: frozenset[str]
    # 같은 영역 안에서 여러 줄에 걸쳐 반복되는, 숫자만 다른 표 행 서명
    row_pattern_headers: frozenset[str]
    row_pattern_footers: frozenset[str]
    # 페이지별, 상·하단 영역 밖 본문 줄의 서명 빈도
    body_signature_counts: dict[int, Counter[str]]
    # 상·하단 영역 밖 본문 줄에서 임계 페이지 수 이상에 걸쳐 나타나는 서명
    # (머리글/바닥글이 아니라 본문에서 반복되는 줄이므로 제거에서 제외)
    body_repeated_signatures: frozenset[str]

    def _positions(self, signature: str, *, top: bool) -> dict[int, set[float]]:
        positions = self.header_positions if top else self.footer_positions
        return positions.get(signature, {})

    def is_repeated(self, signature: str, *, top: bool) -> bool:
        alternating = self.alternating_headers if top else self.alternating_footers
        return len(self._positions(signature, top=top)) >= self.threshold or (
            signature in alternating
        )

    def is_row_pattern(self, signature: str, *, top: bool) -> bool:
        row_patterns = self.row_pattern_headers if top else self.row_pattern_footers
        return signature in row_patterns

    def recurs_in_body(self, page_number: int, signature: str) -> bool:
        """숫자 포함 서명이 같은 페이지의 본문(상·하단 영역 밖)에서도 반복되는지 판정한다."""
        if "#" not in signature:
            return False
        return self.body_signature_counts[page_number][signature] >= _HF_ROW_PATTERN_MIN_LINES

    def is_body_repeated(self, signature: str) -> bool:
        """서명이 상·하단 영역 밖 본문 줄에서 엄격한 임계 페이지 수 이상에 걸쳐 나타나는지 판정한다.

        숫자 유무와 무관하게, 본문에서 여러 페이지에 걸쳐 반복되는 줄은 머리글/바닥글이
        아니라 본문 내용으로 본다. 단, 진짜 머리글/바닥글이 일부 페이지 본문에 우연히 겹쳐도
        제거되지 않도록, 본문 반복 임계는 반복 머리글 임계보다 엄격하게(대부분의 페이지) 잡는다.
        """
        return signature in self.body_repeated_signatures

    def is_at_same_position(
        self, signature: str, page: RawPageData, anchor_y: float, *, top: bool
    ) -> bool:
        """임계 페이지 수 이상에서 같은 서명이 거의 같은 높이에 나타나는지 판정한다."""
        tolerance = max(_HF_SAME_POSITION_MIN_PT, page.height * _HF_SAME_POSITION_RATIO)
        pages_at_y = sum(
            1
            for anchors in self._positions(signature, top=top).values()
            if any(abs(anchor - anchor_y) <= tolerance for anchor in anchors)
        )
        if pages_at_y >= self.threshold:
            return True
        alternating = self.alternating_headers if top else self.alternating_footers
        return signature in alternating and pages_at_y >= 2


def in_top_page_number_zone(top: float, page_height: float) -> bool:
    """스팬 상단이 페이지 상단 쪽번호 구역(상단 8%) 안에 있는지 판정한다.

    표 탐지(`tables.py`) 등 다른 모듈이 상단 쪽번호 구역 기준을 공유하도록 공개한다.
    """
    return top <= page_height * _HF_PAGE_NUM_TOP_RATIO


def _is_page_number_line(line: TextLine, page: RawPageData, *, top: bool) -> bool:
    """페이지 가장자리에 홀로 있는 숫자(쪽번호) 줄인지 판정한다."""
    if not _PAGE_NUM_ONLY_RE.match(line.text):
        return False
    if top:
        return in_top_page_number_zone(line.top, page.height)
    return line.bottom >= page.height * _HF_PAGE_NUM_BOTTOM_RATIO


def _edge_anchor_y(line: TextLine, page: RawPageData, *, top: bool) -> float:
    """머리글은 페이지 위 가장자리부터, 바닥글은 아래 가장자리부터의 거리."""
    return line.top if top else page.height - line.bottom


def _count_distinct_rows(anchor_ys: Sequence[float]) -> int:
    """허용 오차보다 멀리 떨어진 세로 위치(행)의 개수를 센다."""
    if not anchor_ys:
        return 0
    ordered = sorted(anchor_ys)
    return 1 + sum(1 for prev, cur in pairwise(ordered) if cur - prev > _HF_ROW_GAP_PT)


def _line_inside_regions(line: TextLine, regions: Iterable[Region]) -> bool:
    box = (line.x0, line.top, line.x1, line.bottom)
    return any(rect_contains_center(region, box, margin=2.0) for region in regions)


def _region_has_table_rows(region: Region, lines: Sequence[TextLine]) -> bool:
    """영역 전체(상·하단 영역 밖 본문 줄 포함)에서 표 행다운 고유 행이 둘 이상인지 판정한다.

    선(격자·가로선)으로 확인된 표 영역은 호출부에서 무조건 보호하므로, 이 판정은 선이 없는
    무선 표 영역에만 적용된다. 같은 기준선의 가로 조각은 `_count_distinct_rows`와 같은 y 중심
    군집으로 한 행으로 센다. 행 수만으로는 머리글 한 줄 + 바닥글 한 줄처럼 페이지 양 끝에만
    떨어진 줄 쌍도 2행으로 세어지므로, 인접 행(최대 행 간격 이내)이 실제로 존재하는지 함께
    확인해 표 행 구조를 요구한다.
    """
    ys = sorted(
        ln.y_center
        for ln in lines
        if rect_contains_center(region, (ln.x0, ln.top, ln.x1, ln.bottom), margin=2.0)
    )
    if not ys:
        return False
    centers: list[float] = []
    run: list[float] = [ys[0]]
    for y in ys[1:]:
        if y - run[-1] > _HF_ROW_GAP_PT:
            centers.append(sum(run) / len(run))
            run = [y]
        else:
            run.append(y)
    centers.append(sum(run) / len(run))
    if len(centers) < _HF_REGION_MIN_OVERLAP_ROWS:
        return False
    return any(cur - prev <= _HF_REGION_MAX_ROW_PITCH for prev, cur in pairwise(centers))


def _collect_row_pattern_signatures(
    zone_lines: dict[int, list[TextLine]],
    body_signature_counts: dict[int, Counter[str]],
) -> frozenset[str]:
    """표 행처럼 반복되는 숫자 포함 서명을 찾는다.

    같은 페이지의 같은 영역에서 서명이 셋 이상의 줄(행)에 걸쳐 나타나면(예: `29 품목 029`,
    `30 품목 030`, `31 품목 031`) 페이지마다 반복되는 표 행이지 머리글/바닥글이 아니다.
    두 줄만 겹치는 경우는 본문(상·하단 영역 밖)에서 같은 서명이 재반복되는 증거가 있어야
    표 행으로 본다. 그렇지 않으면 `Revision 1`/`Revision 2`처럼 숫자만 다른 두 머리글 줄이
    표 행으로 오인되어 제거되지 않는다. 숫자가 없는 서명은 장식용 구분선처럼 같은 글자가
    위아래로 반복되는 머리글/바닥글일 수 있어 제외하지 않는다.
    """
    patterns: set[str] = set()
    for page, lines in zone_lines.items():
        anchor_ys: dict[str, list[float]] = {}
        for ln in lines:
            signature = _normalize_hf_text(ln.text)
            if "#" in signature:
                anchor_ys.setdefault(signature, []).append(ln.y_center)
        for signature, ys in anchor_ys.items():
            n_rows = _count_distinct_rows(ys)
            if n_rows >= _HF_ROW_PATTERN_STRONG_ROWS or (
                n_rows >= _HF_ROW_PATTERN_MIN_LINES
                and body_signature_counts[page][signature] >= _HF_ROW_PATTERN_MIN_LINES
            ):
                patterns.add(signature)
    return frozenset(patterns)


def _find_alternating_signatures(
    positions: dict[str, dict[int, set[float]]],
    threshold: int,
    tolerance: float,
) -> frozenset[str]:
    """홀수·짝수 페이지에서 번갈아 같은 높이에 나타나는 머리글/바닥글 서명을 찾는다."""
    page_counts = {signature: len(pages) for signature, pages in positions.items()}
    candidates = [signature for signature, count in page_counts.items() if count >= 2]
    alternating: set[str] = set()
    for idx, first in enumerate(candidates):
        first_pages = positions[first]
        first_anchors = [y for anchors in first_pages.values() for y in anchors]
        for second in candidates[idx + 1 :]:
            second_pages = positions[second]
            # 번갈아 찍는 머리글은 한쪽이 홀수 쪽에만, 다른 쪽이 짝수 쪽에만 있다.
            first_parity = {page % 2 for page in first_pages}
            second_parity = {page % 2 for page in second_pages}
            if len(first_parity) != 1 or len(second_parity) != 1 or first_parity == second_parity:
                continue
            if page_counts[first] + page_counts[second] < threshold:
                continue
            second_anchors = [y for anchors in second_pages.values() for y in anchors]
            if any(abs(a - b) <= tolerance for a in first_anchors for b in second_anchors):
                alternating.update((first, second))
    return frozenset(alternating)


def _index_hf_zones(pages: list[RawPageData]) -> _HfZoneIndex:
    """모든 페이지의 상·하단 영역 줄과 서명 위치를 한 번에 모은다."""
    threshold = max(2, int(len(pages) * 0.6)) if len(pages) >= 3 else 9999
    top_lines: dict[int, list[TextLine]] = {}
    bottom_lines: dict[int, list[TextLine]] = {}
    header_positions: dict[str, dict[int, set[float]]] = {}
    footer_positions: dict[str, dict[int, set[float]]] = {}
    body_signature_counts: dict[int, Counter[str]] = {}

    for page in pages:
        # 전체 줄은 상·하단 영역·본문 서명 집계에만 쓰고 보관하지 않는다(메모리). 영역 보호
        # 판정(`detect_running_headers_footers`)은 표 영역이 있는 페이지에서만 줄을 다시 만든다.
        all_lines = _build_lines_from_spans(page, list(range(len(page.spans))))
        tops = [ln for ln in all_lines if ln.top <= page.height * _HF_TOP_ZONE_RATIO]
        bottoms = [ln for ln in all_lines if ln.bottom >= page.height * _HF_BOTTOM_ZONE_RATIO]
        top_lines[page.page] = tops
        bottom_lines[page.page] = bottoms
        zone_lines = set(tops) | set(bottoms)
        body_signature_counts[page.page] = Counter(
            _normalize_hf_text(ln.text) for ln in all_lines if ln not in zone_lines
        )
        for ln in tops:
            signature = _normalize_hf_text(ln.text)
            header_positions.setdefault(signature, {}).setdefault(page.page, set()).add(
                _edge_anchor_y(ln, page, top=True)
            )
        for ln in bottoms:
            signature = _normalize_hf_text(ln.text)
            footer_positions.setdefault(signature, {}).setdefault(page.page, set()).add(
                _edge_anchor_y(ln, page, top=False)
            )

    # 본문(상·하단 영역 밖)에서 임계 페이지 수 이상에 걸쳐 나타나는 서명은 본문 반복 줄로 본다.
    # 본문 반복 임계는 반복 머리글 임계(60%)보다 엄격하게 페이지의 80% 이상으로 잡는다. 완화된
    # 임계를 쓰면 진짜 머리글/바닥글이 일부 페이지 본문에 우연히 겹치는 것만으로 모든 페이지에서
    # 제거되지 않는다. 대부분의 페이지 본문에 나타나는 줄만 본문 내용으로 예외 처리한다.
    body_threshold = max(threshold, (len(pages) * 4 + 4) // 5)
    body_page_counts: Counter[str] = Counter()
    for counts in body_signature_counts.values():
        body_page_counts.update(counts.keys())
    body_repeated_signatures = frozenset(
        signature for signature, n_pages in body_page_counts.items() if n_pages >= body_threshold
    )

    position_tolerance = max(
        _HF_SAME_POSITION_MIN_PT,
        max((page.height for page in pages), default=0.0) * _HF_SAME_POSITION_RATIO,
    )
    alternating_headers = _find_alternating_signatures(
        header_positions, threshold, position_tolerance
    )
    alternating_footers = _find_alternating_signatures(
        footer_positions, threshold, position_tolerance
    )

    return _HfZoneIndex(
        threshold=threshold,
        top_lines=top_lines,
        bottom_lines=bottom_lines,
        header_positions=header_positions,
        footer_positions=footer_positions,
        alternating_headers=alternating_headers,
        alternating_footers=alternating_footers,
        row_pattern_headers=_collect_row_pattern_signatures(top_lines, body_signature_counts),
        row_pattern_footers=_collect_row_pattern_signatures(bottom_lines, body_signature_counts),
        body_signature_counts=body_signature_counts,
        body_repeated_signatures=body_repeated_signatures,
    )


def _certain_header_footer_spans(index: _HfZoneIndex, page: RawPageData) -> set[int]:
    """표 영역 사전 탐지에서 제외할 확실한 머리글/바닥글·쪽번호 스팬을 고른다.

    실제 머리글/바닥글이 표 행으로 흡수되어 표 영역 보호를 받지 않도록, 여기서는 쪽번호와
    "임계 페이지 수 이상에서 같은 서명이 거의 같은 위치에 반복되는" 줄만 제외한다. 위치가
    페이지마다 다른 줄이나 숫자만 다른 표 행 패턴은 표 탐지에 그대로 참여시킨다.
    """
    marked: set[int] = set()
    for top, lines in ((True, index.top_lines[page.page]), (False, index.bottom_lines[page.page])):
        for ln in lines:
            if _is_page_number_line(ln, page, top=top):
                marked.update(ln.span_indices)
                continue
            signature = _normalize_hf_text(ln.text)
            if (
                index.is_repeated(signature, top=top)
                and not index.is_row_pattern(signature, top=top)
                and not index.recurs_in_body(page.page, signature)
                and not index.is_body_repeated(signature)
                and index.is_at_same_position(
                    signature, page, _edge_anchor_y(ln, page, top=top), top=top
                )
            ):
                marked.update(ln.span_indices)
    return marked


def build_hf_zone_index(pages: list[RawPageData]) -> _HfZoneIndex:
    """머리글/바닥글 판정 공용 영역 인덱스를 만든다(여러 판정에서 한 번만 만들어 재사용)."""
    return _index_hf_zones(pages)


def find_certain_header_footer_spans(
    pages: list[RawPageData], *, index: _HfZoneIndex | None = None
) -> dict[int, frozenset[int]]:
    """표 영역 사전 탐지에서 제외할 확실한 머리글/바닥글·쪽번호 스팬을 페이지별로 찾는다."""
    if index is None:
        index = _index_hf_zones(pages)
    return {page.page: frozenset(_certain_header_footer_spans(index, page)) for page in pages}


def detect_running_headers_footers(
    pages: list[RawPageData],
    *,
    table_regions: Mapping[int, Sequence[Region]] | None = None,
    ruled_regions: Mapping[int, Sequence[Region]] | None = None,
    index: _HfZoneIndex | None = None,
) -> tuple[dict[int, frozenset[int]], bool, bool]:
    """문서 전체를 훑어 반복 머리글·바닥글과 쪽번호 스팬 인덱스를 찾아낸다.

    서명 비교는 숫자를 `#`로 바꿔 하므로, 페이지 상·하단 영역에 걸친 표의 행(`29 품목 029 …`,
    `30 품목 030 …`)이 페이지마다 같은 서명으로 반복되어 머리글/바닥글로 오판될 수 있다.
    `table_regions`(사전 탐지된 표 영역) 안의 줄과 같은 영역 안에서 여러 줄에 걸쳐 반복되는
    숫자 포함 서명은 머리글/바닥글에서 제외해 표 행이 삭제되지 않게 한다.

    선(격자·가로선)으로 확인된 표 영역(`ruled_regions`)은 행 수·행 간격과 무관하게 항상
    보호한다. 행 간격 검사(`_region_has_table_rows`)는 선이 없는 무선 표 영역에만 적용한다.
    무선 표 영역 보호 근거는 영역 전체(상·하단 영역 밖 본문 줄 포함)에서 겹치는 고유 행 수로
    판단하며, 같은 기준선의 줄 조각은 한 행으로 세므로, 한 행짜리 머리글이 두 조각으로
    나뉘었다는 이유만으로 그림/도식 오탐 영역이 실제 머리글/바닥글을 가리지 않는다.
    """
    if index is None:
        index = _index_hf_zones(pages)

    result: dict[int, frozenset[int]] = {}
    has_header = False
    has_footer = False

    for page in pages:
        regions: Sequence[Region] = (table_regions or {}).get(page.page, ())
        ruled_set = set((ruled_regions or {}).get(page.page, ()))
        # 표 영역이 있는 페이지에서만 전체 줄을 다시 만들어 행 수를 센다(메모리). 선 확인
        # 영역은 무조건 보호하므로 행 수 검사는 무선 표 영역에만 필요하고, 모든 영역이
        # 선 확인 영역이면 줄 재구성 자체를 생략한다.
        if regions:
            if any(region not in ruled_set for region in regions):
                page_lines = _build_lines_from_spans(page, list(range(len(page.spans))))
                protective_regions = [
                    region
                    for region in regions
                    if region in ruled_set or _region_has_table_rows(region, page_lines)
                ]
            else:
                protective_regions = list(regions)
        else:
            protective_regions = []
        marked: set[int] = set()
        for top, lines in (
            (True, index.top_lines[page.page]),
            (False, index.bottom_lines[page.page]),
        ):
            for ln in lines:
                if _line_inside_regions(ln, protective_regions):
                    continue
                signature = _normalize_hf_text(ln.text)
                if _is_page_number_line(ln, page, top=top) or (
                    index.is_repeated(signature, top=top)
                    and not index.is_row_pattern(signature, top=top)
                    and not index.is_body_repeated(signature)
                ):
                    marked.update(ln.span_indices)
                    if top:
                        has_header = True
                    else:
                        has_footer = True
        result[page.page] = frozenset(marked)

    return result, has_header, has_footer


def _find_vertical_gutters_in_band(
    lines: list[TextLine],
    page_w: float,
    body_font_size: float,
) -> list[float]:
    """한 수평 밴드 안의 텍스트 줄 x 투영에서 다단 여백(gutter)의 중심 x 좌표를 찾는다."""
    if len(lines) < 4:
        return []

    x_min = min(ln.x0 for ln in lines)
    x_max = max(ln.x1 for ln in lines)
    span_w = x_max - x_min
    if span_w < page_w * 0.45:
        return []

    n_bins = int(span_w) + 1
    occ = [0] * n_bins
    for ln in lines:
        b0 = max(0, int(ln.x0 - x_min))
        b1 = min(n_bins - 1, int(ln.x1 - x_min))
        for b in range(b0, b1 + 1):
            occ[b] += 1

    min_gutter_w = max(10, round(body_font_size * 1.0))
    # 가장자리 15% 안쪽의 내부 여백만 탐색
    margin_bins = max(10, int(n_bins * 0.15))

    gutters: list[float] = []
    i = margin_bins
    end_limit = n_bins - margin_bins
    while i < end_limit:
        if occ[i] == 0:
            start = i
            while i < end_limit and occ[i] == 0:
                i += 1
            gap_w = i - start
            if gap_w >= min_gutter_w:
                gutter_x = x_min + (start + i) / 2.0
                left_lines = [ln for ln in lines if ln.x1 <= gutter_x + 2.0]
                right_lines = [ln for ln in lines if ln.x0 >= gutter_x - 2.0]
                crossing = [ln for ln in lines if ln.x0 < gutter_x - 2.0 and ln.x1 > gutter_x + 2.0]
                if len(left_lines) >= 2 and len(right_lines) >= 2 and len(crossing) == 0:
                    # 같은 줄의 가로 조각을 별도 행으로 세지 않도록 고유 행 수·텍스트 밀도 검증
                    row_step = max(6.0, body_font_size * 0.7)
                    left_rows = {round(ln.y_center / row_step) for ln in left_lines}
                    right_rows = {round(ln.y_center / row_step) for ln in right_lines}
                    left_chars = sum(len(ln.text.strip()) for ln in left_lines)
                    right_chars = sum(len(ln.text.strip()) for ln in right_lines)
                    if (
                        len(left_rows) < 2
                        or len(right_rows) < 2
                        or left_chars < 20
                        or right_chars < 20
                    ):
                        continue
                    # 좌우 컬럼이 실제로 수직 겹치는지 확인(서명·주석·표 위 단위 표기 오탐 방지)
                    l_top = min(ln.top for ln in left_lines)
                    l_bot = max(ln.bottom for ln in left_lines)
                    r_top = min(ln.top for ln in right_lines)
                    r_bot = max(ln.bottom for ln in right_lines)
                    ov = min(l_bot, r_bot) - max(l_top, r_top)
                    min_h = max(1.0, min(l_bot - l_top, r_bot - r_top))
                    pair_tol = max(48.0, body_font_size * 3.5)
                    has_parallel_pair = any(
                        abs(ll.y_center - rl.y_center) <= pair_tol
                        for ll in left_lines
                        for rl in right_lines
                    )
                    if ov >= body_font_size * 1.5 and ov / min_h >= 0.25 and has_parallel_pair:
                        gutters.append(round(gutter_x, 2))
        else:
            i += 1

    return gutters[:3]  # 최대 4단까지 지원


def _split_into_reading_groups(
    lines: list[TextLine],
    page_w: float,
    body_font_size: float,
    excluded_boxes: tuple[tuple[float, float, float, float], ...] = (),
) -> tuple[list[tuple[int, list[TextLine]]], int, list[float], float]:
    """혼합 레이아웃(전폭 배너 + 다단 본문)을 지원하며 읽기 순서 그룹을 구성한다.

    단일 컬럼 연속 구간은 합쳐 문단의 마지막 짧은 줄이 분리되지 않게 보존한다.
    반환: ([(column_index, lines_in_column_top_to_bottom), ...], max_column_count, all_gutters)
    """
    if not lines:
        return [], 1, [], 0.0

    ordered = sorted(lines, key=lambda ln: (ln.top, ln.x0))
    content_x0 = min(ln.x0 for ln in ordered)
    content_x1 = max(ln.x1 for ln in ordered)
    content_w = max(1.0, content_x1 - content_x0)
    mid_x = (content_x0 + content_x1) / 2.0

    # 1단계: 페이지 중앙을 가로지르는 전폭 줄·전폭 표/시각 영역을 경계로 수평 밴드 분할
    def is_full_width(ln: TextLine) -> bool:
        return (
            ln.width >= max(content_w * 0.58, page_w * 0.50)
            and ln.x0 < mid_x - 20.0
            and ln.x1 > mid_x + 20.0
        )

    fw_divider_ys = sorted(
        (box[1] + box[3]) / 2.0
        for box in excluded_boxes
        if (box[2] - box[0]) >= max(content_w * 0.55, page_w * 0.48)
        and box[0] < mid_x - 20.0
        and box[2] > mid_x + 20.0
    )

    bands: list[tuple[bool, list[TextLine]]] = []  # (is_banner, band_lines)
    for ln in ordered:
        banner = is_full_width(ln)
        crossed_divider = False
        if bands and fw_divider_ys:
            prev_y = bands[-1][1][-1].y_center
            cur_y = ln.y_center
            crossed_divider = any(prev_y < div_y < cur_y for div_y in fw_divider_ys)
        if not bands or bands[-1][0] != banner or crossed_divider:
            bands.append((banner, [ln]))
        else:
            bands[-1][1].append(ln)

    # 각 밴드가 실제로 다단인지 먼저 판정하고, 연속된 단일 컬럼 밴드는 하나로 병합
    raw_groups: list[tuple[bool, int, list[TextLine]]] = []  # (is_multi_col, col_idx, lines)
    max_cols = 1
    detected_gutters: list[float] = []

    for is_banner, band_lines in bands:
        if is_banner or len(band_lines) < 4:
            raw_groups.append((False, 0, band_lines))
            continue

        gutters = _find_vertical_gutters_in_band(band_lines, page_w, body_font_size)
        head_banners: list[TextLine] = []
        tail_banners: list[TextLine] = []
        column_lines = band_lines
        # 두 단 사이를 가로지르며 위·아래로 떨어진 줄은 배너로 떼어 다단 탐지를 지킨다.
        band_mid_x = (min(ln.x0 for ln in band_lines) + max(ln.x1 for ln in band_lines)) / 2.0
        crossing = [
            ln for ln in band_lines if ln.x0 < band_mid_x - 2.0 and ln.x1 > band_mid_x + 2.0
        ]
        if 0 < len(crossing) < len(band_lines):
            crossing_set = set(crossing)
            others = [ln for ln in band_lines if ln not in crossing_set]
            min_y = min(ln.y_center for ln in others)
            max_y = max(ln.y_center for ln in others)
            head = sorted(
                (ln for ln in crossing if ln.y_center < min_y),
                key=lambda ln: (ln.top, ln.x0),
            )
            tail = sorted(
                (ln for ln in crossing if ln.y_center > max_y),
                key=lambda ln: (ln.top, ln.x0),
            )
            if head or tail:
                banner_set = set(head) | set(tail)
                without_banners = [ln for ln in band_lines if ln not in banner_set]
                split_gutters = _find_vertical_gutters_in_band(
                    without_banners, page_w, body_font_size
                )
                if split_gutters:
                    gutters = split_gutters
                    column_lines = without_banners
                    head_banners = head
                    tail_banners = tail
        if not gutters:
            raw_groups.append((False, 0, band_lines))
            continue

        if head_banners:
            raw_groups.append((False, 0, head_banners))
        n_cols = len(gutters) + 1
        max_cols = max(max_cols, n_cols)
        for g in gutters:
            if not any(abs(g - prev) <= 10.0 for prev in detected_gutters):
                detected_gutters.append(g)

        col_buckets: list[list[TextLine]] = [[] for _ in range(n_cols)]
        for ln in column_lines:
            cx = (ln.x0 + ln.x1) / 2.0
            col_idx = 0
            for g in gutters:
                if cx > g:
                    col_idx += 1
            col_buckets[col_idx].append(ln)

        for ci, bucket in enumerate(col_buckets):
            if bucket:
                bucket.sort(key=lambda ln: (ln.top, ln.x0))
                raw_groups.append((True, ci, bucket))
        if tail_banners:
            raw_groups.append((False, 0, tail_banners))

    # 연속된 단일 컬럼 구간을 병합해 문단의 마지막 짧은 줄이 깨지지 않게 유지
    reading_groups: list[tuple[int, list[TextLine]]] = []
    pending_single: list[TextLine] = []
    mc_chars = 0
    total_chars = 0
    for is_mc, ci, grp_lines in raw_groups:
        grp_chars = sum(len(ln.text.strip()) for ln in grp_lines)
        total_chars += grp_chars
        if not is_mc:
            pending_single.extend(grp_lines)
        else:
            mc_chars += grp_chars
            if pending_single:
                pending_single.sort(key=lambda ln: (ln.top, ln.x0))
                reading_groups.append((0, pending_single))
                pending_single = []
            reading_groups.append((ci, grp_lines))
    if pending_single:
        pending_single.sort(key=lambda ln: (ln.top, ln.x0))
        reading_groups.append((0, pending_single))

    detected_gutters.sort()
    mc_ratio = round(mc_chars / total_chars, 4) if total_chars > 0 else 0.0
    return reading_groups, max_cols, detected_gutters, mc_ratio


def _outline_heading_level(font_size_ratio: float) -> int:
    """Choose the heading level of a line matched to the PDF outline."""
    if font_size_ratio >= 1.45:
        return 1
    if font_size_ratio >= 1.15:
        return 2
    return 3


def _classify_line_kind(
    line: TextLine,
    *,
    body_font_size: float,
    outline_titles: set[str],
) -> tuple[ElementKind, int | None, float]:
    """단일 줄의 요소 유형(제목·목록·캡션·코드·본문)과 제목 레벨을 판정한다."""
    text = line.text.strip()
    ratio = line.font_size / max(1.0, body_font_size)

    if _CAPTION_TABLE_RE.match(text) or _CAPTION_FIGURE_RE.match(text):
        return ElementKind.CAPTION, None, 0.92

    if _LIST_ITEM_RE.match(text) or text.startswith(("o ", "O ", "ㅇ ")):
        return ElementKind.LIST_ITEM, None, 0.90

    if line.is_monospace and len(text) >= 4:
        return ElementKind.FORMULA_OR_CODE, None, 0.85

    # 북마크(Outline) 제목과 일치하면 높은 신뢰도의 제목
    norm_text = re.sub(r"\s+", " ", text).lower()
    if norm_text in outline_titles and len(text) <= 120:
        level = _outline_heading_level(ratio)
        return ElementKind.HEADING, level, 0.96

    # 글꼴 크기 기반 제목 판정
    if len(text) <= 140 and not text.endswith((".", "다.", "요.", "까?")):
        if ratio >= 1.55:
            return ElementKind.HEADING, 1, 0.93
        if ratio >= 1.28:
            return ElementKind.HEADING, 2, 0.90
        if ratio >= 1.14 and (line.is_bold or _HEADING_PREFIX_RE.match(text)):
            return ElementKind.HEADING, 3, 0.87
        if line.is_bold and _HEADING_PREFIX_RE.match(text) and len(text) <= 80:
            return ElementKind.HEADING, 3, 0.84

    return ElementKind.PARAGRAPH, None, 0.90


def _join_line_spans(seg: list[tuple[int, RawTextSpan]]) -> str:
    """가로 순으로 정렬된 스팬 목록을 자연스러운 공백 규칙으로 한 줄 문자열로 합친다."""
    if not seg:
        return ""
    parts: list[str] = [seg[0][1].text.strip()]
    for (_, p_sp), (_, c_sp) in pairwise(seg):
        gap = c_sp.x0 - p_sp.x1
        txt = c_sp.text.strip()
        if not txt:
            continue
        is_c_sup = c_sp.font_size < p_sp.font_size * 0.88 and bool(_SUPERSCRIPT_REF_RE.match(txt))
        is_p_sup = p_sp.font_size < c_sp.font_size * 0.88 and bool(
            _SUPERSCRIPT_REF_RE.match(p_sp.text.strip())
        )
        if is_c_sup and gap <= 3.5:
            parts.append(txt)
            continue
        if is_p_sup and gap <= 2.5:
            parts.append(txt)
            continue
        has_explicit_space = p_sp.text.endswith(" ") or c_sp.text.startswith(" ")
        if has_explicit_space or gap > max(1.4, c_sp.font_size * 0.18):
            parts.append(" " + txt)
        else:
            parts.append(txt)
    return "".join(parts).strip()


def _absorb_inline_superscripts(
    lines: list[TextLine],
    body_font_size: float,
    page_spans: list[RawTextSpan],
) -> list[TextLine]:
    """문장 중간에 끼어든 위첨자 각주 번호('1)', '2)' 등)를 원래 x 위치에 인라인 병합한다."""
    if len(lines) < 2:
        return lines

    def is_sup(ln: TextLine) -> bool:
        return (
            ln.font_size <= body_font_size * 0.85
            and len(ln.text.strip()) <= 4
            and bool(_SUPERSCRIPT_REF_RE.match(ln.text))
        )

    def merge_into(target: TextLine, sup: TextLine) -> TextLine:
        combined_indices = sorted(
            (*target.span_indices, *sup.span_indices),
            key=lambda idx: (page_spans[idx].x0, page_spans[idx].top),
        )
        merged_txt = _join_line_spans([(idx, page_spans[idx]) for idx in combined_indices])
        return TextLine(
            text=merged_txt,
            x0=min(target.x0, sup.x0),
            top=min(target.top, sup.top),
            x1=max(target.x1, sup.x1),
            bottom=max(target.bottom, sup.bottom),
            font_size=target.font_size,
            is_bold=target.is_bold,
            is_monospace=target.is_monospace,
            span_indices=tuple(combined_indices),
            starts_with_space=page_spans[combined_indices[0]].text.startswith(" "),
            ends_with_space=page_spans[combined_indices[-1]].text.endswith(" "),
        )

    out: list[TextLine] = []
    i = 0
    while i < len(lines):
        ln = lines[i]
        if is_sup(ln):
            # 바로 다음 줄과 수직으로 겹치면(위첨자가 본문보다 살짝 위) 다음 줄의 원래 x 위치에 병합
            if i + 1 < len(lines) and not is_sup(lines[i + 1]):
                nxt = lines[i + 1]
                if abs(ln.top - nxt.top) <= max(5.0, body_font_size * 0.55):
                    lines[i + 1] = merge_into(nxt, ln)
                    i += 1
                    continue
            # 바로 앞 줄과 수직으로 겹치면 앞 줄의 원래 x 위치에 병합
            if out and abs(ln.top - out[-1].top) <= max(5.0, body_font_size * 0.55):
                out[-1] = merge_into(out[-1], ln)
                i += 1
                continue
        out.append(ln)
        i += 1
    return out


def _merge_column_lines_into_blocks(
    page: RawPageData,
    col_idx: int,
    lines: list[TextLine],
    *,
    body_font_size: float,
    outline_titles: set[str],
    strategy: ParseStrategy,
    line_end_spaces_kept: bool,
) -> list[LayoutTextBlock]:
    """같은 컬럼 안의 연속된 텍스트 줄들을 의미 블록(제목·문단·목록·캡션)으로 병합한다."""
    if not lines:
        return []

    lines = _absorb_inline_superscripts(list(lines), body_font_size, page.spans)
    column_x1 = max(ln.x1 for ln in lines)

    blocks: list[LayoutTextBlock] = []
    cur_lines: list[TextLine] = []
    cur_kind: ElementKind | None = None
    cur_level: int | None = None
    cur_conf = 0.9

    def flush() -> None:
        nonlocal cur_lines, cur_kind, cur_level
        if not cur_lines or cur_kind is None:
            return
        line_texts = [ln.text for ln in cur_lines]
        if line_end_spaces_kept and cur_kind in (ElementKind.PARAGRAPH, ElementKind.LIST_ITEM):
            line_texts = _rejoin_split_words(cur_lines, column_x1)
        joined_text = _join_paragraph_lines(line_texts, cur_kind)
        bx0 = min(ln.x0 for ln in cur_lines)
        btop = min(ln.top for ln in cur_lines)
        bx1 = max(ln.x1 for ln in cur_lines)
        bbot = max(ln.bottom for ln in cur_lines)
        avg_fs = round(sum(ln.font_size for ln in cur_lines) / len(cur_lines), 2)
        bold_ratio = sum(1 for ln in cur_lines if ln.is_bold) / len(cur_lines)
        blocks.append(
            LayoutTextBlock(
                kind=cur_kind,
                strategy=strategy,
                column_index=col_idx,
                bbox=make_bbox(bx0, btop, bx1, bbot, page.width, page.height),
                text=joined_text,
                heading_level=cur_level,
                font_size=avg_fs,
                is_bold=bold_ratio >= 0.6,
                confidence=cur_conf,
            )
        )
        cur_lines = []
        cur_kind = None
        cur_level = None

    for ln in lines:
        kind, level, conf = _classify_line_kind(
            ln, body_font_size=body_font_size, outline_titles=outline_titles
        )
        if not cur_lines:
            cur_lines = [ln]
            cur_kind = kind
            cur_level = level
            cur_conf = conf
            continue

        prev = cur_lines[-1]
        v_gap = ln.top - prev.bottom
        max_line_gap = max(prev.font_size, ln.font_size) * 0.95

        can_merge = False
        if cur_kind == ElementKind.PARAGRAPH and kind == ElementKind.PARAGRAPH:
            same_size = abs(ln.font_size - prev.font_size) <= 1.2
            same_indent = abs(ln.x0 - prev.x0) <= max(24.0, body_font_size * 2.2)
            if v_gap <= max_line_gap and same_size and same_indent:
                can_merge = True
        elif cur_kind == ElementKind.LIST_ITEM and kind == ElementKind.PARAGRAPH:
            # 목록 항목의 이어지는 들여쓰기 줄 병합
            if (
                v_gap <= max_line_gap
                and ln.x0 >= prev.x0 - 4.0
                and abs(ln.font_size - prev.font_size) <= 1.2
            ):
                can_merge = True
        elif cur_kind == ElementKind.CAPTION and kind == ElementKind.PARAGRAPH:
            # 2줄로 줄바꿈된 '<그림 1> ... / 고용률 추세' 캡션의 이어지는 짧은 줄 병합
            if (
                len(cur_lines) < 3
                and v_gap <= max_line_gap * 0.95
                and abs(ln.font_size - prev.font_size) <= 1.2
                and len(ln.text.strip()) <= 65
                and not ln.text.strip().endswith(("다.", "요."))
            ):
                can_merge = True
        elif cur_kind == ElementKind.HEADING and kind == ElementKind.HEADING and level == cur_level:
            if v_gap <= max_line_gap * 0.85 and abs(ln.font_size - prev.font_size) <= 1.0:
                can_merge = True
        elif cur_kind == ElementKind.FORMULA_OR_CODE and kind == ElementKind.FORMULA_OR_CODE:
            if v_gap <= max_line_gap * 1.4:
                can_merge = True

        if can_merge:
            cur_lines.append(ln)
        else:
            flush()
            cur_lines = [ln]
            cur_kind = kind
            cur_level = level
            cur_conf = conf

    flush()
    return blocks


def _rejoin_split_words(lines: list[TextLine], column_x1: float) -> list[str]:
    """낱말 가운데서 넘어간 한글 줄을 다음 줄과 붙인 글자 목록을 돌려준다.

    줄 끝 공백을 남기는 PDF에서만 부른다. 오른쪽 끝까지 차지 않은 줄은 사람이 줄을 바꾼
    것일 수 있으므로 붙이지 않는다.
    """
    block_x1 = max(ln.x1 for ln in lines)
    texts = [lines[0].text]
    for prev, cur in pairwise(lines):
        reaches_edge = (
            block_x1 - prev.x1 <= prev.font_size * _WRAP_BLOCK_EDGE_EM
            and column_x1 - prev.x1 <= prev.font_size * _WRAP_COLUMN_EDGE_EM
        )
        if (
            reaches_edge
            and not prev.ends_with_space
            and not cur.starts_with_space
            and _is_line_right_below(prev, cur)
            and _is_hangul_syllable(prev.text[-1])
            and _is_hangul_syllable(cur.text[0])
        ):
            texts[-1] += cur.text
        else:
            texts.append(cur.text)
    return texts


def _join_paragraph_lines(lines: list[str], kind: ElementKind) -> str:
    if kind == ElementKind.FORMULA_OR_CODE:
        return "\n".join(lines)
    out = ""
    for line in lines:
        s = line.strip()
        if not s:
            continue
        if not out:
            out = s
        elif out.endswith("-") and len(out) >= 2 and out[-2].isalpha() and s[0].isalpha():
            # 영문 줄바꿈 하이픈 복원
            out = out[:-1] + s
        else:
            out = f"{out} {s}"
    return out


def analyze_page_layout(
    page: RawPageData,
    *,
    excluded_span_indices: frozenset[int],
    header_footer_span_indices: frozenset[int],
    body_font_size: float | None,
    outline: list[OutlineEntry],
    excluded_boxes: tuple[tuple[float, float, float, float], ...] = (),
    line_end_spaces_kept: bool = False,
) -> PageLayoutResult:
    """한 페이지의 텍스트 레이아웃(다단·읽기 순서·제목·목록·머리글/바닥글)을 분석한다."""
    all_sizes = [sp.font_size for sp in page.spans if sp.text.strip() and sp.font_size > 0]
    median_fs: float | None = None
    max_fs: float | None = None
    if all_sizes:
        ordered_sizes = sorted(all_sizes)
        median_fs = round(ordered_sizes[len(ordered_sizes) // 2], 2)
        max_fs = round(ordered_sizes[-1], 2)

    ref_body_size = body_font_size or median_fs or 10.5
    outline_titles = {
        re.sub(r"\s+", " ", entry.title.strip()).lower()
        for entry in outline
        if entry.page is None or entry.page == page.page
    }

    # 머리글/바닥글 블록 별도 생성
    hf_lines = _build_lines_from_spans(page, sorted(header_footer_span_indices))
    hf_blocks = [
        LayoutTextBlock(
            kind=ElementKind.HEADER_FOOTER,
            strategy=ParseStrategy.SKIP_DECORATIVE,
            column_index=0,
            bbox=make_bbox(ln.x0, ln.top, ln.x1, ln.bottom, page.width, page.height),
            text=ln.text,
            heading_level=None,
            font_size=ln.font_size,
            is_bold=ln.is_bold,
            confidence=0.9,
        )
        for ln in hf_lines
    ]

    skip_all = excluded_span_indices | header_footer_span_indices
    body_indices = [i for i in range(len(page.spans)) if i not in skip_all]
    body_lines = _build_lines_from_spans(page, body_indices)

    reading_groups, col_count, gutters, mc_ratio = _split_into_reading_groups(
        body_lines, page.width, ref_body_size, excluded_boxes=excluded_boxes
    )
    text_strategy = (
        ParseStrategy.MULTI_COLUMN_LAYOUT
        if (col_count >= 2 and mc_ratio >= 0.30)
        else ParseStrategy.NATIVE_TEXT
    )

    text_blocks: list[LayoutTextBlock] = []
    for col_idx, col_lines in reading_groups:
        text_blocks.extend(
            _merge_column_lines_into_blocks(
                page,
                col_idx,
                col_lines,
                body_font_size=ref_body_size,
                outline_titles=outline_titles,
                strategy=text_strategy,
                line_end_spaces_kept=line_end_spaces_kept,
            )
        )

    return PageLayoutResult(
        text_blocks=text_blocks,
        header_footer_blocks=hf_blocks,
        column_count=col_count,
        column_gutters_x=gutters,
        line_count=len(body_lines) + len(hf_lines),
        median_font_size=median_fs,
        max_font_size=max_fs,
        multi_column_char_ratio=mc_ratio,
    )


def link_captions_to_elements(
    text_blocks: list[LayoutTextBlock],
    tables: list[ExtractedTable],
    visuals: list[VisualRegion],
) -> tuple[list[ExtractedTable], list[VisualRegion]]:
    """근접한 표·그림 캡션 블록을 해당 표/시각 영역에 연결한다."""
    caption_blocks = [b for b in text_blocks if b.kind == ElementKind.CAPTION]
    if not caption_blocks:
        return tables, visuals

    def find_caption(target: BBox, *, for_table: bool) -> str | None:
        pattern = _CAPTION_TABLE_RE if for_table else _CAPTION_FIGURE_RE
        best_text: str | None = None
        best_dist = 54.0
        for blk in caption_blocks:
            if not pattern.match(blk.text):
                continue
            h_ov = min(blk.bbox.x1, target.x1) - max(blk.bbox.x0, target.x0)
            if h_ov < -24.0:
                continue
            if blk.bbox.bottom <= target.top + 6.0:
                dist = target.top - blk.bbox.bottom
            elif blk.bbox.top >= target.bottom - 6.0:
                dist = blk.bbox.top - target.bottom
            else:
                continue
            if 0.0 <= dist < best_dist:
                best_dist = dist
                best_text = blk.text
        return best_text

    updated_tables = [
        t.model_copy(update={"caption": cap})
        if (cap := find_caption(t.bbox, for_table=True)) is not None
        else t
        for t in tables
    ]
    updated_visuals = [
        v.model_copy(update={"caption": cap})
        if (cap := find_caption(v.bbox, for_table=False)) is not None
        else v
        for v in visuals
    ]
    return updated_tables, updated_visuals
