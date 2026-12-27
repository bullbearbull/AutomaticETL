"""배치 재개가 옵션과 산출물 완성 상태를 확인하는 회귀 시험."""

from __future__ import annotations

import zipfile
from pathlib import Path

from autoetl.parser import ParseOptions, parse_batch
from autoetl.parser.chunker import ChunkOptions


def _write_docx(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(
            "word/document.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f"<w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body>"
            "</w:document>",
        )
    return path


def _bundle(out_dir: Path) -> Path:
    return out_dir / "documents" / "보고서__docx"


def test_resume_reparses_when_chunk_options_change(tmp_path: Path) -> None:
    """청크 옵션이 바뀌었으면 이전 청크를 재개 결과로 쓰면 안 된다."""
    in_dir = tmp_path / "in"
    out_dir = tmp_path / "out"
    _write_docx(in_dir / "보고서.docx", "청크 옵션 확인용 본문")
    parse_batch(in_dir, out_dir)
    changed = ChunkOptions(max_chars=20, overlap_chars=0)

    resumed = parse_batch(in_dir, out_dir, resume=True, chunk_options=changed)

    assert resumed.items[0].status == "ok"
    same = parse_batch(in_dir, out_dir, resume=True, chunk_options=changed)
    assert same.items[0].status == "skipped_resume"


def test_resume_reparses_when_parse_options_change(tmp_path: Path) -> None:
    """페이지 해석 옵션이 바뀌면 같은 입력도 다시 파싱해야 한다."""
    in_dir = tmp_path / "in"
    out_dir = tmp_path / "out"
    _write_docx(in_dir / "보고서.docx", "해석 옵션 확인용 본문")
    parse_batch(in_dir, out_dir)
    changed = ParseOptions(include_header_footer_in_markdown=True)

    resumed = parse_batch(in_dir, out_dir, resume=True, options=changed)

    assert resumed.items[0].status == "ok"
    same = parse_batch(in_dir, out_dir, resume=True, options=changed)
    assert same.items[0].status == "skipped_resume"


def test_resume_reparses_when_required_output_is_missing(tmp_path: Path) -> None:
    """본문 Markdown이 빠진 번들은 완성된 재개 결과로 건너뛰면 안 된다."""
    in_dir = tmp_path / "in"
    out_dir = tmp_path / "out"
    _write_docx(in_dir / "보고서.docx", "누락 산출물 확인용 본문")
    parse_batch(in_dir, out_dir)
    (_bundle(out_dir) / "document.md").unlink()

    resumed = parse_batch(in_dir, out_dir, resume=True)

    assert resumed.items[0].status == "ok"
    assert (_bundle(out_dir) / "document.md").is_file()


def test_resume_does_not_reuse_chunks_from_an_older_run(tmp_path: Path) -> None:
    """청크 없이 갱신한 뒤 재개하면 옛 청크를 섞지 않고 다시 만든다."""
    in_dir = tmp_path / "in"
    out_dir = tmp_path / "out"
    source = _write_docx(in_dir / "보고서.docx", "옛본문")
    parse_batch(in_dir, out_dir)
    _write_docx(source, "새본문")
    without_chunks = parse_batch(in_dir, out_dir, include_chunks=False)
    assert without_chunks.succeeded == 1

    resumed = parse_batch(in_dir, out_dir, resume=True)

    assert resumed.items[0].status == "ok"
    merged = (out_dir / "all_chunks.jsonl").read_text(encoding="utf-8")
    assert "새본문" in merged
    assert "옛본문" not in merged
