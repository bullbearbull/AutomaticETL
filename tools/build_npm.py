"""npm에 올릴 묶음 여섯 개를 만든다. 리눅스 x64에서 돌린다.

    python tools/build_npm.py dist/automaticetl-0.3.0-py3-none-any.whl npm-dist

`automatics`(실행 파일)와 `@automatics/<운영체제>-<cpu>` 다섯 개를 `npm-dist`에 .tgz로 만든다.
운영체제별 묶음에는 python-build-standalone의 파이썬(`npm/platform/python-builds.json`에 고정),
`src/autoetl/extension/requirements.txt`의 라이브러리, 받은 wheel이 들어간다. 라이브러리는
미리 만들어진 wheel만 쓰므로 다른 운영체제의 묶음도 한 컴퓨터에서 만들 수 있다. 사용자의
컴퓨터에서는 아무것도 더 받지 않고, 설치 스크립트도 돌지 않는다.

`npm-dist/locked`에는 만든 파일의 해시를 적은 package-lock.json을 둔다. 올린 뒤 여기서
`npm ci`를 하면, npm이 내려 주는 것이 만들어 시험한 그 파일인지까지 확인된다.

표준 라이브러리만 쓰고, `uv`와 `npm` 명령이 있어야 한다.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from release_info import VERSION_FILE, release_info

ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = ROOT / "npm" / "automatics"
PLATFORM = ROOT / "npm" / "platform"
REQUIREMENTS = ROOT / "src" / "autoetl" / "extension" / "requirements.txt"
BUILD_TARGET = "linux-x64"

COMMON: dict[str, Any] = {
    "license": "Apache-2.0",
    "homepage": "https://github.com/bullbearbull/AutomaticETL#readme",
    "bugs": "https://github.com/bullbearbull/AutomaticETL/issues",
    "repository": {
        "type": "git",
        "url": "git+https://github.com/bullbearbull/AutomaticETL.git",
    },
    "publishConfig": {"access": "public"},
}

# 묶음에 남기는 것. 나머지(헤더, Tcl/Tk, 공유 라이브러리판 파이썬 등)는 쓰지 않는다.
KEEP_UNIX = ("bin/python{python}", "lib/python{python}/")
KEEP_WINDOWS = ("python.exe", "python3.dll", "python313.dll", "vcruntime140.dll")
KEEP_WINDOWS += ("vcruntime140_1.dll", "LICENSE.txt", "DLLs/", "Lib/")
# 남긴 것 가운데 쓰지 않는 것. `_dbm`은 Berkeley DB(Sleepycat 라이선스)를 담고 있어 꼭 뺀다.
DROP_MODULES = ("ensurepip", "idlelib", "site-packages", "test", "tkinter", "turtledemo")
DROP_BINARIES = ("_ctypes_test", "_curses", "_curses_panel", "_dbm", "_test", "_tkinter")
DROP_BINARIES += ("_xxtestfuzz", "readline", "tcl86t", "tk86t", "xxsubtype")


class BuildError(Exception):
    """묶음을 만들 수 없다."""


def wanted(relative: str, keep: Iterable[str]) -> bool:
    """받은 파이썬의 `relative` 파일을 묶음에 넣는지."""
    if not any(relative == k or (k.endswith("/") and relative.startswith(k)) for k in keep):
        return False
    parts = relative.split("/")
    # lib/python3.13/<모듈>/… 또는 Lib/<모듈>/…
    library = parts[2:] if parts[0] == "lib" else parts[1:]
    if library and (library[0] in DROP_MODULES or library[0].startswith("config-")):
        return False
    if "__pycache__" in parts:
        return False
    if parts[0] == "DLLs" or "lib-dynload" in parts:
        return not parts[-1].startswith(DROP_BINARIES)
    return True


def fetch(url: str, sha256: str) -> bytes:
    with urllib.request.urlopen(url, timeout=300) as answer:
        data: bytes = answer.read()
    if hashlib.sha256(data).hexdigest() != sha256:
        raise BuildError(f"받은 파일의 SHA-256이 적어 둔 것과 다르다: {url}")
    return data


def unpack_python(data: bytes, folder: Path, python: str, *, windows: bool) -> None:
    """`folder/python`에 필요한 파일만 푼다. npm은 심볼릭 링크를 담지 않으므로 링크는 뺀다."""
    keep = KEEP_WINDOWS if windows else tuple(k.format(python=python) for k in KEEP_UNIX)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        members = [
            m
            for m in archive.getmembers()
            if m.isfile() and wanted(m.name.removeprefix("python/"), keep)
        ]
        archive.extractall(folder, members=members, filter="data")


def install_libraries(site: Path, wheel: Path, python: str, triple: str) -> None:
    """잠금 파일과 같은 라이브러리와 `wheel`을 `site`에 그 운영체제용으로 넣는다."""
    base = ["uv", "pip", "install", "--quiet", "--no-deps", "--no-build", "--link-mode", "copy"]
    base += ["--target", str(site), "--python-version", python, "--python-platform", triple]
    subprocess.run([*base, "--require-hashes", "-r", str(REQUIREMENTS)], check=True)
    subprocess.run([*base, str(wheel)], check=True)
    # 만든 컴퓨터의 경로가 든 파일과, 이 배치에서는 돌지 않는 명령 파일을 지운다.
    for leftover in [*site.glob("*.dist-info/direct_url.json"), site / ".lock"]:
        leftover.unlink(missing_ok=True)
    for scripts in ("bin", "Scripts"):
        shutil.rmtree(site / scripts, ignore_errors=True)


def compile_all(interpreter: Path, library: Path) -> None:
    """첫 실행이 느리지 않게 미리 컴파일한다.

    npm은 파일 시각을 바꾸므로 시각으로 견주는 보통의 .pyc는 쓸모가 없다. 설치된 뒤에는 고쳐질
    일이 없으니 견주지 않는 .pyc로 만든다. 라이브러리가 쓰는 견본 파일처럼 컴파일되지 않는
    것이 있어도 괜찮으므로 종료 코드는 보지 않는다.
    """
    command = [str(interpreter), "-I", "-m", "compileall", "-q", "-j", "0"]
    command += ["--invalidation-mode", "unchecked-hash", "-s", str(library), str(library)]
    subprocess.run(command, check=False, stdout=subprocess.DEVNULL)


def pack(folder: Path, package: dict[str, Any], out: Path) -> Path:
    """`folder`에 package.json과 LICENSE를 넣고 .tgz로 묶는다."""
    text = json.dumps({**package, **COMMON}, ensure_ascii=False, indent=2) + "\n"
    (folder / "package.json").write_text(text, encoding="utf-8")
    shutil.copy(ROOT / "LICENSE", folder)
    command = ["npm", "pack", "--silent", "--ignore-scripts", "--pack-destination", str(out)]
    done = subprocess.run(command, cwd=folder, check=True, capture_output=True, text=True)
    return out / done.stdout.strip().splitlines()[-1]


def platform_package(target: str, version: str) -> dict[str, Any]:
    system, cpu = target.split("-")
    package: dict[str, Any] = {
        "name": f"@automatics/{target}",
        "version": version,
        "description": f"automatics가 {system} {cpu}에서 쓰는 파이썬과 라이브러리",
        "os": [system],
        "cpu": [cpu],
        "files": ["python", "python-licenses"],
        "preferUnplugged": True,
    }
    if system == "linux":
        package["libc"] = ["glibc"]
    return package


def launcher_package(targets: Iterable[str], version: str) -> dict[str, Any]:
    return {
        "name": "automatics",
        "version": version,
        "description": "문서와 엑셀 자료를 내 컴퓨터 안에서 DB로 옮기는 도구",
        "keywords": ["etl", "excel", "hwp", "pdf", "sqlite", "duckdb", "korean"],
        "bin": {"automatics": "bin/run.js", "autoetl": "bin/run.js"},
        "files": ["bin"],
        "engines": {"node": ">=18"},
        "optionalDependencies": {f"@automatics/{target}": version for target in targets},
    }


def lock(packages: Iterable[tuple[dict[str, Any], bytes]]) -> tuple[dict[str, Any], dict[str, Any]]:
    """`packages`(package.json과 .tgz)를 그대로만 받게 하는 package.json과 package-lock.json."""
    entries: dict[str, Any] = {}
    for package, tgz in packages:
        name, version = package["name"], package["version"]
        file = f"{name.split('/')[-1]}-{version}.tgz"
        entry = {k: package[k] for k in ("version", "os", "cpu", "libc") if k in package}
        entry["resolved"] = f"https://registry.npmjs.org/{name}/-/{file}"
        entry["integrity"] = f"sha512-{base64.b64encode(hashlib.sha512(tgz).digest()).decode()}"
        if name.startswith("@"):
            entry["optional"] = True
        else:
            entry |= {k: package[k] for k in ("bin", "engines", "optionalDependencies")}
        entries[f"node_modules/{name}"] = entry
    project = {
        "name": "automatics-check",
        "version": "0.0.0",
        "private": True,
        "dependencies": {"automatics": entries["node_modules/automatics"]["version"]},
    }
    root = {k: project[k] for k in ("name", "version", "dependencies")}
    locked = {
        "name": project["name"],
        "version": project["version"],
        "lockfileVersion": 3,
        "requires": True,
        "packages": {"": root, **entries},
    }
    return project, locked


def build(wheel: Path, out: Path) -> list[Path]:
    builds = json.loads((PLATFORM / "python-builds.json").read_text(encoding="utf-8"))
    python: str = builds["python"]
    targets: dict[str, dict[str, str]] = builds["targets"]
    info = release_info(VERSION_FILE.read_text(encoding="utf-8"))
    if wheel.name.split("-")[1] != info.version:
        raise BuildError(f"wheel의 버전이 {info.version}이 아니다: {wheel.name}")
    version = info.tag.removeprefix("v")
    out.mkdir(parents=True, exist_ok=True)
    made: list[Path] = []
    packages: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="automatics_npm_") as name:
        work = Path(name)
        interpreter = work / BUILD_TARGET / "python" / "bin" / f"python{python}"
        for target, spec in sorted(targets.items(), key=lambda item: item[0] != BUILD_TARGET):
            windows = target.startswith("win32")
            folder = work / target
            shutil.copytree(PLATFORM / "python-licenses", folder / "python-licenses")
            data = fetch(builds["url"].format(triple=spec["triple"]), spec["sha256"])
            unpack_python(data, folder, python, windows=windows)
            library = folder / "python" / ("Lib" if windows else f"lib/python{python}")
            install_libraries(library / "site-packages", wheel, python, spec["triple"])
            compile_all(interpreter, library)
            packages.append(platform_package(target, version))
            made.append(pack(folder, packages[-1], out))
            print(f"{made[-1].name}: {made[-1].stat().st_size / 1e6:.0f}MB", flush=True)
        launcher = work / "automatics"
        shutil.copytree(LAUNCHER, launcher)
        packages.append(launcher_package(targets, version))
        made.append(pack(launcher, packages[-1], out))
    contents = [path.read_bytes() for path in made]
    (out / "locked").mkdir(exist_ok=True)
    names = ("package.json", "package-lock.json")
    for name, value in zip(names, lock(zip(packages, contents, strict=True)), strict=True):
        text = json.dumps(value, ensure_ascii=False, indent=2) + "\n"
        (out / "locked" / name).write_text(text, encoding="utf-8")
    return made


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="npm에 올릴 묶음을 만든다.")
    parser.add_argument("wheel", type=Path, help="`uv build`로 만든 automaticetl의 wheel")
    parser.add_argument("out", type=Path, help=".tgz를 둘 폴더")
    args = parser.parse_args(argv)
    try:
        made = build(args.wheel.resolve(), args.out.resolve())
    except (BuildError, OSError, subprocess.CalledProcessError) as exc:
        print(f"npm 묶음을 만들지 못했다: {exc}", file=sys.stderr)
        return 1
    print("\n".join(path.name for path in made))
    return 0


if __name__ == "__main__":
    sys.exit(main())
