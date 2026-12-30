import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig, mergeConfig, type Plugin } from 'vite';
import appConfig from './vite.config.ts';

/**
 * The in-browser demo (`npm run build:demo`): the same screen as `/next/`,
 * built from demo.html into dist-demo/ for a static host such as GitHub
 * Pages, with the site's install page (install.html) beside it. Run
 * `npm run demo:wheels` and `npm run demo:ocr` first: they put the engine
 * files (Pyodide and the Python wheels) into demo-public/py/ and the scan
 * reading files (ONNX Runtime Web, pdf.js and the OCR models) into
 * demo-public/ocr/, so the built demo needs no other site.
 */

const here = path.dirname(fileURLToPath(import.meta.url));
const OUT_DIR = path.join(here, 'dist-demo');
const REQUIRED_FILES = [
  { file: path.join(here, 'demo-public', 'py', 'manifest.json'), command: 'npm run demo:wheels' },
  { file: path.join(here, 'demo-public', 'ocr', 'manifest.json'), command: 'npm run demo:ocr' },
];

/**
 * Like the server's header for `/next/` (src/autoetl/ui/static_files.py),
 * plus what the engine worker needs. Only the built page gets it: the dev
 * server needs an inline script. The engine worker's code is built into the
 * page and started from a blob (see src/demo/main.tsx), so it runs under this
 * policy too and `connect-src` keeps it on this site. `'wasm-unsafe-eval'`
 * lets Pyodide compile its WebAssembly; JavaScript `eval` stays off.
 * `worker-src` allows blob workers only: a worker started from a file of this
 * site would take that file's (empty) policy instead, so neither the page nor
 * the engine may start one.
 */
const CONTENT_SECURITY_POLICY = [
  "default-src 'self'",
  "script-src 'self' 'wasm-unsafe-eval'",
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data:",
  "connect-src 'self'",
  "worker-src blob:",
  "object-src 'none'",
  "base-uri 'none'",
  "form-action 'self'",
].join('; ');

/**
 * Stops the build at once when the engine or scan reading files are missing,
 * instead of shipping a demo that cannot start or cannot read scans.
 */
function requireEngineFiles(): Plugin {
  return {
    name: 'demo-require-engine-files',
    apply: 'build',
    buildStart() {
      for (const { file, command } of REQUIRED_FILES) {
        if (!fs.existsSync(file)) this.error(`${file} is missing. Run \`${command}\` first.`);
      }
    },
  };
}

/** Adds the practice files of the start screens (public/samples/), which the app gets from its own public folder. */
function sharedSamples(): Plugin {
  const folder = path.join(here, 'public', 'samples');
  return {
    name: 'demo-shared-samples',
    apply: 'build',
    generateBundle() {
      for (const name of fs.readdirSync(folder)) {
        this.emitFile({ type: 'asset', fileName: `samples/${name}`, source: fs.readFileSync(path.join(folder, name)) });
      }
    },
  };
}

/** Adds the policy and a no-referrer rule to the built pages, and names the demo index.html. */
function demoPage(): Plugin {
  const charset = '<meta charset="UTF-8" />';
  return {
    name: 'demo-page',
    apply: 'build',
    transformIndexHtml(html) {
      if (!html.includes(charset)) throw new Error(`demo.html and install.html must start their head with ${charset}`);
      // Right after the charset, so the policy covers every script and stylesheet below it.
      return html.replace(
        charset,
        `${charset}\n    <meta http-equiv="Content-Security-Policy" content="${CONTENT_SECURITY_POLICY}" />` +
          '\n    <meta name="referrer" content="no-referrer" />',
      );
    },
    closeBundle() {
      const page = path.join(OUT_DIR, 'demo.html');
      if (fs.existsSync(page)) fs.renameSync(page, path.join(OUT_DIR, 'index.html'));
    },
  };
}

export default mergeConfig(
  appConfig,
  defineConfig({
    // Relative addresses, so the demo works under any folder (for example /AutomaticETL/).
    base: './',
    publicDir: 'demo-public',
    plugins: [requireEngineFiles(), sharedSamples(), demoPage()],
    // A module worker; main.tsx builds it into the page (`?worker&inline`).
    worker: { format: 'es' },
    build: {
      outDir: OUT_DIR,
      emptyOutDir: true,
      rolldownOptions: { input: [path.join(here, 'demo.html'), path.join(here, 'install.html')] },
    },
  }),
);
