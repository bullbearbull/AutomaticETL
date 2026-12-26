/**
 * A list file of the stored history that cannot be read: the tabs open empty
 * and say why, and the settings tab can clear what the list no longer shows.
 */
import { writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { buttonCopy, errorCopy, tabLabels } from '../src/copy/common.ts';
import { fileListBrokenCopy } from '../src/copy/fileHistory.ts';
import { exportCopy } from '../src/features/database/copy.ts';
import { historyStorageCopy } from '../src/features/settings/historyStorageCopy.ts';
import { openApp, tabPanel, type FilePayload } from './support/app.ts';
import { expectNoAxeViolations } from './support/axe.ts';
import { expect, test } from './support/fixtures.ts';
import { deleteAllInSettings, fileRows, historySection, openTab, pick } from './support/history.ts';

const CSV: FilePayload = {
  name: 'report.csv',
  mimeType: 'text/csv',
  buffer: Buffer.from('id,note\n1,first\n2,second\n', 'utf-8'),
};

/** Breaks the list file the way a cut-off write would. */
async function breakListFile(): Promise<void> {
  const folder = process.env.AUTOETL_E2E_HISTORY_DIR;
  if (folder === undefined) throw new Error('AUTOETL_E2E_HISTORY_DIR is not set');
  await writeFile(join(folder, 'index.json'), '{"names": [', 'utf-8');
}

test('the three tabs say the stored list is broken, and settings clears what is left', async ({ page }) => {
  await openApp(page);
  const database = await openTab(page, tabLabels.database);
  await pick(page, database, CSV, buttonCopy.pickFiles);
  await expect(fileRows(database)).toHaveCount(1);

  await breakListFile();
  await openApp(page);
  for (const label of [tabLabels.extract, tabLabels.database, tabLabels.search]) {
    const panel = await openTab(page, label);
    await expect(panel.getByRole('alert')).toContainText(fileListBrokenCopy.what);
    await expect(panel.getByRole('button', { name: buttonCopy.pickFiles })).toBeVisible();
    await expectNoAxeViolations(page);
  }

  // The settings tab does not call the history empty, and 모두 지우기 is open.
  await openTab(page, tabLabels.settings);
  const section = historySection(page);
  await expect(section.getByText(historyStorageCopy.listBroken)).toBeVisible();
  await expect(section.getByText(historyStorageCopy.empty)).toHaveCount(0);
  await expectNoAxeViolations(page);
  await deleteAllInSettings(page);
  await expect(section.getByText(historyStorageCopy.listBroken)).toHaveCount(0);

  await openApp(page);
  await openTab(page, tabLabels.database);
  await expect(tabPanel(page, tabLabels.database).getByText(fileListBrokenCopy.what)).toHaveCount(0);
});

test('a file added after the broken list takes the notice away', async ({ page }) => {
  await breakListFile();
  await openApp(page);
  const panel = await openTab(page, tabLabels.database);
  await expect(panel.getByText(fileListBrokenCopy.what)).toBeVisible();
  await pick(page, panel, CSV, buttonCopy.pickFiles);
  await expect(fileRows(panel)).toHaveCount(1);
  await expect(panel.getByText(fileListBrokenCopy.what)).toHaveCount(0);
});

test('a screen left open over a restart points to the new screen', async ({ page }) => {
  await page.route('**/api/analyze-tables', (route) =>
    route.fulfill({ status: 401, json: { error: '접근이 거부되었다.' } }),
  );
  await page.route('**/api/download/**', (route) =>
    route.fulfill({ status: 401, json: { error: '접근이 거부되었다.' } }),
  );
  await openApp(page);
  const panel = await openTab(page, tabLabels.database);
  await pick(page, panel, CSV, buttonCopy.pickFiles);
  await expect(panel.getByRole('alert')).toContainText(errorCopy.restarted.how);

  // The same after a result: a download that is refused does not ask to press again.
  await page.unroute('**/api/analyze-tables');
  await openApp(page);
  await openTab(page, tabLabels.database);
  await panel.getByRole('button', { name: /DB 파일로 저장/ }).click();
  await expect(panel.getByText(errorCopy.restarted.how)).toBeVisible();
  await expect(panel.getByText(exportCopy.dbDownloadFailed)).toHaveCount(0);
});
