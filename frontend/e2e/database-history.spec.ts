import type { Locator, Page } from '@playwright/test';
import { appCopy, buttonCopy, tabLabels } from '../src/copy/common.ts';
import { databaseErrorCopy, resultCopy, startCopy } from '../src/features/database/copy.ts';
import { openApp } from './support/app.ts';
import { expect, test } from './support/fixtures.ts';

type AnalysisRequest = { files: Array<{ filename: string }> };

function csvPayload(name: string, content: string) {
  return { name, mimeType: 'text/csv', buffer: Buffer.from(content, 'utf-8') };
}

const FIRST_CSV = csvPayload('report.csv', 'id,name\n1,first\n2,second\n');
const SECOND_CSV = csvPayload('report.csv', 'id,name\n1,updated\n2,changed\n3,added\n');

async function openDatabaseTab(page: Page): Promise<Locator> {
  await openApp(page);
  const tabList = page.getByRole('tablist', { name: appCopy.tabListLabel });
  await tabList.getByRole('tab', { name: tabLabels.database }).click();
  const panel = page.getByRole('tabpanel', { name: tabLabels.database, exact: true });
  await expect(panel.getByRole('heading', { level: 2, name: startCopy.title })).toBeVisible();
  return panel;
}

async function pickFiles(
  panel: Locator,
  page: Page,
  files: ReturnType<typeof csvPayload>[],
  button: string = buttonCopy.pickFiles,
) {
  const chooser = page.waitForEvent('filechooser');
  await panel.getByRole('button', { name: button }).click();
  await (await chooser).setFiles(files);
}

/** Opens the DB tab when it starts with files restored from history. */
async function openDatabaseTabAfterRestore(page: Page): Promise<Locator> {
  await openApp(page);
  const tabList = page.getByRole('tablist', { name: appCopy.tabListLabel });
  await tabList.getByRole('tab', { name: tabLabels.database }).click();
  return page.getByRole('tabpanel', { name: tabLabels.database, exact: true });
}

/** The uploaded file names an analyze request carried (empty for session revalidations). */
function uploadedNames(request: { postData(): string | null }): string[] {
  const body = request.postData() ?? '';
  if (!body.includes('content_base64')) return [];
  const parsed = JSON.parse(body) as AnalysisRequest;
  return parsed.files.map((file) => file.filename);
}

test('a file added to the DB tab is back after a reload, and the same name is added as a newer version', async ({
  page,
}) => {
  const panel = await openDatabaseTab(page);
  await pickFiles(panel, page, [FIRST_CSV]);

  const fileRows = panel.getByRole('listitem').filter({ hasText: 'report.csv' });
  await expect(fileRows).toHaveCount(1);
  await expect(panel.getByRole('button', { name: /DB 파일로 저장/ })).toBeVisible({ timeout: 20_000 });

  // Adding the same name keeps both versions and analyzes only the newest one.
  const sent: string[][] = [];
  const historyCalls: string[] = [];
  page.on('request', (request) => {
    const url = new URL(request.url()).pathname;
    if (url.startsWith('/api/history/')) historyCalls.push(url);
    if (request.url().endsWith('/api/analyze-tables') && request.method() === 'POST') {
      const names = uploadedNames(request);
      if (names.length > 0) sent.push(names);
    }
  });

  // Reload: the history brings the stored version back without picking it again,
  // and its original is read back for the analysis that follows.
  await page.reload();
  const reloaded = await openDatabaseTabAfterRestore(page);
  await expect(reloaded.getByRole('listitem').filter({ hasText: 'report.csv' })).toHaveCount(1);
  await expect(reloaded.getByRole('button', { name: /DB 파일로 저장/ })).toBeVisible({ timeout: 20_000 });
  await expect.poll(() => historyCalls).toContain('/api/history/get');

  await pickFiles(reloaded, page, [SECOND_CSV], buttonCopy.addFiles);

  await expect(reloaded.getByRole('listitem').filter({ hasText: 'report.csv' })).toHaveCount(2);
  await expect(reloaded.getByRole('button', { name: /DB 파일로 저장/ })).toBeVisible({ timeout: 20_000 });

  expect(sent.length).toBeGreaterThan(0);
  for (const names of sent) {
    expect(names.filter((name) => name === 'report.csv')).toHaveLength(1);
  }
  expect(historyCalls).toContain('/api/history/get');
});

test('analysis still runs with a short notice when history cannot be kept on this PC', async ({ page }) => {
  // Remote-access mode: the server refuses the history calls with 403.
  const refuse = { status: 403, json: { error: '원격 접속에서는 파일 이력을 남길 수 없다.' } };
  await page.route('**/api/history', (route) => route.fulfill(refuse));
  await page.route('**/api/history/add', (route) => route.fulfill(refuse));
  await page.route('**/api/history/get', (route) => route.fulfill(refuse));

  const panel = await openDatabaseTab(page);
  await pickFiles(panel, page, [FIRST_CSV]);

  await expect(panel.getByText(databaseErrorCopy.historyNotSaved.what)).toBeVisible();
  await expect(panel.getByRole('listitem').filter({ hasText: 'report.csv' })).toHaveCount(1);
  await expect(panel.getByRole('button', { name: /DB 파일로 저장/ })).toBeVisible({ timeout: 20_000 });
});

test('a stored version the server cannot return is named and ends in an error, not in progress', async ({ page }) => {
  const panel = await openDatabaseTab(page);
  await pickFiles(panel, page, [FIRST_CSV]);
  await expect(panel.getByRole('button', { name: /DB 파일로 저장/ })).toBeVisible({ timeout: 20_000 });

  // The listing still has the version, but its original is gone.
  await page.route('**/api/history/get', (route) =>
    route.fulfill({ status: 404, json: { error: '파일 이력에서 원본을 찾을 수 없다.' } }),
  );
  await page.reload();

  const reloaded = await openDatabaseTabAfterRestore(page);
  await expect(
    reloaded.getByRole('heading', { level: 2, name: resultCopy.errorTitle }),
  ).toBeVisible({ timeout: 20_000 });
  await expect(reloaded.getByText(databaseErrorCopy.historyFilesUnreadable(['report.csv']).what).first()).toBeVisible();
});

test('files added while the stored list loads are kept, and the list joins them', async ({ page }) => {
  const first = await openDatabaseTab(page);
  await pickFiles(first, page, [FIRST_CSV]);
  await expect(first.getByRole('button', { name: /DB 파일로 저장/ })).toBeVisible({ timeout: 20_000 });

  // Hold the listing until a file has been added, so the list arrives while the
  // tab already has files and an analysis of its own.
  let releaseListing = () => {};
  const listingHeld = new Promise<void>((resolve) => {
    releaseListing = resolve;
  });
  await page.route('**/api/history', async (route) => {
    await listingHeld;
    await route.continue();
  });

  const sent: string[][] = [];
  page.on('request', (request) => {
    if (!request.url().endsWith('/api/analyze-tables') || request.method() !== 'POST') return;
    const names = uploadedNames(request);
    if (names.length > 0) sent.push(names);
  });

  await page.reload();
  const reloaded = await openDatabaseTabAfterRestore(page);
  await pickFiles(reloaded, page, [csvPayload('orders.csv', 'id,name\n1,강남\n')], buttonCopy.pickFiles);
  await expect(reloaded.getByRole('listitem').filter({ hasText: 'orders.csv' })).toHaveCount(1);
  await expect(reloaded.getByRole('button', { name: /DB 파일로 저장/ })).toBeVisible({ timeout: 20_000 });

  // Nothing was dropped: the stored version comes back with the added file.
  releaseListing();
  await expect(reloaded.getByRole('listitem').filter({ hasText: 'report.csv' })).toHaveCount(1);
  await expect(reloaded.getByRole('listitem').filter({ hasText: 'orders.csv' })).toHaveCount(1);
  await expect
    .poll(() => sent.some((names) => names.includes('report.csv') && names.includes('orders.csv')))
    .toBe(true);
});

test('a screen that only has stored versions ends in an error asking for the files again', async ({ page }) => {
  const panel = await openDatabaseTab(page);
  await pickFiles(panel, page, [FIRST_CSV]);
  await expect(panel.getByRole('button', { name: /DB 파일로 저장/ })).toBeVisible({ timeout: 20_000 });

  // The listing loads, but the originals cannot be read and history cannot be
  // used here: only placeholders are on screen, so there is nothing to send.
  const refuse = { status: 403, json: { error: '원격 접속에서는 파일 이력을 남길 수 없다.' } };
  await page.route('**/api/history/get', (route) => route.fulfill(refuse));
  await page.reload();

  const reloaded = await openDatabaseTabAfterRestore(page);
  await expect(
    reloaded.getByRole('heading', { level: 2, name: resultCopy.errorTitle }),
  ).toBeVisible({ timeout: 20_000 });
  await expect(reloaded.getByText(databaseErrorCopy.historyNothingToSend.what).first()).toBeVisible();
});
