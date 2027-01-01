"""배치 발견·번들 경로·재개 서명의 경계 경우를 검증한다."""

from __future__ import annotations

import unicodedata
import zipfile
from pathlib import Path

from autoetl.parser import discover_batch_files, parse_batch
from autoetl.parser.adapters import VisionRequest, VisionResult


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


class _FakeVision:
    """이름만 다른 가짜 비전 어댑터."""

    @property
    def name(self) -> str:
        return "fake-vision-2"

    def parse_region(self, request: VisionRequest) -> VisionResult:
        return VisionResult(adapter_name=self.name, succeeded=True, text="읽은 글")


def test_discovery_extension_spellings_match_single_parse(tmp_path: Path) -> None:
    """끝 공백·점이 붙은 파일과 빈 확장자 목록을 바르게 다룬다."""
    in_dir = tmp_path / "in"
    _write_mini_docx(in_dir / "보고서.docx ", "공백 문서")
    _write_mini_docx(in_dir / "회의록.docx.", "점 문서")
    _write_mini_docx(in_dir / "일반.docx", "일반 문서")

    # Windows는 이름 끝의 공백·점을 떼고 만들므로 실제로 만들어진 이름과 견준다.
    written = sorted(p.name for p in in_dir.iterdir())
    assert len(written) == 3

    found = [p.name for p in discover_batch_files(in_dir)]
    assert sorted(found) == written
    # 빈 목록은 "아무것도 고르지 않음"이지 전체 허용이 아니다.
    assert discover_batch_files(in_dir, include_extensions=()) == []
    # 공백·전각으로 쓴 확장자 지정도 같은 뜻으로 읽는다.
    fullwidth = " .\uff24\uff2f\uff23\uff38 "  # 전각 DOCX
    spaced = discover_batch_files(in_dir, include_extensions=(fullwidth,))
    assert len(spaced) == 3


def test_bundle_dirs_do_not_collide_by_case_or_unicode_form(tmp_path: Path) -> None:
    """대소문자·NFC/NFD만 다른 이름은 대소문자 무시 파일시스템에서도 겹치지 않는다."""
    in_dir = tmp_path / "in"
    out_dir = tmp_path / "out"
    _write_mini_docx(in_dir / "Report.docx", "대문자 문서")
    _write_mini_docx(in_dir / "report.docx", "소문자 문서")
    nfc_name = unicodedata.normalize("NFC", "보고서.docx")
    nfd_name = unicodedata.normalize("NFD", "보고서.docx")
    _write_mini_docx(in_dir / nfc_name, "NFC 문서")
    _write_mini_docx(in_dir / nfd_name, "NFD 문서")

    # macOS와 Windows는 이런 이름을 한 파일로 덮어쓰므로 실제로 만들어진 수와 견준다.
    written = len(list(in_dir.iterdir()))

    manifest = parse_batch(in_dir, out_dir)
    assert manifest.succeeded == written
    keys = [
        unicodedata.normalize("NFC", item.out_subdir or "").casefold() for item in manifest.items
    ]
    assert len(set(keys)) == written
    for item in manifest.items:
        assert (out_dir / (item.out_subdir or "") / "parsed.json").is_file()


def test_resume_reparses_when_vision_adapter_changes(tmp_path: Path) -> None:
    """비전 어댑터를 바꾸면 옛 번들을 재사용하지 않는다."""
    in_dir = tmp_path / "in"
    out_dir = tmp_path / "out"
    _write_mini_docx(in_dir / "문서.docx", "본문 문서")

    first = parse_batch(in_dir, out_dir, resume=True)
    assert first.succeeded == 1
    second = parse_batch(in_dir, out_dir, resume=True, vision_adapter=_FakeVision())
    assert second.skipped_resume == 0
    assert second.succeeded == 1
    # 같은 어댑터로 다시 돌리면 재개 스킵이 된다.
    third = parse_batch(in_dir, out_dir, resume=True, vision_adapter=_FakeVision())
    assert third.skipped_resume == 1
