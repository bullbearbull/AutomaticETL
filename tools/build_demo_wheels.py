"""브라우저 안 체험판(frontend/demo.html)의 엔진 파일(Pyodide와 파이썬 휠)을 모은다.

표준 라이브러리와 `uv`만 쓴다.

    uv run --frozen python tools/build_demo_wheels.py

- `autoetl`: 이 체크아웃에서 `uv build --wheel`로 만든다.
- `pypdf`·`sqlglot`: Pyodide가 갖고 있지 않은 순수 파이썬 의존성이다. `uv.lock`에 고정한 판의
  `py3-none-any` 휠을 내려받고, 잠금 파일의 sha256과 같은지 확인한다.
- Pyodide(`pyodide/` 폴더): 런타임 파일은 `PYODIDE_CORE_FILES`에 고정한 sha256과,
  Pyodide가 빌드해 둔 패키지(`PYODIDE_PACKAGES`와 그 의존성)는 Pyodide 잠금 파일
  (`pyodide-lock.json`)의 sha256과 같은지 확인한다. 체험판은 이 파일들을 자기 사이트에서
  읽으므로 방문자의 브라우저는 다른 곳에 접속하지 않는다.
- `rhwp-python`은 브라우저용 휠이 없어 체험판은 HWP·HWPX를 읽지 못한다.

출력 폴더는 `frontend/demo-public/py`로 정해져 있다(먼저 비우므로 명령줄로 바꾸지 않는다).
이 폴더에는 휠, `pyodide/`, `manifest.json`(`{"wheels": [휠 파일 이름, ...],
"packages": [Pyodide 패키지 이름, ...]}`)만 남긴다.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_LOCKFILE = ROOT / "uv.lock"
DEFAULT_OUT_DIR = ROOT / "frontend" / "demo-public" / "py"

# Pyodide 배포본에 없어 PyPI 휠을 함께 올리는 런타임 의존성.
EXTRA_PACKAGES = ("pypdf", "sqlglot")
MANIFEST_NAME = "manifest.json"
_DOWNLOAD_TIMEOUT_SECONDS = 60

# 체험판이 싣는 Pyodide 판. 이 판의 Python에서 이 체크아웃의 휠이 돌아야 한다.
PYODIDE_VERSION = "314.0.8"
PYODIDE_BASE_URL = f"https://cdn.jsdelivr.net/pyodide/v{PYODIDE_VERSION}/full/"
PYODIDE_DIR_NAME = "pyodide"
PYODIDE_LOCK_NAME = "pyodide-lock.json"
PYODIDE_NOTICE_NAME = "NOTICE.md"
# Pyodide 런타임 파일과 그 sha256. jsDelivr와 npm `pyodide@314.0.8` 묶음에서 같은 값임을 확인했다.
# 판을 올릴 때는 두 곳에서 다시 확인해 함께 바꾼다.
PYODIDE_CORE_FILES: Mapping[str, str] = {
    "pyodide.mjs": "1bb8cc14f9405aaa7cd4e00c12edd0a8539de9cc026618d6ee5a9663f367dc70",
    "pyodide.asm.mjs": "22514b8be6980e28a02c8b1d6387ce8dfe666fc4edf8d547cff5dce29ff4d972",
    "pyodide.asm.wasm": "e14d49ceca9b4a0e274ea918f3a898de2d3880b6e5573a6cfe1a2267ecc70329",
    "python_stdlib.zip": "2bd3394a145bfbbe5bbc9d9d6ab9136abbb986c6fef6c142b3a2962227aa5c28",
    PYODIDE_LOCK_NAME: "5dc2fc119108bc148c7457dc86e7675b5c87e1cafd420b9c34c1eaef7b36c010",
}
# 엔진이 쓰는 의존성 중 Pyodide가 빌드해 둔 패키지. 그 의존성은 잠금 파일에서 따라간다.
PYODIDE_PACKAGES = ("duckdb", "pydantic", "pyyaml", "charset-normalizer")
_PLAIN_FILE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.+-]*")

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
    """휠이나 Pyodide 파일을 찾거나 확인하지 못했다."""


class Collected(NamedTuple):
    """`collect`가 쓴 파일 이름들."""

    wheels: list[str]
    pyodide_files: list[str]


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


def _checked(name: str, data: bytes, expected: str, source: str) -> bytes:
    actual = hashlib.sha256(data).hexdigest()
    if actual != expected:
        raise DemoWheelError(
            f"{name}: sha256이 {source}과 다르다 (받은 값 {actual}, 기대 {expected})"
        )
    return data


def fetch_verified(wheel: LockedWheel, out_dir: Path, opener: Opener = _download) -> Path:
    """휠을 내려받아 sha256을 확인한 뒤 `out_dir`에 쓴다. 다르면 쓰지 않고 멈춘다."""
    data = _checked(wheel.filename, opener(wheel.url), wheel.sha256, "uv.lock")
    target = out_dir / wheel.filename
    target.write_bytes(data)
    return target


def _normalized(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def pyodide_closure(lock: Mapping[str, Any], names: Sequence[str]) -> list[dict[str, Any]]:
    """Pyodide 잠금 파일에서 `names`와 그 의존성 항목을 이름 순으로 돌려준다."""
    packages = {_normalized(key): entry for key, entry in lock.get("packages", {}).items()}
    found: dict[str, dict[str, Any]] = {}
    pending = [_normalized(name) for name in names]
    while pending:
        key = pending.pop()
        if key in found:
            continue
        entry = packages.get(key)
        if entry is None:
            raise DemoWheelError(f"{key}: {PYODIDE_LOCK_NAME}에 없는 패키지다")
        found[key] = entry
        pending.extend(_normalized(str(dep)) for dep in entry.get("depends", []))
    return [found[key] for key in sorted(found)]


def _pyodide_notice(lock: Mapping[str, Any], package_files: Sequence[str]) -> str:
    python = str(lock.get("info", {}).get("python", "3"))
    lines = [
        "# Third-party software in this folder",
        "",
        f"- Pyodide {PYODIDE_VERSION}, unmodified: Mozilla Public License 2.0.",
        "  Source: https://github.com/pyodide/pyodide",
        "  Files: " + ", ".join(f"`{name}`" for name in PYODIDE_CORE_FILES),
        f"- CPython {python} standard library, inside `python_stdlib.zip` and"
        " `pyodide.asm.wasm`: Python Software Foundation License.",
        "  https://docs.python.org/3/license.html",
        "- Packages built by Pyodide, unmodified. Each wheel carries its license in its"
        " `.dist-info` folder:",
        *(f"  - `{name}`" for name in package_files),
        "",
    ]
    return "\n".join(lines)


def fetch_pyodide(
    out_dir: Path,
    opener: Opener = _download,
    *,
    core: Mapping[str, str] = PYODIDE_CORE_FILES,
    packages: Sequence[str] = PYODIDE_PACKAGES,
) -> list[str]:
    """Pyodide 런타임과 `packages`(의존성 포함)를 확인해 새 폴더 `out_dir`에 쓴다.

    모두 내려받아 확인한 뒤에 쓰므로, 하나라도 다르면 아무것도 쓰지 않는다. 쓴 파일 이름을
    이름 순으로 돌려준다.
    """
    files = {
        name: _checked(name, opener(PYODIDE_BASE_URL + name), sha, "고정값")
        for name, sha in core.items()
    }
    lock = json.loads(files[PYODIDE_LOCK_NAME])
    package_files = []
    for entry in pyodide_closure(lock, packages):
        name = str(entry.get("file_name", ""))
        if not _PLAIN_FILE_NAME.fullmatch(name):
            raise DemoWheelError(f"{PYODIDE_LOCK_NAME}의 파일 이름이 맞지 않다: {name!r}")
        expected = str(entry.get("sha256", ""))
        files[name] = _checked(name, opener(PYODIDE_BASE_URL + name), expected, PYODIDE_LOCK_NAME)
        package_files.append(name)
    out_dir.mkdir()
    for name, data in files.items():
        (out_dir / name).write_bytes(data)
    notice = _pyodide_notice(lock, package_files)
    (out_dir / PYODIDE_NOTICE_NAME).write_text(notice, encoding="utf-8")
    return sorted([*files, PYODIDE_NOTICE_NAME])


def _run(command: Sequence[str]) -> None:
    subprocess.run(list(command), check=True, cwd=ROOT)


def build_autoetl_wheel(out_dir: Path, runner: Runner = _run) -> Path:
    """`uv build --wheel`로 automaticetl 휠을 만들어 `out_dir`로 옮긴다."""
    with tempfile.TemporaryDirectory(prefix="autoetl_demo_build_") as tmp:
        runner(["uv", "build", "--wheel", "--out-dir", tmp])
        built = sorted(Path(tmp).glob("automaticetl-*-py3-none-any.whl"))
        if len(built) != 1:
            raise DemoWheelError(f"automaticetl 휠을 하나만 기대했지만 {len(built)}개가 생겼다")
        target = out_dir / built[0].name
        shutil.move(str(built[0]), target)
    return target


def collect(
    out_dir: Path,
    lock: dict[str, Any],
    *,
    opener: Opener = _download,
    runner: Runner = _run,
    pyodide_core: Mapping[str, str] = PYODIDE_CORE_FILES,
) -> Collected:
    """출력 폴더를 비우고 휠, `pyodide/`, `manifest.json`을 쓴다. 쓴 파일 이름들을 돌려준다.

    `manifest.json`은 맨 마지막에 쓰므로, 도중에 멈추면 체험판 빌드가 바로 알아챈다.
    """
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    names = [build_autoetl_wheel(out_dir, runner).name]
    names += [fetch_verified(locked_wheel(lock, n), out_dir, opener).name for n in EXTRA_PACKAGES]
    pyodide_files = fetch_pyodide(out_dir / PYODIDE_DIR_NAME, opener, core=pyodide_core)
    manifest = {"wheels": names, "packages": list(PYODIDE_PACKAGES)}
    (out_dir / MANIFEST_NAME).write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return Collected(wheels=names, pyodide_files=pyodide_files)


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "체험판의 엔진 파일(Pyodide와 파이썬 휠)을 모은다. "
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
    pyodide_core: Mapping[str, str] = PYODIDE_CORE_FILES,
) -> int:
    """엔진 파일을 모으고 결과를 출력한다. 0이 성공이다.

    명령줄은 인자를 받지 않는다(`--help`만). 키워드 인자는 테스트용이다.
    """
    _parse_args(argv)
    try:
        lock = load_lock(lockfile.read_text(encoding="utf-8"))
        collected = collect(out_dir, lock, opener=opener, runner=runner, pyodide_core=pyodide_core)
    except (OSError, ValueError, DemoWheelError, subprocess.CalledProcessError) as exc:
        print(f"체험판 엔진 파일을 모으지 못했다: {exc}", file=sys.stderr)
        return 1
    for name in collected.wheels:
        print(f"  {name}")
    print(
        f"{out_dir}에 휠 {len(collected.wheels)}개, Pyodide {PYODIDE_VERSION} 파일 "
        f"{len(collected.pyodide_files)}개({PYODIDE_DIR_NAME}/), {MANIFEST_NAME}을 썼다."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
