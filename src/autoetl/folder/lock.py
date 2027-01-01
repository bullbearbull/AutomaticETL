"""한 자료 폴더의 DB와 색인에 쓰는 프로그램을 하나로 묶는 잠금.

프로그램이 갑자기 꺼져도 운영체제가 잠금을 풀어 주므로 남은 파일을 지울 필요가 없다.
"""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

_RETRY_SECONDS = 0.1


def _try_lock(fd: int) -> bool:
    try:
        if sys.platform == "win32":
            import msvcrt

            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


@contextmanager
def writer_lock(path: Path, *, wait_seconds: float = 0.0) -> Iterator[bool]:
    """잠금을 얻었는지 돌려준다. 다른 쪽이 쥐고 있으면 `wait_seconds`까지만 기다린다."""
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        deadline = time.monotonic() + wait_seconds
        locked = _try_lock(fd)
        while not locked and time.monotonic() < deadline:
            time.sleep(_RETRY_SECONDS)
            locked = _try_lock(fd)
        yield locked
    finally:
        # 파일을 닫으면 잠금도 풀린다.
        os.close(fd)


__all__ = ["writer_lock"]
