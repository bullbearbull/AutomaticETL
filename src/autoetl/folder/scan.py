"""자료 폴더를 훑어 어떤 파일이 있는지 본다. 파일의 내용은 읽지 않는다."""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from autoetl.parser.pipeline import supported_extensions

FileKind = Literal["table", "document", "unsupported"]

TABLE_EXTENSIONS = frozenset({".csv", ".tsv", ".xlsx"})
_DOCUMENT_EXTENSIONS = frozenset(supported_extensions()) - TABLE_EXTENSIONS
# 오피스가 여는 동안 만드는 파일, 내려받는 중인 파일, 운영체제가 만드는 파일.
_LEFTOVER_PREFIXES = ("~$", ".")
_PARTIAL_SUFFIXES = frozenset({".crdownload", ".part", ".partial", ".download", ".tmp"})
_SYSTEM_NAMES = frozenset({"thumbs.db", "desktop.ini", "icon\r"})

_IMAGES = frozenset(
    {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".heic", ".tif", ".tiff", ".svg"}
)
_UNSUPPORTED_REASONS = {
    ".txt": "글 파일(.txt)은 아직 읽지 못합니다.",
    ".md": "글 파일(.md)은 아직 읽지 못합니다.",
    ".xls": "옛 엑셀 형식(.xls)입니다. 엑셀에서 .xlsx로 저장해 넣어 주세요.",
    ".xlsm": "매크로가 든 엑셀(.xlsm)입니다. 엑셀에서 .xlsx로 저장해 넣어 주세요.",
    ".xlsb": "엑셀 이진 형식(.xlsb)입니다. 엑셀에서 .xlsx로 저장해 넣어 주세요.",
    ".numbers": "Numbers 문서입니다. 엑셀(.xlsx)이나 CSV로 내보내 넣어 주세요.",
    ".pages": "Pages 문서입니다. PDF나 워드(.docx)로 내보내 넣어 주세요.",
    ".zip": (
        "압축 파일입니다. 압축을 풀어 넣어 주세요. "
        "공시 원본(XBRL) ZIP은 `autoetl load`로 저장할 수 있습니다."
    ),
}


@dataclass(frozen=True)
class SeenFile:
    """폴더에서 본 파일 하나. ``path``는 자료 폴더에서부터의 경로다."""

    path: str
    size: int
    mtime_ns: int
    kind: FileKind
    reason: str = ""


@dataclass
class FolderView:
    """한 번 훑은 결과."""

    files: dict[str, SeenFile] = field(default_factory=dict)
    unreadable: list[str] = field(default_factory=list)
    # 글자로 나타낼 수 없는 이름이라 넣지 못하는 파일과 폴더의 수.
    unnamed: int = 0

    def may_hold(self, path: str) -> bool:
        """열지 못한 폴더에 든 파일인가. 그렇다면 없어졌다고 볼 수 없다."""
        return any(path.startswith(f"{folder}/") for folder in self.unreadable)


def _kind_of(name: str) -> tuple[FileKind, str]:
    ext = Path(name).suffix.lower()
    if ext in TABLE_EXTENSIONS:
        return "table", ""
    if ext in _DOCUMENT_EXTENSIONS:
        return "document", ""
    if ext in _IMAGES:
        return "unsupported", "그림 파일은 아직 읽지 못합니다."
    return "unsupported", _UNSUPPORTED_REASONS.get(ext, "아직 읽지 못하는 형식입니다.")


def _is_passed_over(name: str) -> bool:
    return (
        name.startswith(_LEFTOVER_PREFIXES)
        or name.lower() in _SYSTEM_NAMES
        or Path(name).suffix.lower() in _PARTIAL_SUFFIXES
    )


def _is_text(name: str) -> bool:
    """이름을 글자로 적어 둘 수 있는가. 리눅스에서는 깨진 이름도 만들 수 있다."""
    try:
        name.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _look_at(entry: os.DirEntry[str], path: str) -> SeenFile | None:
    try:
        found = entry.stat(follow_symlinks=False)
    except OSError:
        # 훑는 사이에 없어진 파일이다.
        return None
    if stat.S_ISLNK(found.st_mode):
        reason = "바로가기(링크)는 읽지 않습니다. 파일을 넣어 주세요."
        return SeenFile(path, found.st_size, found.st_mtime_ns, "unsupported", reason)
    if not stat.S_ISREG(found.st_mode):
        return None
    kind, reason = _kind_of(entry.name)
    return SeenFile(path, found.st_size, found.st_mtime_ns, kind, reason)


def _entries(folder: Path) -> tuple[list[os.DirEntry[str]], int]:
    """폴더 바로 아래의 것과, 이름을 글자로 적을 수 없어 뺀 것의 수."""
    with os.scandir(folder) as found:
        entries = [entry for entry in found if not _is_passed_over(entry.name)]
    named = [entry for entry in entries if _is_text(entry.name)]
    return sorted(named, key=lambda entry: entry.name), len(entries) - len(named)


def _without_ending(path: str) -> tuple[str, str]:
    """`매출.csv`가 `매출 사본.csv`, `매출 (1).csv`보다 앞에 오게 하는 순서."""
    return os.path.splitext(path)


def scan_folder(root: Path) -> FolderView:
    """하위 폴더까지 훑는다. 숨긴 파일과 폴더는 보지 않고, 링크는 따라가지 않는다."""
    view = FolderView()
    found: dict[str, SeenFile] = {}
    waiting = [""]
    while waiting:
        inside = waiting.pop()
        try:
            entries, unnamed = _entries(root / inside)
        except OSError:
            if not inside:
                raise
            view.unreadable.append(inside)
            continue
        view.unnamed += unnamed
        for entry in entries:
            path = f"{inside}/{entry.name}" if inside else entry.name
            if entry.is_dir(follow_symlinks=False):
                waiting.append(path)
            elif (seen := _look_at(entry, path)) is not None:
                found[path] = seen
    view.files = {path: found[path] for path in sorted(found, key=_without_ending)}
    return view


__all__ = ["TABLE_EXTENSIONS", "FileKind", "FolderView", "SeenFile", "scan_folder"]
