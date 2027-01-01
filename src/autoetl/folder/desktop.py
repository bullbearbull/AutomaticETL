"""이 컴퓨터의 파일 관리자에서 폴더를 여는 일."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

from autoetl.core.errors import InputError

_CANNOT_SHOW = "이 컴퓨터에서 폴더를 여는 프로그램을 찾지 못했습니다. 경로를 보고 직접 열어 주세요."


def _opener() -> list[str] | None:
    if sys.platform == "darwin":
        # 이름이 `.app`으로 끝나는 폴더가 프로그램으로 실행되지 않게 Finder를 정해 준다.
        return ["/usr/bin/open", "-a", "Finder"]
    found = shutil.which("xdg-open")
    return [found] if found else None


def show_folder(folder: Path) -> None:
    """파일 관리자에서 폴더를 연다. 폴더가 아닌 것은 열지 않는다."""
    if not folder.is_dir():
        raise InputError(f"폴더가 없습니다: {folder}")
    try:
        if sys.platform == "win32":
            import os

            os.startfile(folder)
            return
        opener = _opener()
        if opener is None:
            raise InputError(_CANNOT_SHOW)
        subprocess.Popen(
            [*opener, str(folder)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError as exc:
        raise InputError(_CANNOT_SHOW) from exc


__all__ = ["show_folder"]
