// 만든 npm 묶음을 이 컴퓨터 안에서만 보여 주는 시험용 저장소. Node의 기본 모듈만 쓴다.
import { spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import { readFileSync, readdirSync } from 'node:fs';
import { createServer } from 'node:http';
import path from 'node:path';
import { gunzipSync } from 'node:zlib';

export const WINDOWS = process.platform === 'win32';

export function fail(message) {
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
export async function openRegistry(folder) {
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

/** 명령을 돌려 적은 글을 돌려준다. 시험용 저장소도 답해야 하므로 비동기로 기다린다. */
export function run(command, args, options = {}) {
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

/** npm이 시험용 저장소와 `work` 폴더만 쓰게 하는 환경변수. */
export function npmEnv(registry, work) {
  return {
    ...process.env,
    npm_config_registry: registry.url,
    npm_config_cache: path.join(work, 'cache'),
    npm_config_prefix: path.join(work, 'global'),
    npm_config_update_notifier: 'false',
    npm_config_audit: 'false',
    npm_config_fund: 'false',
    NO_PROXY: '127.0.0.1',
    no_proxy: '127.0.0.1',
  };
}
