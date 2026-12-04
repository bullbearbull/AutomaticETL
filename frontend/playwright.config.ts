import { randomUUID } from 'node:crypto';
import { mkdirSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { defineConfig, devices } from '@playwright/test';
import { ORIGIN, PORT } from './e2e/support/server.ts';

/**
 * Browser tests against the real local server (`autoetl ui`), which serves
 * the built screen from src/autoetl/ui/static/ at /next/. Run
 * `npm run build` first so the server has the current build.
 */

// One token for this run: the server only accepts requests that carry it, and
// the browser sends it on every request (see use.extraHTTPHeaders). The
// readiness check is an exception: Playwright probes `webServer.url` without
// these headers and treats 401 as ready.
//
// Playwright loads this config once in the main process and again in every
// worker. Calling randomUUID() directly would give the server and the workers
// different tokens, so the first load stores the token in the environment and
// later loads reuse it: workers inherit the main process's environment, and
// `webServer.env` is built from the same value in the process that starts the
// server.
process.env.AUTOETL_E2E_TOKEN ??= process.env.AUTOETL_UI_TOKEN ?? randomUUID();
const ACCESS_TOKEN = process.env.AUTOETL_E2E_TOKEN;

// The server keeps the DB tab's file history under the user's real history
// folder by default, so files one test stores would show up in the next one.
// Point the server at a fresh folder for this run instead; fixtures.ts empties
// it before every test through the history API.
//
// The folder is created once, like the token: the main process builds the
// server environment and the workers inherit it from `process.env`.
function historyFolder(): string {
  if (process.env.AUTOETL_HISTORY_DIR) return process.env.AUTOETL_HISTORY_DIR;
  const folder = join(tmpdir(), `autoetl-e2e-history-${randomUUID()}`);
  mkdirSync(folder, { recursive: true });
  process.env.AUTOETL_HISTORY_DIR = folder;
  return folder;
}
const HISTORY_DIR = historyFolder();

export default defineConfig({
  testDir: './e2e',
  // The server keeps the last 10 ZIPs for all clients, so tests run one at a time.
  workers: 1,
  fullyParallel: false,
  retries: 0,
  forbidOnly: !!process.env.CI,
  reporter: [['list'], ['html', { open: 'never', outputFolder: 'playwright-report' }]],
  use: {
    baseURL: ORIGIN,
    trace: 'off',
    locale: 'ko-KR',
    // Every request from the page passes the server's access check.
    extraHTTPHeaders: { 'X-AutoETL-Token': ACCESS_TOKEN },
    // On Linux, Chromium encodes file names with the locale's character set.
    // In a C/POSIX locale a Korean download name falls back to "download",
    // so give the browser a UTF-8 character type, as a desktop session has.
    ...(process.platform === 'linux' ? { launchOptions: { env: { ...process.env, LC_CTYPE: 'C.UTF-8' } } } : {}),
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
  webServer: {
    command: `uv run --frozen autoetl ui --port ${PORT} --no-browser`,
    cwd: '..',
    url: `${ORIGIN}/next/`,
    // Always start a server with the fresh history folder above. A server left
    // running on this port would keep the user's real history, and the history
    // reset before each test would empty it; Playwright refuses instead.
    reuseExistingServer: false,
    timeout: 180_000,
    stdout: 'pipe',
    stderr: 'pipe',
    // The server prints Korean. Keep its output UTF-8 whatever the locale.
    env: {
      LANG: 'C.UTF-8',
      PYTHONIOENCODING: 'utf-8',
      AUTOETL_UI_TOKEN: ACCESS_TOKEN,
      AUTOETL_HISTORY_DIR: HISTORY_DIR,
    },
  },
});
