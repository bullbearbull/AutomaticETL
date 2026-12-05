import type { Locator, Page } from '@playwright/test';
import { appCopy, buttonCopy, tabLabels } from '../src/copy/common.ts';
import { fileHistoryCopy, listCopy, startCopy } from '../src/features/database/copy.ts';
import { openApp, type FilePayload } from './support/app.ts';
import { expectNoAxeViolations } from './support/axe.ts';
import { expect, test } from './support/fixtures.ts';

type AnalyzeRequest = { files: Array<{ filename: string; content_base64: string }> };
type PinRequest = { name: string; version_id: string | null };

const EARLIER = { name: 'report.csv', mimeType: 'text/csv', buffer: Buffer.from('id,name\n1,first\n', 'utf-8') };
const LATER = { name: 'report.csv', mimeType: 'text/csv', buffer: Buffer.from('id,name\n1,updated\n', 'utf-8') };

async function openDatabaseTab(page: Page): Promise<Locator> {
  await openApp(page);
  const tabList = page.getByRole('tablist', { name: appCopy.tabListLabel });
  await tabList.getByRole('tab', { name: tabLabels.database }).click();
  const panel = page.getByRole('tabpanel', { name: tabLabels.database, exact: true });
  await expect(panel.getByRole('heading', { level: 2, name: startCopy.title })).toBeVisible();
  return panel;
}

async function pickFiles(panel: Locator, page: Page, files: readonly FilePayload[], button: string) {
  const chooser = page.waitForEvent('filechooser');
  await panel.getByRole('button', { name: button }).click();
  await (await chooser).setFiles([...files]);
}

/** The single name row of the list (versions are nested list items). */
function nameRow(panel: Locator): Locator {
  return panel.locator('[data-file-history-row]');
}

/** The decoded bodies of the analyze requests the page sent after now. */
function watchAnalyze(page: Page): string[] {
  const contents: string[] = [];
  page.on('request', (request) => {
    if (!request.url().endsWith('/api/analyze-tables') || request.method() !== 'POST') return;
    const body = request.postData() ?? '';
    if (!body.includes('content_base64')) return;
    const parsed = JSON.parse(body) as AnalyzeRequest;
    for (const file of parsed.files) {
      contents.push(Buffer.from(file.content_base64, 'base64').toString('utf-8'));
    }
  });
  return contents;
}

/** Adds both versions of the same name and waits until the server stored them. */
async function addTwoVersions(panel: Locator, page: Page): Promise<void> {
  const stored = page.waitForResponse(
    (response) => new URL(response.url()).pathname === '/api/history/add',
  );
  await pickFiles(panel, page, [EARLIER], buttonCopy.pickFiles);
  expect((await stored).ok()).toBe(true);

  const storedAgain = page.waitForResponse(
    (response) => new URL(response.url()).pathname === '/api/history/add',
  );
  await pickFiles(panel, page, [LATER], buttonCopy.addFiles);
  expect((await storedAgain).ok()).toBe(true);
  await expect(panel.getByRole('button', { name: /DB 파일로 저장/ })).toBeVisible({ timeout: 20_000 });
}

test('setting the earlier version re-analyzes with that version', async ({ page }) => {
  const panel = await openDatabaseTab(page);
  await addTwoVersions(panel, page);

  // One row for the name, with the newest version shown by default.
  const row = nameRow(panel);
  await expect(row).toHaveCount(1);
  await expect(row.getByText(fileHistoryCopy.latestTag)).toBeVisible();

  await row.getByRole('button', { name: fileHistoryCopy.expandLabel('report.csv', 2) }).click();
  const versions = row.getByRole('listitem');
  await expect(versions).toHaveCount(2);
  await expect(row.getByText(fileHistoryCopy.versionsTitle(2))).toBeVisible();

  const pins: PinRequest[] = [];
  page.on('request', (request) => {
    if (new URL(request.url()).pathname !== '/api/history/pin') return;
    pins.push(JSON.parse(request.postData() ?? '{}') as PinRequest);
  });
  const analyzed = watchAnalyze(page);

  // Newest first: the earlier version is the second Set box.
  const earlierSet = versions.nth(1).getByRole('checkbox');
  await expect(earlierSet).not.toBeChecked();
  await earlierSet.check();

  await expect.poll(() => pins.map((body) => body.version_id)).toHaveLength(1);
  expect(pins[0]?.name).toBe('report.csv');
  expect(typeof pins[0]?.version_id).toBe('string');

  // The analysis that follows sends the earlier content, one version per name.
  await expect
    .poll(() => analyzed.some((body) => body.includes('first\n')), { timeout: 20_000 })
    .toBe(true);
  expect(analyzed.some((body) => body.includes('updated\n'))).toBe(false);

  // The row now shows the pinned version as the baseline.
  await expect(versions.nth(1).getByRole('checkbox')).toBeChecked();
  await expect(versions.nth(0).getByRole('checkbox')).not.toBeChecked();
  await expect(row.getByText(fileHistoryCopy.baselineTag)).toBeVisible();
  await expectNoAxeViolations(page);
});

test('turning Set off again unpins the name and sends the newest version', async ({ page }) => {
  const panel = await openDatabaseTab(page);
  await addTwoVersions(panel, page);
  const row = nameRow(panel);
  await row.getByRole('button', { name: fileHistoryCopy.expandLabel('report.csv', 2) }).click();
  const versions = row.getByRole('listitem');
  const earlierSet = versions.nth(1).getByRole('checkbox');

  await earlierSet.check();
  await expect(earlierSet).toBeChecked();

  const pins: PinRequest[] = [];
  page.on('request', (request) => {
    if (new URL(request.url()).pathname !== '/api/history/pin') return;
    pins.push(JSON.parse(request.postData() ?? '{}') as PinRequest);
  });
  const analyzed = watchAnalyze(page);

  await earlierSet.uncheck();
  await expect.poll(() => pins.map((body) => body.version_id)).toEqual([null]);
  await expect
    .poll(() => analyzed.some((body) => body.includes('updated\n')), { timeout: 20_000 })
    .toBe(true);
  await expect(earlierSet).not.toBeChecked();
});

test('after the other version is removed, the last version can still be unset from its row', async ({
  page,
}) => {
  const panel = await openDatabaseTab(page);
  await addTwoVersions(panel, page);

  // A second name, pinned too, so the list is not reduced to one row.
  const orders = { name: 'orders.csv', mimeType: 'text/csv', buffer: Buffer.from('id,name\n1,남\n', 'utf-8') };
  const ordersStored = page.waitForResponse(
    (response) => new URL(response.url()).pathname === '/api/history/add',
  );
  await pickFiles(panel, page, [orders], buttonCopy.addFiles);
  expect((await ordersStored).ok()).toBe(true);

  const rows = nameRow(panel);
  await expect(rows).toHaveCount(2);
  const ordersRow = rows.filter({ hasText: 'orders.csv' });
  await ordersRow.getByRole('checkbox').check();
  await expect(ordersRow.getByRole('checkbox')).toBeChecked();

  // Pin the earlier version of report.csv.
  const reportRow = rows.filter({ hasText: 'report.csv' });
  await reportRow.getByRole('button', { name: fileHistoryCopy.expandLabel('report.csv', 2) }).click();
  const versions = reportRow.getByRole('listitem');
  await versions.nth(1).getByRole('checkbox').check();
  await expect(reportRow.getByText(fileHistoryCopy.baselineTag)).toBeVisible({ timeout: 20_000 });

  // The press never touched the other name's Set.
  await expect(ordersRow.getByRole('checkbox')).toBeChecked();

  // Remove the newer, unpinned version: only the pinned one is left.
  const versionCount = await versions.count();
  let removeIndex = 0;
  for (let index = 0; index < versionCount; index += 1) {
    const label = (await versions.nth(index).getByRole('checkbox').getAttribute('aria-label')) ?? '';
    if (label.startsWith(fileHistoryCopy.setButton)) removeIndex = index;
  }
  await versions.nth(removeIndex).getByRole('button', { name: listCopy.removeFile('report.csv') }).click();

  // One version left: the name no longer expands, and its Set box stays on the
  // row, so the name can still be unpinned instead of being stuck on the old
  // baseline.
  await expect(reportRow.getByRole('button', { name: /펼치기|접기/ })).toHaveCount(0);
  const lastSet = reportRow.getByRole('checkbox');
  await expect(lastSet).toBeChecked();
  await lastSet.uncheck();
  await expect(lastSet).not.toBeChecked();
  await expect(reportRow.getByRole('checkbox')).toHaveCount(1);
  await expectNoAxeViolations(page);
});

test('a refused Set puts the box back and shows a short notice', async ({ page }) => {
  const panel = await openDatabaseTab(page);
  await addTwoVersions(panel, page);
  const row = nameRow(panel);
  await row.getByRole('button', { name: fileHistoryCopy.expandLabel('report.csv', 2) }).click();
  const earlierSet = row.getByRole('listitem').nth(1).getByRole('checkbox');

  await page.route('**/api/history/pin', (route) =>
    route.fulfill({ status: 409, json: { error: '파일 이력 폴더를 읽을 수 없다.' } }),
  );
  // A plain click: the box flips at once and goes back when the server refuses,
  // so a strict check() would fail on the reverted state.
  await earlierSet.click();

  await expect(panel.getByText(fileHistoryCopy.setFailed.what)).toBeVisible();
  // The server never accepted the pin, so the box goes back to off.
  await expect(earlierSet).not.toBeChecked();
  await expect(row.getByText(fileHistoryCopy.latestTag)).toBeVisible();
  await expectNoAxeViolations(page);
});
