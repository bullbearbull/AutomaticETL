import type { Locator, Page, Request } from '@playwright/test';
import { appCopy, buttonCopy, tabLabels } from '../src/copy/common.ts';
import { fileHistoryCopy } from '../src/copy/fileHistory.ts';
import { resultCopy, startCopy } from '../src/features/search/copy.ts';
import { expectNoAxeViolations } from './support/axe.ts';
import { linesDocxFile } from './support/docx.ts';
import { expect, test } from './support/fixtures.ts';
import { APP_PATH } from './support/server.ts';

/** Two versions of one document name; each has a line only it holds. */
const NAME = '자료_보관_규정.docx';
const EARLIER_LINE = '첫 판에는 자료를 3년 동안 보관한다고 적었다.';
const LATER_LINE = '고친 판에는 자료를 7년 동안 보관한다고 적었다.';
const EARLIER = linesDocxFile(NAME, ['자료 보관 규정', EARLIER_LINE]);
const LATER = linesDocxFile(NAME, ['자료 보관 규정', LATER_LINE]);

type BuildRequest = { files: Array<{ filename: string; content_base64: string }> };

function searchPanel(page: Page): Locator {
  return page.getByRole('tabpanel', { name: tabLabels.search, exact: true });
}

/** Opens the search tab; the extract tab may have restored the same stored documents. */
async function openSearchTab(page: Page): Promise<Locator> {
  await page.goto(APP_PATH);
  const tabList = page.getByRole('tablist', { name: appCopy.tabListLabel });
  await tabList.getByRole('tab', { name: tabLabels.search }).click();
  return searchPanel(page);
}

async function pick(panel: Locator, page: Page, file: typeof EARLIER, button: string) {
  const stored = page.waitForResponse((response) => new URL(response.url()).pathname === '/api/history/add');
  const chooser = page.waitForEvent('filechooser');
  await panel.getByRole('button', { name: button }).click();
  await (await chooser).setFiles([file]);
  expect((await stored).ok()).toBe(true);
}

/** The documents of every index build the page asks for from now on (names and text). */
function watchBuilds(page: Page): Array<Array<{ name: string; text: string }>> {
  const builds: Array<Array<{ name: string; text: string }>> = [];
  page.on('request', (request: Request) => {
    if (new URL(request.url()).pathname !== '/api/docindex/build' || request.method() !== 'POST') return;
    const body = JSON.parse(request.postData() ?? '{}') as BuildRequest;
    builds.push(
      body.files.map((file) => ({
        name: file.filename,
        // The test DOCX is stored without compression, so its text is readable as is.
        text: Buffer.from(file.content_base64, 'base64').toString('utf-8'),
      })),
    );
  });
  return builds;
}

function lastBuild(builds: ReturnType<typeof watchBuilds>) {
  return builds.at(-1) ?? [];
}

function nameRow(panel: Locator): Locator {
  return panel.locator('[data-file-history-row]');
}

/** The buttons change color when the index arrives; axe must look after that. */
async function waitForIndex(panel: Locator): Promise<void> {
  const search = panel.getByRole('searchbox', { name: resultCopy.searchForm.label });
  await expect(search).toBeEnabled({ timeout: 20_000 });
}

async function addTwoVersions(page: Page): Promise<Locator> {
  const panel = await openSearchTab(page);
  await expect(panel.getByRole('heading', { level: 2, name: startCopy.title })).toBeVisible();
  await pick(panel, page, EARLIER, buttonCopy.pickFiles);
  await pick(panel, page, LATER, buttonCopy.addFiles);
  return panel;
}

test('a second document with the same name keeps both versions and indexes the newest', async ({ page }) => {
  const builds = watchBuilds(page);
  const panel = await addTwoVersions(page);

  // One row for the name, showing the newest version.
  const row = nameRow(panel);
  await expect(row).toHaveCount(1);
  await expect(row.getByText(fileHistoryCopy.latestTag)).toBeVisible();
  await row.getByRole('button', { name: fileHistoryCopy.expandLabel(NAME, 2) }).click();
  await expect(row.getByRole('listitem')).toHaveCount(2);

  // The index gets one version of the name: the newest.
  await expect.poll(() => lastBuild(builds).length, { timeout: 20_000 }).toBe(1);
  expect(lastBuild(builds)[0]?.text).toContain(LATER_LINE);
  expect(lastBuild(builds)[0]?.text).not.toContain(EARLIER_LINE);
  await waitForIndex(panel);
  await expectNoAxeViolations(page);
});

test('Set on the earlier version rebuilds the index with it, and both stay after a reload', async ({ page }) => {
  const builds = watchBuilds(page);
  const panel = await addTwoVersions(page);
  const row = nameRow(panel);
  await row.getByRole('button', { name: fileHistoryCopy.expandLabel(NAME, 2) }).click();
  const versions = row.getByRole('listitem');
  await expect(versions).toHaveCount(2);

  // Newest first: the earlier version is the second Set box.
  const pinned = page.waitForResponse((response) => new URL(response.url()).pathname === '/api/history/pin');
  await versions.nth(1).getByRole('checkbox').check();
  expect((await pinned).ok()).toBe(true);
  await expect
    .poll(() => lastBuild(builds)[0]?.text.includes(EARLIER_LINE) ?? false, { timeout: 20_000 })
    .toBe(true);
  expect(lastBuild(builds)).toHaveLength(1);
  expect(lastBuild(builds)[0]?.text).not.toContain(LATER_LINE);
  await expect(versions.nth(1).getByRole('checkbox')).toBeChecked();
  await expect(row.getByText(fileHistoryCopy.baselineTag)).toBeVisible();

  // A reload shows both stored versions again and indexes the pinned one,
  // read back from this PC's history.
  const rebuilt = builds.length;
  await page.reload();
  const reopened = await openSearchTab(page);
  const restoredRow = nameRow(reopened);
  await expect(restoredRow).toHaveCount(1);
  await expect.poll(() => builds.length, { timeout: 20_000 }).toBeGreaterThan(rebuilt);
  expect(lastBuild(builds)).toHaveLength(1);
  expect(lastBuild(builds)[0]?.text).toContain(EARLIER_LINE);
  await restoredRow.getByRole('button', { name: fileHistoryCopy.expandLabel(NAME, 2) }).click();
  const restoredVersions = restoredRow.getByRole('listitem');
  await expect(restoredVersions).toHaveCount(2);
  await expect(restoredVersions.nth(1).getByRole('checkbox')).toBeChecked();
  await expect(restoredVersions.nth(0).getByRole('checkbox')).not.toBeChecked();
  await waitForIndex(reopened);
  await expectNoAxeViolations(page);
});

test('the search tab restores only the document formats it opens', async ({ page }) => {
  // Another tab stored a CSV under the same history; this tab does not open CSV.
  const csv = await page.request.post('/api/history/add', {
    data: { filename: 'report.csv', content_base64: Buffer.from('id,name\n1,a\n').toString('base64') },
  });
  expect(csv.ok()).toBe(true);
  const docx = await page.request.post('/api/history/add', {
    data: { filename: NAME, content_base64: EARLIER.buffer.toString('base64') },
  });
  expect(docx.ok()).toBe(true);
  const builds = watchBuilds(page);

  const panel = await openSearchTab(page);
  await expect(nameRow(panel)).toHaveCount(1);
  await expect(nameRow(panel)).toContainText(NAME);
  await expect(panel.getByText('report.csv')).toHaveCount(0);
  await expect.poll(() => lastBuild(builds).length, { timeout: 20_000 }).toBe(1);
  expect(lastBuild(builds).map((file) => file.name)).toEqual([NAME]);
});

test('history saves keep the order the documents were added in', async ({ page }) => {
  const OTHER = linesDocxFile('기타_안내.docx', ['기타 안내']);
  // The first save waits until the second batch is on screen, so a second
  // batch that saved on its own would reach the server first.
  let release = () => {};
  const held = new Promise<void>((resolve) => {
    release = resolve;
  });
  const saved: string[] = [];
  await page.route('**/api/history/add', async (route) => {
    const body = JSON.parse(route.request().postData() ?? '{}') as { filename: string; content_base64: string };
    const text = Buffer.from(body.content_base64, 'base64').toString('utf-8');
    if (text.includes(EARLIER_LINE)) saved.push('earlier');
    else if (text.includes(LATER_LINE)) saved.push('later');
    else saved.push(body.filename);
    if (saved.length === 1) await held;
    await route.continue();
  });
  const builds = watchBuilds(page);
  const panel = await openSearchTab(page);
  await expect(panel.getByRole('heading', { level: 2, name: startCopy.title })).toBeVisible();

  let chooser = page.waitForEvent('filechooser');
  await panel.getByRole('button', { name: buttonCopy.pickFiles }).click();
  await (await chooser).setFiles([OTHER, EARLIER]);
  await expect.poll(() => saved.length).toBe(1);

  const secondBuild = page.waitForRequest(
    (request) => new URL(request.url()).pathname === '/api/docindex/build' && builds.length >= 1,
  );
  chooser = page.waitForEvent('filechooser');
  await panel.getByRole('button', { name: buttonCopy.addFiles }).click();
  await (await chooser).setFiles([LATER]);
  await secondBuild;
  release();

  await expect.poll(() => saved.length, { timeout: 20_000 }).toBe(3);
  expect(saved).toEqual(['기타_안내.docx', 'earlier', 'later']);
});
