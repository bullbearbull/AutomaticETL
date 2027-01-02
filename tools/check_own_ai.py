"""내려받는 AI가 이 컴퓨터에서 정말 도는지 본다.

가장 작은 모델과 실행 파일을 올려 둔 곳에서 받아 켜고, 물음 하나에 답하는지 확인한다.
`src/autoetl/localai/catalog.py`의 판을 바꾸면 세 운영체제에서 이것을 돌린다.

    uv run python tools/check_own_ai.py
"""

from __future__ import annotations

import io
import os
import sys
import tempfile
import time
from pathlib import Path

from autoetl.localai import own
from autoetl.localai.catalog import OWN_MODELS

_CHOICES = ["계약서", "회의록"]
_SHAPE = {
    "type": "object",
    "properties": {"answer": {"enum": _CHOICES}},
    "required": ["answer"],
    "additionalProperties": False,
}


def main() -> int:
    """받고, 켜고, 묻는다. 답이 나오면 0을 돌려준다."""
    if isinstance(sys.stdout, io.TextIOWrapper):
        # 윈도우의 화면이 한글을 모르면 글자 대신 번호로 적는다.
        sys.stdout.reconfigure(errors="backslashreplace")
    model = min(OWN_MODELS, key=lambda one: one.download.size_bytes)
    # 사용자가 받아 둔 것은 쓰지도 지우지도 않는다.
    with tempfile.TemporaryDirectory() as folder:
        # 사용자 이름이 한글이거나 빈칸이 있는 컴퓨터에서도 켜져야 한다.
        os.environ["AUTOETL_AI_DIR"] = str(Path(folder) / "가나 다" / "ai")
        started = time.monotonic()
        own.want(model)
        own.get(model, lambda _done, _total: True)
        print(f"{model.title}: {own.spare_bytes() / 1e9:.1f}GB, {time.monotonic() - started:.0f}초")
        started = time.monotonic()
        with own.running(model) as server:
            print(f"켜는 데 {time.monotonic() - started:.0f}초")
            said = server.ask(
                model.title,
                system="문서의 종류를 고릅니다.",
                question="참석자와 안건, 결정한 일을 적은 문서는 무엇인가요?",
                shape=_SHAPE,
            )
        print(f"답: {said}")
    return 0 if said.get("answer") in _CHOICES else 1


if __name__ == "__main__":
    sys.exit(main())
