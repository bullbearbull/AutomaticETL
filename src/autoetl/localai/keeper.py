"""프로그램 하나를 돌리다가, 시킨 쪽이 꺼지면 함께 끈다.

시킨 쪽은 이 파일의 표준 입력을 열어 둔 채로 있다. 갑자기 꺼져도 운영체제가 그것을 닫으므로,
모델이 메모리를 쥔 채 남지 않는다. 빨리 켜지게 이 파일만 따로 실행한다.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading

# 윈도우에서 필요한 DLL이 없어 켜지지 않았다. 이 값 그대로는 종료 코드로 넘길 수 없다.
_WINDOWS_NO_DLL = 0xC0000135
NO_DLL = 78


def _stop_with_owner(child: subprocess.Popen[bytes]) -> None:
    # 이 스레드가 읽는 채로 끝날 수 있어 `sys.stdin`의 잠금을 쥐지 않고 바로 읽는다.
    while os.read(0, 1024):
        pass
    # 저장할 것이 없어 바로 끝내도 된다.
    child.kill()


def main(command: list[str]) -> int:
    """``command``를 돌리고, 끝나면 그 종료 코드를 돌려준다."""
    child = subprocess.Popen(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    threading.Thread(target=_stop_with_owner, args=(child,), daemon=True).start()
    code = child.wait()
    return NO_DLL if code == _WINDOWS_NO_DLL else code


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
