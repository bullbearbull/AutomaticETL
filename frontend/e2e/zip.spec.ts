import { readFile } from 'node:fs/promises';
import type { Page, Response } from '@playwright/test';
import { buttonCopy, errorCopy, workspaceCopy } from '../src/copy/common.ts';
import { exportCopy, quoted, rereadCopy, statusText, unitCopy } from '../src/features/extract/copy.ts';
import { openWithDocx, parseThroughApi, statusLine } from './support/app.ts';
import { docxFile, DROP_DOCX_NAME } from './support/docx.ts';
import { expect, test } from './support/fixtures.ts';

/** How many ZIPs the server keeps (`_MAX_CACHED_BUNDLES` in server.py). */
const SERVER_KEEPS_ZIPS = 10;

function zipResponse(page: Page): Promise<Response> {
  return page.waitForResponse((response) => new URL(response.url()).pathname.startsWith('/api/download/'));
}

/** The file name in a Content-Disposition header: `filename*` (RFC 5987) first, then `filename`. */
function dispositionName(header: string | undefined): string {
  const extended = /filename\*=UTF-8''([^;]+)/i.exec(header ?? '');
  if (extended?.[1]) return decodeURIComponent(extended[1].trim());
  const plain = /filename="([^"]*)"/i.exec(header ?? '');
  return plain?.[1] ?? '';
}

test('[ZIP으로 저장하기] saves the ZIP under the name the server gives', async ({ page }) => {
  await page.clock.install();
  await openWithDocx(page);

  const response = zipResponse(page);
  const download = page.waitForEvent('download');
  await page.getByRole('button', { name: exportCopy.saveZip }).click();

  expect((await response).status()).toBe(200);
  const serverName = dispositionName((await response).headers()['content-disposition']);
  expect(serverName).toMatch(/\.zip$/);
  expect((await download).suggestedFilename()).toBe(serverName);

  const saved = await readFile(await (await download).path());
  expect(saved.subarray(0, 4)).toEqual(Buffer.from([0x50, 0x4b, 0x03, 0x04]));
  await expect(statusLine(page, exportCopy.saveStarted(serverName))).toBeVisible();

  // The folded file-name list opens to show actual files inside the ZIP.
  const detailsToggle = page.getByRole('button', { name: exportCopy.zipFilesSummary });
  await expect(detailsToggle).toHaveAttribute('aria-expanded', 'false');
  await detailsToggle.click();
  await expect(detailsToggle).toHaveAttribute('aria-expanded', 'true');
  await expect(page.getByText('document.md')).toBeVisible();
  await expect(page.getByText('parsed.json')).toBeVisible();

  // Save notice stays visible past MESSAGE_MS (6s) instead of disappearing.
  await page.clock.fastForward(6500);
  await expect(statusLine(page, exportCopy.saveStarted(serverName))).toBeVisible();
});

test('a ZIP the server has dropped offers [다시 읽기] and saves nothing', async ({ page, request }) => {
  await openWithDocx(page);

  // Other reads push the shown result's ZIP out of the server's cache.
  for (let index = 0; index < SERVER_KEEPS_ZIPS; index += 1) {
    await parseThroughApi(request, docxFile(`other-${index}.docx`));
  }

  let downloads = 0;
  page.on('download', () => {
    downloads += 1;
  });
  const response = zipResponse(page);
  await page.getByRole('button', { name: exportCopy.saveZip }).click();
  expect((await response).status()).toBe(404);

  await expect(page.getByText(exportCopy.expired)).toBeVisible();
  // The pressed button becomes [다시 읽기] and keeps focus.
  await expect(page.getByRole('button', { name: rereadCopy.button, exact: true })).toBeFocused();
  await expect(statusLine(page, exportCopy.zipMissing)).toBeVisible();
  await expect(page.getByRole('button', { name: exportCopy.saveZip })).toHaveCount(0);
  // The save message for any file name: its text after the quoted name.
  const savedTail = exportCopy.saveStarted('').slice(quoted('').length);
  await expect(statusLine(page, savedTail)).toHaveCount(0);
  expect(downloads).toBe(0);
});

test('a server error when saving Extract ZIP shows an ErrorNotice with retry and updates status', async ({
  page,
}) => {
  await openWithDocx(page);

  let failOnce = true;
  await page.route('**/api/download/*', async (route) => {
    if (failOnce) {
      failOnce = false;
      await route.fulfill({
        status: 500,
        contentType: 'application/json',
        body: JSON.stringify({ error: '일시적 ZIP 생성 오류' }),
      });
      return;
    }
    await route.continue();
  });

  await page.getByRole('button', { name: exportCopy.saveZip }).click();
  await expect(page.getByRole('alert').getByText(errorCopy.server.what)).toBeVisible();
  await expect(statusLine(page, exportCopy.zipFailedStatus)).toBeVisible();

  // Adding and switching to another file and returning keeps both the error notice and status line in sync.
  const chooser = page.waitForEvent('filechooser');
  await page.getByRole('button', { name: buttonCopy.addFiles }).click();
  await (await chooser).setFiles([docxFile(DROP_DOCX_NAME)]);
  const list = page.getByRole('region', { name: workspaceCopy.list, exact: true });
  await expect(list.getByRole('option')).toHaveCount(2);
  // Wait for the newly added file to finish reading and auto-switch so auto-selection does not race the switch-back check.
  await expect(list.getByRole('option', { name: new RegExp(DROP_DOCX_NAME) })).toContainText(unitCopy.page.count(1), {
    timeout: 15_000,
  });
  await expect(statusLine(page, statusText.autoSwitchedTail)).toBeVisible();
  await expect(page.getByRole('alert')).toHaveCount(0);
  await list.getByRole('option').first().click();
  await expect(page.getByRole('alert').getByText(errorCopy.server.what)).toBeVisible();
  await expect(statusLine(page, exportCopy.zipFailedStatus)).toBeVisible();

  const download = page.waitForEvent('download');
  await page.getByRole('alert').getByRole('button', { name: exportCopy.zipFailedRetry }).click();
  await download;
  await expect(page.getByRole('alert')).toHaveCount(0);
});
