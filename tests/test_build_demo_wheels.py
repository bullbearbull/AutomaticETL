"""tools/build_demo_wheels.py 단위 테스트(내려받기·빌드는 가짜로 바꿔 돌린다)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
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
            {"name": "autoetl", "version": "0.0.0"},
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


def _fake_opener(url: str) -> bytes:
    return _PYPDF if "/pypdf-" in url else _SQLGLOT


def _fake_runner(command: Sequence[str]) -> None:
    out_dir = Path(command[command.index("--out-dir") + 1])
    (out_dir / "autoetl-0.0.0-py3-none-any.whl").write_bytes(b"autoetl wheel")


def test_locked_wheel_picks_pure_python_wheel() -> None:
    wheel = build_demo_wheels.locked_wheel(_lock(), "sqlglot")
    assert wheel.filename == "sqlglot-30.30.0-py3-none-any.whl"
    assert wheel.version == "30.30.0"
    assert wheel.sha256 == hashlib.sha256(_SQLGLOT).hexdigest()


@pytest.mark.parametrize(
    ("name", "message"),
    [("no-such-package", "없는 패키지"), ("autoetl", "py3-none-any 휠이 없다")],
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


def test_collect_writes_wheels_and_manifest(tmp_path: Path) -> None:
    out_dir = tmp_path / "py"
    out_dir.mkdir()
    (out_dir / "stale.whl").write_bytes(b"old")

    names = build_demo_wheels.collect(out_dir, _lock(), opener=_fake_opener, runner=_fake_runner)

    assert names == [
        "autoetl-0.0.0-py3-none-any.whl",
        "pypdf-7.1.1-py3-none-any.whl",
        "sqlglot-30.30.0-py3-none-any.whl",
    ]
    assert sorted(p.name for p in out_dir.iterdir()) == sorted([*names, "manifest.json"])
    manifest = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest == {"wheels": names}
    assert (out_dir / "pypdf-7.1.1-py3-none-any.whl").read_bytes() == _PYPDF


def test_build_autoetl_wheel_needs_exactly_one_wheel(tmp_path: Path) -> None:
    with pytest.raises(build_demo_wheels.DemoWheelError, match="0개"):
        build_demo_wheels.build_autoetl_wheel(tmp_path, runner=lambda _command: None)


def test_main_reports_failure_without_traceback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lockfile = tmp_path / "uv.lock"
    lockfile.write_text("not = [valid", encoding="utf-8")
    assert build_demo_wheels.main([], out_dir=tmp_path / "py", lockfile=lockfile) == 1
    assert "체험판 휠을 모으지 못했다" in capsys.readouterr().err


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
        [], out_dir=out_dir, lockfile=lockfile, opener=_fake_opener, runner=_fake_runner
    )

    assert code == 0
    out = capsys.readouterr().out
    assert "pypdf-7.1.1-py3-none-any.whl" in out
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
