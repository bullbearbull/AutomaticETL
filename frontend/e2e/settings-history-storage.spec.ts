import type { Locator, Page } from '@playwright/test';
import { appCopy, buttonCopy, tabLabels } from '../src/copy/common.ts';
import { startCopy } from '../src/features/database/copy.ts';
import { fileHistoryCopy } from '../src/copy/fileHistory.ts';
import { settingsCopy as settingsTabCopy } from '../src/features/settings/copy.ts';
import { formatStorageSize } from '../src/features/settings/historyStorage.ts';
import { historyStorageCopy } from '../src/features/settings/historyStorageCopy.ts';
import { openApp, tabPanel, type FilePayload } from './support/app.ts';
import { expectNoAxeViolations } from './support/axe.ts';
import { expect, test } from './support/fixtures.ts';
import { ORIGIN } from './support/server.ts';

/** A CSV large enough that its stored size shows in tenths of an MB. */
function makeCsv(targetBytes: number): Buffer {
  const rows = ['id,note'];
  let size = 'id,note\n'.length;
  let nextId = 1;
  while (size < targetBytes) {
    const line = `${nextId},${'x'.repeat(48)}`;
    rows.push(line);
    size += line.length + 1;
    nextId += 1;
  }
  return Buffer.from(`${rows.join('\n')}\n`, 'utf-8');
}

const EARLIER: FilePayload = { name: 'report.csv', mimeType: 'text/csv', buffer: makeCsv(160 * 1024) };
const LATER: FilePayload = { name: 'report.csv', mimeType: 'text/csv', buffer: makeCsv(120 * 1024) };

interface HistoryEventRecord {
  type: string;
  detail: unknown;
}

function historySection(page: Page): Locator {
  return tabPanel(page, tabLabels.settings).getByRole('region', {
    name: historyStorageCopy.heading,
    exact: true,
  });
}

async function openSettingsTab(page: Page): Promise<Locator> {
  const tabList = page.getByRole('tablist', { name: appCopy.tabListLabel });
  await tabList.getByRole('tab', { name: tabLabels.settings }).click();
  const panel = tabPanel(page, tabLabels.settings);
  await expect(panel.getByText(settingsTabCopy.lead)).toBeVisible();
  return panel;
}

/** Opens the DB tab, stores both versions of the same name, and pins the earlier one. */
async function storeTwoVersionsAndPinEarlier(page: Page): Promise<void> {
  await openApp(page);
  const tabList = page.getByRole('tablist', { name: appCopy.tabListLabel });
  await tabList.getByRole('tab', { name: tabLabels.database }).click();
  const panel = tabPanel(page, tabLabels.database);
  await expect(panel.getByRole('heading', { level: 2, name: startCopy.title })).toBeVisible();

  for (const [index, file] of [EARLIER, LATER].entries()) {
    const stored = page.waitForResponse(
      (response) => new URL(response.url()).pathname === '/api/history/add',
    );
    const chooser = page.waitForEvent('filechooser');
    const button = index === 0 ? buttonCopy.pickFiles : buttonCopy.addFiles;
    await panel.getByRole('button', { name: button }).click();
    await (await chooser).setFiles([file]);
    expect((await stored).ok()).toBe(true);
  }
  await expect(panel.getByRole('button', { name: /DB 파일로 저장/ })).toBeVisible({ timeout: 20_000 });

  const row = panel.locator('[data-file-history-row]');
  await expect(row).toHaveCount(1);
  await row.getByRole('button', { name: fileHistoryCopy.expandLabel('report.csv', 2) }).click();
  const versions = row.getByRole('listitem');
  await expect(versions).toHaveCount(2);

  const pinned = page.waitForResponse(
    (response) => new URL(response.url()).pathname === '/api/history/pin',
  );
  await versions.nth(1).getByRole('checkbox').check();
  expect((await pinned).ok()).toBe(true);
  await expect(versions.nth(1).getByRole('checkbox')).toBeChecked();
}

test('shows the stored file history, deletes one pinned version after a confirm, then clears all', async ({
  page,
  context,
  request,
}) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write'], { origin: ORIGIN });
  await storeTwoVersionsAndPinEarlier(page);

  const usageResponse = await request.get('/api/history/usage');
  expect(usageResponse.ok()).toBe(true);
  const usage = (await usageResponse.json()) as { path: string };
  const totalSize = formatStorageSize(EARLIER.buffer.length + LATER.buffer.length);
  const remainingSize = formatStorageSize(LATER.buffer.length);

  await openSettingsTab(page);
  const section = historySection(page);
  const empty = section.getByText(historyStorageCopy.empty);

  // Usage: two files and their total size; the folder path waits inside 자세히.
  await expect(section.getByText(historyStorageCopy.usage(2, totalSize))).toBeVisible();
  await expect(section.locator('[data-history-storage-version]')).toHaveCount(2);
  await expect(section.getByText(historyStorageCopy.pinnedTag)).toHaveCount(1);
  await expect(section.getByText(usage.path, { exact: true })).toBeHidden();
  await expect(empty).toHaveCount(0);
  await expectNoAxeViolations(page);

  // 자세히 opens the folder path and its copy button writes the path to the clipboard.
  await section.getByRole('button', { name: historyStorageCopy.detailsSummary }).click();
  await expect(section.getByText(usage.path, { exact: true })).toBeVisible();
  await section.getByRole('button', { name: historyStorageCopy.copyPathButton }).click();
  await expect(section.getByText(historyStorageCopy.copiedPath)).toBeVisible();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(usage.path);

  await page.evaluate(() => {
    const store = window as unknown as { __historyEvents: HistoryEventRecord[] };
    store.__historyEvents = [];
    window.addEventListener('autoetl:history-changed', (event) => {
      store.__historyEvents.push({
        type: event.type,
        detail: (event as CustomEvent).detail,
      });
    });
  });

  // Deleting the pinned version asks first, names the pin, and focuses the first button.
  const pinnedRow = section
    .locator('[data-history-storage-version]')
    .filter({ hasText: historyStorageCopy.pinnedTag });
  await expect(pinnedRow).toHaveCount(1);
  const deleteButton = pinnedRow.getByRole('button');
  await deleteButton.click();

  const dialog = page.getByRole('alertdialog');
  await expect(dialog).toBeVisible();
  await expect(dialog).toContainText(historyStorageCopy.deleteVersion.title);
  await expect(dialog).toContainText(historyStorageCopy.deleteVersion.pinnedNote);
  const firstButton = dialog.getByRole('button').first();
  await expect(firstButton).toHaveText(historyStorageCopy.deleteVersion.confirm);
  await expect(firstButton).toBeFocused();
  await expectNoAxeViolations(page);

  // Esc cancels: nothing is deleted and focus returns to the button that opened the dialog.
  await page.keyboard.press('Escape');
  await expect(dialog).toHaveCount(0);
  await expect(deleteButton).toBeFocused();
  await expect(section.locator('[data-history-storage-version]')).toHaveCount(2);

  // Confirming deletes the version, updates usage and list, and announces the change once.
  await deleteButton.click();
  await expect(dialog).toBeVisible();
  const deleted = page.waitForResponse(
    (response) => new URL(response.url()).pathname === '/api/history/delete',
  );
  await dialog
    .getByRole('button', { name: historyStorageCopy.deleteVersion.confirm, exact: true })
    .click();
  expect((await deleted).ok()).toBe(true);

  await expect(section.getByText(historyStorageCopy.deletedVersionNotice(true))).toBeVisible();
  await expect(section.getByText(historyStorageCopy.usage(1, remainingSize))).toBeVisible();
  await expect(section.locator('[data-history-storage-version]')).toHaveCount(1);
  await expect(section.getByText(historyStorageCopy.pinnedTag)).toHaveCount(0);
  await expect
    .poll(() =>
      page.evaluate(
        () => (window as unknown as { __historyEvents: HistoryEventRecord[] }).__historyEvents.length,
      ),
    )
    .toBe(1);
  const events = await page.evaluate(
    () => (window as unknown as { __historyEvents: HistoryEventRecord[] }).__historyEvents,
  );
  expect(events).toEqual([{ type: 'autoetl:history-changed', detail: null }]);
  await expectNoAxeViolations(page);

  // 모두 지우기 asks again with the count and size; the first press alone deletes nothing.
  const deleteAllButton = section.getByRole('button', {
    name: historyStorageCopy.deleteAllButton,
    exact: true,
  });
  await deleteAllButton.click();
  await expect(dialog).toBeVisible();
  await expect(dialog).toContainText(historyStorageCopy.deleteAll.title);
  await expect(dialog).toContainText(historyStorageCopy.deleteAll.body(1, 1, remainingSize));
  await expect(dialog).not.toContainText(historyStorageCopy.deleteAll.pinnedNote(1));
  const allFirstButton = dialog.getByRole('button').first();
  await expect(allFirstButton).toHaveText(historyStorageCopy.deleteAll.confirm);
  await expect(allFirstButton).toBeFocused();
  await expect(section.locator('[data-history-storage-version]')).toHaveCount(1);

  const cleared = page.waitForResponse(
    (response) => new URL(response.url()).pathname === '/api/history/delete-all',
  );
  await allFirstButton.click();
  expect((await cleared).ok()).toBe(true);

  await expect(section.getByText(historyStorageCopy.deletedAllNotice(false))).toBeVisible();
  await expect(section.getByText(historyStorageCopy.usage(0, '0MB'))).toBeVisible();
  await expect(empty).toBeVisible();
  await expect(section.locator('[data-history-storage-version]')).toHaveCount(0);
  await expect(deleteAllButton).toBeDisabled();
  await expect
    .poll(() =>
      page.evaluate(
        () => (window as unknown as { __historyEvents: HistoryEventRecord[] }).__historyEvents.length,
      ),
    )
    .toBe(2);
  await expectNoAxeViolations(page);
});

for (const [status, kind] of [
  [403, 'forbidden'],
  [409, 'conflict'],
] as const) {
  test(`a ${status} history refusal turns the section buttons off and shows the reason`, async ({
    page,
  }) => {
    await page.route(/\/api\/history(\/usage)?$/, (route) =>
      route.fulfill({ status, json: { error: `history refused (${status})` } }),
    );
    await openApp(page);
    await openSettingsTab(page);
    const section = historySection(page);

    await expect(section.getByText(historyStorageCopy.unavailable[kind].what)).toBeVisible();
    await expect(section.getByText(historyStorageCopy.unavailable[kind].why)).toBeVisible();
    await expect(
      section.getByRole('button', { name: historyStorageCopy.deleteAllButton, exact: true }),
    ).toBeDisabled();
    await expectNoAxeViolations(page);
  });
}

test('a refused delete turns the buttons off, keeps the list, and shows the reason', async ({
  page,
  request,
}) => {
  const added = await request.post('/api/history/add', {
    data: {
      filename: 'keep.csv',
      content_base64: Buffer.from('id,name\n1,row\n', 'utf-8').toString('base64'),
    },
  });
  expect(added.ok()).toBe(true);

  await page.route('**/api/history/delete', (route) =>
    route.fulfill({
      status: 409,
      json: { error: '파일 이력 폴더를 읽거나 쓸 수 없어요.' },
    }),
  );
  await openApp(page);
  await openSettingsTab(page);
  const section = historySection(page);
  const versionRow = section.locator('[data-history-storage-version]');
  await expect(versionRow).toHaveCount(1);

  await versionRow.getByRole('button').click();
  const dialog = page.getByRole('alertdialog');
  await dialog
    .getByRole('button', { name: historyStorageCopy.deleteVersion.confirm, exact: true })
    .click();

  await expect(section.getByText(historyStorageCopy.unavailable.conflict.what)).toBeVisible();
  await expect(versionRow).toHaveCount(1);
  await expect(versionRow.getByRole('button')).toBeDisabled();
  await expect(
    section.getByRole('button', { name: historyStorageCopy.deleteAllButton, exact: true }),
  ).toBeDisabled();
  await expectNoAxeViolations(page);
});

test('files stored while the settings tab is in the background show when it is opened again', async ({
  page,
}) => {
  await openApp(page);
  await openSettingsTab(page);
  const section = historySection(page);
  await expect(section.getByText(historyStorageCopy.empty)).toBeVisible();
  const deleteAll = section.getByRole('button', { name: historyStorageCopy.deleteAllButton, exact: true });
  await expect(deleteAll).toBeDisabled();

  // The settings tab stays mounted while a file is stored from the DB tab.
  const tabList = page.getByRole('tablist', { name: appCopy.tabListLabel });
  await tabList.getByRole('tab', { name: tabLabels.database }).click();
  const panel = tabPanel(page, tabLabels.database);
  await expect(panel.getByRole('heading', { level: 2, name: startCopy.title })).toBeVisible();
  const stored = page.waitForResponse((response) => new URL(response.url()).pathname === '/api/history/add');
  const chooser = page.waitForEvent('filechooser');
  await panel.getByRole('button', { name: buttonCopy.pickFiles }).click();
  await (await chooser).setFiles([EARLIER]);
  expect((await stored).ok()).toBe(true);

  // Coming back reads the usage and the list again.
  await openSettingsTab(page);
  await expect(
    section.getByText(historyStorageCopy.usage(1, formatStorageSize(EARLIER.buffer.length))),
  ).toBeVisible();
  await expect(section.locator('[data-history-storage-version]')).toHaveCount(1);
  await expect(deleteAll).toBeEnabled();
});

test('a failed delete shows the failure notice and leaves the buttons usable', async ({
  page,
  request,
}) => {
  const added = await request.post('/api/history/add', {
    data: {
      filename: 'keep.csv',
      content_base64: Buffer.from('id,name\n1,row\n', 'utf-8').toString('base64'),
    },
  });
  expect(added.ok()).toBe(true);

  await page.route('**/api/history/delete', (route) =>
    route.fulfill({ status: 500, json: { error: 'internal failure' } }),
  );
  await openApp(page);
  await openSettingsTab(page);
  const section = historySection(page);
  const versionRow = section.locator('[data-history-storage-version]');
  await expect(versionRow).toHaveCount(1);

  await versionRow.getByRole('button').click();
  const dialog = page.getByRole('alertdialog');
  await dialog
    .getByRole('button', { name: historyStorageCopy.deleteVersion.confirm, exact: true })
    .click();

  await expect(section.getByText(historyStorageCopy.failure.server.what)).toBeVisible();
  await expect(versionRow).toHaveCount(1);
  await expect(versionRow.getByRole('button')).toBeEnabled();
  await expect(
    section.getByRole('button', { name: historyStorageCopy.deleteAllButton, exact: true }),
  ).toBeEnabled();
  await expectNoAxeViolations(page);
});
