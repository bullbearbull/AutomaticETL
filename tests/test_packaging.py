"""배포하는 패키지의 모양과, 릴리스 워크플로가 쓰는 도구를 본다."""

from __future__ import annotations

import importlib
import importlib.util
import json
import re
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

import autoetl
from autoetl.cli import main as autoetl_main

ROOT = Path(__file__).resolve().parents[1]
EXTENSION = ROOT / "src" / "autoetl" / "extension"
EXPORT_COMMAND = (
    "uv export --frozen --no-dev --no-emit-project --no-header --no-annotate "
    "-o src/autoetl/extension/requirements.txt"
)


def _tool(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / "tools" / f"{name}.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


release_info = _tool("release_info")
check_installed = _tool("check_installed")
license_check = _tool("license_check")


def _toml(path: Path) -> dict[str, Any]:
    module = importlib.import_module("tomllib" if sys.version_info >= (3, 11) else "tomli")
    loaded: dict[str, Any] = module.loads(path.read_text(encoding="utf-8"))
    return loaded


def _locked_runtime_hashes() -> dict[str, set[str]]:
    """uv.lock에서 automaticetl에 딸린 것(개발용 제외)의 `이름==버전`과 해시."""
    packages: dict[str, list[dict[str, Any]]] = {}
    for package in _toml(ROOT / "uv.lock")["package"]:
        packages.setdefault(package["name"], []).append(package)
    hashes: dict[str, set[str]] = {}
    queue = ["automaticetl"]
    while queue:
        for package in packages[queue.pop()]:
            queue += [
                dep["name"]
                for dep in package.get("dependencies", [])
                if not any(key.startswith(f"{dep['name']}==") for key in hashes)
            ]
            if package["name"] != "automaticetl":
                files = [package["sdist"]] if "sdist" in package else []
                files += package.get("wheels", [])
                hashes[f"{package['name']}=={package['version']}"] = {f["hash"] for f in files}
    return hashes


def test_requirements_match_the_lock_file() -> None:
    text = (EXTENSION / "requirements.txt").read_text(encoding="utf-8")
    listed: dict[str, set[str]] = {}
    current = ""
    for line in text.splitlines():
        if line.startswith("    --hash="):
            listed[current].add(line.strip().removeprefix("--hash=").removesuffix(" \\"))
        else:
            current = re.split(r"[ ;\\]", line)[0]
            listed[current] = set()
    assert listed == _locked_runtime_hashes(), f"다시 만들기: {EXPORT_COMMAND}"


def test_manifest_matches_the_project(capsys: pytest.CaptureFixture[str]) -> None:
    manifest = json.loads((EXTENSION / "manifest.json").read_text(encoding="utf-8"))
    project = _toml(ROOT / "pyproject.toml")["project"]
    assert manifest["contract"] == 1
    assert manifest["python"] == project["requires-python"]
    assert (ROOT / "src" / manifest["requirements"]).is_file()
    assert set(project["scripts"]) == set(check_installed.COMMANDS)
    # 이름이 다르면 라이선스 검사가 볼 의존성을 찾지 못한다.
    assert project["name"] == license_check.PROJECT_NAME
    with pytest.raises(SystemExit) as stopped:
        autoetl_main(manifest["commands"]["version"])
    assert stopped.value.code == 0
    assert capsys.readouterr().out.strip() == f"autoetl {autoetl.__version__}"


def test_readme_links_work_outside_the_repository() -> None:
    """README.md는 PyPI 소개 쪽에도 실린다. 상대 주소는 거기서 깨진다."""
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    targets = re.findall(r'\]\(([^)\s]+)\)|(?:src|href)="([^"]+)"', text)
    relative = [a or b for a, b in targets if not (a or b).startswith(("https://", "#"))]
    assert relative == []


@pytest.mark.parametrize(
    ("version", "tag", "prerelease"),
    [
        ("0.3.0b2", "v0.3.0-beta.2", True),
        ("1.0.0rc1", "v1.0.0-rc.1", True),
        ("0.3.0", "v0.3.0", False),
    ],
)
def test_release_info_names_the_tag(version: str, tag: str, prerelease: bool) -> None:
    source = f'"""설명"""\n\n__version__ = "{version}"\n'
    assert release_info.release_info(source) == (version, tag, prerelease)


@pytest.mark.parametrize("source", ["", '__version__ = "0.3.0.dev1"\n'])
def test_release_info_refuses_other_versions(source: str) -> None:
    with pytest.raises(release_info.ReleaseInfoError):
        release_info.release_info(source)


CHANGELOG = """# Changelog

## [Unreleased]

## [0.3.0-beta.2] — 2026-12-30 (`0.3.0b2`)

새 이름

### Changed

- 하나

## [0.3.0-beta.1] — 2026-12-26 (`0.3.0b1`)

옛 글
"""


def test_release_notes_are_one_section_of_the_changelog() -> None:
    notes = release_info.release_notes(CHANGELOG, "v0.3.0-beta.2")
    assert notes == "새 이름\n\n### Changed\n\n- 하나\n"


def test_release_info_main(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    version_file = tmp_path / "__init__.py"
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(CHANGELOG, encoding="utf-8")

    version_file.write_text('__version__ = "0.3.0b2"\n', encoding="utf-8")
    assert release_info.main([], version_file=version_file, changelog=changelog) == 0
    assert capsys.readouterr().out == "version=0.3.0b2\ntag=v0.3.0-beta.2\nprerelease=true\n"
    assert release_info.main(["--notes"], version_file=version_file, changelog=changelog) == 0
    assert capsys.readouterr().out == "새 이름\n\n### Changed\n\n- 하나\n"

    # 변경 이력에 절이 없는 버전은 올리지 않는다.
    version_file.write_text('__version__ = "0.3.0"\n', encoding="utf-8")
    assert release_info.main([], version_file=version_file, changelog=changelog) == 1
    assert "0.3.0" in capsys.readouterr().err


def test_release_notes_refuse_an_empty_section() -> None:
    with pytest.raises(release_info.ReleaseInfoError, match="비어"):
        release_info.release_notes("## [0.3.0]\n\n## [0.2.0]\n", "v0.3.0")


@pytest.fixture
def from_source(monkeypatch: pytest.MonkeyPatch) -> None:
    """설치된 명령 대신 이 저장소의 코드를 켠다. 패키지를 설치하지 않은 환경에서도 돌게 한다.

    진짜로 설치된 명령은 릴리스 워크플로가 세 운영체제에서 켜 본다.
    """
    start = "import sys; from autoetl.cli import main; sys.exit(main())"
    monkeypatch.setattr(check_installed, "command", lambda _name: [sys.executable, "-c", start])


@pytest.mark.usefixtures("from_source")
def test_check_installed_passes_here(capsys: pytest.CaptureFixture[str]) -> None:
    assert check_installed.main([autoetl.__version__]) == 0, capsys.readouterr().err


@pytest.mark.usefixtures("from_source")
@pytest.mark.parametrize("args", [["--help"], ["doctor", "--json"]])
def test_commands_print_where_korean_cannot_be_encoded(
    monkeypatch: pytest.MonkeyPatch, args: list[str]
) -> None:
    """한글판이 아닌 윈도우에서 출력을 다른 프로그램이 이어받을 때와 같은 인코딩."""
    monkeypatch.setenv("PYTHONIOENCODING", "cp1252")
    printed = check_installed.run("autoetl", *args)
    assert "\\u" in printed
    if "--json" in args:
        assert re.search("[가-힣]", json.dumps(json.loads(printed), ensure_ascii=False))


@pytest.mark.usefixtures("from_source")
def test_check_installed_refuses_another_version(capsys: pytest.CaptureFixture[str]) -> None:
    assert check_installed.main(["9.9.9"]) == 1
    assert "9.9.9" in capsys.readouterr().err


def test_check_installed_notices_a_missing_command() -> None:
    with pytest.raises(check_installed.CheckError, match="no-such-command"):
        check_installed.command("no-such-command")


@pytest.mark.usefixtures("from_source")
@pytest.mark.parametrize(
    "broken",
    [
        lambda: check_installed.run("autoetl", "no-such-command"),
        lambda: check_installed.check_screen(["--version"]),
    ],
)
def test_check_installed_notices_what_is_broken(broken: Callable[[], object]) -> None:
    with pytest.raises(check_installed.CheckError):
        broken()
