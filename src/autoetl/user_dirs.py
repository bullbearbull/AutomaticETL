"""이 컴퓨터에서 사용자마다 따로 쓰는 설정 폴더의 자리."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def config_dir() -> Path:
    """Return the per-user configuration folder, following the platform convention."""
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support"
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        return Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
    xdg_config = os.environ.get("XDG_CONFIG_HOME")
    return Path(xdg_config) if xdg_config else Path.home() / ".config"


__all__ = ["config_dir"]
