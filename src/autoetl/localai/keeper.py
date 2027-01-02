"""프로그램 하나를 돌리다가, 시킨 쪽이 꺼지면 함께 끈다.

돌릴 것은 명령줄이 아니라 표준 입력의 첫 줄로 받는다. 시킨 쪽만 적을 수 있는 자리다. 시킨 쪽은
그것을 열어 둔 채로 있다. 갑자기 꺼져도 운영체제가 닫으므로, 모델이 메모리를 쥔 채 남지 않는다.
빨리 켜지게 이 파일만 따로 실행한다.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading

# 윈도우에서 필요한 DLL이 없어 켜지지 않았다. 이 값 그대로는 종료 코드로 넘길 수 없다.
_WINDOWS_NO_DLL = 0xC0000135
NO_DLL = 78


def _stop_with_owner(child: subprocess.Popen[bytes]) -> None:
    # 더 오는 것은 없으므로 읽기가 끝나면 닫힌 것이다. 이 스레드가 읽는 채로 끝날 수 있어
    # `sys.stdin`의 잠금을 쥐지 않고 바로 읽는다.
    os.read(0, 1)
    # 저장할 것이 없어 바로 끝내도 된다.
    child.kill()


def order(command: list[str]) -> bytes:
    """표준 입력에 적어 줄 첫 줄."""
    return json.dumps(command).encode() + b"\n"


def main() -> int:
    """받은 것을 돌리고, 끝나면 그 종료 코드를 돌려준다."""
    child = subprocess.Popen(
        json.loads(sys.stdin.buffer.readline()),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    threading.Thread(target=_stop_with_owner, args=(child,), daemon=True).start()
    code = child.wait()
    return NO_DLL if code == _WINDOWS_NO_DLL else code


if __name__ == "__main__":
    raise SystemExit(main())
