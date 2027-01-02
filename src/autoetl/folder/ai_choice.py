"""이 컴퓨터에서 쓸 수 있는 AI를 찾아 고르고, 어느 일까지 맡길지 정한다."""

from __future__ import annotations

import os
import sys
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from autoetl.folder.ai_labels import Labeler
from autoetl.folder.places import OWN_AI, AiChoice, FolderSettings, Workspace
from autoetl.localai import LocalAiError, Model, Server, catalog, connect, own, running_servers
from autoetl.localai.catalog import OwnModel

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
    # 이 메모리에서 쓸 만한 모델의 크기.
    most_bytes: int


_ADVICE = (
    Advice("Gemma 4 E4B", 16, "gemma4:e4b-it-qat", 7_000_000_000),
    Advice("Gemma 4 E2B", 8, "gemma4:e2b-it-qat", 5_000_000_000),
    Advice("Qwen3.5 0.8B", 0, "qwen3.5:0.8b", 2_000_000_000),
)


@dataclass(frozen=True)
class OfferedModel:
    """골라 쓸 수 있는 모델 하나. ``is_full``이 거짓이면 문서의 종류와 날짜만 권한다."""

    name: str
    size_bytes: int
    is_full: bool


@dataclass(frozen=True)
class OfferedServer:
    """켜져 있는 서버 하나와 거기서 골라 쓸 수 있는 모델."""

    title: str
    url: str
    models: tuple[OfferedModel, ...]
    # 인터넷의 서버에서 도는 모델이라 빼고 보여 주는 것의 수.
    cloud_models: int


@dataclass(frozen=True)
class OfferedDownload:
    """내려받아 쓸 수 있는 모델 하나."""

    name: str
    # 쓰려면 더 받아야 하는 크기. 이미 받아 두었으면 0이다.
    left_bytes: int
    is_full: bool
    # 이 컴퓨터의 메모리에 맞는 것인가.
    is_suggested: bool


@dataclass(frozen=True)
class Offer:
    """화면에서 고를 수 있는 AI."""

    servers: tuple[OfferedServer, ...]
    suggested: AiChoice | None
    advice: Advice
    # 이 컴퓨터에서 도는 실행 파일이 없으면 비어 있다.
    downloads: tuple[OfferedDownload, ...]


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


def _offered(server: Server) -> OfferedServer:
    models = server.models()
    return OfferedServer(
        server.title,
        server.url,
        tuple(
            OfferedModel(model.name, model.size_bytes, is_full(model))
            for model in models
            if not model.is_cloud and server.can_answer(model)
        ),
        cloud_models=sum(model.is_cloud for model in models),
    )


def _best(servers: Iterable[OfferedServer], most_bytes: int) -> AiChoice | None:
    """메모리에 맞으면서 이름까지 맡길 수 있는 것, 그 가운데 큰 것. 다 크면 가장 작은 것."""
    found = [(server.url, model) for server in servers for model in server.models]
    if not found:
        return None
    fitting = [one for one in found if one[1].size_bytes <= most_bytes]
    url, model = (
        max(fitting, key=lambda one: (one[1].is_full, one[1].size_bytes))
        if fitting
        else min(found, key=lambda one: one[1].size_bytes)
    )
    return AiChoice(url, model.name)


def downloads(advice: Advice) -> tuple[OfferedDownload, ...]:
    """내려받아 쓸 수 있는 모델."""
    if catalog.program() is None:
        return ()
    return tuple(
        OfferedDownload(
            model.title,
            own.bytes_left(model),
            model.family == _FULL_FAMILY,
            is_suggested=model.title == advice.title,
        )
        for model in catalog.OWN_MODELS
    )


def own_model(name: str) -> OwnModel:
    """내려받아 쓰는 모델을 이름으로 찾는다."""
    found = catalog.find_model(name)
    if found is None:
        names = ", ".join(model.title for model in catalog.OWN_MODELS)
        raise LocalAiError(f"`{name}`은 내려받을 수 있는 모델이 아닙니다. 고를 수 있는 것: {names}")
    return found


def own_model_in_use(ai: AiChoice | None) -> OwnModel | None:
    """고른 AI가 내려받아 쓰는 모델이면 그 모델."""
    return catalog.find_model(ai.model) if ai is not None and ai.is_own else None


def own_choice(model: OwnModel) -> AiChoice:
    """내려받아 쓰는 모델을 골랐을 때 적어 둘 것."""
    return AiChoice(OWN_AI, model.title)


def offer(url: str = "") -> Offer:
    """켜져 있는 AI와, 이 컴퓨터의 메모리에 맞는 것. ``url``은 늘 쓰는 주소 말고 더 볼 주소다."""
    if url:
        # 적어 준 주소에서 찾지 못하면 까닭을 알린다.
        connect(url)
    servers = tuple(map(_offered, running_servers(url)))
    advice = advised(memory_bytes())
    return Offer(servers, _best(servers, advice.most_bytes), advice, downloads(advice))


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


def _never() -> bool:
    return False


@contextmanager
def labeler_for(
    workspace: Workspace, settings: FolderSettings, stopping: Callable[[], bool] = _never
) -> Iterator[Labeler]:
    """고른 AI로 이름표를 붙일 준비를 한다. 내려받은 모델이면 그동안만 켜 둔다."""
    ai = settings.ai
    if ai is None:
        raise LocalAiError("쓸 AI를 고르지 않았습니다. `autoetl folder ai`로 골라 주세요.")
    if ai.is_own:
        chosen = own_model(ai.model)
        with own.running(chosen, stopping) as server:
            yield Labeler(
                workspace,
                server,
                chosen.title,
                full=chosen.family == _FULL_FAMILY,
                mask_personal=settings.mask_personal,
            )
        return
    server = connect(ai.url)
    model = _find(server, ai.model)
    yield Labeler(
        workspace,
        server,
        model.name,
        full=is_full(model),
        mask_personal=settings.mask_personal,
    )


__all__ = [
    "Advice",
    "Offer",
    "OfferedDownload",
    "OfferedModel",
    "OfferedServer",
    "advised",
    "choice_for",
    "downloads",
    "is_full",
    "labeler_for",
    "memory_bytes",
    "offer",
    "own_choice",
    "own_model",
    "own_model_in_use",
]
