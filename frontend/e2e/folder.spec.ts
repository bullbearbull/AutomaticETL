/** "내 자료": files put into the folder are tidied by themselves while the server runs. */
import { mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import type { APIRequestContext, Locator, Page } from '@playwright/test';
import { errorCopy, tabLabels } from '../src/copy/common.ts';
import {
  choiceLabels,
  folderCopy,
  folderStatusCopy,
  listCopy,
  placesCopy,
  questionCopy,
  sectionCopy,
} from '../src/features/folder/copy.ts';
import { tabPanel } from './support/app.ts';
import { expectNoAxeViolations } from './support/axe.ts';
import { makeDocx } from './support/docx.ts';
import { expect, test as base } from './support/fixtures.ts';
import { APP_PATH, ORIGIN } from './support/server.ts';

/** A file is read once it stopped changing, so its result takes a few seconds. */
const TIDIED = { timeout: 30_000 };

async function choose(request: APIRequestContext, folder: string): Promise<void> {
  const response = await request.post('/api/folder/choose', { headers: { Origin: ORIGIN }, data: { folder } });
  expect(response.ok(), await response.text()).toBe(true);
}

/** Each test has a folder of its own, so nothing an earlier test put in shows up. */
const test = base.extend<{ folder: string }>({
  folder: async ({ request }, use) => {
    const before = (await (await request.get('/api/folder')).json()) as { folder: string };
    const folder = await mkdtemp(join(tmpdir(), 'autoetl-e2e-files-'));
    await choose(request, folder);
    await use(folder);
    await choose(request, before.folder);
    await rm(folder, { recursive: true, force: true });
  },
});

function sales(month: number, days: number): string {
  const rows = Array.from({ length: days }, (_, day) => `2041-0${month}-0${day + 1},상품${day % 2},${1000 + day}`);
  return `날짜,상품,금액\n${rows.join('\n')}\n`;
}

async function openFolderTab(page: Page): Promise<Locator> {
  await page.goto(`${APP_PATH}folder`);
  const panel = tabPanel(page, tabLabels.folder);
  await expect(panel.getByRole('button', { name: folderCopy.open })).toBeVisible();
  return panel;
}

function section(panel: Locator, title: string): Locator {
  return panel.getByRole('region', { name: new RegExp(`^${title}`) });
}

test('an empty folder says what to do, and files put into it show up by themselves', async ({ page, folder }) => {
  const panel = await openFolderTab(page);
  await expect(panel.getByText(folder)).toBeVisible();
  await expect(panel.getByText(folderCopy.empty.title)).toBeVisible();
  await expect(panel.getByText(folderStatusCopy.ready)).toBeVisible(TIDIED);
  await expectNoAxeViolations(page);

  const customers = '고객번호,이름,전화번호\n1,김예제,010-0000-0001\n2,이예제,010-0000-0002\n';
  await writeFile(join(folder, '고객.csv'), customers);
  await mkdir(join(folder, '규정'));
  await writeFile(join(folder, '규정', '점검 안내.docx'), makeDocx());
  await writeFile(join(folder, '사진.heic'), 'not a picture');

  const table = section(panel, sectionCopy.tables).getByRole('listitem');
  await expect(table).toContainText('고객', TIDIED);
  await expect(table).toContainText(listCopy.rows(2));
  await expect(table).toContainText(listCopy.masked('이름, 전화번호'));
  await expect(section(panel, sectionCopy.documents)).toContainText('규정/점검 안내.docx', TIDIED);
  await expect(section(panel, sectionCopy.notLoaded)).toContainText('사진.heic');
  await expect(panel.getByText(folderCopy.empty.title)).toHaveCount(0);
  await expectNoAxeViolations(page);

  expect(await readFile(join(folder, '고객.csv'), 'utf-8')).toBe(customers);
});

test('files with the same columns are joined once the user says so, and the answer can be changed', async ({
  page,
  folder,
}) => {
  await writeFile(join(folder, '1월_매출.csv'), sales(1, 3));
  await writeFile(join(folder, '2월_매출.csv'), sales(2, 4));
  const panel = await openFolderTab(page);
  const card = panel.getByRole('region', { name: questionCopy.join.title(2) });
  await expect(card.getByRole('listitem')).toHaveText(['1월_매출.csv', '2월_매출.csv'], TIDIED);

  await card.getByLabel(questionCopy.join.name).fill('올해 매출');
  await card.getByRole('button', { name: choiceLabels.together }).click();
  const tables = section(panel, sectionCopy.tables).getByRole('listitem');
  await expect(tables).toHaveCount(1);
  await expect(tables).toContainText(listCopy.rows(7));
  await expect(tables).toContainText('올해');
  await expect(card).toHaveCount(0);
  // The answered card is gone, so the keyboard goes on from the top of the tab.
  await expect(panel.getByRole('heading', { name: folderCopy.title, exact: true })).toBeFocused();

  // A later file with the same columns follows the answer without a question.
  await writeFile(join(folder, '3월_매출.csv'), sales(3, 2));
  await expect(tables).toContainText(listCopy.rows(9), TIDIED);

  await panel.getByRole('button', { name: '자세히' }).click();
  await section(panel, sectionCopy.answers).getByRole('button', { name: choiceLabels.apart }).click();
  await expect(tables).toHaveCount(3);
  await expect(section(panel, sectionCopy.answers)).toContainText(listCopy.apart);
});

test('a file that left the folder stays until the user takes it out', async ({ page, folder }) => {
  await writeFile(join(folder, '매출.csv'), sales(1, 3));
  await writeFile(join(folder, '비용.csv'), '항목,비용\n종이,300\n');
  const panel = await openFolderTab(page);
  const tables = section(panel, sectionCopy.tables).getByRole('listitem');
  await expect(tables).toHaveCount(2, TIDIED);

  await rm(join(folder, '매출.csv'));
  const card = panel.getByRole('region', { name: questionCopy.gone.title(1) });
  await expect(card).toContainText('매출.csv', TIDIED);
  await expect(tables).toHaveCount(2);
  await card.getByRole('button', { name: choiceLabels.keep }).click();
  await expect(card).toHaveCount(0);
  await expect(tables).toHaveCount(2);

  // Kept once, taken out later.
  await panel.getByRole('button', { name: '자세히' }).click();
  await section(panel, sectionCopy.kept)
    .getByRole('button', { name: listCopy.removeLabel('매출.csv') })
    .click();
  await expect(tables).toHaveCount(1);
  await expect(tables).toContainText('비용');
  await expect(section(panel, sectionCopy.kept)).toHaveCount(0);
});

test('a broken file is tried again when asked, and everything can be made anew', async ({ page, folder }) => {
  await writeFile(join(folder, '보고서.docx'), 'broken');
  await writeFile(join(folder, '비용.csv'), '항목,비용\n종이,300\n');
  const panel = await openFolderTab(page);
  const failed = section(panel, sectionCopy.notLoaded);
  await expect(failed).toContainText('보고서.docx', TIDIED);
  const retried = page.waitForRequest('**/api/folder/retry');
  await failed.getByRole('button', { name: listCopy.retryLabel('보고서.docx') }).click();
  expect((await retried).postDataJSON()).toEqual({ folder, paths: ['보고서.docx'] });
  await expect(failed).toContainText('보고서.docx', TIDIED);

  await panel.getByRole('button', { name: '자세히' }).click();
  await panel.getByRole('button', { name: placesCopy.rebuild }).click();
  const dialog = page.getByRole('alertdialog', { name: placesCopy.rebuildTitle });
  await expect(dialog).toContainText(placesCopy.rebuildBody);
  const rebuilt = page.waitForResponse('**/api/folder/rebuild');
  await dialog.getByRole('button', { name: placesCopy.rebuild }).click();
  expect((await rebuilt).ok()).toBe(true);
  await expect(section(panel, sectionCopy.tables).getByRole('listitem')).toContainText('비용', TIDIED);
});

test('another folder can be used, and a wrong path says why not', async ({ page, folder }) => {
  const other = join(folder, '다른 자료');
  await mkdir(other);
  await writeFile(join(other, '비용.csv'), '항목,비용\n종이,300\n');
  const panel = await openFolderTab(page);
  await panel.getByRole('button', { name: folderCopy.change }).click();
  const path = panel.getByLabel(folderCopy.picker.label);
  await expect(path).toBeFocused();

  await path.fill(join(folder, '없는 폴더'));
  await panel.getByRole('button', { name: folderCopy.picker.use }).click();
  await expect(panel.getByRole('alert')).toContainText(folderCopy.refused.what);
  await expect(panel.getByRole('alert')).toContainText('폴더가 없습니다');

  // A path copied in Windows Explorer comes in quotes.
  await path.fill(`"${other}"`);
  await path.press('Enter');
  await expect(panel.getByText(other, { exact: true })).toBeVisible();
  await expect(path).toHaveCount(0);
  await expect(panel.getByRole('alert')).toHaveCount(0);
  await expect(section(panel, sectionCopy.tables)).toContainText('비용', TIDIED);
});

test('a name being typed and an open dialog belong to their folder alone', async ({ page, request, folder }) => {
  const places = { 매출: join(folder, '영업'), 비용: join(folder, '지출') };
  for (const [name, place] of Object.entries(places)) {
    await mkdir(place);
    await writeFile(join(place, `${name}_1월.csv`), sales(1, name === '매출' ? 3 : 5));
    await writeFile(join(place, `${name}_2월.csv`), sales(2, name === '매출' ? 3 : 5));
  }
  const panel = await openFolderTab(page);
  const name = panel.getByLabel(questionCopy.join.name);
  // Another window chooses the folder; both ask about the same columns.
  await choose(request, places.매출);
  await expect(name).toHaveValue('매출', TIDIED);
  await choose(request, places.비용);
  await expect(name).toHaveValue('비용', TIDIED);
  await panel.getByRole('button', { name: '자세히' }).click();
  await panel.getByRole('button', { name: placesCopy.rebuild }).click();
  await expect(page.getByRole('alertdialog')).toBeVisible();

  await choose(request, places.매출);
  await expect(page.getByRole('alertdialog')).toHaveCount(0);
  await expect(name).toHaveValue('매출');
});

test('[폴더 열기] asks the server to show the folder', async ({ page, folder }) => {
  // The real request would open a window on this computer.
  await page.route('**/api/folder/open', async (route) => {
    await route.fulfill({ response: await route.fetch({ url: `${ORIGIN}/api/folder`, method: 'GET', postData: '' }) });
  });
  const panel = await openFolderTab(page);
  const opened = page.waitForRequest('**/api/folder/open');
  await panel.getByRole('button', { name: folderCopy.open }).click();
  expect((await opened).method()).toBe('POST');
  await expect(panel.getByText(folder)).toBeVisible();
  await expect(panel.getByRole('alert')).toHaveCount(0);
});

test('when the program stops answering, the tab says so and goes on afterwards', async ({ page, folder }) => {
  const panel = await openFolderTab(page);
  await page.route('**/api/folder', (route) => route.abort());
  const alert = panel.getByRole('alert');
  await expect(alert).toContainText(errorCopy.network.what, { timeout: 15_000 });
  // What was known stays on the screen.
  await expect(panel.getByText(folder)).toBeVisible();
  await page.unroute('**/api/folder');
  await panel.getByRole('button', { name: folderCopy.retryLoading }).click();
  await expect(alert).toHaveCount(0);
});

base.describe('at 320px wide', () => {
  test.use({ viewport: { width: 320, height: 640 } });

  test('long names wrap instead of scrolling the page sideways', async ({ page, folder }) => {
    const long = '아주_긴_이름의_매출_자료'.repeat(4);
    await writeFile(join(folder, `${long}_1월.csv`), sales(1, 2));
    await writeFile(join(folder, `${long}_2월.csv`), sales(2, 2));
    await writeFile(join(folder, `${long}.docx`), 'broken');
    const panel = await openFolderTab(page);
    await expect(section(panel, sectionCopy.notLoaded)).toBeVisible(TIDIED);
    await expect(section(panel, sectionCopy.questions)).toBeVisible(TIDIED);
    await panel.getByRole('button', { name: '자세히' }).click();
    await panel.getByRole('button', { name: folderCopy.change }).click();
    const { scrollWidth, viewportWidth } = await page.evaluate(() => ({
      scrollWidth: document.documentElement.scrollWidth,
      viewportWidth: window.innerWidth,
    }));
    expect(scrollWidth).toBeLessThanOrEqual(viewportWidth);
    await expectNoAxeViolations(page);
  });
});
