"""tools/build_demo_wheels.py 단위 테스트(내려받기·빌드는 가짜로 바꿔 돌린다)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "build_demo_wheels",
    Path(__file__).resolve().parents[1] / "tools" / "build_demo_wheels.py",
)
assert _SPEC is not None
assert _SPEC.loader is not None
build_demo_wheels = importlib.util.module_from_spec(_SPEC)
sys.modules["build_demo_wheels"] = build_demo_wheels
_SPEC.loader.exec_module(build_demo_wheels)

_PYPDF = b"pypdf wheel bytes"
_SQLGLOT = b"sqlglot wheel bytes"


def _wheel_entry(name: str, version: str, data: bytes, tag: str = "py3-none-any") -> dict[str, Any]:
    return {
        "url": f"https://files.example/{name}-{version}-{tag}.whl",
        "hash": "sha256:" + hashlib.sha256(data).hexdigest(),
    }


def _lock() -> dict[str, Any]:
    return {
        "package": [
            {"name": "automaticetl", "version": "0.0.0"},
            {
                "name": "pypdf",
                "version": "7.1.1",
                "wheels": [_wheel_entry("pypdf", "7.1.1", _PYPDF)],
            },
            {
                "name": "sqlglot",
                "version": "30.30.0",
                "wheels": [
                    _wheel_entry("sqlglot", "30.30.0", b"native", tag="cp313-cp313-linux_x86_64"),
                    _wheel_entry("sqlglot", "30.30.0", _SQLGLOT),
                ],
            },
        ]
    }


def _pyodide_package(name: str, file_name: str, depends: Sequence[str] = ()) -> dict[str, Any]:
    return {
        "name": name,
        "file_name": file_name,
        "sha256": hashlib.sha256(file_name.encode()).hexdigest(),
        "depends": list(depends),
    }


_PYODIDE_PACKAGES: dict[str, dict[str, Any]] = {
    "duckdb": _pyodide_package("duckdb", "duckdb-1.5.1-cp314-wasm32.whl"),
    "pydantic": _pyodide_package(
        "pydantic", "pydantic-2.12.5-py3-none-any.whl", ["typing-extensions", "pydantic_core"]
    ),
    "pydantic-core": _pyodide_package(
        "pydantic-core", "pydantic_core-2.41.5-cp314-wasm32.whl", ["typing-extensions"]
    ),
    "typing-extensions": _pyodide_package(
        "typing-extensions", "typing_extensions-4.15.0-py3-none-any.whl"
    ),
    "pyyaml": _pyodide_package("pyyaml", "pyyaml-6.0.3-cp314-wasm32.whl"),
    "charset-normalizer": _pyodide_package(
        "charset-normalizer", "charset_normalizer-3.4.7-py3-none-any.whl"
    ),
    "numpy": _pyodide_package("numpy", "numpy-2.0.0-cp314-wasm32.whl"),
}
_PYODIDE_LOCK = {"info": {"python": "3.14.2"}, "packages": _PYODIDE_PACKAGES}
_PYODIDE_CORE_BYTES = {
    "pyodide.mjs": b"pyodide.mjs",
    "pyodide.asm.mjs": b"pyodide.asm.mjs",
    "pyodide.asm.wasm": b"pyodide.asm.wasm",
    "python_stdlib.zip": b"python_stdlib.zip",
    "pyodide-lock.json": json.dumps(_PYODIDE_LOCK).encode(),
}
_PYODIDE_CORE = {
    name: hashlib.sha256(data).hexdigest() for name, data in _PYODIDE_CORE_BYTES.items()
}
_PYODIDE_PACKAGE_FILES = sorted(
    entry["file_name"] for key, entry in _PYODIDE_PACKAGES.items() if key != "numpy"
)


def _fake_opener(url: str) -> bytes:
    if url.startswith(build_demo_wheels.PYODIDE_BASE_URL):
        name = url.removeprefix(build_demo_wheels.PYODIDE_BASE_URL)
        return _PYODIDE_CORE_BYTES.get(name, name.encode())
    return _PYPDF if "/pypdf-" in url else _SQLGLOT


def _fake_runner(command: Sequence[str]) -> None:
    out_dir = Path(command[command.index("--out-dir") + 1])
    (out_dir / "automaticetl-0.0.0-py3-none-any.whl").write_bytes(b"autoetl wheel")


def test_locked_wheel_picks_pure_python_wheel() -> None:
    wheel = build_demo_wheels.locked_wheel(_lock(), "sqlglot")
    assert wheel.filename == "sqlglot-30.30.0-py3-none-any.whl"
    assert wheel.version == "30.30.0"
    assert wheel.sha256 == hashlib.sha256(_SQLGLOT).hexdigest()


@pytest.mark.parametrize(
    ("name", "message"),
    [("no-such-package", "없는 패키지"), ("automaticetl", "py3-none-any 휠이 없다")],
)
def test_locked_wheel_rejects_missing_package_or_wheel(name: str, message: str) -> None:
    lock = _lock()
    with pytest.raises(build_demo_wheels.DemoWheelError, match=message):
        build_demo_wheels.locked_wheel(lock, name)


def test_fetch_verified_refuses_hash_mismatch(tmp_path: Path) -> None:
    wheel = build_demo_wheels.locked_wheel(_lock(), "pypdf")
    with pytest.raises(build_demo_wheels.DemoWheelError, match="sha256"):
        build_demo_wheels.fetch_verified(wheel, tmp_path, opener=lambda _url: b"tampered")
    assert list(tmp_path.iterdir()) == []


def test_download_refuses_plain_http() -> None:
    with pytest.raises(build_demo_wheels.DemoWheelError, match="https"):
        build_demo_wheels._download("http://files.example/pypdf.whl")


def test_collect_writes_wheels_pyodide_and_manifest(tmp_path: Path) -> None:
    out_dir = tmp_path / "py"
    out_dir.mkdir()
    (out_dir / "stale.whl").write_bytes(b"old")

    collected = build_demo_wheels.collect(
        out_dir, _lock(), opener=_fake_opener, runner=_fake_runner, pyodide_core=_PYODIDE_CORE
    )

    names = collected.wheels
    assert names == [
        "automaticetl-0.0.0-py3-none-any.whl",
        "pypdf-7.1.1-py3-none-any.whl",
        "sqlglot-30.30.0-py3-none-any.whl",
    ]
    assert sorted(p.name for p in out_dir.iterdir()) == sorted([*names, "manifest.json", "pyodide"])
    manifest = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest == {
        "wheels": names,
        "packages": ["duckdb", "pydantic", "pyyaml", "charset-normalizer"],
    }
    assert (out_dir / "pypdf-7.1.1-py3-none-any.whl").read_bytes() == _PYPDF

    pyodide_dir = out_dir / "pyodide"
    expected = sorted([*_PYODIDE_CORE, *_PYODIDE_PACKAGE_FILES, "NOTICE.md"])
    assert collected.pyodide_files == expected
    assert sorted(p.name for p in pyodide_dir.iterdir()) == expected
    assert (pyodide_dir / "pyodide-lock.json").read_bytes() == _PYODIDE_CORE_BYTES[
        "pyodide-lock.json"
    ]
    notice = (pyodide_dir / "NOTICE.md").read_text(encoding="utf-8")
    assert "Pyodide 314.0.8, unmodified: Mozilla Public License 2.0." in notice
    assert "CPython 3.14.2 standard library" in notice
    assert all(f"`{name}`" in notice for name in _PYODIDE_PACKAGE_FILES)
    assert "numpy" not in notice


def test_pyodide_closure_follows_dependencies_by_normalized_name() -> None:
    entries = build_demo_wheels.pyodide_closure(_PYODIDE_LOCK, ["Pydantic"])
    assert [entry["name"] for entry in entries] == [
        "pydantic",
        "pydantic-core",
        "typing-extensions",
    ]


def test_pyodide_closure_rejects_unknown_package() -> None:
    with pytest.raises(
        build_demo_wheels.DemoWheelError, match=re.escape("pyodide-lock.json에 없는 패키지")
    ):
        build_demo_wheels.pyodide_closure(_PYODIDE_LOCK, ["no-such-package"])


@pytest.mark.parametrize("tampered", ["pyodide.asm.wasm", "duckdb-1.5.1-cp314-wasm32.whl"])
def test_fetch_pyodide_writes_nothing_when_a_hash_differs(tmp_path: Path, tampered: str) -> None:
    def opener(url: str) -> bytes:
        return b"tampered" if url.endswith("/" + tampered) else _fake_opener(url)

    out_dir = tmp_path / "pyodide"
    with pytest.raises(build_demo_wheels.DemoWheelError, match=re.escape(f"{tampered}: sha256")):
        build_demo_wheels.fetch_pyodide(out_dir, opener, core=_PYODIDE_CORE)
    assert not out_dir.exists()


def test_fetch_pyodide_refuses_file_names_with_a_path(tmp_path: Path) -> None:
    lock = {"packages": {"duckdb": _pyodide_package("duckdb", "../duckdb.whl")}}
    lock_bytes = json.dumps(lock).encode()
    core = {**_PYODIDE_CORE, "pyodide-lock.json": hashlib.sha256(lock_bytes).hexdigest()}

    def opener(url: str) -> bytes:
        return lock_bytes if url.endswith("/pyodide-lock.json") else _fake_opener(url)

    with pytest.raises(build_demo_wheels.DemoWheelError, match="파일 이름이 맞지 않다"):
        build_demo_wheels.fetch_pyodide(
            tmp_path / "pyodide", opener, core=core, packages=["duckdb"]
        )
    assert not (tmp_path / "pyodide").exists()


def test_pinned_pyodide_files_are_sha256_values() -> None:
    assert set(build_demo_wheels.PYODIDE_CORE_FILES) == set(_PYODIDE_CORE_BYTES)
    for digest in build_demo_wheels.PYODIDE_CORE_FILES.values():
        assert len(digest) == 64
        assert int(digest, 16) >= 0
    assert build_demo_wheels.PYODIDE_BASE_URL == ("https://cdn.jsdelivr.net/pyodide/v314.0.8/full/")


def test_build_autoetl_wheel_needs_exactly_one_wheel(tmp_path: Path) -> None:
    with pytest.raises(build_demo_wheels.DemoWheelError, match="0개"):
        build_demo_wheels.build_autoetl_wheel(tmp_path, runner=lambda _command: None)


def test_main_reports_failure_without_traceback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lockfile = tmp_path / "uv.lock"
    lockfile.write_text("not = [valid", encoding="utf-8")
    assert build_demo_wheels.main([], out_dir=tmp_path / "py", lockfile=lockfile) == 1
    assert "체험판 엔진 파일을 모으지 못했다" in capsys.readouterr().err


def test_main_takes_no_output_folder_from_the_command_line(tmp_path: Path) -> None:
    """출력 폴더를 먼저 비우므로 명령줄로 다른 폴더를 줄 수 없다."""
    keep = tmp_path / "keep.txt"
    keep.write_text("keep", encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        build_demo_wheels.main([str(tmp_path)])
    assert exc.value.code == 2
    assert keep.read_text(encoding="utf-8") == "keep"
    root = Path(__file__).resolve().parents[1]
    assert root / "frontend" / "demo-public" / "py" == build_demo_wheels.DEFAULT_OUT_DIR


def _lock_toml() -> str:
    lines = []
    for package in _lock()["package"]:
        lines += ["[[package]]", f'name = "{package["name"]}"', f'version = "{package["version"]}"']
        wheels = package.get("wheels", [])
        if wheels:
            items = ", ".join(f'{{ url = "{w["url"]}", hash = "{w["hash"]}" }}' for w in wheels)
            lines.append(f"wheels = [{items}]")
        lines.append("")
    return "\n".join(lines)


def test_main_collects_from_lockfile(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    lockfile = tmp_path / "uv.lock"
    lockfile.write_text(_lock_toml(), encoding="utf-8")
    out_dir = tmp_path / "py"

    code = build_demo_wheels.main(
        [],
        out_dir=out_dir,
        lockfile=lockfile,
        opener=_fake_opener,
        runner=_fake_runner,
        pyodide_core=_PYODIDE_CORE,
    )

    assert code == 0
    out = capsys.readouterr().out
    assert "pypdf-7.1.1-py3-none-any.whl" in out
    assert "Pyodide 314.0.8 파일 12개(pyodide/)" in out
    assert (out_dir / "manifest.json").is_file()


def test_repository_lockfile_pins_demo_wheels() -> None:
    """저장소 uv.lock에 체험판이 올릴 순수 파이썬 휠이 실제로 있다."""
    lockfile = Path(__file__).resolve().parents[1] / "uv.lock"
    lock = build_demo_wheels.load_lock(lockfile.read_text(encoding="utf-8"))
    for name in build_demo_wheels.EXTRA_PACKAGES:
        wheel = build_demo_wheels.locked_wheel(lock, name)
        assert wheel.url.startswith("https://files.pythonhosted.org/")
        assert len(wheel.sha256) == 64


def test_run_raises_on_failed_command() -> None:
    with pytest.raises(subprocess.CalledProcessError):
        build_demo_wheels._run([sys.executable, "-c", "raise SystemExit(3)"])
