import { defineConfig, devices } from '@playwright/test';

/**
 * Browser tests for the in-browser demo. They open the built demo
 * (dist-demo/, from `npm run demo:wheels` and `npm run build:demo`) through
 * `vite preview`. The engine worker downloads Pyodide from its CDN, so these
 * tests need the internet.
 */

export const DEMO_PORT = 4180;
export const DEMO_ORIGIN = `http://127.0.0.1:${DEMO_PORT}`;

// Chromium does not read HTTPS_PROXY. Behind a proxy, pass it on for the CDN
// and keep the preview server direct.
const proxyServer = process.env.HTTPS_PROXY ?? process.env.https_proxy;

export default defineConfig({
  testDir: './e2e-demo',
  workers: 1,
  fullyParallel: false,
  retries: 0,
  forbidOnly: !!process.env.CI,
  // The first test waits for the engine to download and start.
  timeout: 240_000,
  reporter: [['list'], ['html', { open: 'never', outputFolder: 'playwright-report' }]],
  use: {
    baseURL: DEMO_ORIGIN,
    trace: 'off',
    locale: 'ko-KR',
    acceptDownloads: true,
    ...(proxyServer ? { proxy: { server: proxyServer, bypass: '127.0.0.1,localhost' } } : {}),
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
