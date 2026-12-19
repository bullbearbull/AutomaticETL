import type { Locator, Page } from '@playwright/test';
import { appCopy, buttonCopy, tabLabels } from '../src/copy/common.ts';
import { startCopy } from '../src/features/database/copy.ts';
import { fileHistoryCopy } from '../src/copy/fileHistory.ts';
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

test('a baseline change that arrives while stored versions are still loading is what the analysis sends', async ({
  page,
}) => {
  await storeTwoVersions(page);

  // After a reload the screen holds no contents: each baseline is read back
  // from the server first. Hold those reads so the change below arrives while
  // the automatic read and analysis are still waiting.
  let release: () => void = () => {};
  const held = new Promise<void>((resolve) => {
    release = resolve;
  });
  const reads: string[] = [];
  await page.route('**/api/history/get', async (route) => {
    reads.push(route.request().postData() ?? '');
    await held;
    await route.continue();
  });
  const sent = watchAnalyze(page);

  await page.reload();
  const tabList = page.getByRole('tablist', { name: appCopy.tabListLabel });
  await tabList.getByRole('tab', { name: tabLabels.database }).click();
  const dbPanel = tabPanel(page, tabLabels.database);
  await expect(nameRow(dbPanel)).toHaveCount(1, { timeout: 20_000 });
  await expect.poll(() => reads.length, { timeout: 20_000 }).toBeGreaterThan(0);
  expect(sent).toHaveLength(0);

  // No file is added: only the stored list changes, through the settings tab.
  await openSettingsTab(page);
  const saved = page.waitForResponse(
    (response) => new URL(response.url()).pathname === '/api/history/policy',
  );
  await choosePolicy(baselineGroup(page), 'oldest');
  expect((await saved).ok()).toBe(true);
  await expect(page.getByText(baseline.kept(earliest))).toBeVisible();

  await tabList.getByRole('tab', { name: tabLabels.database }).click();
  release();
  await expect(dbPanel.getByRole('button', { name: /DB 파일로 저장/ })).toBeVisible({ timeout: 20_000 });
  await expect(nameRow(dbPanel).getByText(fileHistoryCopy.latestTag)).toHaveCount(0);

  // The analysis that the screen ends on carries the first version only. An
  // analysis started before the change may still be answered first, so wait
  // for the one that follows it instead of reading whichever came last.
  await expect
    .poll(() => (sent.at(-1) ?? []).join(''), { timeout: 20_000 })
    .toContain('first\n');
  const last = sent.at(-1) ?? [];
  expect(last).toHaveLength(1);
  expect(last[0]).toContain('first\n');
  expect(last.some((file) => file.includes('updated\n'))).toBe(false);
});

test('a stored list that changes only the baseline during an analysis analyzes again with the new baseline', async ({
  page,
  request,
}) => {
  // The server already keeps the first version as the baseline, but this tab
  // only learns it from the stored list, which is held below.
  expect((await request.post('/api/history/policy', { data: { policy: 'oldest' } })).ok()).toBe(true);

  let releaseListing: () => void = () => {};
  const listingHeld = new Promise<void>((resolve) => {
    releaseListing = resolve;
  });
  await page.route('**/api/history', async (route) => {
    await listingHeld;
    await route.continue();
  });
  let releaseAnalyze: () => void = () => {};
  const analyzeHeld = new Promise<void>((resolve) => {
    releaseAnalyze = resolve;
  });
  await page.route('**/api/analyze-tables', async (route) => {
    await analyzeHeld;
    await route.continue();
  });
  const sent = watchAnalyze(page);

  await openApp(page);
  const tabList = page.getByRole('tablist', { name: appCopy.tabListLabel });
  await tabList.getByRole('tab', { name: tabLabels.database }).click();
  const panel = tabPanel(page, tabLabels.database);
  await expect(panel.getByRole('heading', { level: 2, name: startCopy.title })).toBeVisible();

  // Both versions are added and stored while the list is held; the tab still
  // uses its own default (newest) and its analysis waits.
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
  await expect
    .poll(() => sent.some((files) => files.some((file) => file.includes('updated\n'))), {
      timeout: 20_000,
    })
    .toBe(true);

  // The list arrives during that analysis. It adds no file (both are on
  // screen already) but names another baseline.
  const listed = page.waitForResponse((response) => new URL(response.url()).pathname === '/api/history');
  releaseListing();
  expect((await listed).ok()).toBe(true);
  releaseAnalyze();

  // The analysis that the screen ends on carries the first version only.
  await expect(panel.getByRole('button', { name: /DB 파일로 저장/ })).toBeVisible({ timeout: 20_000 });
  await expect(nameRow(panel).getByText(fileHistoryCopy.latestTag)).toHaveCount(0);
  await expect
    .poll(() => (sent.at(-1) ?? []).some((file) => file.includes('first\n')), { timeout: 20_000 })
    .toBe(true);
  const last = sent.at(-1) ?? [];
  expect(last).toHaveLength(1);
  expect(last.some((file) => file.includes('updated\n'))).toBe(false);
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
