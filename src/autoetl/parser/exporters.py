"""Auto Parser 결과물 내보내기 — 통합 Markdown, 구조·전략 리포트, 표 CSV/JSON/XLSX, IR JSON."""

from __future__ import annotations

import csv
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Context, Decimal
from pathlib import Path
from typing import TYPE_CHECKING

from autoetl.parser.contracts import (
    ElementKind,
    ExtractedTable,
    PageCategory,
    ParsedDocument,
    ParseStrategy,
    RoutingPlan,
    VisionStatus,
    VisualRegion,
)
from autoetl.parser.xlsx_writer import (
    XLSX_MAX_CELL_CHARS,
    XLSX_MAX_COLS,
    XLSX_MAX_ROWS,
    XlsxCell,
    XlsxLimitError,
    XlsxNumber,
    XlsxSheet,
    XlsxText,
    check_xlsx_sheet_limits,
    write_xlsx_workbook,
)

if TYPE_CHECKING:
    from autoetl.parser.chunker import ChunkOptions

_ORDERED_LIST_PREFIX_RE = re.compile(
    r"^(?:\d+(?:\.\d+)*[.)]|[a-zA-Z][.)]|[ivxlcdmIVXLCDM]+\.|[가-하ㄱ-ㅎ][.)]|\(\d+\))\s+"
)

_CATEGORY_LABELS: dict[PageCategory, str] = {
    PageCategory.DIGITAL_TEXT: "디지털 본문",
    PageCategory.MULTI_COLUMN: "다단 레이아웃",
    PageCategory.TABLE_HEAVY: "표 중심",
    PageCategory.SCANNED_IMAGE: "스캔/이미지",
    PageCategory.HYBRID_TEXT_IMAGE: "텍스트+시각 혼재",
    PageCategory.SLIDE_LIKE: "슬라이드형",
    PageCategory.VECTOR_DIAGRAM_HEAVY: "벡터 도식/차트",
    PageCategory.BLANK: "빈 페이지",
}

_STRATEGY_LABELS: dict[ParseStrategy, str] = {
    ParseStrategy.NATIVE_TEXT: "네이티브 텍스트 추출",
    ParseStrategy.MULTI_COLUMN_LAYOUT: "다단 XY-Cut 읽기 순서",
    ParseStrategy.RULED_TABLE: "격자선 표 복원",
    ParseStrategy.HORIZONTAL_RULED_TABLE: "가로선(booktabs) 표 복원",
    ParseStrategy.BORDERLESS_TABLE: "무선 공백정렬 표 복원",
    ParseStrategy.EMBEDDED_IMAGE_OCR: "내장 이미지 OCR",
    ParseStrategy.VLM_REGION: "부분 영역 VLM 해석",
    ParseStrategy.VLM_FULL_PAGE: "전체 페이지 VLM 해석",
    ParseStrategy.SKIP_DECORATIVE: "장식/반복 요소 제외",
}


@dataclass(frozen=True)
class ExportManifest:
    """`export_parse_bundle`이 생성한 산출물 경로 모음."""

    out_dir: Path
    parsed_json: Path
    document_markdown: Path
    routing_report_json: Path
    routing_report_markdown: Path
    table_csv_paths: tuple[Path, ...]
    table_json_paths: tuple[Path, ...]
    crop_paths: tuple[Path, ...]
    chunks_jsonl: Path | None = None
    chunk_count: int = 0
    tables_xlsx: Path | None = None
    xlsx_skipped_table_ids: tuple[str, ...] = ()
    xlsx_blocked_by_source: bool = False
    # 이번 내보내기에서 기존 `tables.xlsx`를 지웠는지(표가 없는 문서를 내보낼 때).
    xlsx_deleted_existing: bool = False
    # 이번 내보내기에서 이 번들 소속이 아닌 기존 `tables.xlsx`를 덮어썼는지.
    xlsx_overwrote_foreign: bool = False


def _escape_md_cell(value: str) -> str:
    return value.replace("|", "\\|").replace("\r", " ").replace("\n", "<br>").strip()


def render_table_markdown(table: ExtractedTable) -> str:
    """`ExtractedTable`을 GFM 파이프 테이블 Markdown으로 렌더링한다."""
    n_cols = table.col_count
    headers = list(table.headers)
    if len(headers) < n_cols:
        headers.extend(f"col_{i + 1}" for i in range(len(headers), n_cols))
    headers = headers[:n_cols]

    lines: list[str] = []
    if table.caption:
        lines.append(f"*{table.caption}*")
        lines.append("")
    elif table.continued_from_table_id:
        lines.append(f"*(이전 페이지 표 `{table.continued_from_table_id}`에서 이어짐)*")
        lines.append("")
    lines.append("| " + " | ".join(_escape_md_cell(h) for h in headers) + " |")
    lines.append("| " + " | ".join("---" for _ in range(n_cols)) + " |")
    for row in table.rows:
        padded = list(row[:n_cols]) + [""] * max(0, n_cols - len(row))
        lines.append("| " + " | ".join(_escape_md_cell(c) for c in padded) + " |")
    return "\n".join(lines)


def _format_crop_link(crop_path: str | None, relative_to: Path | None) -> str | None:
    if not crop_path:
        return None
    p = Path(crop_path)
    if relative_to is not None:
        try:
            return p.resolve().relative_to(relative_to.resolve()).as_posix()
        except ValueError:
            return p.as_posix()
    return p.as_posix()


def _render_visual_block_markdown(
    region: VisualRegion,
    *,
    relative_to: Path | None = None,
) -> str:
    rel_link = _format_crop_link(region.crop_path, relative_to)
    if region.vision_status == VisionStatus.COMPLETED and (
        region.vision_markdown or region.vision_text
    ):
        body = (region.vision_markdown or region.vision_text or "").strip()
        header = (
            f"<!-- {region.region_id}: {region.element_kind.value} via {region.vision_adapter} -->"
        )
        meta_bits: list[str] = []
        if region.vision_adapter:
            meta_bits.append(f"`{region.vision_adapter}`")
        if rel_link:
            meta_bits.append(f"원본 크롭: [{Path(rel_link).name}]({rel_link})")
        parts = [header]
        if region.caption:
            parts.append(f"*{region.caption}*")
        if meta_bits:
            parts.append(f"<sub>시각 해석: {' · '.join(meta_bits)}</sub>")
        parts.append("")
        parts.append(body)
        return "\n".join(parts)

    strat_label = _STRATEGY_LABELS.get(
        region.recommended_strategy, region.recommended_strategy.value
    )
    bbox_text = f"({region.bbox.x0}, {region.bbox.top}) ~ ({region.bbox.x1}, {region.bbox.bottom})"
    status_line = f"> - 상태: `{region.vision_status.value}` / 크롭: `{region.crop_status.value}`"
    if region.vision_adapter:
        status_line += f" / 어댑터: `{region.vision_adapter}`"
    if region.vision_status == VisionStatus.FAILED and region.vision_metadata.get("vision_error"):
        status_line += f" (`{region.vision_metadata['vision_error']}`)"
    lines = [
        f"> **[{region.element_kind.value.upper()} · {region.region_id}]** "
        f"권장 전략: `{region.recommended_strategy.value}` ({strat_label})",
        f"> - 판정 근거: {region.reason}",
        f"> - 위치(pt): `{bbox_text}`",
        status_line,
    ]
    if region.caption:
        lines.append(f"> - 캡션: {region.caption}")
    if rel_link:
        lines.append(f"> - 크롭 파일: [{Path(rel_link).name}]({rel_link})")
    if region.embedded_text_hints:
        hints_preview = ", ".join(region.embedded_text_hints[:12])
        lines.append(f"> - 내부 텍스트 힌트: {hints_preview}")
    return "\n".join(lines)


def render_document_markdown(
    doc: ParsedDocument,
    *,
    relative_to: Path | None = None,
    include_header_footer: bool = False,
) -> str:
    """통합 IR을 읽기 순서가 보존된 Markdown 문서로 렌더링한다."""
    parts: list[str] = []
    title = doc.document.title or doc.document.source_path
    parts.append(f"# {title}")
    parts.append("")
    parts.append(
        f"> 출처: `{doc.document.source_path}` · 형식: `{doc.document.format.value}` · "
        f"분석 페이지: {doc.routing_plan.summary.analyzed_pages}/{doc.document.page_count} · "
        f"추출 표: {len(doc.tables)}개 · 시각 영역: {len(doc.visual_regions)}개"
    )
    parts.append("")

    for parsed_page in doc.pages:
        cat_label = _CATEGORY_LABELS.get(
            parsed_page.route.category, parsed_page.route.category.value
        )
        strat_label = _STRATEGY_LABELS.get(
            parsed_page.route.primary_strategy, parsed_page.route.primary_strategy.value
        )
        parts.append(
            f"<!-- Page {parsed_page.page} | category={parsed_page.route.category.value} "
            f"| strategy={parsed_page.route.primary_strategy.value} -->"
        )
        parts.append(f"## Page {parsed_page.page} ({cat_label} · {strat_label})")
        parts.append("")

        table_map = {t.table_id: t for t in parsed_page.tables}
        visual_map = {v.region_id: v for v in parsed_page.visual_regions}
        linked_captions = {
            c
            for c in [
                *(t.caption for t in parsed_page.tables),
                *(v.caption for v in parsed_page.visual_regions),
            ]
            if c
        }

        if include_header_footer and parsed_page.header_footer_blocks:
            hf_texts = " / ".join(b.text for b in parsed_page.header_footer_blocks)
            parts.append(f"<sub>머리글·바닥글: {hf_texts}</sub>")
            parts.append("")

        if not parsed_page.blocks:
            parts.append("*(추출된 본문 블록이 없는 페이지)*")
            parts.append("")
            continue

        prev_was_list = False
        for blk in parsed_page.blocks:
            if prev_was_list and blk.kind != ElementKind.LIST_ITEM:
                parts.append("")
                prev_was_list = False

            if blk.kind == ElementKind.TABLE and blk.table_id and blk.table_id in table_map:
                parts.append(render_table_markdown(table_map[blk.table_id]))
                parts.append("")
            elif blk.visual_region_id and blk.visual_region_id in visual_map:
                parts.append(
                    _render_visual_block_markdown(
                        visual_map[blk.visual_region_id], relative_to=relative_to
                    )
                )
                parts.append("")
            elif blk.kind == ElementKind.HEADING:
                level = min(6, max(3, (blk.heading_level or 1) + 2))
                parts.append(f"{'#' * level} {blk.text}")
                parts.append("")
            elif blk.kind == ElementKind.LIST_ITEM:
                stripped = blk.text.strip()
                if stripped.startswith(("o ", "O ", "ㅇ ")):
                    sub = stripped[2:].strip()
                    if _ORDERED_LIST_PREFIX_RE.match(sub):
                        parts.append(f"  {sub}")
                    else:
                        parts.append(f"  - {sub}")
                elif _ORDERED_LIST_PREFIX_RE.match(stripped):
                    parts.append(stripped)
                else:
                    text = stripped.lstrip("•▪▫■□●○◦◆◇▶▷▸▹►·-* ").strip()
                    parts.append(f"- {text or stripped}")
                prev_was_list = True
            elif blk.kind == ElementKind.FORMULA_OR_CODE:
                parts.append("```text")
                parts.append(blk.text)
                parts.append("```")
                parts.append("")
            elif blk.kind == ElementKind.CAPTION:
                if blk.text in linked_captions:
                    continue
                parts.append(f"*{blk.text}*")
                parts.append("")
            else:
                parts.append(blk.text)
                parts.append("")

        if prev_was_list:
            parts.append("")

        parts.append("---")
        parts.append("")

    return "\n".join(parts).rstrip() + "\n"


def render_routing_report_markdown(plan: RoutingPlan) -> str:
    """문서 구조 진단 및 페이지·요소별 파싱 전략 결정 근거 리포트를 Markdown으로 생성한다."""
    doc = plan.document
    s = plan.summary
    outline_desc = f"있음 ({len(plan.outline)}항목)" if doc.has_outline else "없음"
    body_font_desc = f"{s.detected_body_font_size:.1f} pt" if s.detected_body_font_size else "-"
    hf_desc = (
        f"{'감지' if s.running_header_detected else '미감지'} / "
        f"{'감지' if s.running_footer_detected else '미감지'}"
    )
    multi_col_desc = ", ".join(map(str, s.multi_column_pages)) if s.multi_column_pages else "없음"
    vision_desc = (
        ", ".join(map(str, s.vision_required_pages)) if s.vision_required_pages else "없음"
    )
    lines: list[str] = [
        f"# 문서 구조 진단 및 파싱 전략 리포트 — `{doc.source_path}`",
        "",
        "## 1. 문서 개요",
        "",
        "| 항목 | 값 |",
        "| --- | --- |",
        f"| 파일명 | `{doc.source_path}` |",
        f"| 형식 | `{doc.format.value}` |",
        f"| 크기 | {doc.file_size_bytes:,} bytes |",
        f"| 전체 / 분석 페이지 | {s.total_pages} / {s.analyzed_pages} |",
        f"| 제목 메타데이터 | {doc.title or '-'} |",
        f"| 목차(Outline) | {outline_desc} |",
        f"| 추정 본문 글꼴 크기 | {body_font_desc} |",
        f"| 반복 머리글 / 바닥글 | {hf_desc} |",
        f"| 탐지된 표 / 시각 영역 | 표 {s.table_count}개 · 시각 영역 {s.visual_region_count}개 |",
        f"| 다단 레이아웃 페이지 | {multi_col_desc} |",
        f"| OCR/VLM 필요 페이지 | {vision_desc} |",
        "",
        "## 2. 구조 유형 및 파싱 전략 분포",
        "",
        "| 페이지 구조 유형 | 페이지 수 |",
        "| --- | ---: |",
    ]
    for cat_key, cnt in s.category_counts.items():
        try:
            label = _CATEGORY_LABELS[PageCategory(cat_key)]
        except ValueError:
            label = cat_key
        lines.append(f"| {label} (`{cat_key}`) | {cnt} |")

    lines.extend(
        [
            "",
            "| 적용 파싱 전략 | 적용 횟수(주+보조) |",
            "| --- | ---: |",
        ]
    )
    for strat_key, cnt in s.strategy_counts.items():
        try:
            label = _STRATEGY_LABELS[ParseStrategy(strat_key)]
        except ValueError:
            label = strat_key
        lines.append(f"| {label} (`{strat_key}`) | {cnt} |")

    lines.extend(
        [
            "",
            "## 3. 페이지별 구조 분류 및 전략 결정",
            "",
            "| 페이지 | 크기(pt) | 구조 유형 | 주 파싱 전략 | 보조 전략 "
            "| 문자/표/시각 | 단수 | 신뢰도 | 결정 근거 |",
            "| ---: | --- | --- | --- | --- | --- | ---: | ---: | --- |",
        ]
    )

    for dec in plan.pages:
        m = dec.metrics
        cat_label = _CATEGORY_LABELS.get(dec.category, dec.category.value)
        prim_label = _STRATEGY_LABELS.get(dec.primary_strategy, dec.primary_strategy.value)
        sec_text = (
            ", ".join(f"`{st.value}`" for st in dec.secondary_strategies)
            if dec.secondary_strategies
            else "-"
        )
        reason_text = _escape_md_cell("; ".join(dec.reasons))
        size_text = f"{m.width_pt:.0f}x{m.height_pt:.0f}"
        counts_text = f"{m.usable_char_count}자 / 표 {m.table_count} / 시각 {m.visual_region_count}"
        lines.append(
            f"| {dec.page} | {size_text} | {cat_label} (`{dec.category.value}`) | "
            f"{prim_label} (`{dec.primary_strategy.value}`) | {sec_text} | "
            f"{counts_text} | {m.column_count} | {dec.confidence:.2f} | {reason_text} |"
        )

    lines.extend(["", "## 4. 주요 비정형 요소(표·시각 영역) 라우팅 세부 내역", ""])
    special_kinds = (
        ElementKind.TABLE,
        ElementKind.FIGURE_IMAGE,
        ElementKind.VECTOR_DIAGRAM,
        ElementKind.SCANNED_PAGE,
        ElementKind.FORMULA_OR_CODE,
    )
    special_rows = [
        (dec.page, reg)
        for dec in plan.pages
        for reg in dec.regions
        if reg.element_kind in special_kinds or reg.requires_vision
    ]
    if not special_rows:
        lines.append("특수 비정형 요소(표·그림·도식·스캔)가 감지되지 않았다.")
    else:
        lines.extend(
            [
                "| 페이지 | 영역 ID | 요소 유형 | 배정 전략 | OCR/VLM | 신뢰도 | 근거 |",
                "| ---: | --- | --- | --- | --- | ---: | --- |",
            ]
        )
        for page_num, reg in special_rows:
            lines.append(
                f"| {page_num} | `{reg.region_id}` | `{reg.element_kind.value}` | "
                f"`{reg.strategy.value}` | {'필요' if reg.requires_vision else '불필요'} | "
                f"{reg.confidence:.2f} | {_escape_md_cell(reg.reason)} |"
            )

    if plan.outline:
        lines.extend(["", "## 5. 문서 목차(Outline)", ""])
        for entry in plan.outline[:50]:
            indent = "  " * (entry.level - 1)
            pg = f" (p.{entry.page})" if entry.page else ""
            lines.append(f"{indent}- {entry.title}{pg}")

    return "\n".join(lines).rstrip() + "\n"


# 스프레드시트(엑셀·Numbers 등)가 칸 값을 수식으로 읽기 시작하는 첫 글자.
_SPREADSHEET_FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")
# 위 글자로 시작해도 그냥 숫자인 값(-1,234 · +5% · -3.5 · -.5)은 숫자로 남긴다.
# 예외는 일부러 좁게 둔다. 지수 표기(-1e5)는 예외에 넣지 않아 앞에 '가 붙는다.
_PLAIN_NUMBER_RE = re.compile(
    r"[+-]?(?:(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?|\.[0-9]+)%?"
)


def spreadsheet_safe_cell(value: str) -> str:
    """표 칸 값이 스프레드시트에서 수식으로 실행되지 않도록 앞에 ``'``를 붙인다.

    ``=``, ``+``, ``-``, ``@``, 탭, CR로 시작하는 값에만 붙인다. ``-1,234``·``+5%`` 같은
    숫자와 빈칸 표시로 쓰는 ``-`` 하나는 그대로 둔다. 화면의 표 복사
    (``frontend/src/lib/tableClipboard.ts``의 ``spreadsheetSafe``)도 같은 규칙을 쓴다.
    """
    if not value.startswith(_SPREADSHEET_FORMULA_STARTS):
        return value
    if value == "-" or _PLAIN_NUMBER_RE.fullmatch(value):
        return value
    return "'" + value


def export_table_csv(table: ExtractedTable, out_path: Path) -> None:
    """추출된 표 하나를 BOM이 포함된 UTF-8 CSV로 저장한다.

    칸 값은 ``spreadsheet_safe_cell``을 거쳐 스프레드시트에서 수식으로 실행되지 않게 한다.
    """
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        if table.headers:
            writer.writerow([spreadsheet_safe_cell(cell) for cell in table.headers])
        for row in table.rows:
            writer.writerow([spreadsheet_safe_cell(cell) for cell in row])


# 번들 안에서 표를 시트별로 모은 엑셀 파일의 이름.
TABLES_XLSX_NAME = "tables.xlsx"
# 엑셀은 숫자를 15자리까지만 정확히 담는다. 더 긴 값은 글자로 둔다.
_XLSX_MAX_NUMBER_DIGITS = 15
# 엑셀의 셀 서식 화면이 받는 소수 자리는 30개까지다. 더 긴 소수는 글자로 둔다.
# 이 한도 덕분에 숫자 칸의 값은 엑셀이 담는 크기 범위(약 1E-308~1E+308) 안에 든다.
_XLSX_MAX_DECIMAL_PLACES = 30
# 부르는 쪽의 Decimal 정밀도 설정에 값이 반올림되지 않도록 변환 전용 컨텍스트를 쓴다.
_XLSX_NUMBER_CONTEXT = Context(prec=60)


def is_bundle_tables_workbook(path: Path) -> bool:
    """`path`가 `export_parse_bundle`이 만든 번들 안의 `tables.xlsx`인지 본다.

    폴더를 훑어 입력 파일을 모으는 쪽이 자기가 내보낸 파일을 다시 읽지 않도록 쓴다.
    """
    return path.name == TABLES_XLSX_NAME and (path.parent / "parsed.json").is_file()


def _is_same_file(a: Path, b: Path) -> bool:
    """두 경로가 같은 파일을 가리키는지 본다(대소문자를 가리지 않는 파일 시스템, 링크 포함)."""
    try:
        return a.samefile(b)
    except OSError:
        return False


def _xlsx_number_cell(value: str) -> XlsxNumber | None:
    """`-1,234`·`5%` 같은 값을 숫자 칸으로 바꾼다. 숫자로 두면 값이 달라지면 `None`."""
    if not _PLAIN_NUMBER_RE.fullmatch(value):
        return None
    negative = value.startswith("-")
    body = value.lstrip("+-")
    percent = body.endswith("%")
    int_part, _, frac_part = body.rstrip("%").partition(".")
    int_digits = int_part.replace(",", "")
    # 00123 같은 값은 숫자로 바꾸면 앞의 0이 사라진다.
    if len(int_digits) > 1 and int_digits.startswith("0"):
        return None
    if len((int_digits + frac_part).lstrip("0")) > _XLSX_MAX_NUMBER_DIGITS:
        return None
    if len(frac_part) > _XLSX_MAX_DECIMAL_PLACES:
        return None
    number = Decimal(f"{'-' if negative else ''}{int_digits or '0'}.{frac_part or '0'}")
    if percent:
        number = number.scaleb(-2, _XLSX_NUMBER_CONTEXT)
    format_code = "#,##0" if "," in int_part else "0"
    if frac_part:
        format_code += "." + "0" * len(frac_part)
    if percent:
        format_code += "%"
    plain = "0" if number == 0 else format(number.normalize(_XLSX_NUMBER_CONTEXT), "f")
    return XlsxNumber(value=plain, format_code=format_code, display=value)


def _xlsx_cell(value: str, *, header: bool = False) -> XlsxCell:
    """표 칸 값 하나를 엑셀 칸으로 바꾼다.

    숫자로 볼 값의 기준은 CSV(`spreadsheet_safe_cell`)와 같은 `_PLAIN_NUMBER_RE`다. 그 밖의
    값은 모두 글자 칸이라 `=1+1`도 계산되지 않고, 앞에 `'`를 붙이지 않는다. 헤더는 늘 글자다.
    """
    if not header:
        number = _xlsx_number_cell(value)
        if number is not None:
            return number
    looks_like_formula = spreadsheet_safe_cell(value) != value
    looks_like_number = _PLAIN_NUMBER_RE.fullmatch(value) is not None
    return XlsxText(value, force_text=looks_like_formula or looks_like_number)


def _table_xlsx_rows(table: ExtractedTable) -> list[list[XlsxCell]]:
    rows: list[list[XlsxCell]] = []
    if table.headers:
        rows.append([_xlsx_cell(cell, header=True) for cell in table.headers])
    rows.extend([_xlsx_cell(cell) for cell in row] for row in table.rows)
    return rows


def export_tables_xlsx(tables: Sequence[ExtractedTable], out_path: Path) -> tuple[str, ...]:
    """추출된 표들을 표마다 시트 하나씩 담은 엑셀 파일(`.xlsx`)로 저장한다.

    CSV와 같은 표를 담되, 수식처럼 보이는 칸은 `'` 없이 글자 칸으로 둔다(`_xlsx_cell`).
    엑셀 시트 한도를 넘는 표는 CSV를 보라는 안내 시트로 대신하고, 그 `table_id`들을
    돌려준다. `tables`가 비어 있으면 `ValueError`를 낸다.
    """
    sheets: list[XlsxSheet] = []
    skipped: list[str] = []
    for table in tables:
        rows = _table_xlsx_rows(table)
        try:
            check_xlsx_sheet_limits(rows)
        except XlsxLimitError:
            skipped.append(table.table_id)
            notice = (
                f"이 표는 엑셀 시트 한도(행 {XLSX_MAX_ROWS:,}개, 열 {XLSX_MAX_COLS:,}개, "
                f"한 칸 {XLSX_MAX_CELL_CHARS:,}자)를 넘어 여기에 담지 못했습니다. "
                f"같은 폴더의 tables/table_{table.table_id}.csv 파일을 열어 주세요."
            )
            rows = [[XlsxText(notice)]]
        sheets.append(XlsxSheet(name=table.table_id, rows=rows))
    write_xlsx_workbook(out_path, sheets)
    return tuple(skipped)


def export_table_json(table: ExtractedTable, out_path: Path) -> None:
    """추출된 표 하나를 셀·병합·메타 정보 포함 JSON으로 저장한다."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload = table.model_dump(mode="json")
    out_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def export_parse_bundle(
    doc: ParsedDocument,
    out_dir: Path,
    *,
    include_header_footer: bool = False,
    include_chunks: bool = True,
    chunk_options: ChunkOptions | None = None,
    source_file: Path | None = None,
) -> ExportManifest:
    """통합 IR JSON, Markdown, 청크(JSONL), 전략 리포트(JSON·MD), 표 CSV/JSON/XLSX를 저장한다.

    `source_file`은 `doc`을 읽어 온 원본 파일이다. 원본이 `out_dir` 바로 아래의
    `tables.xlsx`이면 그 파일을 덮어쓰거나 지우지 않고 `tables.xlsx` 내보내기를 건너뛴다
    (`ExportManifest.xlsx_blocked_by_source`). 기존 `tables.xlsx`를 지우거나 번들 소속이
    아닌 같은 이름 파일을 덮어쓰면 `ExportManifest.xlsx_deleted_existing` /
    `xlsx_overwrote_foreign`로 알린다.

    `parsed.json`은 다른 산출물이 다 성공한 뒤 맨 마지막에 쓴다. 같은 폴더에 이 파일이
    있어야 `tables.xlsx`가 번들 소속으로 보이므로(`is_bundle_tables_workbook`), 실패한
    실행이 `parsed.json`을 남기면 사용자의 `tables.xlsx`를 번들 파일로 잘못 알게 된다.
    """
    out_dir.mkdir(parents=True, exist_ok=True)

    xlsx_path = out_dir / TABLES_XLSX_NAME
    # parsed.json을 쓰기 전에 확인해야 이전 실행의 번들 소속 여부를 정확히 알 수 있다.
    xlsx_foreign_present = xlsx_path.is_file() and not is_bundle_tables_workbook(xlsx_path)

    # 직렬화 오류는 다른 파일을 쓰기 전에 드러나도록 텍스트는 미리 만들어 둔다.
    parsed_json = out_dir / "parsed.json"
    parsed_json_text = doc.model_dump_json(indent=2) + "\n"

    routing_json = out_dir / "routing_report.json"
    routing_json.write_text(
        doc.routing_plan.model_dump_json(indent=2) + "\n",
        encoding="utf-8",
    )

    routing_md = out_dir / "routing_report.md"
    routing_md.write_text(
        render_routing_report_markdown(doc.routing_plan),
        encoding="utf-8",
    )

    doc_md = out_dir / "document.md"
    doc_md.write_text(
        render_document_markdown(
            doc,
            relative_to=out_dir,
            include_header_footer=include_header_footer,
        ),
        encoding="utf-8",
    )

    chunks_jsonl_path: Path | None = None
    chunk_count = 0
    if include_chunks:
        from autoetl.parser.chunker import chunk_document, write_chunks_jsonl

        chunks = chunk_document(doc, options=chunk_options)
        chunks_jsonl_path = write_chunks_jsonl(chunks, out_dir / "chunks.jsonl")
        chunk_count = len(chunks)

    tables_dir = out_dir / "tables"
    csv_paths: list[Path] = []
    json_paths: list[Path] = []
    for table in doc.tables:
        csv_p = tables_dir / f"table_{table.table_id}.csv"
        json_p = tables_dir / f"table_{table.table_id}.json"
        export_table_csv(table, csv_p)
        export_table_json(table, json_p)
        csv_paths.append(csv_p)
        json_paths.append(json_p)

    tables_xlsx: Path | None = None
    xlsx_skipped: tuple[str, ...] = ()
    xlsx_deleted_existing = False
    xlsx_overwrote_foreign = False
    xlsx_blocked = source_file is not None and _is_same_file(xlsx_path, source_file)
    if xlsx_blocked:
        pass  # 내보낼 자리에 원본 파일이 있다. 덮어쓰지도 지우지도 않는다.
    elif doc.tables:
        tables_xlsx = xlsx_path
        xlsx_overwrote_foreign = xlsx_foreign_present
        xlsx_skipped = export_tables_xlsx(doc.tables, xlsx_path)
    else:
        # 같은 폴더에 다시 내보낼 때, 이전 문서의 표 파일이 남아 이번 결과처럼 보이지 않게 한다.
        xlsx_deleted_existing = xlsx_path.exists()
        xlsx_path.unlink(missing_ok=True)

    crop_paths = tuple(Path(v.crop_path) for v in doc.visual_regions if v.crop_path is not None)

    # 번들 소속 표시인 parsed.json은 맨 마지막에 쓴다(함수 주석 참조).
    parsed_json.write_text(parsed_json_text, encoding="utf-8")

    return ExportManifest(
        out_dir=out_dir,
        parsed_json=parsed_json,
        document_markdown=doc_md,
        routing_report_json=routing_json,
        routing_report_markdown=routing_md,
        table_csv_paths=tuple(csv_paths),
        table_json_paths=tuple(json_paths),
        crop_paths=crop_paths,
        chunks_jsonl=chunks_jsonl_path,
        chunk_count=chunk_count,
        tables_xlsx=tables_xlsx,
        xlsx_skipped_table_ids=xlsx_skipped,
        xlsx_blocked_by_source=xlsx_blocked,
        xlsx_deleted_existing=xlsx_deleted_existing,
        xlsx_overwrote_foreign=xlsx_overwrote_foreign,
    )
