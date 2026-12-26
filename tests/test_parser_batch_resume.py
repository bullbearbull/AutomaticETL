"""배치 재개가 입력·옵션·산출물의 같은 실행만 건너뛰는지 본다."""

from __future__ import annotations

import json
import os
import zipfile
from pathlib import Path
from typing import Any

import pytest

from autoetl.parser import ParseOptions, exporters, parse_batch
from autoetl.parser.chunker import ChunkOptions


def _write_mini_docx(path: Path, body_text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(
            "word/document.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f"<w:body><w:p><w:r><w:t>{body_text}</w:t></w:r></w:p></w:body>"
            "</w:document>",
        )
    return path


def _bundle(out_dir: Path) -> Path:
    return out_dir / "documents" / "a__docx"


def _assert_bundle_text(out_dir: Path, expected: str, absent: str) -> None:
    bundle = _bundle(out_dir)
    parsed = (bundle / "parsed.json").read_text(encoding="utf-8")
    chunks = (bundle / "chunks.jsonl").read_text(encoding="utf-8")
    merged = (out_dir / "all_chunks.jsonl").read_text(encoding="utf-8")
    for text in (parsed, chunks, merged):
        assert expected in text
        assert absent not in text
    assert (bundle / ".bundle_complete.json").is_file()


def test_resume_reparses_after_a_run_without_chunks(tmp_path: Path) -> None:
    in_dir = tmp_path / "in"
    out_dir = tmp_path / "out"
    source = _write_mini_docx(in_dir / "a.docx", "OLD")

    first = parse_batch(in_dir, out_dir)
    assert first.succeeded == 1

    _write_mini_docx(source, "NEW")
    without_chunks = parse_batch(in_dir, out_dir, include_chunks=False)
    assert without_chunks.succeeded == 1
    assert "NEW" in (_bundle(out_dir) / "parsed.json").read_text(encoding="utf-8")
    assert "OLD" in (_bundle(out_dir) / "chunks.jsonl").read_text(encoding="utf-8")

    resumed = parse_batch(in_dir, out_dir, resume=True)
    assert resumed.items[0].status == "ok"
    _assert_bundle_text(out_dir, "NEW", "OLD")


def test_resume_reparses_after_stop_between_chunks_and_parsed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    in_dir = tmp_path / "in"
    out_dir = tmp_path / "out"
    source = _write_mini_docx(in_dir / "a.docx", "OLD")
    parse_batch(in_dir, out_dir)

    _write_mini_docx(source, "NEW")
    real_write = Path.write_text
    real_atomic = getattr(exporters, "_atomic_write_text", None)

    def _stop_atomic(path: Path, text: str) -> None:
        if path.name == "parsed.json":
            raise KeyboardInterrupt
        assert real_atomic is not None
        real_atomic(path, text)

    def _stop_path_write(self: Path, *args: Any, **kwargs: Any) -> int:
        if self.name == "parsed.json":
            raise KeyboardInterrupt
        return real_write(self, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", _stop_path_write)
    if real_atomic is not None:
        monkeypatch.setattr(exporters, "_atomic_write_text", _stop_atomic)
    with pytest.raises(KeyboardInterrupt):
        parse_batch(in_dir, out_dir, resume=True)
    monkeypatch.undo()

    bundle = _bundle(out_dir)
    assert not (bundle / ".bundle_complete.json").exists()
    assert "OLD" in (bundle / "parsed.json").read_text(encoding="utf-8")
    assert "NEW" in (bundle / "chunks.jsonl").read_text(encoding="utf-8")

    _write_mini_docx(source, "OLD")
    resumed = parse_batch(in_dir, out_dir, resume=True)
    assert resumed.items[0].status == "ok"
    _assert_bundle_text(out_dir, "OLD", "NEW")


def test_resume_reparses_when_result_options_change(tmp_path: Path) -> None:
    in_dir = tmp_path / "in"
    out_dir = tmp_path / "out"
    _write_mini_docx(in_dir / "a.docx", "같은 옵션")
    parse_batch(in_dir, out_dir)

    changes: list[dict[str, Any]] = [
        {"chunk_options": ChunkOptions(max_chars=20, overlap_chars=0)},
        {"options": ParseOptions(include_header_footer_in_markdown=True)},
        {"options": ParseOptions(include_speaker_notes=False)},
        {"options": ParseOptions(include_comments=True)},
        {"options": ParseOptions(pages=(1,))},
    ]
    for change in changes:
        resumed = parse_batch(in_dir, out_dir, resume=True, **change)
        assert resumed.items[0].status == "ok"
        same = parse_batch(in_dir, out_dir, resume=True, **change)
        assert same.items[0].status == "skipped_resume"


def test_legacy_damaged_and_newer_marks_reparse_once(tmp_path: Path) -> None:
    in_dir = tmp_path / "in"
    out_dir = tmp_path / "out"
    _write_mini_docx(in_dir / "a.docx", "표시 테스트")
    parse_batch(in_dir, out_dir)
    mark_path = _bundle(out_dir) / ".bundle_complete.json"

    mark_path.unlink()
    assert parse_batch(in_dir, out_dir, resume=True).items[0].status == "ok"
    assert parse_batch(in_dir, out_dir, resume=True).items[0].status == "skipped_resume"

    mark_path.write_text("{broken", encoding="utf-8")
    assert parse_batch(in_dir, out_dir, resume=True).items[0].status == "ok"
    assert parse_batch(in_dir, out_dir, resume=True).items[0].status == "skipped_resume"

    mark = json.loads(mark_path.read_text(encoding="utf-8"))
    mark["version"] = 999
    mark_path.write_text(json.dumps(mark), encoding="utf-8")
    assert parse_batch(in_dir, out_dir, resume=True).items[0].status == "ok"
    assert parse_batch(in_dir, out_dir, resume=True).items[0].status == "skipped_resume"

    parsed_path = _bundle(out_dir) / "parsed.json"
    parsed_path.write_text(parsed_path.read_text(encoding="utf-8") + " ", encoding="utf-8")
    assert parse_batch(in_dir, out_dir, resume=True).items[0].status == "ok"
    assert parse_batch(in_dir, out_dir, resume=True).items[0].status == "skipped_resume"


def test_mark_does_not_hold_input_path_or_document_text(tmp_path: Path) -> None:
    in_dir = tmp_path / "in"
    out_dir = tmp_path / "out"
    _write_mini_docx(in_dir / "a.docx", "PRIVATE BODY")
    parse_batch(in_dir, out_dir)
    raw = (_bundle(out_dir) / ".bundle_complete.json").read_text(encoding="utf-8")
    assert str(in_dir) not in raw
    assert "a.docx" not in raw
    assert "PRIVATE BODY" not in raw


def _patch_writes(monkeypatch: pytest.MonkeyPatch, stop: int | None = None) -> list[int]:
    count = [0]
    real_write = Path.write_text
    real_replace = os.replace

    def _bump() -> None:
        count[0] += 1
        if stop == count[0]:
            raise KeyboardInterrupt

    def _write(self: Path, *args: Any, **kwargs: Any) -> int:
        result = real_write(self, *args, **kwargs)
        _bump()
        return result

    def _replace(src: Any, dst: Any) -> None:
        real_replace(src, dst)
        _bump()

    monkeypatch.setattr(Path, "write_text", _write)
    monkeypatch.setattr(os, "replace", _replace)
    return count


def test_stop_at_every_write_never_leaves_a_mixed_resumable_bundle(tmp_path: Path) -> None:
    count_in = tmp_path / "count_in"
    count_out = tmp_path / "count_out"
    _write_mini_docx(count_in / "a.docx", "COUNT")
    with pytest.MonkeyPatch.context() as monkeypatch:
        count = _patch_writes(monkeypatch)
        parse_batch(count_in, count_out)
    total_writes = count[0]
    assert total_writes > 0

    for stop in range(1, total_writes + 1):
        in_dir = tmp_path / f"in_{stop}"
        out_dir = tmp_path / f"out_{stop}"
        source = _write_mini_docx(in_dir / "a.docx", "OLD")
        parse_batch(in_dir, out_dir)
        _write_mini_docx(source, "NEW")

        with pytest.MonkeyPatch.context() as monkeypatch:
            _patch_writes(monkeypatch, stop)
            with pytest.raises(KeyboardInterrupt):
                parse_batch(in_dir, out_dir, resume=True)

        resumed = parse_batch(in_dir, out_dir, resume=True)
        assert resumed.items[0].status in ("ok", "skipped_resume")
        _assert_bundle_text(out_dir, "NEW", "OLD")

        _write_mini_docx(source, "OLD")
        restored = parse_batch(in_dir, out_dir, resume=True)
        assert restored.items[0].status == "ok"
        _assert_bundle_text(out_dir, "OLD", "NEW")


def test_workers_resume_keeps_user_and_old_table_files(tmp_path: Path) -> None:
    in_dir = tmp_path / "in"
    out_dir = tmp_path / "out"
    _write_mini_docx(in_dir / "a.docx", "A")
    _write_mini_docx(in_dir / "b.docx", "B")
    bundle = _bundle(out_dir)
    bundle.mkdir(parents=True)
    old_table = bundle / "tables_20200101_000000.xlsx"
    user_file = bundle / "keep.txt"
    old_table.write_bytes(b"old table")
    user_file.write_text("keep", encoding="utf-8")

    first = parse_batch(in_dir, out_dir, workers=2)
    second = parse_batch(in_dir, out_dir, workers=2, resume=True)
    assert first.succeeded == 2
    assert second.skipped_resume == 2
    assert old_table.read_bytes() == b"old table"
    assert user_file.read_text(encoding="utf-8") == "keep"
    assert (bundle / ".bundle_complete.json").is_file()
    assert (out_dir / "documents" / "b__docx" / ".bundle_complete.json").is_file()


def test_plan_only_resume_uses_the_same_mark_rules(tmp_path: Path) -> None:
    in_dir = tmp_path / "in"
    out_dir = tmp_path / "out"
    _write_mini_docx(in_dir / "a.docx", "계획")
    first = parse_batch(in_dir, out_dir, plan_only=True)
    second = parse_batch(in_dir, out_dir, plan_only=True, resume=True)
    third = parse_batch(
        in_dir,
        out_dir,
        plan_only=True,
        resume=True,
        options=ParseOptions(pages=(1,)),
    )
    assert first.succeeded == 1
    assert second.skipped_resume == 1
    assert third.succeeded == 1


@pytest.mark.skipif(os.name == "nt", reason="POSIX 권한")
def test_atomic_write_keeps_default_file_mode(tmp_path: Path) -> None:
    """임시 파일로 바꿔 쓴 결과도 평소 파일과 같은 권한이어야 한다."""
    plain = tmp_path / "plain.json"
    plain.write_text("{}", encoding="utf-8")
    exporters._atomic_write_text(tmp_path / "atomic.json", "{}")

    assert (tmp_path / "atomic.json").stat().st_mode == plain.stat().st_mode
