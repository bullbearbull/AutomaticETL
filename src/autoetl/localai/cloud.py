"""이 컴퓨터의 주소로 부르지만 실제로는 다른 회사의 서버에서 도는 모델을 알아본다.

Ollama의 클라우드 모델은 `127.0.0.1`의 Ollama가 물음을 받아 인터넷으로 넘긴다. 주소만 보면
이 컴퓨터의 모델과 같으므로, 문서나 표를 보이기 전에 모델도 따로 확인해야 한다.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

_CLOUD_TAG = "cloud"


def has_cloud_name(model: str) -> bool:
    """이름의 꼬리표가 클라우드 모델인가(`이름:cloud`, `이름:120b-cloud`)."""
    _, colon, tag = model.strip().casefold().rpartition(":")
    return bool(colon) and (tag == _CLOUD_TAG or tag.endswith(f"-{_CLOUD_TAG}"))


def runs_elsewhere(model: str, described: Mapping[str, Any]) -> bool:
    """Ollama가 알려 준 모델 정보로 다른 서버에서 도는 모델인지 본다.

    클라우드 모델을 다른 이름으로 복사해도 정보에는 넘겨줄 서버(`remote_host`)가 남는다.
    """
    remote = described.get("remote_host") or described.get("remote_model")
    return bool(remote) or has_cloud_name(model)


__all__ = ["has_cloud_name", "runs_elsewhere"]
