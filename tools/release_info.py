"""릴리스할 버전, 태그 이름, 릴리스 글을 저장소의 파일에서 읽는다.

    python tools/release_info.py
    python tools/release_info.py --notes

`.github/workflows/release.yml`이 쓴다. 버전은 `src/autoetl/__init__.py`에서, 릴리스 글은
CHANGELOG.md에서 그 버전의 절을 읽어, 버전을 적는 곳이 둘로 나뉘지 않게 한다. 표준
라이브러리만 쓴다.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[1]
VERSION_FILE = ROOT / "src" / "autoetl" / "__init__.py"
CHANGELOG = ROOT / "CHANGELOG.md"

_VERSION_LINE = re.compile(r'^__version__ = "([^"]+)"$', re.MULTILINE)
_VERSION = re.compile(r"(\d+\.\d+\.\d+)(?:(a|b|rc)(\d+))?")
_PRE_RELEASE_NAMES = {"a": "alpha", "b": "beta", "rc": "rc"}


class ReleaseInfoError(Exception):
    """버전이나 변경 이력이 릴리스할 모양이 아니다."""


class ReleaseInfo(NamedTuple):
    version: str
    """파이썬 패키지의 버전. 예: `0.3.0b2`"""
    tag: str
    """같은 버전의 태그 이름. 예: `v0.3.0-beta.2`"""
    prerelease: bool


def release_info(source: str) -> ReleaseInfo:
    """`__init__.py`의 내용에서 버전을 읽고 태그 이름을 짓는다."""
    line = _VERSION_LINE.search(source)
    if line is None:
        raise ReleaseInfoError("__version__ 줄을 찾지 못했다")
    version = _VERSION.fullmatch(line[1])
    if version is None:
        raise ReleaseInfoError(f"릴리스할 수 있는 버전이 아니다: {line[1]!r}")
    base, kind, number = version.groups()
    if kind is None:
        return ReleaseInfo(line[1], f"v{base}", False)
    return ReleaseInfo(line[1], f"v{base}-{_PRE_RELEASE_NAMES[kind]}.{number}", True)


def release_notes(changelog: str, tag: str) -> str:
    """CHANGELOG에서 `tag` 버전의 절을 제목 줄 없이 돌려준다. 없거나 비었으면 오류다."""
    heading = f"## [{tag.removeprefix('v')}]"
    lines = changelog.splitlines()
    starts = [n for n, line in enumerate(lines) if line.startswith(heading)]
    if len(starts) != 1:
        raise ReleaseInfoError(f"CHANGELOG.md에 {heading!r} 절이 하나여야 하는데 {len(starts)}개다")
    body = lines[starts[0] + 1 :]
    end = next((n for n, line in enumerate(body) if line.startswith("## ")), len(body))
    notes = "\n".join(body[:end]).strip()
    if not notes:
        raise ReleaseInfoError(f"CHANGELOG.md의 {heading!r} 절이 비어 있다")
    return notes + "\n"


def main(
    argv: Sequence[str] | None = None,
    *,
    version_file: Path = VERSION_FILE,
    changelog: Path = CHANGELOG,
) -> int:
    """`이름=값` 줄을, `--notes`를 주면 릴리스 글을 출력한다. 0이 성공이다."""
    parser = argparse.ArgumentParser(description="릴리스할 버전과 태그 이름을 출력한다.")
    parser.add_argument("--notes", action="store_true", help="버전 대신 릴리스 글을 출력")
    args = parser.parse_args(argv)
    try:
        info = release_info(version_file.read_text(encoding="utf-8"))
        # 버전만 물어도 읽는다. 변경 이력에 절이 없는 버전은 올리기 전에 멈춰야 한다.
        notes = release_notes(changelog.read_text(encoding="utf-8"), info.tag)
    except (OSError, ReleaseInfoError) as exc:
        print(f"릴리스 정보를 읽지 못했다: {exc}", file=sys.stderr)
        return 1
    if args.notes:
        print(notes, end="")
        return 0
    print(f"version={info.version}")
    print(f"tag={info.tag}")
    print(f"prerelease={str(info.prerelease).lower()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
