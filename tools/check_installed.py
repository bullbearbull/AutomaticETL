"""설치한 automaticetl이 도는지 본다. 그 환경의 파이썬으로 실행한다.

    python -I -X utf8 tools/check_installed.py 0.3.0b2

`.github/workflows/release.yml`이 올리기 전에는 만든 묶음을, 올린 뒤에는 PyPI에서 받은 것을
새 환경에 설치하고 이 파일을 돌린다. 저장소의 코드가 아니라 설치된 것을 보아야 하므로
`-I`로 켜고, 표준 라이브러리와 설치된 `autoetl`만 쓴다. `-X utf8`은 이 파일이 적는 글에만
쓰인다. 확인하는 명령은 사용자가 돌릴 때와 같은 인코딩으로 돈다.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from collections.abc import Sequence
from contextlib import closing
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import autoetl

COMMANDS = ("autoetl", "automaticetl")
MANIFEST = "autoetl/extension/manifest.json"
_WAIT_SECONDS = 60


class CheckError(Exception):
    """설치한 것이 기대와 다르다."""


def command(name: str) -> list[str]:
    """지금 파이썬과 같은 환경에 설치된 명령을 켜는 인자."""
    folder = Path(sys.executable).parent
    path = folder / (f"{name}.exe" if sys.platform == "win32" else name)
    if not path.is_file():
        raise CheckError(f"명령이 설치되지 않았다: {path}")
    return [str(path)]


def run(name: str, *args: str) -> str:
    """명령을 돌려 표준 출력을 돌려준다. 0이 아닌 값으로 끝나면 오류다."""
    done = subprocess.run(
        [*command(name), *args],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=_WAIT_SECONDS * 5,
        check=False,
    )
    if done.returncode != 0:
        raise CheckError(f"{name} {' '.join(args)}: 종료 코드 {done.returncode}\n{done.stderr}")
    return done.stdout


def installed_manifest() -> dict[str, Any]:
    """패키지에 든 `manifest.json`. 거기 적힌 해시 목록 파일도 있는지 본다."""
    root = Path(autoetl.__file__).parents[1]
    manifest: dict[str, Any] = json.loads((root / MANIFEST).read_text(encoding="utf-8"))
    if "--hash=sha256:" not in (root / manifest["requirements"]).read_text(encoding="utf-8"):
        raise CheckError(f"해시가 없다: {manifest['requirements']}")
    return manifest


def check_version(expected: str, version_args: Sequence[str]) -> None:
    for name in COMMANDS:
        printed = run(name, *version_args).strip()
        if printed != f"autoetl {expected}":
            raise CheckError(f"{name}의 버전이 {expected}이 아니다: {printed!r}")


def check_load(folder: Path) -> None:
    """작은 CSV를 SQLite와 DuckDB에 저장하고 SQLite에서 다시 읽는다."""
    source = folder / "orders.csv"
    source.write_text("주문번호,수량\n1,10\n2,20\n3,30\n", encoding="utf-8")
    database = folder / "orders.sqlite"
    run("autoetl", "load", str(source), "--db", str(database))
    run("autoetl", "load", str(source), "--db", str(folder / "orders.duckdb"))
    with closing(sqlite3.connect(database)) as connection:
        rows = connection.execute('SELECT "수량" FROM orders ORDER BY 1').fetchall()
    if [int(row[0]) for row in rows] != [10, 20, 30]:
        raise CheckError(f"저장한 값이 다르다: {rows}")


def _status(url: str) -> int:
    try:
        with urllib.request.urlopen(url, timeout=_WAIT_SECONDS) as answer:
            return int(answer.status)
    except urllib.error.HTTPError as exc:
        return exc.code


def check_screen(screen_args: Sequence[str]) -> None:
    """화면을 켜서, 알려 준 주소로는 열리고 토큰이 없으면 열리지 않는지 본다."""
    args = [arg.replace("{port}", "0") for arg in screen_args]
    server = subprocess.Popen(
        [*command("autoetl"), *args],
        stdout=subprocess.PIPE,
        encoding="utf-8",
        errors="replace",
    )
    # 주소를 끝내 알려 주지 않으면 프로그램을 꺼서 아래 읽기가 끝나게 한다.
    watchdog = threading.Timer(_WAIT_SECONDS, server.kill)
    watchdog.start()
    try:
        assert server.stdout is not None
        words = server.stdout.readline().split()
        # 화면은 이 컴퓨터에서만 열려야 하므로 다른 주소면 찾지 못한 것으로 본다.
        address = next((word for word in words if urlsplit(word).hostname == "127.0.0.1"), None)
        if address is None:
            raise CheckError("화면의 주소를 알려 주지 않았다")
        if (status := _status(address)) != 200:
            raise CheckError(f"화면이 열리지 않는다: {status}")
        if (status := _status(address.partition("?")[0])) != 401:
            raise CheckError(f"토큰이 없는 요청에 {status}로 답했다")
    finally:
        watchdog.cancel()
        server.kill()
        server.communicate()


def main(argv: Sequence[str] | None = None) -> int:
    """차례로 확인한다. 0이 성공이다."""
    parser = argparse.ArgumentParser(description="설치한 automaticetl이 도는지 본다.")
    parser.add_argument("version", help="설치되어 있어야 하는 버전")
    expected = parser.parse_args(argv).version
    try:
        commands = installed_manifest()["commands"]
        check_version(expected, commands["version"])
        json.loads(run("autoetl", "doctor", "--json"))
        with tempfile.TemporaryDirectory(prefix="autoetl_check_") as folder:
            check_load(Path(folder))
        check_screen(commands["screen"])
    except (CheckError, OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        print(f"설치 확인 실패: {exc}", file=sys.stderr)
        return 1
    print(f"automaticetl {expected}: 명령, 저장, 화면이 모두 돈다.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
