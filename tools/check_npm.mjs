// npm 묶음이 이 컴퓨터에서 도는지 본다.
//
//     node tools/check_npm.mjs npm-dist
//
// `tools/build_npm.py`가 만든 .tgz를 이 컴퓨터 안에만 있는 시험용 npm 저장소로 보여 주고,
// 사용자가 하는 대로 `npx automatics`와 `npm install -g automatics`를 해 본다. 그래서 npm이 이
// 컴퓨터에 맞는 묶음을 고르는 것까지 확인된다. 올린 뒤의 확인에 쓰는 `npm-dist/locked`로도
// 설치해 본다. Node의 기본 모듈만 쓴다.
import { spawn, spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { cpSync, mkdtempSync, readFileSync, readdirSync, rmSync } from 'node:fs';
import { createServer } from 'node:http';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { gunzipSync } from 'node:zlib';

const WINDOWS = process.platform === 'win32';
const WAIT_MS = 120_000;
const SAMPLES = path.join(import.meta.dirname, '../frontend/public/samples');
const sample = (name) => path.join(SAMPLES, name);

function fail(message) {
  throw new Error(message);
}

/** .tgz 안의 package/package.json. tar의 머리글 512바이트에 이름과 8진수 크기가 있다. */
function readManifest(tgz) {
  const tar = gunzipSync(tgz);
  let offset = 0;
  while (offset + 512 <= tar.length) {
    const name = tar.toString('utf8', offset, offset + 100).split('\0', 1)[0];
    const size = Number.parseInt(tar.toString('ascii', offset + 124, offset + 136), 8) || 0;
    if (name === 'package/package.json') {
      return JSON.parse(tar.toString('utf8', offset + 512, offset + 512 + size));
    }
    offset += 512 + Math.ceil(size / 512) * 512;
  }
  return fail('package.json이 없다');
}

/** `folder`의 .tgz를 보여 주는 읽기 전용 npm 저장소를 연다. */
async function openRegistry(folder) {
  const packages = new Map();
  const files = new Map();
  for (const file of readdirSync(folder).filter((name) => name.endsWith('.tgz'))) {
    const tgz = readFileSync(path.join(folder, file));
    const manifest = readManifest(tgz);
    const integrity = `sha512-${createHash('sha512').update(tgz).digest('base64')}`;
    const base = path.posix.basename(manifest.name);
    const tarball = `/${manifest.name}/-/${base}-${manifest.version}.tgz`;
    files.set(tarball, tgz);
    packages.set(`/${manifest.name}`, { manifest, tarball, integrity });
  }
  const server = createServer((request, response) => {
    const url = decodeURIComponent(request.url);
    const found = packages.get(url);
    if (files.has(url)) {
      response.end(files.get(url));
    } else if (found) {
      const { manifest, integrity } = found;
      const tarball = `http://127.0.0.1:${server.address().port}${found.tarball}`;
      response.setHeader('content-type', 'application/json');
      response.end(
        JSON.stringify({
          name: manifest.name,
          'dist-tags': { latest: manifest.version },
          versions: { [manifest.version]: { ...manifest, dist: { tarball, integrity } } },
        }),
      );
    } else {
      response.statusCode = 404;
      response.end('{}');
    }
  });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const launcher = packages.get('/automatics') ?? fail('automatics 묶음이 없다');
  return {
    version: launcher.manifest.version,
    names: [...packages.keys()].map((name) => name.slice(1)),
    wanted: Object.keys(launcher.manifest.optionalDependencies),
    url: `http://127.0.0.1:${server.address().port}`,
    close: () => server.close(),
  };
}

/** 이 스크립트의 시험용 저장소도 답해야 하므로 끝나기를 비동기로 기다린다. */
function run(command, args, options = {}) {
  return new Promise((resolve, reject) => {
    const child = spawn(command, args, { ...options, stdio: ['ignore', 'pipe', 'pipe'] });
    let stdout = '';
    let stderr = '';
    child.stdout.setEncoding('utf8').on('data', (text) => (stdout += text));
    child.stderr.setEncoding('utf8').on('data', (text) => (stderr += text));
    child.on('error', reject);
    child.on('close', (code) => {
      if (code === 0) resolve(stdout);
      else reject(new Error(`${path.basename(command)} ${args.join(' ')}: ${code}\n${stderr}`));
    });
  });
}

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
      ...process.env,
      npm_config_registry: registry.url,
      npm_config_cache: path.join(work, 'cache'),
      npm_config_prefix: path.join(work, 'global'),
      npm_config_update_notifier: 'false',
      npm_config_audit: 'false',
      npm_config_fund: 'false',
      AUTOETL_HISTORY_DIR: path.join(work, 'history'),
      AUTOETL_MASKING_KEY_FILE: path.join(work, 'masking_key.json'),
      // 브라우저를 여는 대신 아무 일도 하지 않는다.
      BROWSER: 'true',
      NO_PROXY: '127.0.0.1',
      no_proxy: '127.0.0.1',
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
