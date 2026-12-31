"""저장할 공시 ZIP 찾기."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

from autoetl.core.errors import InputError
from autoetl.core.multi_context import is_ignored_file
from autoetl.xbrl.archive import filing_key_from_name, holds_xbrl, unnamed_message
from autoetl.xbrl.models import FilingKey


@dataclass(frozen=True, slots=True)
class FilingFile:
    """공시로 보이는 ZIP 하나."""

    path: Path
    #: 이름에서 읽은 접수번호. 이름이 접수번호가 아니면 None.
    key: FilingKey | None
    #: 폴더에서 찾은 것이 아니라 사용자가 바로 고른 파일인가.
    chosen: bool = False

    def is_filing(self) -> bool:
        """정말 공시인가. 폴더에 있던 다른 ZIP을 공시로 잘못 보지 않게 한다.

        한국의 접수번호는 숫자 열네 자리라서 `20310401091500.zip`처럼 시각으로 지은 이름과
        모양이 같다. 그래서 설명 JSON이 없으면 ZIP에 든 파일의 이름까지 본다.
        """
        if self.chosen or self.key is None or self.key.source == "sec" or _has_sidecar(self.path):
            return True
        return holds_xbrl(self.path, if_unreadable=True)


def is_zip(path: Path) -> bool:
    """파일이면서 이름이 `.zip`으로 끝나는가."""
    return path.suffix.lower() == ".zip" and path.is_file()


def find_filings(inputs: Sequence[Path], *, recursive: bool = True) -> list[FilingFile]:
    """파일과 폴더의 목록에서 공시 ZIP을 찾는다. ZIP에 든 값은 아직 읽지 않는다.

    Raises:
        InputError: 바로 고른 ZIP의 이름이 접수번호가 아닐 때.
    """
    found: dict[Path, FilingFile] = {}
    for item in inputs:
        if is_zip(item):
            found[item.resolve()] = _chosen(item)
        elif item.is_dir():
            for file in _in_folder(item, recursive=recursive):
                found.setdefault(file.path.resolve(), file)
    # 같은 공시가 두 곳에 있으면 설명 JSON이 있는 것을 먼저 쓴다.
    return sorted(
        found.values(), key=lambda file: (not _has_sidecar(file.path), file.path.as_posix().lower())
    )


def _chosen(path: Path) -> FilingFile:
    key = filing_key_from_name(path)
    if key is None:
        raise InputError(unnamed_message(path))
    return FilingFile(path, key, chosen=True)


def _in_folder(folder: Path, *, recursive: bool) -> Iterator[FilingFile]:
    for path in folder.rglob("*") if recursive else folder.glob("*"):
        if is_ignored_file(path) or not is_zip(path):
            continue
        key = filing_key_from_name(path)
        if key is not None or holds_xbrl(path, if_unreadable=False):
            yield FilingFile(path, key)


def _has_sidecar(path: Path) -> bool:
    return path.with_suffix(".json").is_file()
