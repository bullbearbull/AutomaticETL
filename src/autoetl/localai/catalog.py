"""내려받아 쓸 수 있는 모델과, 그것을 돌리는 프로그램.

주소에 판을 적고 크기와 해시를 함께 적어 둔다. 올린 곳에서 파일을 바꿔도 다른 것을 쓰지 않는다.
"""

from __future__ import annotations

import platform
import sys
from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class Download:
    """내려받을 파일 하나."""

    url: str
    size_bytes: int
    sha256: str

    @property
    def file(self) -> str:
        """저장할 이름."""
        return self.url.rpartition("/")[2]


@dataclass(frozen=True)
class OwnModel:
    """내려받아 쓰는 모델 하나. 모두 Apache 2.0이다."""

    # 명령에서 고를 때 쓰는 짧은 이름.
    key: str
    title: str
    family: str
    download: Download


def _gemma(kind: str, commit: str, size_bytes: int, sha256: str) -> OwnModel:
    # Google이 직접 줄여 올린 파일이다.
    place = f"https://huggingface.co/google/gemma-4-{kind}-it-qat-q4_0-gguf/resolve/{commit}"
    return OwnModel(
        kind.casefold(),
        f"Gemma 4 {kind}",
        "gemma4",
        Download(f"{place}/gemma-4-{kind}_q4_0-it.gguf", size_bytes, sha256),
    )


# 큰 것부터.
OWN_MODELS = (
    _gemma(
        "E4B",
        "4b4a2c1d584be7264f87aac328a1bc739ce81b6c",
        5_154_941_280,
        "676c35070db6dbe52f93e9c864ee0fba4eddea94b9c875d9cb10daff453fbaee",
    ),
    _gemma(
        "E2B",
        "675cff42a74c774d6cb76f76d8eacb49b48c9b93",
        3_349_516_256,
        "fa401b55b07ee70a54c6dae3903c783a6e65064312529ea57175cb5f8dec6634",
    ),
    OwnModel(
        "0.8b",
        "Qwen3.5 0.8B",
        "qwen35",
        Download(
            "https://huggingface.co/ggml-org/Qwen3.5-0.8B-GGUF/resolve/"
            "1c0b5292de5ccd62235595d1557c0d70d46c3d9d/Qwen3.5-0.8B-Q4_0.gguf",
            563_036_064,
            "57d1997790d1744fba5b40a7317df71ea5e2acee28c47e78f0cce39c0703f8cf",
        ),
    ),
)

# llama.cpp(MIT)가 올린 그대로의 `llama-server` 묶음. 바꿀 때는 세 운영체제에서 켜 본다.
_BUILD = "b13701"


def _llama(system: str, size_bytes: int, sha256: str) -> Download:
    place = f"https://github.com/ggml-org/llama.cpp/releases/download/{_BUILD}"
    return Download(f"{place}/llama-{_BUILD}-bin-{system}", size_bytes, sha256)


_PROGRAMS: Mapping[tuple[str, str], Download] = {
    ("darwin", "arm64"): _llama(
        "macos-arm64.tar.gz",
        17_924_460,
        "92f3eeef9795701a0fa4d145b75b9ba6f2b6fbfbb7ddf1e59f1c9df9904a1d6b",
    ),
    ("linux", "x86_64"): _llama(
        "ubuntu-x64.tar.gz",
        24_832_092,
        "f7d24325a81b07f5fcf4d60c25ec57322904082b19fd614bb567e5849acdb119",
    ),
    ("linux", "aarch64"): _llama(
        "ubuntu-arm64.tar.gz",
        20_267_839,
        "560d3669a918b68133975268893fe88ecfd887dcaa28a4dcee849ff51c6f3fc6",
    ),
    ("win32", "amd64"): _llama(
        "win-cpu-x64.zip",
        27_791_253,
        "33f34f524d28ca9363bafbb8b256bb7d533920033ead6bde8e6aaa9ec2ffe971",
    ),
    ("win32", "arm64"): _llama(
        "win-cpu-arm64.zip",
        15_611_222,
        "52098a010e026c04016c187b46cf038bf008c16d0507266afcaca0a85e98eef0",
    ),
}


def program() -> Download | None:
    """이 컴퓨터에서 도는 `llama-server` 묶음. 인텔 맥처럼 맞는 것이 없으면 ``None``이다."""
    return _PROGRAMS.get((sys.platform, platform.machine().casefold()))


def find_model(name: str) -> OwnModel | None:
    """짧은 이름이나 보이는 이름으로 모델을 찾는다."""
    wanted = name.strip().casefold()
    return next((one for one in OWN_MODELS if wanted in (one.key, one.title.casefold())), None)


__all__ = ["OWN_MODELS", "Download", "OwnModel", "find_model", "program"]
