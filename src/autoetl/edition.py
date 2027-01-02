"""설치한 방법에 맞는 안내 글.

npm판은 파이썬까지 한 묶음이라 사용자가 파이썬 패키지를 더할 수 없다. 그래서 같은 상황에서도
"pip install …" 대신 PyPI판을 안내한다. npm판의 실행 파일(`npm/automatics/bin/run.js`)이
환경변수로 알려 준다.
"""

from __future__ import annotations

import os

EDITION_ENV = "AUTOETL_EDITION"


def is_npm_edition() -> bool:
    """npm으로 설치한 묶음에서 도는지."""
    return os.environ.get(EDITION_ENV) == "npm"


def own_command() -> str:
    """안내 글에 적을, 이 프로그램을 켜는 명령."""
    return "npx automatics" if is_npm_edition() else "autoetl"


def optional_package_hint(packages: str) -> str:
    """선택 의존성 `packages`(pip에 적는 그대로)를 쓰는 방법 한 줄."""
    if is_npm_edition():
        return (
            "npm판에서는 쓸 수 없음. PyPI판(`pip install automaticetl`)을 설치하고 "
            f"`pip install {packages}`를 더하면 됨"
        )
    return f"선택 설치: pip install {packages}"
