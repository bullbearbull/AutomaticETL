// npm 묶음이 이 컴퓨터에서 도는지 본다.
//
//     node tools/check_npm.mjs npm-dist
//
// `tools/build_npm.py`가 만든 .tgz를 이 컴퓨터 안에만 있는 시험용 npm 저장소로 보여 주고,
// 사용자가 하는 대로 `npx automatics`와 `npm install -g automatics`를 해 본다. 그래서 npm이 이
// 컴퓨터에 맞는 묶음을 고르는 것까지 확인된다. 올린 뒤의 확인에 쓰는 `npm-dist/locked`로도
// 설치해 본다. Node의 기본 모듈만 쓴다.
import { spawn, spawnSync } from 'node:child_process';
import { cpSync, mkdtempSync, rmSync } from 'node:fs';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import path from 'node:path';

import { WINDOWS, fail, npmEnv, openRegistry, run } from './npm_registry.mjs';

const WAIT_MS = 120_000;
const SAMPLES = path.join(import.meta.dirname, '../frontend/public/samples');
const sample = (name) => path.join(SAMPLES, name);

/** 인자 없이 켜면 화면이 열리는지, 토큰이 없으면 막는지, Ctrl+C로 꺼지는지 본다. */
async function checkScreen(launcher, env) {
  const child = spawn(process.execPath, [launcher], { env, stdio: ['ignore', 'pipe', 'inherit'] });
  const watchdog = setTimeout(() => child.kill('SIGKILL'), WAIT_MS);
  const ended = new Promise((resolve) => child.on('exit', (code) => resolve(code)));
  try {
    let printed = '';
    const address = await new Promise((resolve, reject) => {
      child.stdout.setEncoding('utf8').on('data', (text) => {
        printed += text;
        const found = /http:\/\/127\.0\.0\.1:\d+\/\?token=\S+/.exec(printed);
        if (found) resolve(found[0]);
      });
      child.on('exit', () => reject(new Error(`화면의 주소를 알려 주지 않았다: ${printed}`)));
    });
    const opened = await fetch(address);
    if (opened.status !== 200) fail(`화면이 열리지 않는다: ${opened.status}`);
    const refused = await fetch(address.split('?', 1)[0]);
    if (refused.status !== 401) fail(`토큰이 없는 요청에 ${refused.status}로 답했다`);
    if (WINDOWS) {
      // 윈도우에서는 다른 프로세스에 Ctrl+C를 보낼 수 없어, 딸린 프로세스까지 끈다.
      const taskkill = path.join(process.env.SystemRoot, 'System32', 'taskkill.exe');
      spawnSync(taskkill, ['/T', '/F', '/PID', String(child.pid)]);
      await ended;
      return;
    }
    child.kill('SIGTERM');
    await ended;
    const still = await fetch(address).then(
      () => true,
      () => false,
    );
    if (still) fail('껐는데 화면이 아직 열린다');
  } finally {
    clearTimeout(watchdog);
  }
}

async function check(folder) {
  const registry = await openRegistry(folder);
  const work = mkdtempSync(path.join(tmpdir(), 'automatics-check-'));
  try {
    const missing = registry.wanted.filter((name) => !registry.names.includes(name));
    if (missing.length > 0) fail(`묶음이 없다: ${missing.join(', ')}`);
    const env = {
      ...npmEnv(registry, work),
      AUTOETL_HISTORY_DIR: path.join(work, 'history'),
      AUTOETL_MASKING_KEY_FILE: path.join(work, 'masking_key.json'),
      // 브라우저를 여는 대신 아무 일도 하지 않는다.
      BROWSER: 'true',
    };
    const npm = (args) => run('npm', args, { env, cwd: work, shell: WINDOWS });

    const printed = await npm(['exec', '--yes', '--', 'automatics', '--version']);
    if (!printed.startsWith('autoetl ')) fail(`npx automatics --version: ${printed}`);

    const locked = path.join(work, 'locked');
    cpSync(path.join(folder, 'locked'), locked, { recursive: true });
    const inLocked = (args) => run('npm', args, { env, cwd: locked, shell: WINDOWS });
    await inLocked(['ci', '--ignore-scripts']);
    const same = await inLocked(['exec', '--no', '--', 'automatics', '--version']);
    if (same !== printed) fail(`npm ci로 설치한 automatics --version: ${same}`);

    await npm(['install', '--global', 'automatics']);
    const modules = (await npm(['root', '--global'])).trim();
    const launcher = path.join(modules, 'automatics', 'bin', 'run.js');
    const automatics = (...args) => run(process.execPath, [launcher, ...args], { env, cwd: work });

    const report = JSON.parse(await automatics('doctor', '--json'));
    const broken = report.checks.filter((c) => c.category === 'core_parser' && !c.available);
    if (broken.length > 0) fail(`읽지 못하는 형식이 있다: ${JSON.stringify(broken)}`);

    for (const engine of ['sqlite', 'duckdb']) {
      await automatics('load', sample('orders.csv'), '--db', `orders.${engine}`, '--engine', engine);
    }
    for (const name of ['records-rules.docx', 'support-report.pdf']) {
      await automatics('parse', sample(name), '--out', `parsed-${name}`);
    }

    // AI 모델에 https로 물을 때 쓰는 인증서를 이 컴퓨터에서 찾는지 본다.
    const platform = `@automatics/${process.platform}-${process.arch}`;
    const manifest = createRequire(launcher).resolve(`${platform}/package.json`);
    const python = path.join(manifest, '../python', WINDOWS ? 'python.exe' : 'bin/python3.13');
    const https = "from urllib.request import urlopen; urlopen('https://registry.npmjs.org/')";
    await run(python, ['-I', '-c', https], { env, cwd: work });

    await checkScreen(launcher, env);
    console.log(`automatics ${registry.version}: ${process.platform}-${process.arch}에서 돈다.`);
  } finally {
    registry.close();
    rmSync(work, { recursive: true, force: true, maxRetries: 5, retryDelay: 1000 });
  }
}

await check(path.resolve(process.argv[2] ?? 'npm-dist'));
