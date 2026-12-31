"""선택적 LibreOffice 헤드리스 기반 구형 바이너리 오피스 변환 유틸리티.

핵심 의존성 추가 없이 시스템 PATH에 `soffice`/`libreoffice`가 설치되어 있을 때
구형 바이너리 포맷(`.doc` → `.docx`, `.ppt` → `.pptx`, `.hwp` → `.pdf`)을
임시 디렉터리로 변환해 고충실도 XML 어댑터로 승격(Tier-1)할 수 있게 지원한다.
LibreOffice가 없으면 각 어댑터의 무의존성 순수 Python MS-CFB 네이티브 파서(Tier-2)가 동작한다.
"""

from __future__ import annotations

import math
import subprocess
import tempfile
from pathlib import Path

from autoetl.parser.adapters import ParserInputError
from autoetl.parser.pptx.renderer import find_libreoffice_binary


def _file_mark(path: Path) -> tuple[int, int, int] | None:
    """파일이 바뀌었는지 볼 표시(inode, 수정 시각, 크기). 읽을 수 없으면 None."""
    try:
        info = path.lstat()
    except OSError:
        return None
    return info.st_ino, info.st_mtime_ns, info.st_size


def _accept_direct_output(
    expected: Path, before_mark: tuple[int, int, int] | None, fmt: str
) -> Path:
    """결과가 최종 위치에 직접 생겼다면 실행 전과 달라졌을 때만 받는다."""
    if not expected.is_file() or _file_mark(expected) == before_mark:
        raise ParserInputError(f"LibreOffice 변환 결과 .{fmt} 파일을 찾을 수 없다: {expected.name}")
    if expected.stat().st_size == 0:
        raise ParserInputError(f"LibreOffice 변환 결과 .{fmt} 파일이 비어 있다: {expected.name}")
    return expected


def convert_legacy_office_document(
    source_path: Path | str,
    target_format: str,
    out_dir: Path | str,
    *,
    binary: str | None = None,
    timeout_seconds: float = 60.0,
) -> Path:
    """구형 바이너리 문서를 LibreOffice 헤드리스 모드로 `docx`/`pptx`/`pdf`로 변환한다."""
    src = Path(source_path)
    if not src.is_file():
        raise ParserInputError(f"변환할 문서 파일이 존재하지 않는다: {src.name}")

    fmt = target_format.strip().lower().lstrip(".")
    if not fmt:
        raise ParserInputError("변환 대상 형식이 비어 있다.")
    if (
        isinstance(timeout_seconds, bool)
        or not isinstance(timeout_seconds, (int, float))
        or not math.isfinite(timeout_seconds)
        or timeout_seconds <= 0
    ):
        raise ParserInputError("변환 제한 시간이 올바르지 않다.")

    soffice = find_libreoffice_binary(binary)
    if soffice is None:
        raise ParserInputError(
            f"구형 문서({src.suffix}) 변환에 필요한 LibreOffice(`soffice`/`libreoffice`)가 "
            "PATH에 없다."
        )

    target_dir = Path(out_dir)
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ParserInputError(f"변환 결과 폴더를 만들 수 없다: {target_dir.name}") from exc
    expected = target_dir / f"{src.stem}.{fmt}"
    before_mark = _file_mark(expected)
    # 실행마다 따로 둔 폴더에서 변환해 동시 실행끼리 결과를 지우거나 섞지 않는다.
    # 성공한 뒤에만 최종 위치로 옮기므로 실패해도 기존 파일이 그대로 남는다.
    with (
        tempfile.TemporaryDirectory(prefix="autoetl_lo_profile_") as profile_dir,
        tempfile.TemporaryDirectory(prefix="autoetl_lo_staging_", dir=target_dir) as staging_dir,
    ):
        profile_uri = Path(profile_dir).resolve().as_uri()
        staged = Path(staging_dir) / expected.name
        cmd = [
            soffice,
            "--headless",
            "--nologo",
            "--nodefault",
            "--norestore",
            f"-env:UserInstallation={profile_uri}",
            "--convert-to",
            fmt,
            "--outdir",
            str(Path(staging_dir).resolve()),
            # 대시로 시작하는 상대 경로가 옵션으로 읽히지 않게 절대 경로로 넘긴다.
            # 결과 이름이 이 경로의 이름을 따르므로 심볼릭 링크는 풀지 않는다.
            str(src.absolute()),
        ]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                timeout=timeout_seconds,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ParserInputError(
                f"LibreOffice {src.suffix}→.{fmt} 변환이 실패했다: {src.name}"
            ) from exc

        if proc.returncode != 0:
            raise ParserInputError(
                f"LibreOffice {src.suffix}→.{fmt} 변환이 비정상 종료했다"
                f"(exit={proc.returncode}): {src.name}"
            )

        if not staged.is_file():
            return _accept_direct_output(expected, before_mark, fmt)
        if staged.stat().st_size == 0:
            raise ParserInputError(
                f"LibreOffice 변환 결과 .{fmt} 파일이 비어 있다: {expected.name}"
            )
        try:
            staged.replace(expected)
        except OSError as exc:
            raise ParserInputError(
                f"LibreOffice 변환 결과 .{fmt} 파일을 옮길 수 없다: {expected.name}"
            ) from exc
        return expected


__all__ = [
    "convert_legacy_office_document",
    "find_libreoffice_binary",
]
