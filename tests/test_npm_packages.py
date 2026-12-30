"""npm 묶음에 무엇이 들어가는지와, npm판에서 바뀌는 안내 글을 본다."""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import io
import json
import re
import subprocess
import sys
import tarfile
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

import autoetl
from autoetl import edition
from autoetl.doctor import collect_doctor_report
from autoetl.ui import server

ROOT = Path(__file__).resolve().parents[1]


def _tool(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / "tools" / f"{name}.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


build_npm = _tool("build_npm")
UNIX = tuple(k.format(python="3.13") for k in build_npm.KEEP_UNIX)


@pytest.mark.parametrize(
    ("relative", "keep", "expected"),
    [
        ("bin/python3.13", UNIX, True),
        ("bin/pip3.13", UNIX, False),
        ("lib/libpython3.13.so.1.0", UNIX, False),
        ("lib/python3.13/LICENSE.txt", UNIX, True),
        ("lib/python3.13/json/decoder.py", UNIX, True),
        ("lib/python3.13/json/__pycache__/decoder.cpython-313.pyc", UNIX, False),
        ("lib/python3.13/site-packages/pip/__init__.py", UNIX, False),
        ("lib/python3.13/config-3.13-darwin/Makefile", UNIX, False),
        ("lib/python3.13/lib-dynload/_sqlite3.cpython-313-darwin.so", UNIX, True),
        # Berkeley DB(Sleepycat 라이선스)가 든 파일은 나가면 안 된다.
        ("lib/python3.13/lib-dynload/_dbm.cpython-313-x86_64-linux-gnu.so", UNIX, False),
        ("python.exe", build_npm.KEEP_WINDOWS, True),
        ("Lib/tkinter/__init__.py", build_npm.KEEP_WINDOWS, False),
        ("Lib/json/decoder.py", build_npm.KEEP_WINDOWS, True),
        ("DLLs/libssl-3-x64.dll", build_npm.KEEP_WINDOWS, True),
        ("DLLs/_testcapi.pyd", build_npm.KEEP_WINDOWS, False),
        ("tcl/tcl8.6/init.tcl", build_npm.KEEP_WINDOWS, False),
    ],
)
def test_only_needed_python_files_are_packed(
    relative: str, keep: tuple[str, ...], expected: bool
) -> None:
    assert build_npm.wanted(relative, keep) is expected


@pytest.mark.skipif(sys.version_info < (3, 12), reason="만드는 도구는 최신 파이썬에서만 돌린다")
def test_unpacking_leaves_out_links_and_unused_files(tmp_path: Path) -> None:
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:gz") as archive:
        for name in ("bin/python3.13", "bin/pip3", "lib/python3.13/os.py", "include/Python.h"):
            member = tarfile.TarInfo(f"python/{name}")
            member.size = 1
            archive.addfile(member, io.BytesIO(b"x"))
        link = tarfile.TarInfo("python/bin/python3")
        link.type = tarfile.SYMTYPE
        link.linkname = "python3.13"
        archive.addfile(link)
    build_npm.unpack_python(data.getvalue(), tmp_path, "3.13", windows=False)
    files = {p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*") if not p.is_dir()}
    assert files == {"python/bin/python3.13", "python/lib/python3.13/os.py"}


def test_the_launcher_asks_for_every_platform_at_the_same_version() -> None:
    builds = json.loads((build_npm.PLATFORM / "python-builds.json").read_text(encoding="utf-8"))
    targets = builds["targets"]
    launcher = build_npm.launcher_package(targets, "1.2.3-beta.4")
    packages = [build_npm.platform_package(target, "1.2.3-beta.4") for target in targets]
    assert launcher["optionalDependencies"] == {p["name"]: p["version"] for p in packages}
    assert {(*p["os"], *p["cpu"]) for p in packages} == {
        ("linux", "x64"),
        ("linux", "arm64"),
        ("darwin", "x64"),
        ("darwin", "arm64"),
        ("win32", "x64"),
    }
    assert all(("libc" in p) == (p["os"] == ["linux"]) for p in packages)
    assert all(re.fullmatch(r"[0-9a-f]{64}", spec["sha256"]) for spec in targets.values())
    # 실행 파일이 찾는 이름과 만드는 이름이 갈리면 아무 데서도 켜지지 않는다.
    script = (build_npm.LAUNCHER / "bin" / "run.js").read_text(encoding="utf-8")
    assert "`@automatics/${process.platform}-${process.arch}`" in script
    assert f'"bin/python{builds["python"]}"' in script
    assert 'AUTOETL_EDITION: "npm"' in script
    assert edition.EDITION_ENV == "AUTOETL_EDITION"


def test_build_packs_the_launcher_last(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    unpacked: list[bool] = []

    def unpack(_data: bytes, folder: Path, _python: str, *, windows: bool) -> None:
        library = "Lib" if windows else "lib/python3.13"
        (folder / "python" / library / "site-packages" / "bin").mkdir(parents=True)
        unpacked.append(windows)

    def run(command: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        if command[0] != "npm":
            return subprocess.CompletedProcess(command, 0)
        manifest = json.loads((options["cwd"] / "package.json").read_text(encoding="utf-8"))
        assert (options["cwd"] / "LICENSE").is_file()
        assert manifest["repository"]["url"].endswith("/bullbearbull/AutomaticETL.git")
        name = f"{manifest['name'].removeprefix('@').replace('/', '-')}.tgz"
        (tmp_path / "out" / name).write_bytes(b"x")
        return subprocess.CompletedProcess(command, 0, stdout=f"{name}\n")

    monkeypatch.setattr(build_npm, "fetch", lambda _url, _sha256: b"")
    monkeypatch.setattr(build_npm, "unpack_python", unpack)
    monkeypatch.setattr(build_npm.subprocess, "run", run)
    wheel = tmp_path / f"automaticetl-{autoetl.__version__}-py3-none-any.whl"
    assert build_npm.main([str(wheel), str(tmp_path / "out")]) == 0
    assert sorted(unpacked) == [False] * 4 + [True]
    made = [path.name for path in build_npm.build(wheel, tmp_path / "out")]
    assert made[0] == "automatics-linux-x64.tgz"
    assert made[-1] == "automatics.tgz"
    assert len(made) == 6

    # 올린 뒤의 확인은 여기에 적힌 해시와 다른 파일을 받지 않는다.
    locked = json.loads((tmp_path / "out/locked/package-lock.json").read_text(encoding="utf-8"))
    entries = {k.removeprefix("node_modules/"): v for k, v in locked["packages"].items() if k}
    version = entries["automatics"]["version"]
    assert set(entries["automatics"]["optionalDependencies"]) == set(entries) - {"automatics"}
    digest = base64.b64encode(hashlib.sha512(b"x").digest()).decode()
    assert {e["integrity"] for e in entries.values()} == {f"sha512-{digest}"}
    assert entries["@automatics/win32-x64"]["resolved"] == (
        f"https://registry.npmjs.org/@automatics/win32-x64/-/win32-x64-{version}.tgz"
    )


def test_a_changed_download_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(build_npm.urllib.request, "urlopen", lambda *_a, **_k: io.BytesIO(b"x"))
    digest = hashlib.sha256(b"x").hexdigest()
    assert build_npm.fetch("https://example.invalid/python", digest) == b"x"
    with pytest.raises(build_npm.BuildError, match="SHA-256"):
        build_npm.fetch("https://example.invalid/python", "0" * 64)


def test_a_wheel_of_another_version_is_refused(tmp_path: Path) -> None:
    with pytest.raises(build_npm.BuildError, match="버전"):
        build_npm.build(tmp_path / "automaticetl-0.0.1-py3-none-any.whl", tmp_path / "out")
    assert build_npm.main([str(tmp_path / "automaticetl-0.0.1-py3-none-any.whl"), "out"]) == 1


def test_npm_edition_points_to_pypi_instead_of_pip(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(edition.EDITION_ENV, raising=False)
    assert edition.optional_package_hint("onnxruntime") == "선택 설치: pip install onnxruntime"
    monkeypatch.setenv(edition.EDITION_ENV, "npm")
    assert "pip install automaticetl" in edition.optional_package_hint("onnxruntime")
    hints = [check.install_hint for check in collect_doctor_report().checks]
    assert not any(hint.startswith("선택 설치: pip") for hint in hints)


def test_a_second_screen_opens_on_a_free_port(monkeypatch: pytest.MonkeyPatch) -> None:
    with server.create_ui_server(port=0) as first:
        monkeypatch.setattr(server, "DEFAULT_PORT", first.port)
        with server._start_on("127.0.0.1", None, None) as second:
            assert second.port not in (0, first.port)
        # 포트를 직접 정했으면 다른 데서 열지 않고 알린다.
        with pytest.raises(OSError):
            server._start_on("127.0.0.1", first.port, None)
