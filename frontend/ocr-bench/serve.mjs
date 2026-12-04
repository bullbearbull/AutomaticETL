#!/usr/bin/env node
/**
 * Serves the test page on this computer only (127.0.0.1), under the same
 * Content-Security-Policy as the in-browser demo, so a run here also shows
 * whether ONNX Runtime works inside the demo's rules.
 *
 *   node frontend/ocr-bench/serve.mjs            # http://127.0.0.1:8765/
 *   node frontend/ocr-bench/serve.mjs --isolated # also COOP/COEP: several threads
 *
 * --isolated sends the headers that let WebAssembly use several threads.
 * GitHub Pages cannot send them, so the demo itself runs on one thread.
 */
import { createReadStream } from 'node:fs';
import { stat } from 'node:fs/promises';
import { createServer } from 'node:http';
import { dirname, extname, join, normalize, sep } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = dirname(fileURLToPath(import.meta.url));

const TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.wasm': 'application/wasm',
  '.onnx': 'application/octet-stream',
  '.pdf': 'application/pdf',
  '.txt': 'text/plain; charset=utf-8',
  // pdf.js character maps for PDFs whose fonts are not embedded.
  '.bcmap': 'application/octet-stream',
};

/** The demo's policy (vite.demo.config.ts); --isolated adds file workers for threads. */
function policy(isolated) {
  return [
    "default-src 'self'",
    "script-src 'self' 'wasm-unsafe-eval'",
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: blob:",
    "connect-src 'self'",
    isolated ? "worker-src 'self' blob:" : 'worker-src blob:',
    "object-src 'none'",
    "base-uri 'none'",
    "form-action 'self'",
  ].join('; ');
}

export function startServer({ port = 8765, isolated = false } = {}) {
  const server = createServer(async (request, response) => {
    const path = decodeURIComponent(new URL(request.url ?? '/', 'http://localhost').pathname);
    const file = normalize(join(ROOT, path.endsWith('/') ? `${path}index.html` : path));
    const type = TYPES[extname(file)];
    if (!file.startsWith(ROOT + sep) || !type || request.method !== 'GET') {
      response.writeHead(404).end();
      return;
    }
    try {
      const info = await stat(file);
      response.writeHead(200, {
        'Content-Type': type,
        'Content-Length': info.size,
        'Content-Security-Policy': policy(isolated),
        'Cache-Control': 'no-store',
        ...(isolated ? { 'Cross-Origin-Opener-Policy': 'same-origin', 'Cross-Origin-Embedder-Policy': 'require-corp' } : {}),
      });
      createReadStream(file).pipe(response);
    } catch {
      response.writeHead(404).end();
    }
  });
  return new Promise((resolve) => server.listen(port, '127.0.0.1', () => resolve(server)));
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const isolated = process.argv.includes('--isolated');
  const portArg = process.argv.find((arg) => arg.startsWith('--port='));
  const port = portArg ? Number(portArg.slice('--port='.length)) : 8765;
  await startServer({ port, isolated });
  console.log(`http://127.0.0.1:${port}/  (끄려면 Ctrl+C)`);
}
