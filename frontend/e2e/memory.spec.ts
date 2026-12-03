import { appCopy, appTabStatusCopy, buttonCopy, tabLabels } from '../src/copy/common.ts';
import {
  purposeCopy as dbPurposeCopy,
  settingsCopy as dbSettingsCopy,
} from '../src/features/database/copy.ts';
import { settingsCopy as searchSettingsCopy } from '../src/features/search/copy.ts';
import { settingsCopy as appSettingsCopy } from '../src/features/settings/copy.ts';
import { TAB_MEMORY_STORAGE_KEY } from '../src/lib/tabMemory.ts';
import { openApp, tabPanel } from './support/app.ts';
import { expectNoAxeViolations } from './support/axe.ts';
import { expect, test } from './support/fixtures.ts';

test('search and database settings persist across reload and reset cleanly from Settings tab', async ({
  page,
}) => {
  await openApp(page);
  const tabList = page.getByRole('tablist', { name: appCopy.tabListLabel });

  // 1. Change Search settings.
  await tabList.getByRole('tab', { name: tabLabels.search }).click();
  const searchPanel = tabPanel(page, tabLabels.search);
  await searchPanel.getByRole('button', { name: searchSettingsCopy.heading }).click();
  await searchPanel.getByLabel(searchSettingsCopy.topK.label).fill('12');
  await searchPanel.getByLabel(searchSettingsCopy.topK.label).blur();
  await searchPanel.getByLabel(searchSettingsCopy.synonyms.label).fill('휴가=연차');
  await searchPanel.getByLabel(searchSettingsCopy.reranker.label).selectOption('onnx');

  // 2. Change Database settings.
  await tabList.getByRole('tab', { name: tabLabels.database }).click();
  const dbPanel = tabPanel(page, tabLabels.database);
  await dbPanel.getByText('통계·분석용', { exact: true }).click();
  await expect(dbPanel.getByRole('radio', { name: /통계·분석용/ })).toBeChecked();
  await dbPanel.getByRole('button', { name: dbSettingsCopy.heading }).click();
  await dbPanel.getByLabel(dbSettingsCopy.dbEngine.label).selectOption('duckdb');
  const mgmtCheckbox = dbPanel.getByRole('checkbox', {
    name: dbSettingsCopy.includeManagementTables.label,
  });
  await expect(mgmtCheckbox).toBeChecked();
  await dbPanel.getByText(dbSettingsCopy.includeManagementTables.label).click();
  await expect(mgmtCheckbox).not.toBeChecked();

  // 3. Reload and confirm remembered values come back.
  await page.reload();
  const tabsAfterReload = page.getByRole('tablist', { name: appCopy.tabListLabel });
  const reloadedDbPanel = tabPanel(page, tabLabels.database);
  await expect(reloadedDbPanel.getByRole('radio', { name: /통계·분석용/ })).toBeChecked();
  await reloadedDbPanel.getByRole('button', { name: dbSettingsCopy.heading }).click();
  await expect(reloadedDbPanel.getByLabel(dbSettingsCopy.dbEngine.label)).toHaveValue('duckdb');
  await expect(
    reloadedDbPanel.getByRole('checkbox', { name: dbSettingsCopy.includeManagementTables.label }),
  ).not.toBeChecked();

  await tabsAfterReload.getByRole('tab', { name: tabLabels.search }).click();
  const reloadedSearchPanel = tabPanel(page, tabLabels.search);
  await reloadedSearchPanel.getByRole('button', { name: searchSettingsCopy.heading }).click();
  await expect(reloadedSearchPanel.getByLabel(searchSettingsCopy.topK.label)).toHaveValue('12');
  await expect(reloadedSearchPanel.getByLabel(searchSettingsCopy.synonyms.label)).toHaveValue('휴가=연차');
  await expect(reloadedSearchPanel.getByLabel(searchSettingsCopy.reranker.label)).toHaveValue('onnx');

  // 4. Open Settings tab and clear remembered settings via ConfirmDialog.
  await tabsAfterReload.getByRole('tab', { name: tabLabels.settings }).click();
  const settingsPanel = tabPanel(page, tabLabels.settings);
  await expectNoAxeViolations(page);

  await settingsPanel.getByRole('button', { name: appSettingsCopy.memory.clearButton }).click();
  const dialog = page.getByRole('alertdialog');
  await expect(dialog.getByText(appSettingsCopy.memory.dialogTitle)).toBeVisible();
  await expectNoAxeViolations(page);

  await dialog.getByRole('button', { name: appSettingsCopy.memory.dialogConfirm }).click();
  await expect(
    settingsPanel.getByRole('status').filter({ hasText: appSettingsCopy.memory.clearedNotice }),
  ).toBeVisible();

  // 5. Verify both live mounted tabs and freshly reloaded tabs return to defaults.
  await tabsAfterReload.getByRole('tab', { name: tabLabels.search }).click();
  await expect(reloadedSearchPanel.getByLabel(searchSettingsCopy.topK.label)).toHaveValue('5');
  await expect(reloadedSearchPanel.getByLabel(searchSettingsCopy.synonyms.label)).toHaveValue('');
  await expect(reloadedSearchPanel.getByLabel(searchSettingsCopy.reranker.label)).toHaveValue('none');

  await tabsAfterReload.getByRole('tab', { name: tabLabels.database }).click();
  await expect(
    reloadedDbPanel.getByRole('radio', { name: new RegExp(dbPurposeCopy.options[0].label) }),
  ).toBeChecked();
  await expect(reloadedDbPanel.getByLabel(dbSettingsCopy.dbEngine.label)).toHaveValue('sqlite');
  await expect(
    reloadedDbPanel.getByRole('checkbox', { name: dbSettingsCopy.includeManagementTables.label }),
  ).toBeChecked();

  await page.reload();
  await page.getByRole('tablist', { name: appCopy.tabListLabel }).getByRole('tab', { name: tabLabels.search }).click();
  const finalSearchPanel = tabPanel(page, tabLabels.search);
  await finalSearchPanel.getByRole('button', { name: searchSettingsCopy.heading }).click();
  await expect(finalSearchPanel.getByLabel(searchSettingsCopy.topK.label)).toHaveValue('5');
  await expect(finalSearchPanel.getByLabel(searchSettingsCopy.reranker.label)).toHaveValue('none');
});

test('tabs stay fully usable when browser storage throws SecurityError', async ({ page }) => {
  await page.addInitScript(() => {
    Object.defineProperty(window, 'localStorage', {
      configurable: true,
      get() {
        throw new DOMException('Blocked by private browsing', 'SecurityError');
      },
    });
  });

  const errors: string[] = [];
  page.on('pageerror', (err) => errors.push(err.message));

  await openApp(page);
  const tabList = page.getByRole('tablist', { name: appCopy.tabListLabel });

  await tabList.getByRole('tab', { name: tabLabels.search }).click();
  const searchPanel = tabPanel(page, tabLabels.search);
  await searchPanel.getByRole('button', { name: searchSettingsCopy.heading }).click();
  await searchPanel.getByLabel(searchSettingsCopy.topK.label).fill('8');
  await searchPanel.getByLabel(searchSettingsCopy.topK.label).blur();
  await expect(searchPanel.getByLabel(searchSettingsCopy.topK.label)).toHaveValue('8');

  await tabList.getByRole('tab', { name: tabLabels.database }).click();
  const dbPanel = tabPanel(page, tabLabels.database);
  await dbPanel.getByRole('button', { name: dbSettingsCopy.heading }).click();
  await dbPanel.getByLabel(dbSettingsCopy.dbEngine.label).selectOption('duckdb');
  await expect(dbPanel.getByLabel(dbSettingsCopy.dbEngine.label)).toHaveValue('duckdb');
  await expect(dbPanel.getByRole('button', { name: buttonCopy.pickFiles })).toBeVisible();

  expect(errors).toEqual([]);
});

test('clearing remembered settings while Database tab is hidden defers re-analysis until tab is opened', async ({
  page,
}) => {
  let analyzeCalls = 0;
  page.on('request', (req) => {
    if (req.url().includes('/api/analyze-tables') && req.method() === 'POST') {
      analyzeCalls += 1;
    }
  });

  await openApp(page);
  const tabList = page.getByRole('tablist', { name: appCopy.tabListLabel });

  // Switch to Database tab, choose analytics, and upload a small CSV.
  await tabList.getByRole('tab', { name: tabLabels.database }).click();
  const dbPanel = tabPanel(page, tabLabels.database);
  await dbPanel.getByText('통계·분석용', { exact: true }).click();
  await expect(dbPanel.getByRole('radio', { name: /통계·분석용/ })).toBeChecked();

  const chooserPromise = page.waitForEvent('filechooser');
  await dbPanel.getByRole('button', { name: buttonCopy.pickFiles }).click();
  const chooser = await chooserPromise;
  await chooser.setFiles({
    name: 'sales.csv',
    mimeType: 'text/csv',
    buffer: Buffer.from('id,amount\n1,100\n2,200\n', 'utf-8'),
  });
  await expect(dbPanel.getByRole('button', { name: /DB 파일로 저장하기/ })).toBeEnabled();
  const callsBeforeClear = analyzeCalls;
  expect(callsBeforeClear).toBeGreaterThanOrEqual(1);

  // Clear remembered settings while Database tab is hidden in the background.
  await tabList.getByRole('tab', { name: tabLabels.settings }).click();
  const settingsPanel = tabPanel(page, tabLabels.settings);
  await settingsPanel.getByRole('button', { name: appSettingsCopy.memory.clearButton }).click();
  await page.getByRole('alertdialog').getByRole('button', { name: appSettingsCopy.memory.dialogConfirm }).click();
  await expect(
    settingsPanel.getByRole('status').filter({ hasText: appSettingsCopy.memory.clearedNotice }),
  ).toBeVisible();

  // Confirm storage cleared and Database tab stays idle with zero background /api/analyze-tables calls.
  await expect
    .poll(() => page.evaluate((key) => window.localStorage.getItem(key), TAB_MEMORY_STORAGE_KEY))
    .toBeNull();
  await expect(tabList.getByRole('tab', { name: tabLabels.database })).not.toContainText(
    appTabStatusCopy.busy,
  );
  expect(analyzeCalls).toBe(callsBeforeClear);

  // Returning to Database tab applies the reset and refreshes analysis once for default settings.
  const reanalyzeResponse = page.waitForResponse(
    (res) => res.url().includes('/api/analyze-tables') && res.request().method() === 'POST',
  );
  await tabList.getByRole('tab', { name: tabLabels.database }).click();
  await reanalyzeResponse;
  await expect(
    dbPanel.getByRole('radio', { name: new RegExp(dbPurposeCopy.options[0].label) }),
  ).toBeChecked();
  await expect(dbPanel.getByRole('button', { name: /DB 파일로 저장하기/ })).toBeEnabled();
  expect(analyzeCalls).toBe(callsBeforeClear + 1);
});
