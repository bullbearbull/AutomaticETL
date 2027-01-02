"""이 컴퓨터에 켜져 있는 AI 서버(Ollama, llama-server)를 찾아 묻는다.

- 루프백 주소(`127.0.0.1`, `[::1]`)의 서버에만 묻고, 다른 주소로 넘기는 답은 따르지 않는다.
- Ollama의 클라우드 모델은 쓰지 않는다. 물을 때마다 다시 확인한다.
- 답은 언제나 정해 준 JSON 모양으로만 받는다. 모델에게는 파일을 고치거나 보내는 도구가 없다.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from autoetl.core.errors import InputError
from autoetl.localai.cloud import has_cloud_name, runs_elsewhere
from autoetl.security.levels import TrustZone, trust_zone

OLLAMA_URL = "http://127.0.0.1:11434"
# llama-server는 판에 따라 기본 포트가 다르다.
LLAMA_SERVER_URLS = ("http://127.0.0.1:8080", "http://127.0.0.1:9931")

# `own`은 이 프로그램이 내려받아 직접 켠 llama-server다.
ServerKind = Literal["ollama", "llama-server", "own"]

_LOOK_SECONDS = 2.0
_ASK_SECONDS = 300.0
_MOST_BYTES = 4 * 1024 * 1024
_CONTEXT_TOKENS = 4096
_MOST_TOKENS = 700
_SERVER_NAMES: Mapping[ServerKind, str] = {
    "ollama": "Ollama",
    "llama-server": "llama-server",
    "own": "내려받은 AI",
}


class LocalAiError(InputError):
    """이 컴퓨터의 AI에게 물을 수 없다."""


class CloudModelError(LocalAiError):
    """고른 모델이 이 컴퓨터가 아니라 인터넷의 서버에서 돈다."""

    def __init__(self, model: str) -> None:
        super().__init__(
            f"`{model}`은 인터넷의 서버에서 도는 모델이라 쓰지 않습니다. "
            "이 컴퓨터에 내려받은 모델을 골라 주세요."
        )


class _StayHere(urllib.request.HTTPRedirectHandler):
    """다른 주소로 넘기는 답을 따르지 않는다."""

    def redirect_request(self, *_args: Any, **_kwargs: Any) -> None:
        return None


# 루프백 서버에는 시스템의 프록시를 거치지 않고 바로 잇는다.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _StayHere)


def _call(
    url: str, payload: object = None, *, timeout: float = _LOOK_SECONDS, key: str = ""
) -> Any:
    data = None if payload is None else json.dumps(payload).encode()
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    request = urllib.request.Request(url, data=data, headers=headers)
    with _OPENER.open(request, timeout=timeout) as answer:
        raw = answer.read(_MOST_BYTES + 1)
    if len(raw) > _MOST_BYTES:
        raise ValueError("too_long")
    return json.loads(raw)


def _looked_up(url: str, payload: object = None, *, key: str = "") -> dict[str, Any]:
    """서버의 정보. 없거나 알아볼 수 없으면 비어 있다."""
    try:
        found = _call(url, payload, key=key)
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def check_address(url: str) -> str:
    """이 컴퓨터의 주소인지 보고, 끝의 `/`와 `/v1`을 뗀 주소를 돌려준다."""
    text = url.strip().rstrip("/").removesuffix("/v1")
    parsed = urllib.parse.urlsplit(text)
    if parsed.scheme != "http" or not parsed.hostname:
        raise LocalAiError("AI 서버의 주소는 http://127.0.0.1:11434 처럼 적어 주세요.")
    if trust_zone(parsed.hostname) is not TrustZone.LOOPBACK:
        raise LocalAiError(
            "이 컴퓨터에 켜진 AI만 쓸 수 있습니다. 주소를 127.0.0.1이나 [::1]로 적어 주세요."
        )
    return text


@dataclass(frozen=True)
class Model:
    """서버에 있는 모델 하나. ``family``는 모델의 계열(`gemma4`)이다."""

    name: str
    family: str = ""
    size_bytes: int = 0
    is_cloud: bool = False
    # 물음에 답하는 모델인가. 서버의 목록에 적혀 있지 않으면 None이다.
    can_answer: bool | None = None


@dataclass(frozen=True)
class Server:
    """켜져 있는 AI 서버 하나. ``key``는 직접 켠 서버가 우리에게만 답하게 하는 열쇠다."""

    kind: ServerKind
    url: str
    key: str = field(default="", repr=False)

    @property
    def title(self) -> str:
        """사람에게 보일 이름."""
        return _SERVER_NAMES[self.kind]

    def is_ready(self) -> bool:
        """llama-server가 모델을 다 읽고 물음을 받을 수 있는가."""
        return "build_info" in _looked_up(f"{self.url}/props", key=self.key)

    def models(self) -> list[Model]:
        """서버에 있는 모델. 클라우드 모델도 그렇다고 표시해 함께 알려 준다."""
        if self.kind == "ollama":
            return [_ollama_model(row) for row in _rows(f"{self.url}/api/tags", "models")]
        # 한 번에 모델 하나만 켜는 서버라, 켤 때 준 파일의 이름으로 계열을 짐작한다.
        file = str(_looked_up(f"{self.url}/props").get("model_path") or "")
        return [
            Model(name, family=_family_by_name(f"{name} {file}"), size_bytes=_size(row))
            for row in _rows(f"{self.url}/v1/models", "data")
            if (name := str(row.get("id") or ""))
        ]

    def can_answer(self, model: Model) -> bool:
        """물음에 답하는 모델인가. 글을 숫자로 바꾸기만 하는 모델이면 거짓이다."""
        can = model.can_answer
        if can is None and self.kind == "ollama":
            # 오래된 Ollama는 목록에는 적지 않고, 모델마다 물어야 알려 준다.
            can = _can_answer(_looked_up(f"{self.url}/api/show", {"model": model.name}))
        return can is not False

    def check_model(self, model: str) -> None:
        """이 컴퓨터에서 도는 모델인지 본다. 확인하지 못하면 쓰지 않는다."""
        if has_cloud_name(model):
            raise CloudModelError(model)
        if self.kind != "ollama":
            return
        described = self._ask(f"{self.url}/api/show", {"model": model}, _LOOK_SECONDS * 5)
        if runs_elsewhere(model, described):
            raise CloudModelError(model)
        if _can_answer(described) is False:
            raise LocalAiError(
                f"`{model}`은 물음에 답하는 모델이 아닙니다. 다른 모델을 골라 주세요."
            )

    def ask(
        self, model: str, *, system: str, question: str, shape: Mapping[str, Any]
    ) -> dict[str, Any]:
        """물음 하나의 답을 JSON 스키마 ``shape`` 모양으로 받는다."""
        self.check_model(model)
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": question},
        ]
        if self.kind == "ollama":
            answer = self._ask(
                f"{self.url}/api/chat",
                {
                    "model": model,
                    "messages": messages,
                    "stream": False,
                    "think": False,
                    "format": shape,
                    "options": {
                        "temperature": 0,
                        "num_ctx": _CONTEXT_TOKENS,
                        "num_predict": _MOST_TOKENS,
                    },
                },
                _ASK_SECONDS,
            )
            said = answer.get("message")
        else:
            answer = self._ask(
                f"{self.url}/v1/chat/completions",
                {
                    "model": model,
                    "messages": messages,
                    "temperature": 0,
                    "max_tokens": _MOST_TOKENS,
                    "chat_template_kwargs": {"enable_thinking": False},
                    "response_format": {
                        "type": "json_schema",
                        "json_schema": {"name": "answer", "schema": shape, "strict": True},
                    },
                },
                _ASK_SECONDS,
            )
            choices = answer.get("choices")
            first = choices[0] if isinstance(choices, list) and choices else None
            said = first.get("message") if isinstance(first, dict) else None
        return _read_answer(said)

    def _ask(self, url: str, payload: object, timeout: float) -> dict[str, Any]:
        try:
            answer = _call(url, payload, timeout=timeout, key=self.key)
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise LocalAiError(
                    f"{self.title}에 고른 모델이 없습니다. 모델을 내려받거나 다시 골라 주세요."
                ) from exc
            raise LocalAiError(f"{self.title}가 답하지 못했습니다(HTTP {exc.code}).") from exc
        except TimeoutError as exc:
            raise LocalAiError(f"{self.title}의 답이 너무 오래 걸려 멈췄습니다.") from exc
        except (OSError, ValueError) as exc:
            if self.kind == "own":
                raise LocalAiError(f"{self.title}가 답하다가 꺼졌습니다.") from exc
            raise LocalAiError(
                f"{self.title}에 연결할 수 없습니다. 켜져 있는지 확인해 주세요."
            ) from exc
        return answer if isinstance(answer, dict) else {}


def _rows(url: str, key: str) -> list[dict[str, Any]]:
    rows = _looked_up(url).get(key)
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def _size(row: Mapping[str, Any]) -> int:
    meta = row.get("meta")
    size = meta.get("size") if isinstance(meta, dict) else row.get("size")
    return size if isinstance(size, int) else 0


def _can_answer(described: Mapping[str, Any]) -> bool | None:
    """Ollama가 알려 준 모델 정보로 물음에 답하는 모델인지 본다. 적혀 있지 않으면 None이다."""
    can = described.get("capabilities")
    return "completion" in can if isinstance(can, list) and can else None


def _ollama_model(row: Mapping[str, Any]) -> Model:
    name = str(row.get("name") or row.get("model") or "")
    details = row.get("details")
    family = details.get("family") if isinstance(details, dict) else ""
    return Model(
        name,
        family=str(family or ""),
        size_bytes=_size(row),
        is_cloud=runs_elsewhere(name, row),
        can_answer=_can_answer(row),
    )


def _family_by_name(text: str) -> str:
    plain = text.casefold().replace("-", "").replace("_", "").replace(" ", "")
    return "gemma4" if "gemma4" in plain else ""


def _read_answer(said: object) -> dict[str, Any]:
    content = said.get("content") if isinstance(said, dict) else None
    try:
        answer = json.loads(content) if isinstance(content, str) else None
    except ValueError:
        answer = None
    return answer if isinstance(answer, dict) else {}


def connect(url: str) -> Server:
    """주소에 켜져 있는 서버가 무엇인지 알아본다. 모르는 서버는 쓰지 않는다.

    다른 프로그램은 물음을 인터넷으로 넘기는지 확인할 길이 없다.
    """
    address = check_address(url)
    if "version" in _looked_up(f"{address}/api/version"):
        return Server("ollama", address)
    if "build_info" in _looked_up(f"{address}/props"):
        return Server("llama-server", address)
    raise LocalAiError(f"{address}에서 Ollama나 llama-server를 찾지 못했습니다.")


def running_servers(also: str = "") -> list[Server]:
    """늘 쓰는 주소와 ``also``에 켜져 있는 서버."""
    found: list[Server] = []
    for url in dict.fromkeys(filter(None, (also, OLLAMA_URL, *LLAMA_SERVER_URLS))):
        try:
            found.append(connect(url))
        except LocalAiError:
            continue
    return found


__all__ = [
    "LLAMA_SERVER_URLS",
    "OLLAMA_URL",
    "CloudModelError",
    "LocalAiError",
    "Model",
    "Server",
    "ServerKind",
    "check_address",
    "connect",
    "running_servers",
]
