"""켜져 있는 동안 고른 AI로 뒤에서 이름표를 붙이는 일. 받기로 한 AI도 여기서 내려받는다.

폴더를 살피는 일과 따로 돈다. AI가 느리거나 꺼져 있어도 화면과 폴더 정리는 기다리지 않는다.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass
from functools import partial
from typing import Any, Literal

from autoetl.core.errors import InputError
from autoetl.error_reporting import report_current_exception
from autoetl.folder.ai_choice import labeler_for, own_model, own_model_in_use
from autoetl.folder.ai_labels import Labeler
from autoetl.folder.places import AiChoice, FolderSettings, Workspace, read_settings
from autoetl.localai import Server, own
from autoetl.localai.catalog import OwnModel

AiState = Literal["off", "getting", "ready", "asking", "stopped"]

# 다른 프로그램이 넣은 문서도 물을 수 있게 가끔 다시 본다.
_EVERY_SECONDS = 60.0
# 답을 못 받으면 쉬는 시간을 두 배씩 늘려 다시 묻는다.
_FIRST_RETRY_SECONDS = 30.0
_LONGEST_RETRY_SECONDS = 1800.0
_MOST_DOUBLED = 6
# 묻던 것은 몇 분 걸릴 수 있다. 끌 때 답을 기다리지 않는다.
_CLOSE_WAIT_SECONDS = 1.0
_BUSY = "다른 창이나 프로그램이 AI에게 묻고 있습니다."
_FAILED = "AI에게 묻는 중에 문제가 생겼습니다({})."


@dataclass(frozen=True)
class Asking:
    """지금 무엇을 묻고 있고, 이번에 물을 것 가운데 몇 번째인지."""

    about: str
    number: int
    total: int


@dataclass(frozen=True)
class Getting:
    """AI를 얼마나 내려받았는지."""

    done_bytes: int
    total_bytes: int


@dataclass(frozen=True)
class _Work:
    """어느 폴더의 것을 어느 AI에게 물을지. 묻는 사이에 바뀌면 멈춘다."""

    workspace: Workspace
    mask_personal: bool
    ai: AiChoice


class BackgroundLabeler:
    """고른 AI에게 물을 것이 있으면 묻는다.

    ``place``는 지금 살피는 자료 폴더와, 거기서 개인정보를 가리는지를 알려 준다.
    """

    def __init__(self, place: Callable[[], tuple[Workspace, bool] | None]) -> None:
        self._place = place
        self._thread: threading.Thread | None = None
        self._closing = threading.Event()
        self._wake = threading.Event()
        # 잇달아 몇 번이나 답을 못 받았는지.
        self._failures = 0
        self._asking: Asking | None = None
        self._getting: Getting | None = None
        self._trouble = ""
        # 앞서 물은 것과, 그 모델에게 표와 열의 이름까지 맡기는지.
        self._before: tuple[_Work, bool] | None = None

    def start(self) -> None:
        """뒤에서 묻기 시작한다."""
        self._thread = threading.Thread(target=self._run, name="autoetl-folder-ai", daemon=True)
        self._thread.start()

    def close(self) -> None:
        """묻기를 멈춘다. 묻던 것의 답은 기다리지 않는다."""
        self._closing.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=_CLOSE_WAIT_SECONDS)

    def wake(self) -> None:
        """물을 것이 생겼을 수 있으니 바로 다시 본다."""
        self._wake.set()

    def start_over(self) -> None:
        """AI를 바꾸었거나 다시 묻게 했다. 앞서 묻지 못한 까닭은 잊는다."""
        self._trouble = ""
        self._failures = 0
        # 받던 것이 있으면 앞서 고른 AI의 것이다.
        self._getting = None
        self.wake()

    def _run(self) -> None:
        while not self._closing.is_set():
            self.work_once()
            self._wake.wait(self._rest_seconds())
            self._wake.clear()

    def _rest_seconds(self) -> float:
        if not self._failures:
            return _EVERY_SECONDS
        doubled = min(self._failures - 1, _MOST_DOUBLED)
        return min(_FIRST_RETRY_SECONDS * (1 << doubled), _LONGEST_RETRY_SECONDS)

    def _now(self) -> _Work | None:
        """지금 할 일. AI를 쓰지 않거나 폴더를 아직 열지 않았으면 없다."""
        place, ai = self._place(), read_settings().ai
        return None if place is None or ai is None else _Work(*place, ai)

    def work_once(self) -> None:
        """물을 것이 있으면 모두 묻는다. 무엇이 잘못되어도 다음에 다시 물을 수 있게 한다."""
        try:
            self._trouble = self._work()
        except InputError as exc:
            self._trouble = str(exc)
        except Exception as exc:
            report_current_exception("folder.ai")
            self._trouble = _FAILED.format(type(exc).__name__)
        finally:
            self._asking = None
            self._getting = None
        self._failures = self._failures + 1 if self._trouble else 0

    def _get_wanted(self) -> None:
        """받기로 한 AI를 받는다. 그사이 다른 것을 고르면 멈추고 그것을 받는다."""
        while not self._closing.is_set():
            ai = read_settings().ai
            if ai is None or not ai.is_own or not own.is_wanted(own_model(ai.model)):
                return
            own.get(own_model(ai.model), partial(self._tell_getting, ai))
            self._getting = None

    def _tell_getting(self, ai: AiChoice, done: int, total: int) -> bool:
        """얼마나 받았는지 적는다. 더 받지 않아도 되면 거짓을 돌려준다."""
        if self._closing.is_set() or read_settings().ai != ai:
            return False
        self._getting = Getting(done, total)
        return True

    def _work(self) -> str:
        """물을 것을 묻고, 묻지 못한 까닭을 돌려준다."""
        self._get_wanted()
        work = self._now()
        if work is None or not self._has_due(work):
            return ""
        settings = FolderSettings(
            work.workspace.folder, mask_personal=work.mask_personal, ai=work.ai
        )

        def stopping() -> bool:
            return self._closing.is_set() or self._now() != work

        with labeler_for(work.workspace, settings, stopping) as labeler:
            self._before = (work, labeler.full)
            result = labeler.run(stopping=stopping, telling=self._note)
        return _BUSY if result.busy else result.trouble

    def _has_due(self, work: _Work) -> bool:
        """물을 것이 있는가. 없으면 서버가 켜져 있는지도 보지 않는다."""
        before, full = self._before or (None, True)
        # 세기만 하고 묻지 않으므로 어떤 서버인지는 몰라도 된다.
        server = Server("ollama", work.ai.url)
        known_full = full if before == work else True
        return Labeler(work.workspace, server, work.ai.model, full=known_full).due() > 0

    def _note(self, about: str, number: int, total: int) -> None:
        self._asking = Asking(about, number, total)

    # 화면에 보여 줄 모습

    def _getting_now(self, model: OwnModel | None) -> Getting | None:
        if model is None:
            return None
        if self._getting is not None:
            return self._getting
        if self._trouble or not own.is_wanted(model):
            return None
        # 받기로 했고 곧 시작한다.
        total = own.total_bytes(model)
        return Getting(total - own.bytes_left(model), total)

    def _state(
        self, ai: AiChoice | None, asking: Asking | None, getting: Getting | None
    ) -> AiState:
        if ai is None:
            return "off"
        if getting is not None:
            return "getting"
        if asking is not None:
            return "asking"
        return "stopped" if self._trouble else "ready"

    def view(self) -> dict[str, Any]:
        """고른 AI와, 지금 무엇을 묻고 있는지."""
        settings, asking = read_settings(), self._asking
        in_use = own_model_in_use(settings.ai)
        getting = self._getting_now(in_use)
        state = self._state(settings.ai, asking, getting)
        return {
            "state": state,
            "model": settings.ai.model if settings.ai else "",
            # 쓸지 정한 적이 없을 때만 화면이 권한다.
            "decided": settings.ai_decided,
            "asking": asdict(asking) if asking and state == "asking" else None,
            "getting": asdict(getting) if getting else None,
            # 내려받아 두고 쓰지 않는 파일의 크기. 지울 수 있게 알린다.
            "spare_bytes": own.spare_bytes(in_use),
            "notice": self._trouble if state == "stopped" else "",
        }


__all__ = ["Asking", "BackgroundLabeler", "Getting"]
