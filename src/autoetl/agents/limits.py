"""한 번에 넘기는 글의 양과 도구 하나가 쓰는 시간의 한도."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from typing import Any, TypeVar

from autoetl.agents.protocol import ToolError

#: 한 번에 넘기는 글의 양. 한글이면 약 7천 자다. 세 에이전트가 모두 자르지 않고 읽는 크기다.
PAGE_BYTES = 21_000
# 표의 한 칸에서 보여 줄 글자 수. 한 행이 한 번에 넘길 양을 넘으면 줄인다.
_CELL_CHARS = (1_000, 300, 100, 40, 10)
_TOO_WIDE = "열이 {}개라 한 행도 한 번에 넘길 수 없습니다. 필요한 열만 골라 SELECT에 적어 주세요."
# JSON으로 적을 때 가장 긴 글자(눈에 보이지 않는 제어 문자).
_MOST_BYTES_PER_CHAR = 6
SQL_SECONDS = 15.0

_STOP_EVERY_SECONDS = 0.1
# 줄이 바뀌는 자리에서 끊으려고 되돌아가 보는 글자 수.
_LOOK_BACK = 400

Item = TypeVar("Item")


def _bytes_of(text: str) -> int:
    return len(text.encode("utf-8", "replace"))


def size_of(value: Any) -> int:
    """JSON으로 적었을 때의 크기."""
    return _bytes_of(json.dumps(value, ensure_ascii=False))


def one_page(items: Iterable[Item], room: int = PAGE_BYTES) -> tuple[list[Item], bool]:
    """앞에서부터 한 번에 넘길 수 있는 만큼과, 남은 것이 있는지. 하나는 꼭 담는다."""
    page: list[Item] = []
    for item in items:
        room -= size_of(item) + 1
        if page and room < 0:
            return page, True
        page.append(item)
    return page, False


def piece_of(text: str, offset: int, room: int = PAGE_BYTES) -> tuple[str, int | None]:
    """``offset``번째 글자부터 한 번에 넘길 수 있는 만큼과, 이어 읽을 자리."""
    piece = text[offset : offset + room]
    while (over := size_of(piece) - room) > 0:
        piece = piece[: -max(1, over // _MOST_BYTES_PER_CHAR)]
    end = offset + len(piece)
    if end >= len(text):
        return piece, None
    broken = piece.rfind("\n", max(0, len(piece) - _LOOK_BACK))
    if broken > 0:
        piece = piece[: broken + 1]
    return piece, offset + len(piece)


def fitting_row(row: Sequence[Any], show: Callable[[Any, int], Any], room: int) -> list[Any]:
    """표의 한 행. 한 번에 넘길 수 있는 ``room``에 들도록 긴 칸을 줄인다."""
    for longest in _CELL_CHARS:
        cells = [show(value, longest) for value in row]
        if size_of(cells) < room:
            return cells
    raise ToolError(_TOO_WIDE.format(len(row)))


def short_text(text: str, longest: int) -> str:
    """너무 긴 글은 앞부분과 모두 몇 글자인지만 남긴다."""
    return text if len(text) <= longest else f"{text[:longest]}…(모두 {len(text):,}자)"


class TimeLimit:
    """부른 쪽이 그만두거나 시간이 다 되면 돌던 SQL을 멈춘다."""

    def __init__(self, cancelled: threading.Event, seconds: float = SQL_SECONDS) -> None:
        self._cancelled = cancelled
        self.seconds = seconds
        self.is_over = False

    @property
    def too_long(self) -> str:
        """시간이 다 되어 멈췄다고 알리는 말."""
        return (
            f"SQL이 {self.seconds:.0f}초 안에 끝나지 않아 멈췄습니다. "
            "조건을 더해 범위를 좁혀 주세요."
        )

    @contextmanager
    def stopping(self, interrupt: Callable[[], object]) -> Iterator[None]:
        """이 안에서 도는 일을 한도가 지나면 ``interrupt``로 멈춘다."""
        done = threading.Event()
        deadline = time.monotonic() + self.seconds

        def watch() -> None:
            while not done.wait(_STOP_EVERY_SECONDS):
                if self._cancelled.is_set() or time.monotonic() > deadline:
                    self.is_over = True
                    interrupt()

        watcher = threading.Thread(target=watch, name="autoetl-time-limit", daemon=True)
        watcher.start()
        try:
            yield
        finally:
            done.set()
            watcher.join()


__all__ = [
    "PAGE_BYTES",
    "SQL_SECONDS",
    "TimeLimit",
    "fitting_row",
    "one_page",
    "piece_of",
    "short_text",
    "size_of",
]
