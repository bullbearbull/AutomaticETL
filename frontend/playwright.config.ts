import { randomUUID } from 'node:crypto';
import { defineConfig, devices } from '@playwright/test';
import { ORIGIN, PORT } from './e2e/support/server.ts';

/**
 * Browser tests against the real local server (`autoetl ui`), which serves
 * the built screen from src/autoetl/ui/static/ at /next/. Run
 * `npm run build` first so the server has the current build.
 */

// One token for this run: the server only accepts requests that carry it, so
// the readiness check and the browser both send it (see use.extraHTTPHeaders).
const ACCESS_TOKEN = randomUUID();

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
    reuseExistingServer: !process.env.CI,
    timeout: 180_000,
    stdout: 'pipe',
    stderr: 'pipe',
    // The server prints Korean. Keep its output UTF-8 whatever the locale.
    env: {
      LANG: 'C.UTF-8',
      PYTHONIOENCODING: 'utf-8',
      AUTOETL_UI_TOKEN: ACCESS_TOKEN,
    },
  },
});
