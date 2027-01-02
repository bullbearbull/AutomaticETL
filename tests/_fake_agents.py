"""설치된 에이전트 흉내. `mcp add`와 `mcp remove`에 진짜처럼 답하고 제 설정 파일을 고친다.

python _fake_agents.py claude mcp add --scope user automatics -- npx -y automatics mcp
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

import yaml

_HOME = Path(os.environ.get("FAKE_AGENTS_HOME", "."))
_CLAUDE = _HOME / ".claude.json"
_CODEX = _HOME / "codex.json"
_HERMES = _HOME / "hermes" / "config.yaml"


def install(programs: Path, names: tuple[str, ...]) -> None:
    """``programs`` 폴더에 이 흉내를 켜는 명령을 놓는다."""
    programs.mkdir(exist_ok=True)
    for name in names:
        if sys.platform == "win32":
            text = f'@"{sys.executable}" "{__file__}" {name} %*\n'
            (programs / f"{name}.cmd").write_text(text, encoding="utf-8")
        else:
            target = programs / name
            target.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{__file__}" {name} "$@"\n')
            target.chmod(0o755)


def _read(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    found = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(found, dict)
    return found


def _given(argv: list[str]) -> tuple[argparse.Namespace, list[str]]:
    parser = argparse.ArgumentParser()
    parser.add_argument("action")
    parser.add_argument("name")
    parser.add_argument("--scope", default="local")
    parser.add_argument("--env", action="append", default=[])
    parser.add_argument("--json", action="store_true")
    split = argv.index("--") if "--" in argv else len(argv)
    return parser.parse_args(argv[:split]), argv[split + 1 :]


def _entry(command: list[str], env: list[str]) -> dict[str, Any]:
    pairs = dict(pair.split("=", 1) for pair in env)
    return {"command": command[0], "args": command[1:], "env": pairs}


def _claude(argv: list[str]) -> int:
    args, command = _given(argv[1:])
    assert args.scope == "user"
    settings = _read(_CLAUDE)
    servers = settings.setdefault("mcpServers", {})
    if args.action == "add":
        if args.name in servers:
            print(f"MCP server {args.name} already exists in user config", file=sys.stderr)
            return 1
        servers[args.name] = {"type": "stdio", **_entry(command, args.env)}
    elif servers.pop(args.name, None) is None:
        return 1
    _CLAUDE.write_text(json.dumps(settings), encoding="utf-8")
    return 0


def _codex(argv: list[str]) -> int:
    args, command = _given(argv[1:])
    servers = _read(_CODEX)
    if args.action == "get":
        if args.name not in servers:
            print(f"Error: No MCP server named '{args.name}' found.", file=sys.stderr)
            return 1
        print(json.dumps({"enabled": True, "transport": servers[args.name]}))
        return 0
    if args.action == "add":
        servers[args.name] = _entry(command, args.env)
    else:
        servers.pop(args.name, None)
    _CODEX.write_text(json.dumps(servers), encoding="utf-8")
    return 0


def _hermes(argv: list[str]) -> int:
    """무엇이 잘못되어도 0으로 끝나고, 저장하기 전에 묻는다."""
    if argv == ["config", "path"]:
        print(_HERMES)
        return 0
    settings = _read(_HERMES)
    servers = settings.setdefault("mcp_servers", {})
    action, name = argv[1:3]
    print("\x1b[36m  Connecting to\x1b[0m ✓")
    if action == "add" and name in servers:
        print("already exists. Overwrite? [y/N]: Cancelled.")
    elif input("  Enable all 8 tools? [Y/n/select]: "):
        print("Cancelled.")
    elif action == "add":
        split = argv.index("--args")
        env = argv[argv.index("--env") + 1 : split] if "--env" in argv else []
        command = [argv[argv.index("--command") + 1], *argv[split + 1 :]]
        servers[name] = {**_entry(command, env), "enabled": True}
    else:
        servers.pop(name, None)
    _HERMES.parent.mkdir(exist_ok=True)
    _HERMES.write_text(yaml.safe_dump(settings), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    if os.environ.get("FAKE_AGENTS_BROKEN"):
        print("설정 파일을 쓸 수 없다", file=sys.stderr)
        sys.exit(0)
    run = {"claude": _claude, "codex": _codex, "hermes": _hermes}[sys.argv[1]]
    sys.exit(run(sys.argv[2:]))
