import type { Page } from '@playwright/test';
import { buttonCopy, errorCopy, tabLabels, workspaceCopy } from '../src/copy/common.ts';
import { fileHistoryCopy } from '../src/copy/fileHistory.ts';
import { extractErrorCopy, listCopy, statusText } from '../src/features/extract/copy.ts';
import { openApp, resultRegion, statusLine, tabPanel } from './support/app.ts';
import { expect, test } from './support/fixtures.ts';
import { HWPX_NAME, HWPX_PARAGRAPH, hwpxFile } from './support/hwpx.ts';
import { APP_PATH } from './support/server.ts';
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

/** A one-page PDF with one line of text, so the extract tab can read a stored PDF. */
function pdfBuffer(text: string): Buffer {
  const stream = Buffer.from(`BT\n/F1 12 Tf 72 720 Td (${text}) Tj\nET\n`, 'ascii');
  const objs: Buffer[] = [
    Buffer.from('1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n', 'ascii'),
    Buffer.from('2 0 obj\n<< /Type /Pages /Kids [4 0 R] /Count 1 >>\nendobj\n', 'ascii'),
    Buffer.from('3 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n', 'ascii'),
    Buffer.from(
      '4 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> /Contents 5 0 R >>\nendobj\n',
      'ascii',
    ),
    Buffer.concat([
      Buffer.from(`5 0 obj\n<< /Length ${stream.length} >>\nstream\n`, 'ascii'),
      stream,
      Buffer.from('endstream\nendobj\n', 'ascii'),
    ]),
  ];
  const parts: Buffer[] = [Buffer.from('%PDF-1.4\n', 'ascii')];
  const offsets: number[] = [];
  let cursor = parts[0]!.length;
  for (const obj of objs) {
    offsets.push(cursor);
    parts.push(obj);
    cursor += obj.length;
  }
  const xrefOffset = cursor;
  parts.push(Buffer.from(`xref\n0 ${objs.length + 1}\n0000000000 65535 f \n`, 'ascii'));
  for (const off of offsets) {
    parts.push(Buffer.from(`${String(off).padStart(10, '0')} 00000 n \n`, 'ascii'));
  }
  parts.push(
    Buffer.from(
      `trailer\n<< /Size ${objs.length + 1} /Root 1 0 R >>\nstartxref\n${xrefOffset}\n%%EOF\n`,
      'ascii',
    ),
  );
  return Buffer.concat(parts);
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
  await expect(list.getByRole('heading', { name: listCopy.heading(1) })).toBeVisible();
  // The status line counts names the way the heading does.
  await expect(statusLine(page, statusText.doneOne(NAME, 0, 0))).toBeVisible();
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

test("the extract tab restores only its own formats from the shared history", async ({
  page,
  request,
}) => {
  const csv = Buffer.from('id,name\n1,first\n', 'utf-8').toString('base64');
  const added = await request.post('/api/history/add', {
    data: { filename: 'report.csv', content_base64: csv },
  });
  expect(added.ok()).toBe(true);
  const pdf = pdfBuffer('Stored history line.').toString('base64');
  const addedPdf = await request.post('/api/history/add', {
    data: { filename: 'stored.pdf', content_base64: pdf },
  });
  expect(addedPdf.ok()).toBe(true);

  const listed = page.waitForResponse(
    (response) => new URL(response.url()).pathname === '/api/history',
  );
  await page.goto(`${APP_PATH}extract`);
  expect((await listed).ok()).toBe(true);

  // The stored PDF is restored and read from its original; the CSV stays out.
  await expect(resultRegion(page).getByRole('heading', { level: 2, name: 'stored.pdf' })).toBeVisible({
    timeout: 20_000,
  });
  await expect(listRegion(page).getByText('stored.pdf')).toBeVisible();
  await expect(page.getByText('report.csv')).toHaveCount(0);
  await expect(page.getByRole('alert')).toHaveCount(0);
});

test('picking another file for an unreadable stored version keeps that version, also after reload', async ({
  page,
}) => {
  await openApp(page);
  const calls = watchCalls(page);
  const saved = page.waitForResponse(
    (response) => new URL(response.url()).pathname === '/api/history/add',
  );
  const chooser = page.waitForEvent('filechooser');
  await page.getByRole('button', { name: buttonCopy.pickFiles }).click();
  await (await chooser).setFiles([
    { name: NAME, mimeType: DOCX_MIME, buffer: Buffer.from('not a docx file', 'utf-8') },
  ]);
  expect((await saved).ok()).toBe(true);
  const pickOther = resultRegion(page).getByRole('button', { name: extractErrorCopy.actions.pickOther });
  await expect(pickOther).toBeVisible({ timeout: 20_000 });

  const savedAgain = page.waitForResponse(
    (response) => new URL(response.url()).pathname === '/api/history/add',
  );
  const otherChooser = page.waitForEvent('filechooser');
  await pickOther.click();
  await (await otherChooser).setFiles([docxPayload(NAME, LATER_TEXT)]);
  expect((await savedAgain).ok()).toBe(true);
  await expect(resultRegion(page).getByText(LATER_TEXT)).toBeVisible({ timeout: 20_000 });
  expect(calls.filter((path) => path === '/api/history/add')).toHaveLength(2);

  // The unreadable original is still a kept version, so the row shows both.
  const row = listRegion(page).locator('[data-file-history-row]');
  await expect(row).toHaveCount(1);
  await expect(row.getByText(fileHistoryCopy.latestTag)).toBeVisible();
  await row.getByRole('button', { name: fileHistoryCopy.expandLabel(NAME, 2) }).click();
  await expect(row.getByRole('listitem')).toHaveCount(2);

  await page.reload();
  await expect(resultRegion(page).getByText(LATER_TEXT)).toBeVisible({ timeout: 20_000 });
  const reloadedRow = listRegion(page).locator('[data-file-history-row]');
  await expect(reloadedRow).toHaveCount(1);
  await reloadedRow.getByRole('button', { name: fileHistoryCopy.expandLabel(NAME, 2) }).click();
  await expect(reloadedRow.getByRole('listitem')).toHaveCount(2);
});

test('a file handed over from the DB tab is kept once as a version of the extract tab', async ({
  page,
}) => {
  await openApp(page);
  const added: string[] = [];
  page.on('request', (request) => {
    if (new URL(request.url()).pathname !== '/api/history/add') return;
    added.push((JSON.parse(request.postData() ?? '{}') as { filename?: string }).filename ?? '');
  });
  await page.getByRole('tablist').getByRole('tab', { name: tabLabels.database }).click();
  const dbPanel = tabPanel(page, tabLabels.database);
  const chooser = page.waitForEvent('filechooser');
  await dbPanel.getByRole('button', { name: buttonCopy.pickFiles }).click();
  await (await chooser).setFiles(hwpxFile());
  // The DB tab does not keep a file it cannot open.
  const saved = page.waitForResponse(
    (response) => new URL(response.url()).pathname === '/api/history/add',
  );
  await dbPanel
    .getByRole('alert')
    .getByRole('button', { name: errorCopy.unsupportedFile.goToTab(tabLabels.extract) })
    .click();
  expect((await saved).ok()).toBe(true);
  const extractPanel = tabPanel(page, tabLabels.extract);
  await expect(extractPanel.getByText(HWPX_PARAGRAPH)).toBeVisible({ timeout: 20_000 });
  expect(added).toEqual([HWPX_NAME]);

  await page.reload();
  await expect(tabPanel(page, tabLabels.extract).getByText(HWPX_PARAGRAPH)).toBeVisible({
    timeout: 20_000,
  });
  const row = listRegion(page).locator('[data-file-history-row]');
  await expect(row).toHaveCount(1);
  await expect(row).toContainText(HWPX_NAME);
  expect(added).toEqual([HWPX_NAME]);
});
