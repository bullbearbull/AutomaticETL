/** Steps of the specs that check the file history the three tabs share. */
import type { Locator, Page } from '@playwright/test';
import { appCopy, tabLabels } from '../../src/copy/common.ts';
import { fileHistoryCopy } from '../../src/copy/fileHistory.ts';
import { historyStorageCopy } from '../../src/features/settings/historyStorageCopy.ts';
import { tabPanel, type FilePayload } from './app.ts';
import { expect } from './fixtures.ts';

/** Opens an app tab and returns its panel. */
export async function openTab(page: Page, label: string): Promise<Locator> {
  const tabList = page.getByRole('tablist', { name: appCopy.tabListLabel });
  await tabList.getByRole('tab', { name: label }).click();
  return tabPanel(page, label);
}

/** Waits for the answer of one POST to a history route, started by `act`. */
export async function answered(page: Page, path: string, act: () => Promise<unknown>): Promise<void> {
  const response = page.waitForResponse((candidate) => new URL(candidate.url()).pathname === path);
  await act();
  expect((await response).ok()).toBe(true);
}

/** Picks one file in `panel` and waits until the server stored it. */
export async function pick(page: Page, panel: Locator, file: FilePayload, button: string): Promise<void> {
  await answered(page, '/api/history/add', async () => {
    const chooser = page.waitForEvent('filechooser');
    await panel.getByRole('button', { name: button }).click();
    await (await chooser).setFiles([file]);
  });
}

/** The rows of a tab's file list, one per name. */
export function fileRows(panel: Locator): Locator {
  return panel.locator('[data-file-history-row]');
}

/** Opens the versions of `name` and returns them, newest first. */
export async function openVersions(panel: Locator, name: string, count: number): Promise<Locator> {
  const row = fileRows(panel).filter({ hasText: name });
  await row.getByRole('button', { name: fileHistoryCopy.expandLabel(name, count) }).click();
  const versions = row.locator('[data-file-history-version]');
  await expect(versions).toHaveCount(count);
  return versions;
}

/** The settings tab's list of the files kept on this PC. */
export function historySection(page: Page): Locator {
  return tabPanel(page, tabLabels.settings).getByRole('region', {
    name: historyStorageCopy.heading,
    exact: true,
  });
}

/** Deletes every stored version from the settings tab. */
export async function deleteAllInSettings(page: Page): Promise<void> {
  await openTab(page, tabLabels.settings);
  const section = historySection(page);
  const deleteAll = section.getByRole('button', { name: historyStorageCopy.deleteAllButton, exact: true });
  await expect(deleteAll).toBeEnabled();
  await deleteAll.click();
  await answered(page, '/api/history/delete-all', () =>
    page
      .getByRole('alertdialog')
      .getByRole('button', { name: historyStorageCopy.deleteAll.confirm, exact: true })
      .click(),
  );
  await expect(section.getByText(historyStorageCopy.empty)).toBeVisible();
}
