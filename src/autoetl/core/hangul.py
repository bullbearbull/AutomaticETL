"""자음과 모음이 나뉘어 저장된 한글을 한 글자로 합친다.

맥의 파일 이름이나 거기서 옮긴 글은 `전화`가 `ㅈㅓㄴㅎㅘ`처럼 나뉘어 있을 때가 있다. 화면에서는
똑같이 보이지만 다른 글자라서, 제목으로 개인정보 열을 찾지 못하고 표 이름도 달라진다.
"""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path

_CHUNK_BYTES = 1024 * 1024
_SEPARATED_RE = re.compile("[가-힣]?[\u1100-\u11ff]+")
_SEPARATED_UTF8_RE = re.compile(rb"\xe1[\x84-\x87]")
"""`_SEPARATED_RE`가 찾는 자모(U+1100~U+11FF)를 UTF-8로 적을 때의 앞 두 바이트."""


def compose_hangul(text: str) -> str:
    """나뉜 한글만 합친다. 한자나 다른 글자는 바꾸지 않는다."""
    return _SEPARATED_RE.sub(lambda found: unicodedata.normalize("NFC", found[0]), text)


def holds_separated_hangul(path: Path) -> bool:
    """UTF-8 파일에 나뉜 한글이 있는가."""
    last = b""
    with open(path, "rb") as source:
        while chunk := source.read(_CHUNK_BYTES):
            if _SEPARATED_UTF8_RE.search(last + chunk):
                return True
            last = chunk[-1:]
    return False


__all__ = ["compose_hangul", "holds_separated_hangul"]
