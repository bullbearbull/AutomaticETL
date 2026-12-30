#!/usr/bin/env node
"use strict";
// 이 컴퓨터에 맞는 묶음(@automatics/<운영체제>-<cpu>)에 든 파이썬으로 AutoETL을 켠다.
// 인자가 없으면 웹 화면을 연다.
const { spawn } = require("node:child_process");
const path = require("node:path");

const CODE = "import sys; sys.argv[0] = 'autoetl'; from autoetl.cli import main; sys.exit(main())";

function findPython() {
  const name = `@automatics/${process.platform}-${process.arch}`;
  try {
    const root = path.dirname(require.resolve(`${name}/package.json`));
    const file = process.platform === "win32" ? "python.exe" : "bin/python3.13";
    return path.join(root, "python", file);
  } catch {
    console.error(
      `이 컴퓨터용 묶음(${name})이 설치되지 않았습니다.\n` +
        "지원: Windows x64, macOS(Apple Silicon·Intel), Linux x64·arm64(glibc 2.28 이상)\n" +
        "Python 3.10 이상이 있으면 대신 이렇게 쓸 수 있습니다: pip install automaticetl\n" +
        `(No build for this computer was installed: ${name})`,
    );
    process.exit(1);
  }
}

const args = process.argv.slice(2);
// -I: 사용자의 파이썬 설정과 패키지가 섞이지 않게 한다.
const child = spawn(findPython(), ["-I", "-c", CODE, ...(args.length > 0 ? args : ["ui"])], {
  stdio: "inherit",
  env: { ...process.env, AUTOETL_EDITION: "npm" },
});

// Ctrl+C는 터미널이 파이썬에도 직접 보낸다. 여기서는 파이썬이 끝날 때까지 기다리기만 한다.
process.on("SIGINT", () => {});
for (const signal of ["SIGTERM", "SIGHUP"]) process.on(signal, () => child.kill(signal));

child.on("error", (error) => {
  console.error(`실행하지 못했습니다: ${error.message}`);
  process.exit(1);
});
child.on("exit", (code, signal) => {
  if (signal === null) process.exit(code);
  process.removeAllListeners(signal);
  process.kill(process.pid, signal);
});
