"""이 컴퓨터에서 사용자마다 따로 쓰는 폴더의 자리."""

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


def data_dir() -> Path:
    """Return the per-user folder for large files that are not settings.

    On Windows this one stays on the computer instead of following the user to others.
    """
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA")
        return Path(local) if local else Path.home() / "AppData" / "Local"
    if sys.platform == "darwin":
        return config_dir()
    xdg_data = os.environ.get("XDG_DATA_HOME")
    return Path(xdg_data) if xdg_data else Path.home() / ".local" / "share"


__all__ = ["config_dir", "data_dir"]
