import type { Locator, Page, Route } from '@playwright/test';
import { appCopy, buttonCopy, tabLabels } from '../src/copy/common.ts';
import { exportCopy, startCopy } from '../src/features/database/copy.ts';
import { fileHistoryCopy } from '../src/copy/fileHistory.ts';
import { openApp, type FilePayload } from './support/app.ts';
import { expectNoAxeViolations } from './support/axe.ts';
import { expect, test } from './support/fixtures.ts';

type PinRequest = { name: string; version_id: string | null };
type AnalyzeBody = {
  files?: Array<{ filename: string; content_base64: string }>;
  overrides?: { columns?: Array<{ table: string; source_column: string; target_column?: string }> };
};
type ListingBody = {
  names: Array<{ name: string; pinned: string | null; versions: Array<{ version_id: string; insert_date_ms: number }> }>;
};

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

function nameRow(panel: Locator): Locator {
  return panel.locator('[data-file-history-row]');
}

/** Every analyze request with file contents, decoded, in the order sent. */
function watchAnalyze(page: Page): string[][] {
  const sent: string[][] = [];
  page.on('request', (request) => {
    if (!request.url().endsWith('/api/analyze-tables') || request.method() !== 'POST') return;
    const body = JSON.parse(request.postData() ?? '{}') as AnalyzeBody;
    if (!body.files) return;
    sent.push(body.files.map((file) => Buffer.from(file.content_base64, 'base64').toString('utf-8')));
  });
  return sent;
}

function watchPins(page: Page): PinRequest[] {
  const pins: PinRequest[] = [];
  page.on('request', (request) => {
    if (new URL(request.url()).pathname !== '/api/history/pin') return;
    pins.push(JSON.parse(request.postData() ?? '{}') as PinRequest);
  });
  return pins;
}

async function addOne(panel: Locator, page: Page, file: FilePayload, button: string): Promise<void> {
  const stored = page.waitForResponse((response) => new URL(response.url()).pathname === '/api/history/add');
  await pickFiles(panel, page, [file], button);
  expect((await stored).ok()).toBe(true);
}

async function addTwoVersions(panel: Locator, page: Page): Promise<void> {
  await addOne(panel, page, EARLIER, buttonCopy.pickFiles);
  await addOne(panel, page, LATER, buttonCopy.addFiles);
  await expect(panel.getByRole('button', { name: /DB 파일로 저장/ })).toBeVisible({ timeout: 20_000 });
}

/** The two stored version ids of report.csv, oldest first. */
async function storedVersions(page: Page): Promise<string[]> {
  const response = await page.request.get('/api/history');
  expect(response.ok()).toBe(true);
  const listing = (await response.json()) as ListingBody;
  const group = listing.names.find((entry) => entry.name === 'report.csv');
  return [...(group?.versions ?? [])]
    .sort((a, b) => a.insert_date_ms - b.insert_date_ms)
    .map((version) => version.version_id);
}

test('turning Set off leaves a pin another window set meanwhile', async ({ page }) => {
  const panel = await openDatabaseTab(page);
  await addTwoVersions(panel, page);
  const row = nameRow(panel);
  await row.getByRole('button', { name: fileHistoryCopy.expandLabel('report.csv', 2) }).click();
  const versions = row.getByRole('listitem');
  // Newest first: the earlier version is the second Set box.
  const laterSet = versions.nth(0).getByRole('checkbox');
  const earlierSet = versions.nth(1).getByRole('checkbox');
  await earlierSet.check();
  await expect(earlierSet).toBeChecked();

  // Another window pins the newer version.
  const [, later] = await storedVersions(page);
  const other = await page.request.post('/api/history/pin', {
    data: { name: 'report.csv', version_id: later },
  });
  expect(other.ok()).toBe(true);

  const pins = watchPins(page);
  await earlierSet.click();

  await expect(panel.getByText(fileHistoryCopy.setChanged.what)).toBeVisible();
  // The other window's pin is kept and shown; no unpin was sent.
  await expect(laterSet).toBeChecked();
  await expect(earlierSet).not.toBeChecked();
  expect(pins).toEqual([]);
  const listing = (await (await page.request.get('/api/history')).json()) as ListingBody;
  expect(listing.names.find((entry) => entry.name === 'report.csv')?.pinned).toBe(later);
  // The newer version is the baseline again, so the screen analyzes it.
  await expect(panel.getByRole('button', { name: exportCopy.saveDb })).toBeEnabled({ timeout: 20_000 });
  await expectNoAxeViolations(page);
});

test('a version another window stored and pinned is sent when Set off is declined', async ({ page }) => {
  const panel = await openDatabaseTab(page);
  await addTwoVersions(panel, page);
  const row = nameRow(panel);
  await row.getByRole('button', { name: fileHistoryCopy.expandLabel('report.csv', 2) }).click();
  const earlierSet = row.getByRole('listitem').nth(1).getByRole('checkbox');
  await earlierSet.check();
  await expect(earlierSet).toBeChecked();
  await expect(panel.getByRole('button', { name: exportCopy.saveDb })).toBeEnabled({ timeout: 20_000 });

  // Another window stores a third version this screen never loaded, and pins it.
  const added = await page.request.post('/api/history/add', {
    data: { filename: 'report.csv', content_base64: Buffer.from('id,name\n1,third\n').toString('base64') },
  });
  expect(added.ok()).toBe(true);
  const third = ((await added.json()) as { version: { version_id: string } }).version.version_id;
  const pinned = await page.request.post('/api/history/pin', {
    data: { name: 'report.csv', version_id: third },
  });
  expect(pinned.ok()).toBe(true);

  const sent = watchAnalyze(page);
  await earlierSet.click();

  await expect(panel.getByText(fileHistoryCopy.setChanged.what)).toBeVisible();
  // The third version joins the list with its pin, and the next analysis sends it.
  await expect(row.getByRole('listitem')).toHaveCount(3);
  await expect(row.getByRole('listitem').nth(0).getByRole('checkbox')).toBeChecked();
  await expect.poll(() => sent.at(-1)?.join('') ?? '', { timeout: 20_000 }).toContain('third');
  await expect(panel.getByRole('button', { name: exportCopy.saveDb })).toBeEnabled({ timeout: 20_000 });
});

test('a Set answer that is lost after the server applied it shows the server pin', async ({ page }) => {
  const panel = await openDatabaseTab(page);
  await addTwoVersions(panel, page);
  const row = nameRow(panel);
  await row.getByRole('button', { name: fileHistoryCopy.expandLabel('report.csv', 2) }).click();
  const earlierSet = row.getByRole('listitem').nth(1).getByRole('checkbox');
  const sent = watchAnalyze(page);

  // The server stores the pin, but the answer never reaches the screen.
  await page.route('**/api/history/pin', async (route: Route) => {
    await route.fetch();
    await route.abort('failed');
  });
  await earlierSet.click();

  await expect(panel.getByText(fileHistoryCopy.setFailed.what)).toBeVisible();
  // The pin the server holds is read back: the box shows it, and the
  // analysis that follows sends that version.
  await expect(earlierSet).toBeChecked();
  await expect
    .poll(() => (sent.at(-1) ?? []).join(''), { timeout: 20_000 })
    .toContain('first\n');
  await expect(panel.getByRole('button', { name: /DB 파일로 저장/ })).toBeVisible({ timeout: 20_000 });
  // The notice stays after that analysis.
  await expect(panel.getByText(fileHistoryCopy.setFailed.what)).toBeVisible();
});

test('a Set answered before the first stored list arrives is not undone by that list', async ({ page }) => {
  const panel = await openDatabaseTab(page);
  await addOne(panel, page, EARLIER, buttonCopy.pickFiles);
  await expect(panel.getByRole('button', { name: /DB 파일로 저장/ })).toBeVisible({ timeout: 20_000 });

  // After a reload the first list is read from the server at once, but its
  // answer is held until the Set below is answered.
  let release: () => void = () => {};
  const held = new Promise<void>((resolve) => {
    release = resolve;
  });
  let firstListing = true;
  await page.route('**/api/history', async (route: Route) => {
    if (!firstListing || route.request().method() !== 'GET') {
      await route.continue();
      return;
    }
    firstListing = false;
    const response = await route.fetch();
    await held;
    await route.fulfill({ response });
  });
  await page.reload();
  const tabList = page.getByRole('tablist', { name: appCopy.tabListLabel });
  await tabList.getByRole('tab', { name: tabLabels.database }).click();
  await expect(panel.getByRole('heading', { level: 2, name: startCopy.title })).toBeVisible();

  await addOne(panel, page, LATER, buttonCopy.pickFiles);
  await expect(panel.getByRole('button', { name: /DB 파일로 저장/ })).toBeVisible({ timeout: 20_000 });
  const row = nameRow(panel);
  const laterSet = row.getByRole('checkbox');
  await expect(laterSet).toHaveCount(1);
  const pinned = page.waitForResponse((response) => new URL(response.url()).pathname === '/api/history/pin');
  await laterSet.check();
  expect((await pinned).ok()).toBe(true);
  await expect(laterSet).toBeChecked();

  // The list read before the Set says nothing is pinned.
  release();
  await expect(row.getByRole('button', { name: fileHistoryCopy.expandLabel('report.csv', 2) })).toBeVisible({
    timeout: 20_000,
  });
  await row.getByRole('button', { name: fileHistoryCopy.expandLabel('report.csv', 2) }).click();
  const versions = row.getByRole('listitem');
  await expect(versions).toHaveCount(2);
  await expect(versions.nth(0).getByRole('checkbox')).toBeChecked();
  await expect(versions.nth(1).getByRole('checkbox')).not.toBeChecked();
});

test('a file whose history save failed is stored again when the DB is saved', async ({ page }) => {
  const panel = await openDatabaseTab(page);
  // Archive keeps the save free of the personal-data question.
  await panel.getByText('원본 보관용', { exact: true }).click();

  const adds: string[] = [];
  let failNext = true;
  await page.route('**/api/history/add', async (route: Route) => {
    const body = JSON.parse(route.request().postData() ?? '{}') as { filename?: string };
    adds.push(body.filename ?? '');
    if (failNext) {
      failNext = false;
      await route.fulfill({ status: 500, json: { error: '잠시 저장하지 못했다.' } });
      return;
    }
    await route.continue();
  });

  await pickFiles(panel, page, [EARLIER], buttonCopy.pickFiles);
  await expect.poll(() => adds).toEqual(['report.csv']);
  const save = panel.getByRole('button', { name: exportCopy.saveDb });
  await expect(save).toBeEnabled({ timeout: 20_000 });

  const storedAgain = page.waitForResponse(
    (response) => new URL(response.url()).pathname === '/api/history/add',
  );
  const download = page.waitForEvent('download');
  await save.click();
  expect((await storedAgain).ok()).toBe(true);
  await download;
  expect(adds).toEqual(['report.csv', 'report.csv']);

  // The file is stored now, so a second save sends nothing more.
  await expect(save).toBeEnabled({ timeout: 20_000 });
  const secondDownload = page.waitForEvent('download');
  await save.click();
  await secondDownload;
  expect(adds).toEqual(['report.csv', 'report.csv']);
});

test('a file that becomes the newest only once stored is analyzed again as the baseline', async ({ page }) => {
  const panel = await openDatabaseTab(page);
  await addOne(panel, page, EARLIER, buttonCopy.pickFiles);
  await expect(panel.getByRole('button', { name: /DB 파일로 저장/ })).toBeVisible({ timeout: 20_000 });

  // This screen's clock runs an hour behind the server's: the new file looks
  // older than the stored one until the server reports its own insert time.
  await page.clock.setSystemTime(Date.now() - 60 * 60 * 1000);
  const sent = watchAnalyze(page);
  await addOne(panel, page, LATER, buttonCopy.addFiles);

  // The analysis the screen ends on carries the newer content.
  await expect
    .poll(() => (sent.at(-1) ?? []).join(''), { timeout: 20_000 })
    .toContain('updated\n');
  await expect(panel.getByRole('button', { name: /DB 파일로 저장/ })).toBeVisible({ timeout: 20_000 });
  expect((sent.at(-1) ?? []).join('')).not.toContain('first\n');
  await expect(nameRow(panel).getByText(fileHistoryCopy.latestTag)).toBeVisible();
});
