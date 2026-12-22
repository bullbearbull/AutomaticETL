import { buttonCopy, dropZoneCopy, errorCopy, errorTemplateCopy, workspaceCopy } from '../src/copy/common.ts';
import { fileHistoryCopy } from '../src/copy/fileHistory.ts';
import { extractErrorCopy, listCopy, resultCopy, statusText } from '../src/features/extract/copy.ts';
import {
  dropFiles,
  expectDocxRead,
  openApp,
  pickFile,
  resultRegion,
  statusLine,
} from './support/app.ts';
import { DOCX_NAME, DROP_DOCX_NAME, docxFile, docxText, XLS_NAME, xlsFile } from './support/docx.ts';
import { expect, test } from './support/fixtures.ts';

test('a DOCX picked with [파일 고르기] shows its paragraph and table', async ({ page, pageLog }) => {
  await openApp(page);
  await pickFile(page, docxFile());

  await expectDocxRead(page);
  expect(pageLog.requests.filter((url) => url.endsWith('/api/parse'))).toHaveLength(1);

  const result = resultRegion(page);
  await expect(result.getByRole('heading', { level: 2, name: DOCX_NAME })).toBeVisible();
  const body = result.getByRole('tabpanel', { name: resultCopy.body });
  await expect(body.getByText(docxText.paragraph)).toBeVisible();

  const table = body.getByRole('table');
  await expect(table).toHaveCount(1);
  await expect(table.getByRole('columnheader')).toHaveText([...docxText.table[0]]);
  await expect(table.getByRole('row').nth(1).getByRole('cell')).toHaveText([...docxText.table[1]]);
});

test('a DOCX dropped on the drop zone is read', async ({ page }, testInfo) => {
  await openApp(page);
  const zone = page.getByText(dropZoneCopy.prompt);
  await dropFiles(page, zone, [docxFile(DROP_DOCX_NAME)], testInfo);

  await expectDocxRead(page, DROP_DOCX_NAME);
  await expect(resultRegion(page).getByText(docxText.paragraph)).toBeVisible();
  await expect(resultRegion(page).getByRole('table')).toBeVisible();
});

test('an old .xls file gets an error notice and is never sent', async ({ page, pageLog }) => {
  await openApp(page);
  await pickFile(page, xlsFile());

  const alert = resultRegion(page).getByRole('alert');
  await expect(alert).toBeVisible();
  // 무슨 일 · 왜 · 어떻게
  await expect(alert.getByText(errorCopy.unsupportedFile.what)).toBeVisible();
  await expect(alert.getByRole('term')).toHaveText([errorTemplateCopy.why, errorTemplateCopy.how]);
  await expect(alert.getByRole('definition')).toHaveText([
    errorCopy.unsupportedFile.xlsWhy,
    errorCopy.unsupportedFile.xlsHow,
  ]);
  await expect(page.getByRole('region', { name: workspaceCopy.list, exact: true }).locator('[data-file-history-row]')).toHaveCount(1);
  await expect(resultRegion(page).getByRole('heading', { name: XLS_NAME })).toBeVisible();

  expect(pageLog.requests.filter((url) => new URL(url).pathname === '/api/parse')).toEqual([]);
});

test('adding a new file after a finished read auto-switches the screen and ZIP download to the new file', async ({
  page,
}) => {
  await openApp(page);
  await pickFile(page, docxFile('first-doc.docx'));
  await expectDocxRead(page, 'first-doc.docx');

  const chooser = page.waitForEvent('filechooser');
  await page.getByRole('button', { name: buttonCopy.addFiles }).click();
  await (await chooser).setFiles(docxFile('second-doc.docx'));

  await expect(resultRegion(page).getByRole('heading', { level: 2, name: 'second-doc.docx' })).toBeVisible({
    timeout: 15_000,
  });
  await expect(statusLine(page, statusText.autoSwitchedTail)).toBeVisible();

  const download = page.waitForEvent('download');
  await page.getByRole('button', { name: /ZIP으로 저장하기/ }).click();
  expect((await download).suggestedFilename()).toContain('second-doc');
});

test('[다른 파일 넣기] on an error entry replaces that failed file cleanly', async ({ page }) => {
  await openApp(page);
  await pickFile(page, xlsFile());
  await expect(statusLine(page, statusText.failedOne(XLS_NAME))).toBeVisible();

  const chooser = page.waitForEvent('filechooser');
  await resultRegion(page).getByRole('button', { name: extractErrorCopy.actions.pickOther }).click();
  await (await chooser).setFiles(docxFile('fixed.docx'));

  await expectDocxRead(page, 'fixed.docx');
  const list = page.getByRole('region', { name: workspaceCopy.list, exact: true });
  await expect(list.locator('[data-file-history-row]')).toHaveCount(1);
  await expect(list.locator('[data-file-history-row]')).toContainText('fixed.docx');
  await expect(statusLine(page, statusText.doneOne('fixed.docx', 1, 0))).toBeVisible();
});

test('with several files the list and the status line say which one was not read and why', async ({ page }) => {
  await openApp(page);
  const chooser = page.waitForEvent('filechooser');
  await page.getByRole('button', { name: buttonCopy.pickFiles }).click();
  await (await chooser).setFiles([xlsFile(), docxFile('first.docx'), docxFile('second.docx')]);
  await expect(statusLine(page, statusText.doneSome(3, 2, 1))).toBeVisible({ timeout: 20_000 });

  // The row says so without a press, and drops the notes about using the file as the baseline.
  const list = page.getByRole('region', { name: workspaceCopy.list, exact: true });
  const rows = list.locator('[data-file-history-row]');
  await expect(rows).toHaveCount(3);
  const unread = rows.filter({ hasText: XLS_NAME });
  await expect(unread).toContainText(listCopy.problem(errorCopy.unsupportedFile.xlsWhy));
  await expect(unread).not.toContainText(fileHistoryCopy.setUnavailable);
  await expect(unread).not.toContainText(fileHistoryCopy.appliedUnknown);
  await expect(list.locator('[data-file-problem]')).toHaveCount(1);

  // The status line names the file; the name opens its reason.
  await expect(resultRegion(page).getByRole('alert')).toHaveCount(0);
  await page.getByRole('button', { name: statusText.showReason(XLS_NAME) }).click();
  const heading = resultRegion(page).getByRole('heading', { level: 2, name: XLS_NAME });
  await expect(heading).toBeFocused();
  await expect(resultRegion(page).getByRole('alert')).toContainText(errorCopy.unsupportedFile.xlsWhy);
});
