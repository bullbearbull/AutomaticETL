import type { Locator, Page } from '@playwright/test';
import { appCopy, buttonCopy, tabLabels } from '../src/copy/common.ts';
import { fileHistoryCopy, startCopy } from '../src/features/database/copy.ts';
import { settingsCopy as settingsTabCopy } from '../src/features/settings/copy.ts';
import { openApp, tabPanel, type FilePayload } from './support/app.ts';
import { expectNoAxeViolations } from './support/axe.ts';
import { expect, test } from './support/fixtures.ts';

const EARLIER = {
  name: 'report.csv',
  mimeType: 'text/csv',
  buffer: Buffer.from('id,name\n1,first\n', 'utf-8'),
};
const LATER = {
  name: 'report.csv',
  mimeType: 'text/csv',
  buffer: Buffer.from('id,name\n1,updated\n', 'utf-8'),
};

const baseline = settingsTabCopy.baseline;
const earliest = baseline.options.find((option) => option.value === 'oldest')?.label ?? '';
const newest = baseline.options.find((option) => option.value === 'latest')?.label ?? '';

/**
 * One option of the choice. The visible box around the radio is what the
 * user presses; the radio keeps its own name for the screen reader and for
 * the checked state.
 */
function policyOption(group: Locator, label: string): Locator {
  return group.getByRole('radio', { name: label, exact: true });
}

/** Presses the box of one option, the way the user does. */
async function choosePolicy(group: Locator, value: 'latest' | 'oldest'): Promise<void> {
  // A press anywhere on the visible box: the radio covering it takes it.
  await group.locator(`[data-policy-option="${value}"]`).click({ position: { x: 12, y: 12 } });
}

/** The decoded contents of the files each analyze request the page sends carries. */
function watchAnalyze(page: Page): string[][] {
  const bodies: string[][] = [];
  page.on('request', (request) => {
    if (!request.url().endsWith('/api/analyze-tables') || request.method() !== 'POST') return;
    const body = request.postData() ?? '';
    if (!body.includes('content_base64')) return;
    const parsed = JSON.parse(body) as { files: Array<{ content_base64: string }> };
    bodies.push(
      parsed.files.map((file) => Buffer.from(file.content_base64, 'base64').toString('utf-8')),
    );
  });
  return bodies;
}

/** The DB tab's file name row (versions are nested list items). */
function nameRow(panel: Locator): Locator {
  return panel.locator('[data-file-history-row]');
}

/** Opens the DB tab and stores both versions of one name; the newest is the baseline. */
async function storeTwoVersions(page: Page): Promise<Locator> {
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
    await (await chooser).setFiles([file as FilePayload]);
    expect((await stored).ok()).toBe(true);
  }
  await expect(panel.getByRole('button', { name: /DB 파일로 저장/ })).toBeVisible({ timeout: 20_000 });
  const row = nameRow(panel);
  await expect(row).toHaveCount(1);
  // The default value shows the newest version.
  await expect(row.getByText(fileHistoryCopy.latestTag)).toBeVisible();
  return panel;
}

/** The settings tab's same-name baseline radio group. */
function baselineGroup(page: Page): Locator {
  return tabPanel(page, tabLabels.settings).getByRole('radiogroup', {
    name: baseline.heading,
  });
}

async function openSettingsTab(page: Page): Promise<Locator> {
  const tabList = page.getByRole('tablist', { name: appCopy.tabListLabel });
  await tabList.getByRole('tab', { name: tabLabels.settings }).click();
  const panel = tabPanel(page, tabLabels.settings);
  // "설정" headings exist in both tabs' own advanced panels: use the screen title
  // next to the tab's lead line.
  await expect(panel.getByText(settingsTabCopy.lead)).toBeVisible();
  return panel;
}

test('choosing the first version changes the DB tab baseline at once and stays after a reload', async ({
  page,
}) => {
  const dbPanel = await storeTwoVersions(page);
  const row = nameRow(dbPanel);

  // The settings tab shows the saved value, the default newest version.
  await openSettingsTab(page);
  const group = baselineGroup(page);
  await expect(policyOption(group, newest)).toBeChecked();

  // The contents the analyze requests carry after this point.
  const sent = watchAnalyze(page);
  const saved = page.waitForResponse(
    (response) => new URL(response.url()).pathname === '/api/history/policy',
  );
  await choosePolicy(group, 'oldest');
  expect((await saved).ok()).toBe(true);
  await expect(policyOption(group, earliest)).toBeChecked();
  await expect(page.getByText(baseline.kept(earliest))).toBeVisible();

  // The DB tab is still mounted: its row switches to the first version as the
  // baseline without a reopen or a reload, and the analysis that follows sends
  // only that version's content.
  const tabList = page.getByRole('tablist', { name: appCopy.tabListLabel });
  await tabList.getByRole('tab', { name: tabLabels.database }).click();
  await expect(row.getByText(fileHistoryCopy.latestTag)).toHaveCount(0, { timeout: 20_000 });
  await expect
    .poll(() => sent.some((files) => files.some((file) => file.includes('first\n'))), {
      timeout: 20_000,
    })
    .toBe(true);
  expect(sent.some((files) => files.some((file) => file.includes('updated\n')))).toBe(false);
  await expect(dbPanel.getByRole('button', { name: /DB 파일로 저장/ })).toBeVisible({ timeout: 20_000 });

  // A reload reads the saved value back from the server.
  await page.reload();
  await openSettingsTab(page);
  await expect(policyOption(baselineGroup(page), earliest)).toBeChecked();
  await expectNoAxeViolations(page);
});

test('the choice stays off with the reason when the file history cannot be read here', async ({
  page,
}) => {
  // The server refuses the history with 409 when its folder cannot be used.
  await page.route('**/api/history', (route) =>
    route.fulfill({ status: 409, json: { error: '파일 이력 폴더를 쓸 수 없다.' } }),
  );
  await openApp(page);
  await openSettingsTab(page);
  const group = baselineGroup(page);
  await expect(page.getByText(baseline.unavailable.what)).toBeVisible();
  await expect(policyOption(group, newest)).toBeDisabled();
  await expect(policyOption(group, earliest)).toBeDisabled();
  await expect(page.getByText(baseline.loadFailed)).toHaveCount(0);
  await expectNoAxeViolations(page);
});

test('a refused save shows the reason, keeps the old value, and switches the choice off', async ({
  page,
}) => {
  await page.route('**/api/history/policy', (route) =>
    route.fulfill({ status: 403, json: { error: '원격 접속에서는 바꿀 수 없다.' } }),
  );
  await openApp(page);
  await openSettingsTab(page);
  const group = baselineGroup(page);
  await expect(policyOption(group, newest)).toBeChecked();
  await expect(policyOption(group, newest)).toBeEnabled();

  await choosePolicy(group, 'oldest');
  await expect(page.getByText(baseline.cannotSave.what)).toBeVisible();
  await expect(page.getByText(baseline.cannotSave.kept(newest)).first()).toBeVisible();
  await expect(policyOption(group, newest)).toBeDisabled();
  await expectNoAxeViolations(page);
});
