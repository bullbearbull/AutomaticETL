/**
 * The demo site's install page (install.html): it explains how to install,
 * copies the install command, starts no engine, and leads to and from the
 * demo.
 */
import { expect, test } from '@playwright/test';
import { expectNoAxeViolations } from '../e2e/support/axe.ts';
import { demoCopy } from '../src/demo/copy.ts';
import { installCopy } from '../src/demo/install/copy.ts';
import { OPEN_SCREEN_COMMAND, PIP_INSTALL_COMMAND } from '../src/demo/install/installers.ts';
import { DEMO_ORIGIN } from '../playwright.demo.config.ts';

test('the install page explains installing, copies the command and leads to and from the demo', async ({ browser }) => {
  const context = await browser.newContext({ permissions: ['clipboard-read', 'clipboard-write'] });
  const page = await context.newPage();
  const problems: string[] = [];
  const requested: string[] = [];
  page.on('pageerror', (error) => problems.push(`pageerror: ${error.message}`));
  page.on('console', (message) => {
    if (message.type() === 'error') problems.push(`console: ${message.text()}`);
  });
  page.on('request', (request) => requested.push(request.url()));
  await page.addInitScript(() => {
    document.addEventListener('securitypolicyviolation', (event) => {
      console.error(`CSP violation: ${event.violatedDirective} ${event.blockedURI}`);
    });
  });

  await page.goto('/install.html');
  await expect(page).toHaveTitle(installCopy.documentTitle);
  await expect(page.getByRole('heading', { level: 1, name: installCopy.title })).toBeVisible();
  // No installer yet: the page says so instead of offering a file that is not there.
  await expect(page.getByText(installCopy.installers.coming)).toBeVisible();
  await expect(page.getByRole('link', { name: installCopy.installers.download.mac })).toHaveCount(0);
  await expect(page.getByRole('table', { name: installCopy.compare.caption })).toBeVisible();
  const policy = await page.locator('meta[http-equiv="Content-Security-Policy"]').getAttribute('content');
  expect(policy).toContain("script-src 'self' 'wasm-unsafe-eval';");

  await page.getByRole('button', { name: `${installCopy.now.install}: ${installCopy.now.copy}` }).click();
  await expect(page.getByText(installCopy.now.copied)).toBeVisible();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(PIP_INSTALL_COMMAND);
  await page.getByRole('button', { name: `${installCopy.now.open}: ${installCopy.now.copy}` }).click();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(OPEN_SCREEN_COMMAND);

  await expectNoAxeViolations(page);
  // A plain page: it neither starts the engine nor reaches another site.
  expect(requested.filter((url) => url.includes('/py/'))).toEqual([]);
  expect(requested.filter((url) => !url.startsWith(`${DEMO_ORIGIN}/`) && !url.startsWith('data:'))).toEqual([]);
  expect(problems).toEqual([]);

  await page.getByRole('link', { name: installCopy.tryFirst.link }).click();
  // The demo page itself; the screen then adds its tab to the address (#extract).
  await expect(page).toHaveURL((url) => url.origin === DEMO_ORIGIN && url.pathname === '/');
  const banner = page.getByRole('region', { name: demoCopy.regionLabel });
  await expect(banner).toBeVisible();
  await banner.getByRole('link', { name: demoCopy.install }).click();
  await expect(page).toHaveURL(`${DEMO_ORIGIN}/install.html`);
  await context.close();
});

test('the copy buttons say how to copy by hand when the browser gives no clipboard', async ({ page }) => {
  // On a plain-HTTP page that is not localhost, browsers leave out navigator.clipboard.
  const problems: string[] = [];
  page.on('pageerror', (error) => problems.push(`pageerror: ${error.message}`));
  await page.addInitScript(() => {
    Object.defineProperty(Navigator.prototype, 'clipboard', { configurable: true, get: () => undefined });
  });
  await page.goto('/install.html');
  await page.getByRole('button', { name: `${installCopy.now.install}: ${installCopy.now.copy}` }).click();
  await expect(page.getByText(installCopy.now.copyFailed)).toBeVisible();
  expect(problems).toEqual([]);
});
