import type { Page } from '@playwright/test';
import { buttonCopy, tabLabels } from '../src/copy/common.ts';
import { fileHistoryCopy, fileStorageCopy } from '../src/copy/fileHistory.ts';
import { startCopy as databaseStartCopy } from '../src/features/database/copy.ts';
import { listCopy } from '../src/features/extract/copy.ts';
import { resultCopy, searchErrorCopy, startCopy as searchStartCopy } from '../src/features/search/copy.ts';
import { historyStorageCopy } from '../src/features/settings/historyStorageCopy.ts';
import { openApp, tabPanel, type FilePayload } from './support/app.ts';
import { docxFile } from './support/docx.ts';
import { expect, test } from './support/fixtures.ts';
import {
  answered,
  deleteAllInSettings,
  fileRows,
  historySection,
  openTab,
  openVersions,
  pick,
} from './support/history.ts';
import { xlsxFile } from './support/xlsx.ts';

/** Every tab that takes files opens an XLSX. */
const NAME = 'stock.xlsx';
const EARLIER = xlsxFile(NAME, [
  ['code', 'item'],
  ['A1', 'pencil'],
  ['A2', 'eraser'],
]);
const LATER = xlsxFile(NAME, [
  ['code', 'item'],
  ['A1', 'notebook'],
  ['A2', 'eraser'],
]);
const OTHER = xlsxFile('price.xlsx', [
  ['code', 'price'],
  ['A1', '100'],
  ['A2', '200'],
]);

const SAVE_DB = /DB 파일로 저장/;

function csv(name: string, text: string): FilePayload {
  return { name, mimeType: 'text/csv', buffer: Buffer.from(text, 'utf-8') };
}

/** The base64 contents of the files the page sent to `path`, one entry per request. */
function sentTo(page: Page, path: string): string[][] {
  const sent: string[][] = [];
  page.on('request', (request) => {
    if (new URL(request.url()).pathname !== path || request.method() !== 'POST') return;
    const body = JSON.parse(request.postData() ?? '{}') as { files?: Array<{ content_base64?: string }> };
    if (body.files) sent.push(body.files.map((file) => file.content_base64 ?? ''));
  });
  return sent;
}

test('files and pins of one tab reach the two tabs that are already open', async ({ page }) => {
  await openApp(page);
  const extract = tabPanel(page, tabLabels.extract);
  const database = await openTab(page, tabLabels.database);
  await expect(database.getByRole('heading', { level: 2, name: databaseStartCopy.title })).toBeVisible();
  const search = await openTab(page, tabLabels.search);
  await expect(search.getByRole('heading', { level: 2, name: searchStartCopy.title })).toBeVisible();
  const analyzed = sentTo(page, '/api/analyze-tables');
  const earlier = EARLIER.buffer.toString('base64');
  const later = LATER.buffer.toString('base64');

  // A file stored in the extract tab joins the other two.
  await openTab(page, tabLabels.extract);
  await pick(page, extract, EARLIER, buttonCopy.pickFiles);
  await openTab(page, tabLabels.database);
  await expect(fileRows(database)).toHaveCount(1);
  await expect(database.getByRole('button', { name: SAVE_DB })).toBeVisible({ timeout: 20_000 });
  expect(analyzed.at(-1)).toEqual([earlier]);

  // A newer version stored in the DB tab becomes the baseline of the others.
  await pick(page, database, LATER, buttonCopy.addFiles);
  await openTab(page, tabLabels.search);
  const inSearch = await openVersions(search, NAME, 2);
  await openTab(page, tabLabels.extract);
  const inExtract = await openVersions(extract, NAME, 2);
  await expect(extract.getByText('notebook').first()).toBeVisible({ timeout: 20_000 });

  // A pin set in the search tab: the others use that version.
  await openTab(page, tabLabels.search);
  await expect(search.getByRole('searchbox', { name: resultCopy.searchForm.label })).toBeEnabled({ timeout: 20_000 });
  await answered(page, '/api/history/pin', () => inSearch.nth(1).getByRole('checkbox').check());
  await openTab(page, tabLabels.extract);
  await expect(inExtract.nth(1).getByRole('checkbox')).toBeChecked();
  await expect(extract.getByText('pencil').first()).toBeVisible({ timeout: 20_000 });
  await openTab(page, tabLabels.database);
  const inDatabase = await openVersions(database, NAME, 2);
  await expect(inDatabase.nth(1).getByRole('checkbox')).toBeChecked();
  await expect.poll(() => analyzed.at(-1), { timeout: 20_000 }).toEqual([earlier]);

  // Taking the pin off in the DB tab brings the newest version back everywhere.
  await answered(page, '/api/history/pin', () => inDatabase.nth(1).getByRole('checkbox').uncheck());
  await openTab(page, tabLabels.search);
  await expect(inSearch.nth(1).getByRole('checkbox')).not.toBeChecked();
  await openTab(page, tabLabels.extract);
  await expect(inExtract.nth(1).getByRole('checkbox')).not.toBeChecked();
  await expect(extract.getByText('notebook').first()).toBeVisible({ timeout: 20_000 });
  await openTab(page, tabLabels.database);
  await expect.poll(() => analyzed.at(-1), { timeout: 20_000 }).toEqual([later]);
});

test('a file taken off the list does not come back because of another tab', async ({ page }) => {
  await openApp(page);
  const extract = tabPanel(page, tabLabels.extract);
  await pick(page, extract, EARLIER, buttonCopy.pickFiles);
  await pick(page, extract, OTHER, buttonCopy.addFiles);
  const database = await openTab(page, tabLabels.database);
  const search = await openTab(page, tabLabels.search);
  await expect(fileRows(search)).toHaveCount(2);
  await openTab(page, tabLabels.database);
  await expect(fileRows(database)).toHaveCount(2);

  // Taken off here only: the file stays in this PC's history, and the list says so.
  await fileRows(database).filter({ hasText: NAME }).getByRole('button', { name: listCopy.removeButton }).click();
  await expect(fileRows(database)).toHaveCount(1);
  await expect(database.getByText(fileHistoryCopy.announceRemoved(NAME))).toBeAttached();
  await expect(database.getByText(fileStorageCopy.inList)).toBeVisible();

  // Another tab pins the other file, and the settings tab deletes it.
  await openTab(page, tabLabels.search);
  await expect(fileRows(search)).toHaveCount(2);
  const other = fileRows(search).filter({ hasText: OTHER.name });
  await answered(page, '/api/history/pin', () => other.getByRole('checkbox').check());
  await openTab(page, tabLabels.database);
  await expect(fileRows(database).getByRole('checkbox')).toBeChecked();
  await expect(fileRows(database)).toHaveCount(1);

  await openTab(page, tabLabels.settings);
  const stored = historySection(page).locator('[data-history-storage-name]');
  await stored.filter({ hasText: OTHER.name }).getByRole('button').click();
  await answered(page, '/api/history/delete', () =>
    page
      .getByRole('alertdialog')
      .getByRole('button', { name: historyStorageCopy.deleteVersion.confirm, exact: true })
      .click(),
  );
  await openTab(page, tabLabels.search);
  await expect(fileRows(search)).toHaveCount(1);
  await openTab(page, tabLabels.database);
  await expect(fileRows(database)).toHaveCount(0);
  await expect(database.getByRole('heading', { level: 2, name: databaseStartCopy.title })).toBeVisible();
});

test('files deleted while the DB tab analyzes leave it, also when the default version changes', async ({ page }) => {
  await openApp(page);
  const database = await openTab(page, tabLabels.database);
  await pick(page, database, csv('list.csv', 'id,item\n1,first\n'), buttonCopy.pickFiles);
  await expect(database.getByRole('button', { name: SAVE_DB })).toBeVisible({ timeout: 20_000 });

  // The next analysis waits until the test lets it go.
  let release: () => void = () => undefined;
  const released = new Promise<void>((resolve) => {
    release = resolve;
  });
  let held = 0;
  await page.route('**/api/analyze-tables', async (route) => {
    held += 1;
    await released;
    await route.continue();
  });
  await pick(page, database, csv('list.csv', 'id,item\n1,first\n2,second\n'), buttonCopy.addFiles);
  await expect.poll(() => held).toBe(1);

  await deleteAllInSettings(page);
  await answered(page, '/api/history/policy', () =>
    tabPanel(page, tabLabels.settings).locator('[data-policy-option="oldest"]').click(),
  );
  await openTab(page, tabLabels.database);
  await expect(fileRows(database)).toHaveCount(1);

  release();
  await expect(database.getByRole('heading', { level: 2, name: databaseStartCopy.title })).toBeVisible({
    timeout: 20_000,
  });
  await expect(fileRows(database)).toHaveCount(0);
});

test('deleting a pinned version brings the version that stays back as the baseline', async ({ page }) => {
  await openApp(page);
  const extract = tabPanel(page, tabLabels.extract);
  await pick(page, extract, EARLIER, buttonCopy.pickFiles);
  await pick(page, extract, LATER, buttonCopy.addFiles);
  const database = await openTab(page, tabLabels.database);
  const versions = await openVersions(database, NAME, 2);
  await answered(page, '/api/history/pin', () => versions.nth(1).getByRole('checkbox').check());

  await openTab(page, tabLabels.settings);
  await historySection(page).locator('[data-history-storage-version]').nth(1).getByRole('button').click();
  await answered(page, '/api/history/delete', () =>
    page
      .getByRole('alertdialog')
      .getByRole('button', { name: historyStorageCopy.deleteVersion.confirm, exact: true })
      .click(),
  );
  for (const [label, panel] of [
    [tabLabels.database, database],
    [tabLabels.extract, extract],
  ] as const) {
    await openTab(page, label);
    await expect(fileRows(panel).getByRole('checkbox')).toHaveCount(1);
    await expect(fileRows(panel).getByRole('checkbox')).not.toBeChecked();
    await expect(fileRows(panel).getByText(fileHistoryCopy.latestTag)).toBeVisible();
  }
});

test('the keyboard stays on the Set box after a pin is set and taken off', async ({ page }) => {
  await openApp(page);
  const extract = tabPanel(page, tabLabels.extract);
  await pick(page, extract, EARLIER, buttonCopy.pickFiles);
  await pick(page, extract, LATER, buttonCopy.addFiles);

  for (const label of [tabLabels.extract, tabLabels.database, tabLabels.search]) {
    const panel = await openTab(page, label);
    const versions = await openVersions(panel, NAME, 2);
    const set = versions.nth(1).getByRole('checkbox');
    // The search tab builds its index when it opens; a press does nothing until then.
    await expect(set).toBeEnabled({ timeout: 20_000 });
    await set.focus();
    await answered(page, '/api/history/pin', () => page.keyboard.press('Space'));
    await expect(set).toBeChecked();
    // The search tab builds its index again first; the box is off until then.
    await expect(set).toBeEnabled({ timeout: 20_000 });
    await expect(set).toBeFocused();
    await answered(page, '/api/history/pin', () => page.keyboard.press('Space'));
    await expect(set).not.toBeChecked();
    await expect(set).toBeEnabled({ timeout: 20_000 });
    await expect(set).toBeFocused();
    await page.keyboard.press('Tab');
    await expect(versions.nth(1).getByRole('button', { name: listCopy.removeButton })).toBeFocused();
  }
});

test('deleting every record with the keyboard keeps the focus in its section', async ({ page }) => {
  await openApp(page);
  await pick(page, tabPanel(page, tabLabels.extract), EARLIER, buttonCopy.pickFiles);
  await openTab(page, tabLabels.settings);
  const section = historySection(page);
  await section.getByRole('button', { name: historyStorageCopy.deleteAllButton, exact: true }).focus();
  await page.keyboard.press('Enter');
  const confirm = page
    .getByRole('alertdialog')
    .getByRole('button', { name: historyStorageCopy.deleteAll.confirm, exact: true });
  await expect(confirm).toBeFocused();
  await answered(page, '/api/history/delete-all', () => page.keyboard.press('Enter'));
  await expect(section.getByText(historyStorageCopy.empty)).toBeVisible();
  await expect(section.getByRole('heading', { name: historyStorageCopy.heading })).toBeFocused();
  await page.keyboard.press('Tab');
  await expect(section.getByRole('button', { name: historyStorageCopy.detailsSummary })).toBeFocused();
});

test('a table condition that fails leaves the keyboard on its button', async ({ page }) => {
  await openApp(page);
  const search = await openTab(page, tabLabels.search);
  await pick(page, search, docxFile(), buttonCopy.pickFiles);
  await search.getByRole('tab', { name: /문서 속 표/ }).click();
  await search.getByRole('button', { name: resultCopy.tables.sqlSummary }).click();
  await search.getByRole('textbox', { name: resultCopy.tables.sqlLabel }).fill('SELECT nothing FROM');
  const run = search.getByRole('button', { name: resultCopy.tables.runSql });
  // Opening the tables reads the whole table first; the button waits for that answer.
  await expect(run).not.toHaveAttribute('aria-disabled', 'true');
  await run.focus();
  await answeredWithError(page, '/api/docindex/table-sql', () => page.keyboard.press('Enter'));
  await expect(search.getByRole('alert')).toContainText(searchErrorCopy.sqlFailed.what);
  await expect(run).toBeFocused();
});

/** Waits for a refused request, started by `act`. */
async function answeredWithError(page: Page, path: string, act: () => Promise<unknown>): Promise<void> {
  const response = page.waitForResponse((candidate) => new URL(candidate.url()).pathname === path);
  await act();
  expect((await response).status()).toBe(400);
}

test('every start screen says where added files are kept and where to delete them', async ({ page }) => {
  await openApp(page);
  for (const label of [tabLabels.extract, tabLabels.database, tabLabels.search]) {
    const panel = await openTab(page, label);
    await expect(panel.getByText(fileStorageCopy.beforeAdd)).toBeVisible();
  }
  const settings = await openTab(page, tabLabels.settings);
  await expect(settings.getByText(historyStorageCopy.description)).toBeVisible();
});
