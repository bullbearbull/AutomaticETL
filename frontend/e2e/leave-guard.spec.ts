import type { Dialog, Page } from '@playwright/test';
import { startCopy } from '../src/features/extract/copy.ts';
import { expectDocxRead, pickFile } from './support/app.ts';
import { DOCX_NAME, docxFile } from './support/docx.ts';
import { expect, test } from './support/fixtures.ts';
import { APP_PATH } from './support/server.ts';

/**
 * Reloads the page, collecting the leave confirmations the browser showed as
 * `beforeunload` dialogs. Each dialog is accepted so the reload goes on.
 * Every test here opens its own page, so the fixture's automatic answer (for
 * the shared `page`) is not in the way.
 */
async function reloadAndCountDialogs(page: Page): Promise<Dialog[]> {
  const seen: Dialog[] = [];
  page.on('dialog', (dialog) => {
    if (dialog.type() === 'beforeunload') seen.push(dialog);
    void dialog.accept();
  });
  await page.reload();
  return seen;
}

test('nothing was read yet: reloading asks nothing', async ({ browser }) => {
  const page = await browser.newPage({ locale: 'ko-KR' });
  try {
    await page.goto(APP_PATH);
    await expect(page.getByRole('heading', { level: 2, name: startCopy.title })).toBeVisible();
    expect(await reloadAndCountDialogs(page)).toEqual([]);
  } finally {
    await page.close();
  }
});

test('a file is read: reloading asks before the screen and its result are lost', async ({ browser }) => {
  const page = await browser.newPage({ locale: 'ko-KR' });
  try {
    await page.goto(APP_PATH);
    await expect(page.getByRole('heading', { level: 2, name: startCopy.title })).toBeVisible();
    await pickFile(page, docxFile(DOCX_NAME));
    await expectDocxRead(page);
    expect(await reloadAndCountDialogs(page)).toHaveLength(1);
  } finally {
    if (!page.isClosed()) await page.close({ runBeforeUnload: false });
  }
});
