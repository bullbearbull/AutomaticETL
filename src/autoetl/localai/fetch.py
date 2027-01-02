"""큰 파일 하나를 내려받는다. 끊기면 이어서 받고, 해시가 맞을 때만 제자리에 둔다."""

from __future__ import annotations

import hashlib
import shutil
import ssl
import sys
import urllib.error
import urllib.request
from collections.abc import Callable
from http.client import HTTPException
from pathlib import Path
from typing import BinaryIO

from autoetl.localai.catalog import Download
from autoetl.localai.servers import LocalAiError

_CHUNK_BYTES = 1024 * 1024
_TIMEOUT_SECONDS = 60
# 다 받은 뒤에도 디스크에 이만큼은 남긴다.
SPARE_BYTES = 2 * 1024**3
_MAC_CERTIFICATES = Path("/etc/ssl/cert.pem")

_CUT = "내려받다가 연결이 끊겼습니다. 받은 데까지는 남아 있어 이어서 받습니다."
_REFUSED = "내려받을 곳에서 파일을 주지 않았습니다(HTTP {})."
_UNTRUSTED = "내려받을 곳의 인증서를 확인하지 못해 받지 않았습니다."
_WRONG = "받은 파일이 올려 둔 것과 달라 지웠습니다. 다시 하면 처음부터 받습니다."
_NO_ROOM = "디스크에 빈자리가 모자랍니다. {:.1f}GB를 비운 뒤 다시 해 주세요."


def part_of(target: Path) -> Path:
    """받는 동안 쓰는 파일."""
    return target.with_name(f"{target.name}.part")


def fetched_bytes(target: Path) -> int:
    """지금까지 받은 크기."""
    for path in (target, part_of(target)):
        try:
            return path.stat().st_size
        except OSError:
            continue
    return 0


def _certificates() -> ssl.SSLContext:
    trusted = ssl.create_default_context()
    # 맥에 따로 설치한 파이썬은 인증서를 찾지 못할 때가 있다. 맥에 든 것을 함께 쓴다.
    if sys.platform == "darwin" and _MAC_CERTIFICATES.is_file():
        trusted.load_verify_locations(_MAC_CERTIFICATES)
    return trusted


def _check_room(source: Download, target: Path, had: int) -> None:
    needed = source.size_bytes - had + SPARE_BYTES - shutil.disk_usage(target.parent).free
    if needed > 0:
        raise LocalAiError(_NO_ROOM.format(needed / 1e9 + 0.1))


def _refused(error: Exception) -> str:
    if isinstance(error, urllib.error.HTTPError):
        return _REFUSED.format(error.code)
    reason = getattr(error, "reason", error)
    return _UNTRUSTED if isinstance(reason, ssl.SSLCertVerificationError) else _CUT


def _copy(answer: BinaryIO, file: BinaryIO, limit: int, telling: Callable[[int], bool]) -> None:
    """온 만큼 적는다. ``telling``이 거짓을 돌려주면 멈춘다."""
    while telling(file.tell()) and file.tell() <= limit:
        # 모이기를 기다리지 않고 온 만큼 받는다. 느린 곳에서도 바로 멈출 수 있다.
        chunk = answer.read1(_CHUNK_BYTES)  # type: ignore[attr-defined]
        if not chunk:
            return
        file.write(chunk)


def _fetch_on(source: Download, part: Path, had: int, telling: Callable[[int], bool]) -> str:
    """받은 데까지의 뒤를 잇고, 끊겼으면 그 까닭을 돌려준다."""
    request = urllib.request.Request(source.url, headers={"Range": f"bytes={had}-"})
    try:
        with (
            urllib.request.urlopen(
                request, timeout=_TIMEOUT_SECONDS, context=_certificates()
            ) as answer,
            part.open("r+b") as file,
        ):
            # 이어 주지 않는 곳이면 처음부터 온다.
            file.truncate(had if answer.status == 206 else 0)
            file.seek(0, 2)
            _copy(answer, file, source.size_bytes, telling)
    except (urllib.error.URLError, TimeoutError, ConnectionError, HTTPException) as exc:
        return _refused(exc)
    return _CUT


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        while chunk := file.read(_CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


def fetch(source: Download, target: Path, telling: Callable[[int], bool]) -> bool:
    """받아서 ``target``에 둔다. 이미 있으면 받지 않는다.

    받은 크기를 ``telling``에 알리고, 거짓을 돌려받으면 멈춘다. 다 받았는지를 돌려준다.
    """
    if target.exists():
        return True
    part = part_of(target)
    part.touch(mode=0o600)
    while (had := part.stat().st_size) < source.size_bytes:
        _check_room(source, target, had)
        if not telling(had):
            return False
        trouble = _fetch_on(source, part, had, telling)
        if part.stat().st_size == had and telling(had):
            # 조금이라도 더 받았으면 바로 이어 받고, 그대로면 나중에 다시 하게 한다.
            raise LocalAiError(trouble)
    if part.stat().st_size != source.size_bytes or _sha256(part) != source.sha256:
        # 이어 받아서는 고칠 수 없다.
        part.unlink()
        raise LocalAiError(_WRONG)
    part.replace(target)
    return True


__all__ = ["SPARE_BYTES", "fetch", "fetched_bytes", "part_of"]
