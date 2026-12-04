import type { Locator, Page } from '@playwright/test';
import { appCopy, buttonCopy, tabLabels } from '../src/copy/common.ts';
import { databaseErrorCopy, startCopy } from '../src/features/database/copy.ts';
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

async function pickFiles(panel: Locator, page: Page, files: ReturnType<typeof csvPayload>[]) {
  const chooser = page.waitForEvent('filechooser');
  await panel.getByRole('button', { name: buttonCopy.pickFiles }).click();
  await (await chooser).setFiles(files);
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

  // Reload: the history brings the stored version back without picking it again.
  await page.reload();
  const reloaded = await openDatabaseTab(page);
  await expect(reloaded.getByRole('listitem').filter({ hasText: 'report.csv' })).toHaveCount(1);
  await expect(reloaded.getByRole('button', { name: /DB 파일로 저장/ })).toBeVisible({ timeout: 20_000 });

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
  await pickFiles(reloaded, page, [SECOND_CSV]);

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
