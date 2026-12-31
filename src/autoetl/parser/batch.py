"""폴더 단위 다중 문서 일괄 파싱(`batch`)·오류 격리·SHA-256 재개·통합 청크/요약 리포트 엔진."""

from __future__ import annotations

import contextlib
import hashlib
import json
import time
import unicodedata
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path
from typing import Literal

from pydantic import Field

from autoetl.contracts.common import ContractModel
from autoetl.parser.adapters import (
    PageLayoutDetector,
    PageRenderer,
    ParseOptions,
    ParserInputError,
    VisionParserAdapter,
)
from autoetl.parser.chunker import ChunkOptions
from autoetl.parser.exporters import (
    _atomic_write_text,
    _escape_md_cell,
    is_bundle_tables_workbook,
    render_routing_report_markdown,
)
from autoetl.parser.pdf.extractor import skipped_page_warnings
from autoetl.parser.pipeline import (
    inspect_document,
    parse_and_export,
    supported_extensions,
)


class BatchItemResult(ContractModel):
    """폴더 배치 내 개별 문서 1건의 처리 결과."""

    relative_path: str
    format: str
    status: Literal["ok", "skipped_resume", "failed"]
    sha256: str = ""
    file_size_bytes: int = 0
    out_subdir: str | None = None
    page_count: int = 0
    table_count: int = 0
    visual_region_count: int = 0
    chunk_count: int = 0
    elapsed_seconds: float = 0.0
    error: str | None = None


class BatchManifest(ContractModel):
    """폴더 배치 전체 실행 결과 및 통합 산출물 매니페스트."""

    input_dir: str
    out_dir: str
    recursive: bool = True
    resume: bool = False
    plan_only: bool = False
    total_files: int = 0
    succeeded: int = 0
    skipped_resume: int = 0
    failed: int = 0
    total_pages: int = 0
    total_tables: int = 0
    total_visual_regions: int = 0
    total_chunks: int = 0
    elapsed_seconds: float = 0.0
    by_format: dict[str, int] = Field(default_factory=dict)
    all_chunks_jsonl: str | None = None
    items: list[BatchItemResult] = Field(default_factory=list)


def _file_sha256(path: Path) -> tuple[str, int]:
    h = hashlib.sha256()
    size = 0
    with path.open("rb") as fh:
        while True:
            buf = fh.read(65536)
            if not buf:
                break
            h.update(buf)
            size += len(buf)
    return h.hexdigest(), size


_BUNDLE_MARK_NAME = ".bundle_complete.json"
_ROUTING_JSON_NAME = "routing_report.json"
_ROUTING_MD_NAME = "routing_report.md"
_CHUNKS_NAME = "chunks.jsonl"
_BUNDLE_MARK_VERSION = 1


def _normalized_extension(value: str, *, fold_width: bool = False) -> str:
    """확장자 표기를 점으로 시작하는 소문자 형태로 맞춘다."""
    cleaned = unicodedata.normalize("NFKC", value) if fold_width else value
    cleaned = "".join(cleaned.split()).lower().rstrip(".")
    if not cleaned:
        return ""
    return cleaned if cleaned.startswith(".") else f".{cleaned}"


def _file_extension(name: str) -> str:
    """파일 이름 끝 공백·점을 떼고 확장자를 읽는다(단일 파싱과 같은 규칙)."""
    return _normalized_extension(Path(name.rstrip(" .")).suffix)


def _adapter_signature(adapter: object | None) -> dict[str, object] | None:
    """결과를 바꾸는 어댑터의 이름과 사용 가능 여부를 서명에 넣는다."""
    if adapter is None:
        return None
    try:
        name = str(getattr(adapter, "name", type(adapter).__qualname__))
    except Exception:  # 이름 읽기가 실패해도 서명 계산은 이어 간다.
        name = type(adapter).__qualname__
    available = getattr(adapter, "available", None)
    return {"name": name, "available": available if isinstance(available, bool) else None}


def _options_signature(
    options: ParseOptions | None,
    chunk_options: ChunkOptions | None,
    *,
    include_chunks: bool,
    plan_only: bool,
    vision_adapter: VisionParserAdapter | None = None,
    page_renderer: PageRenderer | None = None,
    layout_detector: PageLayoutDetector | None = None,
) -> str:
    """결과를 바꾸는 옵션만 안전하게 해시한다."""
    opts = options or ParseOptions()
    payload = {
        "version": _BUNDLE_MARK_VERSION,
        "plan_only": plan_only,
        "include_chunks": include_chunks,
        "parse": {
            "pages": opts.pages,
            "extract_crops": opts.extract_crops,
            "crop_dir": opts.crop_dir.as_posix() if opts.crop_dir is not None else None,
            "render_dpi": opts.render_dpi,
            "detect_borderless_tables": opts.detect_borderless_tables,
            "detect_running_headers_footers": opts.detect_running_headers_footers,
            "include_header_footer_in_markdown": opts.include_header_footer_in_markdown,
            "layout_detect_all_pages": opts.layout_detect_all_pages,
            "include_speaker_notes": opts.include_speaker_notes,
            "include_comments": opts.include_comments,
        },
        "chunk": asdict(chunk_options or ChunkOptions()) if include_chunks else None,
        "adapters": {
            # 구조 진단에서는 비전 어댑터를 쓰지 않으므로 서명에서도 뺀다.
            "vision": None if plan_only else _adapter_signature(vision_adapter),
            "renderer": _adapter_signature(page_renderer),
            "layout": _adapter_signature(layout_detector),
        },
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _is_atomic_temp(path: Path) -> bool:
    return path.name.startswith(".") and path.name.endswith(".tmp")


def _bundle_file_hashes(doc_out: Path) -> dict[str, str]:
    """완료 표시를 제외한 번들 파일의 해시를 모은다."""
    files: dict[str, str] = {}
    for path in sorted(doc_out.rglob("*"), key=lambda p: p.relative_to(doc_out).as_posix()):
        if not path.is_file() or path.is_symlink() or _is_atomic_temp(path):
            continue
        rel = path.relative_to(doc_out).as_posix()
        if rel == _BUNDLE_MARK_NAME:
            continue
        # 번들에 섞인 읽을 수 없는 파일은 우리 산출물이 아니므로 표시에서 뺀다.
        # 산출물이 빠지면 필수 파일이 모자라 다음 실행에서 다시 파싱한다.
        try:
            digest, _ = _file_sha256(path)
        except OSError:
            continue
        files[rel] = digest
    return files


def _mark_bundle(
    doc_out: Path,
    *,
    file_sha: str,
    file_size: int,
    options_signature: str,
    include_chunks: bool,
    plan_only: bool,
) -> None:
    """모든 산출물 뒤에 완료 표시를 마지막으로 쓴다."""
    payload = {
        "version": _BUNDLE_MARK_VERSION,
        "input_sha256": file_sha,
        "input_size": file_size,
        "options": options_signature,
        "include_chunks": include_chunks,
        "plan_only": plan_only,
        "files": _bundle_file_hashes(doc_out),
    }
    _atomic_write_text(
        doc_out / _BUNDLE_MARK_NAME,
        json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
    )


def _clear_bundle_mark(doc_out: Path) -> None:
    with contextlib.suppress(FileNotFoundError):
        (doc_out / _BUNDLE_MARK_NAME).unlink()


def _required_bundle_files(*, include_chunks: bool, plan_only: bool) -> set[str]:
    """완료된 번들에 반드시 있어야 하는 파일 이름."""
    if plan_only:
        return {_ROUTING_JSON_NAME, _ROUTING_MD_NAME}
    required = {"parsed.json", "document.md", _ROUTING_MD_NAME}
    if include_chunks:
        required.add(_CHUNKS_NAME)
    return required


def _bundle_file_matches(doc_out: Path, root: Path, rel: object, expected: object) -> bool:
    """완료 표시에 적힌 파일 하나가 번들 안에 그대로 있는지 본다."""
    if not isinstance(rel, str) or not isinstance(expected, str) or rel == _BUNDLE_MARK_NAME:
        return False
    rel_path = Path(rel)
    if rel_path.is_absolute() or ".." in rel_path.parts or _is_atomic_temp(rel_path):
        return False
    candidate = doc_out / rel_path
    try:
        candidate.resolve().relative_to(root)
        if not candidate.is_file():
            return False
        digest, _ = _file_sha256(candidate)
    except (OSError, ValueError):
        return False
    return digest == expected


def _bundle_mark_matches(
    doc_out: Path,
    *,
    file_sha: str,
    file_size: int,
    options_signature: str,
    include_chunks: bool,
    plan_only: bool,
) -> bool:
    """입력·옵션·산출물 해시가 모두 같을 때만 완료된 번들로 본다."""
    try:
        payload = json.loads((doc_out / _BUNDLE_MARK_NAME).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    if not isinstance(payload, dict):
        return False
    same_run = (
        payload.get("version") == _BUNDLE_MARK_VERSION
        and payload.get("input_sha256") == file_sha
        and payload.get("input_size") == file_size
        and payload.get("options") == options_signature
        and payload.get("include_chunks") is include_chunks
        and payload.get("plan_only") is plan_only
    )
    files = payload.get("files")
    if not same_run or not isinstance(files, dict) or not files:
        return False
    if not _required_bundle_files(include_chunks=include_chunks, plan_only=plan_only).issubset(
        files
    ):
        return False
    root = doc_out.resolve()
    return all(
        _bundle_file_matches(doc_out, root, rel, expected) for rel, expected in files.items()
    )


def _is_temp_office_file(name: str) -> bool:
    return name.startswith(("~$", ".~lock.", "."))


def discover_batch_files(
    input_dir: Path | str,
    *,
    recursive: bool = True,
    include_extensions: tuple[str, ...] | None = None,
) -> list[Path]:
    """입력 폴더에서 지원 확장자 문서 파일 목록을 결정론적 정렬로 탐색한다."""
    root = Path(input_dir)
    if not root.is_dir():
        raise ParserInputError(f"배치 입력 폴더가 존재하지 않는다: {root}")

    supported = set(supported_extensions())
    if include_extensions is not None:
        # 빈 목록은 아무것도 고르지 않는다는 뜻이다(None만 전체 허용).
        wanted = {
            _normalized_extension(ext, fold_width=True) for ext in include_extensions if ext.strip()
        }
        allowed = supported & wanted
    else:
        allowed = supported

    iterator = root.rglob("*") if recursive else root.glob("*")
    found: list[Path] = []
    for p in iterator:
        if not p.is_file():
            continue
        if _is_temp_office_file(p.name):
            continue
        # 이전 실행이 내보낸 번들 속 표 엑셀 파일은 입력 문서가 아니다.
        if is_bundle_tables_workbook(p):
            continue
        # 숨김 디렉터리 내부 제외
        rel_parts = p.relative_to(root).parts
        if any(part.startswith(".") for part in rel_parts[:-1]):
            continue
        if _file_extension(p.name) in allowed:
            found.append(p)
    found.sort(
        key=lambda p: (
            p.relative_to(root).as_posix().lower(),
            p.relative_to(root).as_posix(),
        )
    )
    return found


def _doc_bundle_dir(out_dir: Path, rel_path: Path, *, disambiguator: str = "") -> Path:
    """동일 폴더의 `a.pdf`와 `a.docx`가 충돌하지 않도록 확장자 접미사를 붙여 출력 경로를 만든다."""
    ext_tag = _file_extension(rel_path.name).lstrip(".") or "doc"
    stem = Path(rel_path.name.rstrip(" .")).stem or rel_path.stem
    leaf = f"{stem}__{ext_tag}"
    if disambiguator:
        leaf = f"{leaf}__{disambiguator}"
    return out_dir / "documents" / rel_path.parent / leaf


def _try_resume_cached_item(
    doc_out: Path,
    *,
    rel_posix: str,
    fmt: str,
    file_sha: str,
    file_size: int,
    out_dir: Path,
    include_chunks: bool,
    plan_only: bool,
    options_signature: str,
) -> BatchItemResult | None:
    """완료 표시의 입력·옵션·산출물 해시가 일치하면 재파싱을 건너뛴다."""
    if not _bundle_mark_matches(
        doc_out,
        file_sha=file_sha,
        file_size=file_size,
        options_signature=options_signature,
        include_chunks=include_chunks,
        plan_only=plan_only,
    ):
        return None
    meta_file = doc_out / (_ROUTING_JSON_NAME if plan_only else "parsed.json")
    try:
        payload = json.loads(meta_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    doc_meta = payload.get("document")
    if not isinstance(doc_meta, dict) or doc_meta.get("sha256") != file_sha:
        return None

    # 페이지를 건너뛴 번들은 일부 내용이 빠져 있으므로 다시 파싱해 보완한다.
    warnings = payload.get("warnings")
    if (
        not plan_only
        and isinstance(warnings, list)
        and skipped_page_warnings(str(item) for item in warnings)
    ):
        return None

    if plan_only:
        summary = payload.get("summary") or {}
        pages = int(summary.get("total_pages", 0) or 0)
        tables = int(summary.get("table_count", 0) or 0)
        visuals = int(summary.get("visual_region_count", 0) or 0)
        chunks_cnt = 0
    else:
        pages = len(payload.get("pages") or [])
        tables = len(payload.get("tables") or [])
        visuals = len(payload.get("visual_regions") or [])
        chunks_file = doc_out / _CHUNKS_NAME
        if include_chunks and chunks_file.is_file():
            chunks_cnt = sum(
                1 for ln in chunks_file.read_text(encoding="utf-8").split("\n") if ln.strip()
            )
        else:
            chunks_cnt = 0

    return BatchItemResult(
        relative_path=rel_posix,
        format=fmt,
        status="skipped_resume",
        sha256=file_sha,
        file_size_bytes=file_size,
        out_subdir=doc_out.relative_to(out_dir).as_posix(),
        page_count=pages,
        table_count=tables,
        visual_region_count=visuals,
        chunk_count=chunks_cnt,
        elapsed_seconds=0.0,
    )


def render_batch_summary_markdown(manifest: BatchManifest) -> str:
    """`BatchManifest`를 사람이 읽기 쉬운 Markdown 요약 리포트로 렌더링한다."""
    lines: list[str] = [
        "# Auto Parser 일괄 처리 요약 리포트",
        "",
        f"- 입력 폴더: `{manifest.input_dir}`",
        f"- 출력 폴더: `{manifest.out_dir}`",
        f"- 모드: {'구조 진단(--plan-only)' if manifest.plan_only else '전체 파싱'}"
        f" · 하위 폴더 포함: `{'예' if manifest.recursive else '아니오'}`"
        f" · 재개(--resume): `{'예' if manifest.resume else '아니오'}`",
        f"- 처리 결과: 총 **{manifest.total_files}건** "
        f"(성공 **{manifest.succeeded}**, 재개 스킵 **{manifest.skipped_resume}**, "
        f"실패/차단 **{manifest.failed}**)",
        f"- 누적 추출량: 페이지 **{manifest.total_pages}**, 표 **{manifest.total_tables}**, "
        f"시각 영역 **{manifest.total_visual_regions}**, RAG 청크 **{manifest.total_chunks}**",
        f"- 총 소요 시간: `{manifest.elapsed_seconds:.2f}s`",
    ]
    if manifest.all_chunks_jsonl:
        lines.append(f"- 통합 RAG 청크 JSONL: `{manifest.all_chunks_jsonl}`")

    if manifest.by_format:
        lines.extend(["", "## 1. 형식별 분포", "", "| 형식 | 파일 수 |", "| --- | ---: |"])
        for fmt, cnt in sorted(manifest.by_format.items()):
            lines.append(f"| `{fmt}` | {cnt} |")

    lines.extend(
        [
            "",
            "## 2. 파일별 처리 결과",
            "",
            "| 파일 | 형식 | 상태 | 페이지 | 표 | 시각 | 청크 | 소요(s) | 비고 |",
            "| --- | --- | :-: | ---: | ---: | ---: | ---: | ---: | --- |",
        ]
    )
    for it in manifest.items:
        note = _escape_md_cell(it.error or it.out_subdir or "")
        lines.append(
            f"| `{_escape_md_cell(it.relative_path)}` | `{it.format}` | `{it.status}` | "
            f"{it.page_count} | {it.table_count} | {it.visual_region_count} | {it.chunk_count} | "
            f"{it.elapsed_seconds:.2f} | {note} |"
        )
    return "\n".join(lines).rstrip() + "\n"


def parse_batch(
    input_dir: Path | str,
    out_dir: Path | str,
    *,
    recursive: bool = True,
    include_extensions: tuple[str, ...] | None = None,
    workers: int = 1,
    resume: bool = False,
    fail_fast: bool = False,
    plan_only: bool = False,
    options: ParseOptions | None = None,
    include_chunks: bool = True,
    chunk_options: ChunkOptions | None = None,
    vision_adapter: VisionParserAdapter | None = None,
    page_renderer: PageRenderer | None = None,
    layout_detector: PageLayoutDetector | None = None,
) -> BatchManifest:
    """폴더 내 모든 지원 문서를 일괄 파싱하고 오류 격리·재개·통합 청크·요약 리포트를 생성한다."""
    src_root = Path(input_dir)
    dst_root = Path(out_dir)
    files = discover_batch_files(
        src_root,
        recursive=recursive,
        include_extensions=include_extensions,
    )
    dst_root.mkdir(parents=True, exist_ok=True)
    t_batch_start = time.perf_counter()
    resume_signature = _options_signature(
        options,
        chunk_options,
        include_chunks=include_chunks,
        plan_only=plan_only,
        vision_adapter=vision_adapter,
        page_renderer=page_renderer,
        layout_detector=layout_detector,
    )

    rel_paths = [path.relative_to(src_root) for path in files]
    default_dirs = {rel.as_posix(): _doc_bundle_dir(dst_root, rel) for rel in rel_paths}

    # 대소문자와 유니코드 정규화 형태를 구분하지 않는 파일시스템에서도
    # 번들이 겹치지 않도록 그 기준으로 충돌을 센다.
    def _collision_key(doc_out: Path) -> str:
        rel_out = doc_out.relative_to(dst_root).as_posix()
        return unicodedata.normalize("NFC", rel_out).casefold()

    dir_counts = Counter(_collision_key(doc_out) for doc_out in default_dirs.values())
    bundle_dirs: dict[str, Path] = {}
    for rel in rel_paths:
        rel_posix = rel.as_posix()
        doc_out = default_dirs[rel_posix]
        if dir_counts[_collision_key(doc_out)] > 1:
            digest = hashlib.sha256(rel_posix.encode("utf-8")).hexdigest()[:12]
            doc_out = _doc_bundle_dir(dst_root, rel, disambiguator=digest)
        bundle_dirs[rel_posix] = doc_out

    def _process_one(path: Path) -> BatchItemResult:
        rel = path.relative_to(src_root)
        rel_posix = rel.as_posix()
        fmt = _file_extension(path.name).lstrip(".")
        doc_out = bundle_dirs[rel_posix]
        t0 = time.perf_counter()

        try:
            file_sha, file_size = _file_sha256(path)
        except OSError as exc:
            return BatchItemResult(
                relative_path=rel_posix,
                format=fmt,
                status="failed",
                elapsed_seconds=round(time.perf_counter() - t0, 3),
                error=f"파일 읽기 오류: {exc.strerror or type(exc).__name__}",
            )

        if resume:
            cached = _try_resume_cached_item(
                doc_out,
                rel_posix=rel_posix,
                fmt=fmt,
                file_sha=file_sha,
                file_size=file_size,
                out_dir=dst_root,
                include_chunks=include_chunks,
                plan_only=plan_only,
                options_signature=resume_signature,
            )
            if cached is not None:
                return cached

        try:
            # 표시를 지우지 못하면 이 파일 하나만 실패로 남기고 배치는 이어 간다.
            _clear_bundle_mark(doc_out)
            if plan_only:
                plan = inspect_document(
                    path,
                    options=options,
                    layout_detector=layout_detector,
                    page_renderer=page_renderer,
                )
                doc_out.mkdir(parents=True, exist_ok=True)
                _atomic_write_text(
                    doc_out / _ROUTING_JSON_NAME,
                    plan.model_dump_json(indent=2) + "\n",
                )
                _atomic_write_text(
                    doc_out / _ROUTING_MD_NAME,
                    render_routing_report_markdown(plan),
                )
                _mark_bundle(
                    doc_out,
                    file_sha=file_sha,
                    file_size=file_size,
                    options_signature=resume_signature,
                    include_chunks=include_chunks,
                    plan_only=True,
                )
                return BatchItemResult(
                    relative_path=rel_posix,
                    format=plan.document.format.value,
                    status="ok",
                    sha256=file_sha,
                    file_size_bytes=file_size,
                    out_subdir=doc_out.relative_to(dst_root).as_posix(),
                    page_count=plan.summary.total_pages,
                    table_count=plan.summary.table_count,
                    visual_region_count=plan.summary.visual_region_count,
                    chunk_count=0,
                    elapsed_seconds=round(time.perf_counter() - t0, 3),
                )

            doc, manifest = parse_and_export(
                path,
                doc_out,
                options=options,
                vision_adapter=vision_adapter,
                page_renderer=page_renderer,
                layout_detector=layout_detector,
                include_chunks=include_chunks,
                chunk_options=chunk_options,
            )
            _mark_bundle(
                doc_out,
                file_sha=file_sha,
                file_size=file_size,
                options_signature=resume_signature,
                include_chunks=include_chunks,
                plan_only=False,
            )
            return BatchItemResult(
                relative_path=rel_posix,
                format=doc.document.format.value,
                status="ok",
                sha256=file_sha,
                file_size_bytes=file_size,
                out_subdir=doc_out.relative_to(dst_root).as_posix(),
                page_count=len(doc.pages),
                table_count=len(doc.tables),
                visual_region_count=len(doc.visual_regions),
                chunk_count=manifest.chunk_count,
                elapsed_seconds=round(time.perf_counter() - t0, 3),
            )
        except ParserInputError as exc:
            return BatchItemResult(
                relative_path=rel_posix,
                format=fmt,
                status="failed",
                sha256=file_sha,
                file_size_bytes=file_size,
                elapsed_seconds=round(time.perf_counter() - t0, 3),
                error=str(exc),
            )
        except Exception:
            # 문서 본문 보호를 위해 미처리 내부 예외 원문은 기록하지 않는다.
            return BatchItemResult(
                relative_path=rel_posix,
                format=fmt,
                status="failed",
                sha256=file_sha,
                file_size_bytes=file_size,
                elapsed_seconds=round(time.perf_counter() - t0, 3),
                error="내부 파싱 오류(문서 본문 보호를 위해 상세 원문 생략)",
            )

    results: list[BatchItemResult] = []
    eff_workers = max(1, workers)
    if eff_workers == 1 or fail_fast or len(files) <= 1:
        for fpath in files:
            res = _process_one(fpath)
            results.append(res)
            if fail_fast and res.status == "failed":
                break
    else:
        with ThreadPoolExecutor(max_workers=eff_workers) as pool:
            results = list(pool.map(_process_one, files))

    # 성공·재개된 개별 문서의 chunks.jsonl을 단일 all_chunks.jsonl로 병합
    all_chunks_rel: str | None = None
    if not plan_only and include_chunks:
        merged_lines: list[str] = []
        for it in results:
            if it.status in ("ok", "skipped_resume") and it.out_subdir:
                cfile = dst_root / it.out_subdir / _CHUNKS_NAME
                if cfile.is_file():
                    for ln in cfile.read_text(encoding="utf-8").split("\n"):
                        if ln.strip():
                            merged_lines.append(ln)
        all_chunks_path = dst_root / "all_chunks.jsonl"
        _atomic_write_text(
            all_chunks_path,
            ("\n".join(merged_lines) + "\n") if merged_lines else "",
        )
        all_chunks_rel = all_chunks_path.relative_to(dst_root).as_posix()

    by_fmt: dict[str, int] = {}
    for it in results:
        by_fmt[it.format] = by_fmt.get(it.format, 0) + 1

    manifest = BatchManifest(
        input_dir=src_root.as_posix(),
        out_dir=dst_root.as_posix(),
        recursive=recursive,
        resume=resume,
        plan_only=plan_only,
        total_files=len(files),
        succeeded=sum(1 for it in results if it.status == "ok"),
        skipped_resume=sum(1 for it in results if it.status == "skipped_resume"),
        failed=sum(1 for it in results if it.status == "failed"),
        total_pages=sum(it.page_count for it in results),
        total_tables=sum(it.table_count for it in results),
        total_visual_regions=sum(it.visual_region_count for it in results),
        total_chunks=sum(it.chunk_count for it in results),
        elapsed_seconds=round(time.perf_counter() - t_batch_start, 3),
        by_format=by_fmt,
        all_chunks_jsonl=all_chunks_rel,
        items=results,
    )

    _atomic_write_text(
        dst_root / "batch_manifest.json",
        manifest.model_dump_json(indent=2) + "\n",
    )
    _atomic_write_text(
        dst_root / "batch_summary.md",
        render_batch_summary_markdown(manifest),
    )
    return manifest


__all__ = [
    "BatchItemResult",
    "BatchManifest",
    "discover_batch_files",
    "parse_batch",
    "render_batch_summary_markdown",
]
