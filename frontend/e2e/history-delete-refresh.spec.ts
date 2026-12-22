import type { Locator, Page } from '@playwright/test';
import { appCopy, buttonCopy, tabLabels } from '../src/copy/common.ts';
import { fileHistoryCopy } from '../src/copy/fileHistory.ts';
import { startCopy as databaseStartCopy } from '../src/features/database/copy.ts';
import { startCopy as extractStartCopy } from '../src/features/extract/copy.ts';
import { startCopy as searchStartCopy } from '../src/features/search/copy.ts';
import { historyStorageCopy } from '../src/features/settings/historyStorageCopy.ts';
import { openApp, tabPanel, type FilePayload } from './support/app.ts';
import { linesDocxFile } from './support/docx.ts';
import { expect, test } from './support/fixtures.ts';

const CSV_NAME = 'report.csv';
const EARLIER_CSV: FilePayload = {
  name: CSV_NAME,
  mimeType: 'text/csv',
  buffer: Buffer.from('id,note\n1,first\n', 'utf-8'),
};
const LATER_CSV: FilePayload = {
  name: CSV_NAME,
  mimeType: 'text/csv',
  buffer: Buffer.from('id,note\n1,first\n2,second\n', 'utf-8'),
};
const DOC_NAME = '보관_규정.docx';
const DOC = linesDocxFile(DOC_NAME, ['보관 규정', '자료는 3년 동안 보관한다.']);

async function openTab(page: Page, label: string): Promise<Locator> {
  const tabList = page.getByRole('tablist', { name: appCopy.tabListLabel });
  await tabList.getByRole('tab', { name: label }).click();
  return tabPanel(page, label);
}

/** Picks one file in `panel` and waits until the server stored it. */
async function pick(page: Page, panel: Locator, file: FilePayload, button: string): Promise<void> {
  const stored = page.waitForResponse((response) => new URL(response.url()).pathname === '/api/history/add');
  const chooser = page.waitForEvent('filechooser');
  await panel.getByRole('button', { name: button }).click();
  await (await chooser).setFiles([file]);
  expect((await stored).ok()).toBe(true);
}

function historySection(page: Page): Locator {
  return tabPanel(page, tabLabels.settings).getByRole('region', {
    name: historyStorageCopy.heading,
    exact: true,
  });
}

/** Deletes every stored version from the settings tab. */
async function deleteAllInSettings(page: Page): Promise<void> {
  await openTab(page, tabLabels.settings);
  const section = historySection(page);
  const deleteAll = section.getByRole('button', { name: historyStorageCopy.deleteAllButton, exact: true });
  await expect(deleteAll).toBeEnabled();
  await deleteAll.click();
  const cleared = page.waitForResponse(
    (response) => new URL(response.url()).pathname === '/api/history/delete-all',
  );
  await page
    .getByRole('alertdialog')
    .getByRole('button', { name: historyStorageCopy.deleteAll.confirm, exact: true })
    .click();
  expect((await cleared).ok()).toBe(true);
  await expect(section.getByText(historyStorageCopy.empty)).toBeVisible();
}

test('the DB tab drops a version the settings tab deleted, and every file after 모두 지우기', async ({
  page,
}) => {
  await openApp(page);
  const panel = await openTab(page, tabLabels.database);
  await expect(panel.getByRole('heading', { level: 2, name: databaseStartCopy.title })).toBeVisible();
  await pick(page, panel, EARLIER_CSV, buttonCopy.pickFiles);
  await pick(page, panel, LATER_CSV, buttonCopy.addFiles);
  await expect(panel.getByRole('button', { name: /DB 파일로 저장/ })).toBeVisible({ timeout: 20_000 });
  const row = panel.locator('[data-file-history-row]');
  await expect(row.getByRole('button', { name: fileHistoryCopy.expandLabel(CSV_NAME, 2) })).toBeVisible();

  // Delete the earlier version only (the list shows the newest first).
  await openTab(page, tabLabels.settings);
  const section = historySection(page);
  const versions = section.locator('[data-history-storage-version]');
  await expect(versions).toHaveCount(2);
  await versions.nth(1).getByRole('button').click();
  const deleted = page.waitForResponse((response) => new URL(response.url()).pathname === '/api/history/delete');
  await page
    .getByRole('alertdialog')
    .getByRole('button', { name: historyStorageCopy.deleteVersion.confirm, exact: true })
    .click();
  expect((await deleted).ok()).toBe(true);
  await expect(versions).toHaveCount(1);

  // Without a reload, the DB tab keeps one version of the name and its result.
  await openTab(page, tabLabels.database);
  await expect(row).toHaveCount(1);
  await expect(row.getByRole('button', { name: fileHistoryCopy.expandLabel(CSV_NAME, 2) })).toHaveCount(0);
  await expect(panel.getByRole('button', { name: /DB 파일로 저장/ })).toBeVisible({ timeout: 20_000 });

  await deleteAllInSettings(page);
  await openTab(page, tabLabels.database);
  await expect(panel.getByRole('heading', { level: 2, name: databaseStartCopy.title })).toBeVisible();
  await expect(row).toHaveCount(0);
});

test('the search tab drops the documents the settings tab deleted', async ({ page }) => {
  await openApp(page);
  const panel = await openTab(page, tabLabels.search);
  await expect(panel.getByRole('heading', { level: 2, name: searchStartCopy.title })).toBeVisible();
  await pick(page, panel, DOC, buttonCopy.pickFiles);
  const row = panel.locator('[data-file-history-row]');
  await expect(row).toHaveCount(1);
  await expect(row).toContainText(DOC_NAME);

  await deleteAllInSettings(page);
  await openTab(page, tabLabels.search);
  await expect(panel.getByRole('heading', { level: 2, name: searchStartCopy.title })).toBeVisible();
  await expect(row).toHaveCount(0);
});

test('the extract tab drops the files the settings tab deleted', async ({ page }) => {
  await openApp(page);
  const panel = tabPanel(page, tabLabels.extract);
  await pick(page, panel, DOC, buttonCopy.pickFiles);
  const row = panel.locator('[data-file-history-row]');
  await expect(row).toHaveCount(1);
  await expect(row).toContainText(DOC_NAME);

  await deleteAllInSettings(page);
  await openTab(page, tabLabels.extract);
  await expect(panel.getByRole('heading', { level: 2, name: extractStartCopy.title })).toBeVisible();
  await expect(row).toHaveCount(0);
});
