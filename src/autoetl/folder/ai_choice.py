"""이 컴퓨터에서 쓸 수 있는 AI를 찾아 고르고, 어느 일까지 맡길지 정한다."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from typing import Any

from autoetl.folder.ai_labels import Labeler
from autoetl.folder.places import AiChoice, FolderSettings, Workspace
from autoetl.localai import LocalAiError, Model, Server, connect, running_servers

# 표와 열의 이름까지 맡겨도 되는 것을 재어 본 계열. 다른 모델에는 문서의 종류와 날짜만 묻고
# 답은 권하기만 한다.
_FULL_FAMILY = "gemma4"
_GIB = 1024**3


@dataclass(frozen=True)
class Advice:
    """메모리에 맞는 모델."""

    title: str
    from_gib: int
    # Ollama에서 내려받을 때 쓰는 이름.
    ollama_name: str


_ADVICE = (
    Advice("Gemma 4 E4B", 16, "gemma4:e4b-it-qat"),
    Advice("Gemma 4 E2B", 8, "gemma4:e2b-it-qat"),
    Advice("Qwen3.5 0.8B", 0, "qwen3.5:0.8b"),
)


def _windows_memory() -> int:
    import ctypes

    class _Status(ctypes.Structure):
        _fields_ = (
            ("length", ctypes.c_ulong),
            ("load", ctypes.c_ulong),
            ("total", ctypes.c_ulonglong),
            ("rest", ctypes.c_ulonglong * 6),
        )

    status = _Status()
    status.length = ctypes.sizeof(_Status)
    windows: Any = getattr(ctypes, "windll", None)
    if windows is None or not windows.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return 0
    return int(status.total)


def memory_bytes() -> int:
    """이 컴퓨터의 메모리. 알 수 없으면 0이다."""
    if sys.platform == "win32":
        return _windows_memory()
    try:
        return os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError):
        return 0


def advised(total_bytes: int) -> Advice:
    """메모리에 맞는 모델. 운영체제가 조금 떼어 쓴 만큼은 봐준다."""
    gib = round(total_bytes / _GIB)
    return next(one for one in _ADVICE if gib >= one.from_gib)


def is_full(model: Model) -> bool:
    """표와 열의 이름까지 맡길 모델인가."""
    return model.family == _FULL_FAMILY


def _find(server: Server, name: str) -> Model:
    models = server.models()
    for wanted in (name, f"{name}:latest"):
        for model in models:
            if model.name == wanted:
                return model
    usable = ", ".join(model.name for model in models if not model.is_cloud) or "없음"
    raise LocalAiError(f"{server.title}에 `{name}` 모델이 없습니다. 있는 모델: {usable}")


def choice_for(model: str, url: str = "") -> AiChoice:
    """켜져 있는 서버에서 모델을 찾아 쓸 수 있는지 보고, 적어 둘 것을 돌려준다."""
    servers = [connect(url)] if url else running_servers()
    if not servers:
        raise LocalAiError(
            "켜져 있는 Ollama나 llama-server를 찾지 못했습니다. 먼저 켜거나 --url로 주소를 "
            "알려 주세요."
        )
    trouble: LocalAiError | None = None
    for server in servers:
        try:
            found = _find(server, model)
            server.check_model(found.name)
        except LocalAiError as exc:
            trouble = trouble or exc
            continue
        return AiChoice(server.url, found.name)
    raise trouble or LocalAiError(f"`{model}` 모델을 찾지 못했습니다.")


def labeler_for(workspace: Workspace, settings: FolderSettings) -> Labeler:
    """고른 AI로 이름표를 붙일 준비를 한다."""
    if settings.ai is None:
        raise LocalAiError("쓸 AI를 고르지 않았습니다. `autoetl folder ai`로 골라 주세요.")
    server = connect(settings.ai.url)
    model = _find(server, settings.ai.model)
    return Labeler(
        workspace,
        server,
        model.name,
        full=is_full(model),
        mask_personal=settings.mask_personal,
    )


__all__ = [
    "Advice",
    "advised",
    "choice_for",
    "is_full",
    "labeler_for",
    "memory_bytes",
]
