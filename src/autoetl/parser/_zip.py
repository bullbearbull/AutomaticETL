"""ZIP 컨테이너 공용 가드: 열기·멤버 읽기 예외를 사용자 입력 오류로 변환한다.

`zipfile`은 손상된 중앙 디렉터리·지원하지 않는 버전·깨진 압축 스트림·암호화된 멤버를
서로 다른 예외로 알린다. 포맷별 패키지 리더가 같은 집합을 같은 방식으로 막도록
여기서 한 번만 정의한다.
"""

from __future__ import annotations

import lzma
import zipfile
import zlib
from collections.abc import Callable
from pathlib import Path

from autoetl.parser.adapters import ParserInputError

#: ZIP 아카이브를 여는 단계에서 손상·미지원으로 판정할 예외.
#: - `BadZipFile`: ZIP 구조 자체가 깨졌다.
#: - `NotImplementedError`: 중앙 디렉터리의 압축 해제 필요 버전이 지원 범위를 넘는다.
#: - `ValueError`: 손상된 헤더 값·잘못된 압축 방식 등.
#: - `EOFError`: 파일이 헤더/중앙 디렉터리 중간에서 끊겼다.
#: - `OSError`: 읽기 실패·명시적으로 지원하지 않는 압축 방식.
ZIP_OPEN_ERRORS = (
    zipfile.BadZipFile,
    NotImplementedError,
    OSError,
    ValueError,
    EOFError,
)

#: 멤버(내부 파트) 스트림을 읽는 단계에서 손상으로 판정할 예외.
#: - `BadZipFile`: CRC 불일치·잘린 스트림.
#: - `RuntimeError`: 암호화된 멤버.
#: - `zlib.error`: deflate 데이터가 깨졌다.
#: - `lzma.LZMAError`: LZMA 데이터·속성 헤더가 깨졌다.
#: - `OSError`/`ValueError`: 입출력·헤더 값 오류.
#: - `EOFError`: 스트림이 끝나기 전에 데이터가 끊겼다.
#: - `NotImplementedError`: 멤버 압축 방식이 지원되지 않는다.
ZIP_MEMBER_ERRORS = (
    zipfile.BadZipFile,
    RuntimeError,
    OSError,
    ValueError,
    zlib.error,
    lzma.LZMAError,
    EOFError,
    NotImplementedError,
)


def has_zip_sentinel(path: Path) -> bool:
    """파일 끝부분(마지막 64KiB + 22B)에 ZIP end-of-central-directory 시그니처가 있는지 본다.

    `zipfile.is_zipfile`은 중앙 디렉터리 전체를 실제로 파싱하므로 미지원 버전·손상 항목에서
    예외를 던진다. 아카이브를 열기 전 "ZIP처럼 보이는가"만 저렴하게 판별할 때 쓴다.
    """
    try:
        with path.open("rb") as fh:
            fh.seek(0, 2)
            size = fh.tell()
            fh.seek(max(0, size - 65557))
            return b"PK\x05\x06" in fh.read()
    except OSError:
        return False


def open_zip(
    path: Path,
    error_factory: Callable[[], ParserInputError],
    *,
    oserror_factory: Callable[[], ParserInputError] | None = None,
) -> zipfile.ZipFile:
    """ZIP 아카이브를 열고, 손상·미지원 예외를 `ParserInputError`로 변환한다.

    호출자는 포맷별 메시지(내용·파일명)를 그대로 유지하기 위해 예외를 함수로 넘긴다.
    `OSError`(읽기 실패 등)는 `oserror_factory`가 주어지면 그 메시지를 쓰고,
    없으면 `error_factory()`를 그대로 쓴다.
    """
    try:
        return zipfile.ZipFile(path, "r")
    except OSError as exc:
        raise (oserror_factory or error_factory)() from exc
    except ZIP_OPEN_ERRORS as exc:
        raise error_factory() from exc
