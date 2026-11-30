import type { Dialog, Page } from '@playwright/test';
import { appCopy, tabErrorCopy, tabLabels } from '../src/copy/common.ts';
import { startCopy as databaseStartCopy } from '../src/features/database/copy.ts';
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
    // A browser shows `beforeunload` only after the user has interacted with
    // the page at least once. Without an interaction here, a reload would ask
    // nothing even if the page always attached its listener, so click another
    // tab and come back first; neither adds a file.
    const tabList = page.getByRole('tablist', { name: appCopy.tabListLabel });
    await tabList.getByRole('tab', { name: tabLabels.database }).click();
    // The database tab must really open. A tab that failed to load reports
    // `false`, so an implementation that always attaches the `beforeunload`
    // listener would still pass the reload check below.
    const databasePanel = page.getByRole('tabpanel', { name: tabLabels.database, exact: true });
    await expect(databasePanel.getByRole('heading', { level: 2, name: databaseStartCopy.title })).toBeVisible();
    await expect(page.getByText(tabErrorCopy.notice.what)).toHaveCount(0);
    await tabList.getByRole('tab', { name: tabLabels.extract }).click();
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
