import { defineConfig, devices } from '@playwright/test';

/**
 * Browser tests for the in-browser demo. They open the built demo
 * (dist-demo/, from `npm run demo:wheels` and `npm run build:demo`) through
 * `vite preview`. Everything the demo loads, Pyodide included, comes from
 * that server, so the browser needs no internet and no proxy.
 */

export const DEMO_PORT = 4180;
export const DEMO_ORIGIN = `http://127.0.0.1:${DEMO_PORT}`;

export default defineConfig({
  testDir: './e2e-demo',
  workers: 1,
  fullyParallel: false,
  retries: 0,
  forbidOnly: !!process.env.CI,
  // The first test waits for the engine to load and start.
  timeout: 240_000,
  reporter: [['list'], ['html', { open: 'never', outputFolder: 'playwright-report' }]],
  use: {
    baseURL: DEMO_ORIGIN,
    trace: 'off',
    locale: 'ko-KR',
    acceptDownloads: true,
    // See playwright.config.ts: Korean download names need a UTF-8 locale on Linux.
    ...(process.platform === 'linux' ? { launchOptions: { env: { ...process.env, LC_CTYPE: 'C.UTF-8' } } } : {}),
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
  webServer: {
    command: `npx vite preview --config vite.demo.config.ts --port ${DEMO_PORT} --strictPort --host 127.0.0.1`,
    url: `${DEMO_ORIGIN}/`,
    reuseExistingServer: !process.env.CI,
    timeout: 60_000,
  },
});
