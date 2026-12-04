"""브라우저 안 체험판(frontend/demo.html)이 설치할 파이썬 휠을 모은다.

표준 라이브러리와 `uv`만 쓴다.

    uv run --frozen python tools/build_demo_wheels.py

- `autoetl`: 이 체크아웃에서 `uv build --wheel`로 만든다.
- `pypdf`·`sqlglot`: Pyodide가 갖고 있지 않은 순수 파이썬 의존성이다. `uv.lock`에 고정한 판의
  `py3-none-any` 휠을 내려받고, 잠금 파일의 sha256과 같은지 확인한다.
- `duckdb`·`pydantic`·`pyyaml`·`charset-normalizer`는 Pyodide 배포본에 들어 있어 여기서 모으지
  않는다(체험판 작업자가 Pyodide에서 바로 불러온다). `rhwp-python`은 브라우저용 휠이 없어
  체험판은 HWP·HWPX를 읽지 못한다.

출력 폴더는 `frontend/demo-public/py`로 정해져 있다(먼저 비우므로 명령줄로 바꾸지 않는다).
이 폴더에는 휠과 `manifest.json`(`{"wheels": [파일 이름, ...]}`)만 남긴다.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, NamedTuple

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_LOCKFILE = ROOT / "uv.lock"
DEFAULT_OUT_DIR = ROOT / "frontend" / "demo-public" / "py"

# Pyodide 배포본에 없어 PyPI 휠을 함께 올리는 런타임 의존성.
EXTRA_PACKAGES = ("pypdf", "sqlglot")
MANIFEST_NAME = "manifest.json"
_DOWNLOAD_TIMEOUT_SECONDS = 60

Opener = Callable[[str], bytes]
Runner = Callable[[Sequence[str]], None]


class LockedWheel(NamedTuple):
    """`uv.lock`에 적힌 휠 하나."""

    name: str
    version: str
    url: str
    sha256: str

    @property
    def filename(self) -> str:
        return self.url.rsplit("/", 1)[-1]


class DemoWheelError(RuntimeError):
    """휠을 찾거나 확인하지 못했다."""


def load_lock(text: str) -> dict[str, Any]:
    """`uv.lock`(TOML)을 읽는다. 3.10에는 `tomllib`이 없어 개발 의존성 `tomli`를 쓴다."""
    module = importlib.import_module("tomllib" if sys.version_info >= (3, 11) else "tomli")
    lock: dict[str, Any] = module.loads(text)
    return lock


def locked_wheel(lock: dict[str, Any], name: str) -> LockedWheel:
    """잠금 파일에서 `name` 패키지의 순수 파이썬 휠(`py3-none-any`)을 찾는다."""
    for package in lock.get("package", []):
        if package.get("name") != name:
            continue
        for wheel in package.get("wheels", []):
            url = str(wheel.get("url", ""))
            digest = str(wheel.get("hash", ""))
            if url.endswith("-py3-none-any.whl") and digest.startswith("sha256:"):
                return LockedWheel(
                    name=name,
                    version=str(package.get("version", "")),
                    url=url,
                    sha256=digest.removeprefix("sha256:"),
                )
        raise DemoWheelError(f"{name}: uv.lock에 py3-none-any 휠이 없다")
    raise DemoWheelError(f"{name}: uv.lock에 없는 패키지다")


def _download(url: str) -> bytes:
    if not url.startswith("https://"):
        raise DemoWheelError(f"https 주소만 내려받는다: {url}")
    with urllib.request.urlopen(url, timeout=_DOWNLOAD_TIMEOUT_SECONDS) as response:
        data: bytes = response.read()
    return data


def fetch_verified(wheel: LockedWheel, out_dir: Path, opener: Opener = _download) -> Path:
    """휠을 내려받아 sha256을 확인한 뒤 `out_dir`에 쓴다. 다르면 쓰지 않고 멈춘다."""
    data = opener(wheel.url)
    actual = hashlib.sha256(data).hexdigest()
    if actual != wheel.sha256:
        raise DemoWheelError(
            f"{wheel.filename}: sha256이 uv.lock과 다르다 (받은 값 {actual}, 기대 {wheel.sha256})"
        )
    target = out_dir / wheel.filename
    target.write_bytes(data)
    return target


def _run(command: Sequence[str]) -> None:
    subprocess.run(list(command), check=True, cwd=ROOT)


def build_autoetl_wheel(out_dir: Path, runner: Runner = _run) -> Path:
    """`uv build --wheel`로 autoetl 휠을 만들어 `out_dir`로 옮긴다."""
    with tempfile.TemporaryDirectory(prefix="autoetl_demo_build_") as tmp:
        runner(["uv", "build", "--wheel", "--out-dir", tmp])
        built = sorted(Path(tmp).glob("autoetl-*-py3-none-any.whl"))
        if len(built) != 1:
            raise DemoWheelError(f"autoetl 휠을 하나만 기대했지만 {len(built)}개가 생겼다")
        target = out_dir / built[0].name
        shutil.move(str(built[0]), target)
    return target


def collect(
    out_dir: Path,
    lock: dict[str, Any],
    *,
    opener: Opener = _download,
    runner: Runner = _run,
) -> list[str]:
    """출력 폴더를 비우고 휠과 `manifest.json`을 쓴다. 휠 파일 이름 목록을 돌려준다."""
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    names = [build_autoetl_wheel(out_dir, runner).name]
    names += [fetch_verified(locked_wheel(lock, n), out_dir, opener).name for n in EXTRA_PACKAGES]
    manifest = {"wheels": names}
    (out_dir / MANIFEST_NAME).write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return names


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "체험판이 설치할 파이썬 휠을 모은다. "
            f"출력 폴더({DEFAULT_OUT_DIR.relative_to(ROOT).as_posix()})를 먼저 비운다."
        )
    )
    return parser.parse_args(argv)


def main(
    argv: Sequence[str] | None = None,
    *,
    out_dir: Path = DEFAULT_OUT_DIR,
    lockfile: Path = DEFAULT_LOCKFILE,
    opener: Opener = _download,
    runner: Runner = _run,
) -> int:
    """휠을 모으고 결과를 출력한다. 0이 성공이다.

    명령줄은 인자를 받지 않는다(`--help`만). `out_dir`·`lockfile`은 테스트용이다.
    """
    _parse_args(argv)
    try:
        lock = load_lock(lockfile.read_text(encoding="utf-8"))
        names = collect(out_dir, lock, opener=opener, runner=runner)
    except (OSError, ValueError, DemoWheelError, subprocess.CalledProcessError) as exc:
        print(f"체험판 휠을 모으지 못했다: {exc}", file=sys.stderr)
        return 1
    for name in names:
        print(f"  {name}")
    print(f"{out_dir}에 휠 {len(names)}개와 {MANIFEST_NAME}을 썼다.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
