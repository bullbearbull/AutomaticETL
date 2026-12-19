import type { Page } from '@playwright/test';
import { buttonCopy, workspaceCopy } from '../src/copy/common.ts';
import { fileHistoryCopy } from '../src/copy/fileHistory.ts';
import { extractErrorCopy, listCopy, startCopy, statusText } from '../src/features/extract/copy.ts';
import { openApp, resultRegion, statusLine } from './support/app.ts';
import { expect, test } from './support/fixtures.ts';
import { storeZip } from './support/zip.ts';

const DOCX_MIME = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document';
const NAME = 'report.docx';
const EARLIER_TEXT = '가장 먼저 넣은 내용이에요.';
const LATER_TEXT = '나중에 고쳐서 다시 넣은 내용이에요.';

/** A one-paragraph DOCX, so the two versions of the same name differ in their result. */
function docxPayload(name: string, paragraph: string) {
  const xml =
    '<?xml version="1.0" encoding="UTF-8"?>' +
    '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>' +
    `<w:p><w:r><w:t>${paragraph}</w:t></w:r></w:p>` +
    '</w:body></w:document>';
  return { name, mimeType: DOCX_MIME, buffer: storeZip([{ name: 'word/document.xml', data: xml }]) };
}

function watchCalls(page: Page): string[] {
  const calls: string[] = [];
  page.on('request', (request) => {
    const path = new URL(request.url()).pathname;
    if (path === '/api/parse' || path.startsWith('/api/history')) calls.push(path);
  });
  return calls;
}

/** Picks one version of the fixture and waits until its result is on screen. */
async function addVersion(page: Page, text: string, button: string): Promise<void> {
  const saved = page.waitForResponse(
    (response) => new URL(response.url()).pathname === '/api/history/add',
  );
  const chooser = page.waitForEvent('filechooser');
  await page.getByRole('button', { name: button }).click();
  await (await chooser).setFiles([docxPayload(NAME, text)]);
  expect((await saved).ok()).toBe(true);
  await expect(resultRegion(page).getByRole('heading', { level: 2, name: NAME })).toBeVisible();
  await expect(resultRegion(page).getByText(text)).toBeVisible({ timeout: 20_000 });
}

function listRegion(page: Page) {
  return page.getByRole('region', { name: workspaceCopy.list, exact: true });
}

test('adding the same-name file twice keeps two versions under one row and shows the latest result', async ({
  page,
}) => {
  await openApp(page);
  const calls = watchCalls(page);
  await addVersion(page, EARLIER_TEXT, buttonCopy.pickFiles);
  await addVersion(page, LATER_TEXT, buttonCopy.addFiles);

  const list = listRegion(page);
  const row = list.locator('[data-file-history-row]');
  await expect(row).toHaveCount(1);
  await expect(row).toContainText(NAME);
  await expect(row).toContainText('넣은 시각:');
  await expect(row.getByText(fileHistoryCopy.latestTag)).toBeVisible();
  // One name: the result picker is not needed.
  await expect(list.getByLabel(listCopy.viewingFileLabel)).toHaveCount(0);
  await expect(resultRegion(page).getByText(LATER_TEXT)).toBeVisible();
  await expect(resultRegion(page).getByText(EARLIER_TEXT)).toHaveCount(0);

  await row.getByRole('button', { name: fileHistoryCopy.expandLabel(NAME, 2) }).click();
  const versions = row.getByRole('listitem');
  await expect(versions).toHaveCount(2);
  await expect(row.getByText(fileHistoryCopy.versionsTitle(2))).toBeVisible();
  // Newest first: both versions show their insert time and Set box, neither is pinned yet.
  await expect(versions.nth(0)).toContainText('넣은 시각:');
  await expect(versions.nth(1)).toContainText('넣은 시각:');
  await expect(versions.nth(0).getByRole('checkbox')).not.toBeChecked();
  await expect(versions.nth(1).getByRole('checkbox')).not.toBeChecked();
  await expect(row.getByText(fileHistoryCopy.baselineTag)).toHaveCount(0);

  expect(calls.filter((path) => path === '/api/parse')).toHaveLength(2);
  expect(calls.filter((path) => path === '/api/history/add')).toHaveLength(2);
});

test('choosing an earlier version with Set shows its result, and history and Set stay after reload', async ({
  page,
}) => {
  await openApp(page);
  const calls = watchCalls(page);
  await addVersion(page, EARLIER_TEXT, buttonCopy.pickFiles);
  await addVersion(page, LATER_TEXT, buttonCopy.addFiles);

  const list = listRegion(page);
  const row = list.locator('[data-file-history-row]');
  await row.getByRole('button', { name: fileHistoryCopy.expandLabel(NAME, 2) }).click();
  const versions = row.getByRole('listitem');
  await expect(versions).toHaveCount(2);

  const pins: Array<{ name: string; version_id: string | null }> = [];
  page.on('request', (request) => {
    if (new URL(request.url()).pathname !== '/api/history/pin') return;
    pins.push(JSON.parse(request.postData() ?? '{}') as { name: string; version_id: string | null });
  });

  const parsesBefore = calls.filter((path) => path === '/api/parse').length;
  const earlierSet = versions.nth(1).getByRole('checkbox');
  await expect(earlierSet).not.toBeChecked();
  await earlierSet.check();
  await expect.poll(() => pins.length).toBe(1);
  expect(pins[0]?.name).toBe(NAME);
  expect(typeof pins[0]?.version_id).toBe('string');

  // The earlier version already has a result from its own read, so it is shown as is.
  await expect(earlierSet).toBeChecked();
  await expect(versions.nth(0).getByRole('checkbox')).not.toBeChecked();
  await expect(resultRegion(page).getByText(EARLIER_TEXT)).toBeVisible();
  await expect(resultRegion(page).getByText(LATER_TEXT)).toHaveCount(0);
  await expect(row.getByText(fileHistoryCopy.baselineTag)).toBeVisible();
  await expect(row.getByText(fileHistoryCopy.latestTag)).toHaveCount(0);
  expect(calls.filter((path) => path === '/api/parse')).toHaveLength(parsesBefore);

  // Reload: the listing restores both versions and the pin. The pinned version
  // has no result on the fresh screen, so its original is fetched and read.
  const reloadCalls = watchCalls(page);
  await page.reload();
  await expect(resultRegion(page).getByRole('heading', { level: 2, name: NAME })).toBeVisible({
    timeout: 20_000,
  });
  await expect(resultRegion(page).getByText(EARLIER_TEXT)).toBeVisible({ timeout: 20_000 });
  await expect.poll(() => reloadCalls).toContain('/api/history');
  await expect.poll(() => reloadCalls).toContain('/api/history/get');

  const reloadedRow = listRegion(page).locator('[data-file-history-row]');
  await expect(reloadedRow).toHaveCount(1);
  await expect(reloadedRow.getByText(fileHistoryCopy.latestTag)).toHaveCount(0);
  await reloadedRow.getByRole('button', { name: fileHistoryCopy.expandLabel(NAME, 2) }).click();
  const reloadedVersions = reloadedRow.getByRole('listitem');
  await expect(reloadedVersions).toHaveCount(2);
  await expect(reloadedVersions.nth(1).getByRole('checkbox')).toBeChecked();
  await expect(reloadedVersions.nth(0).getByRole('checkbox')).not.toBeChecked();
  await expect(reloadedRow.getByText(fileHistoryCopy.baselineTag)).toBeVisible();

  // Choosing the other restored version with no result yet extracts it from its stored original.
  const getsBefore = reloadCalls.filter((path) => path === '/api/history/get').length;
  await reloadedVersions.nth(0).getByRole('checkbox').check();
  await expect(resultRegion(page).getByText(LATER_TEXT)).toBeVisible({ timeout: 20_000 });
  await expect(resultRegion(page).getByText(EARLIER_TEXT)).toHaveCount(0);
  await expect
    .poll(() => reloadCalls.filter((path) => path === '/api/history/get').length)
    .toBeGreaterThan(getsBefore);
});

test('when history cannot be kept here the tab still extracts with a short notice', async ({ page }) => {
  const refuse = { status: 403, json: { error: '원격 접속에서는 파일 이력을 남길 수 없다.' } };
  await page.route('**/api/history', (route) => route.fulfill(refuse));
  await page.route('**/api/history/add', (route) => route.fulfill(refuse));
  await openApp(page);
  const notice = extractErrorCopy.historyNotSaved;
  await expect(page.getByText(notice.what)).toBeVisible();

  const chooser = page.waitForEvent('filechooser');
  await page.getByRole('button', { name: buttonCopy.pickFiles }).click();
  await (await chooser).setFiles([docxPayload(NAME, EARLIER_TEXT)]);
  await expect(statusLine(page, statusText.doneOne(NAME, 0, 0))).toBeVisible({ timeout: 20_000 });
  await expect(resultRegion(page).getByText(EARLIER_TEXT)).toBeVisible();

  const list = listRegion(page);
  await expect(list.locator('[data-file-history-row]')).toHaveCount(1);
  // A version that never reached the server history cannot be set.
  await expect(list.getByText(fileHistoryCopy.setUnavailable)).toBeVisible();
  await expect(page.getByText(notice.what)).toBeVisible();
});

test("another tab's CSV in the shared history is not shown and needs no notice", async ({
  page,
  request,
}) => {
  const csv = Buffer.from('id,name\n1,first\n', 'utf-8').toString('base64');
  const added = await request.post('/api/history/add', {
    data: { filename: 'report.csv', content_base64: csv },
  });
  expect(added.ok()).toBe(true);

  const listed = page.waitForResponse(
    (response) => new URL(response.url()).pathname === '/api/history',
  );
  await openApp(page);
  expect((await listed).ok()).toBe(true);

  await expect(page.getByRole('heading', { level: 2, name: startCopy.title })).toBeVisible();
  await expect(page.getByText('report.csv')).toHaveCount(0);
  await expect(page.getByRole('alert')).toHaveCount(0);
});
