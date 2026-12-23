import type { Locator, Page } from '@playwright/test';
import { buttonCopy, tabLabels, workspaceCopy } from '../src/copy/common.ts';
import { listCopy, provisionCopy, startCopy } from '../src/features/search/copy.ts';
import { SEARCH_VERSION_EDITS_KEY } from '../src/lib/searchVersionEdits.ts';
import { linesDocxFile } from './support/docx.ts';
import { expect, test } from './support/fixtures.ts';
import { answered, deleteAllInSettings, openTab, pick } from './support/history.ts';
import { APP_PATH } from './support/server.ts';

const NAME = '사내_도서대여_내규.docx';
const LINES = [
  '사내 도서 대여 내규',
  '제1조(목적) 이 내규는 도서 대여 절차를 정한다.',
  '제2조(기간) 대여 기간은 14일로 한다.',
  '제3조(반납) 반납 기한을 지켜야 한다.',
  '부칙',
  '이 규정은 2041년 3월 1일부터 시행한다.',
];
const DOC = linesDocxFile(NAME, LINES);
const NEWER_DOC = linesDocxFile(NAME, [...LINES.slice(0, 4), '제4조(연장) 한 번 늘릴 수 있다.', ...LINES.slice(4)]);
const AUTO_PERIOD = `2041-03-01 ~ ${provisionCopy.openEnded}`;
const EDITED_PERIOD = '2041-04-01 ~ 2042-03-31';

/** Opens the document's provision tree and returns the row of 제2조. */
async function openArticle(panel: Locator): Promise<Locator> {
  const list = panel.getByRole('region', { name: workspaceCopy.list, exact: true });
  await list.getByRole('button', { name: listCopy.provisions.openLabel(NAME) }).click({ timeout: 20_000 });
  return panel.getByRole('tree', { name: provisionCopy.treeLabel }).getByRole('treeitem', { name: /제2조 기간/ });
}

async function editArticleDates(page: Page, panel: Locator, article: Locator): Promise<void> {
  await article.click();
  await panel.getByLabel(provisionCopy.dates.startLabel).fill('2041-04-01');
  await panel.getByLabel(provisionCopy.dates.endLabel).fill('2042-03-31');
  await answered(page, '/api/docindex/provision-dates', () =>
    panel.getByRole('button', { name: provisionCopy.dates.saveButton }).click(),
  );
  await expect(article).toContainText(EDITED_PERIOD);
}

/** Loads the page and opens the search tab; the extract tab may hold the same stored document. */
async function openSearch(page: Page): Promise<Locator> {
  await page.goto(APP_PATH);
  return openTab(page, tabLabels.search);
}

test('edited provision dates stay after a reload and go with the deleted record', async ({ page }) => {
  let panel = await openSearch(page);
  await pick(page, panel, DOC, buttonCopy.pickFiles);
  let article = await openArticle(panel);
  await expect(article).toContainText(AUTO_PERIOD);
  await editArticleDates(page, panel, article);

  panel = await openSearch(page);
  article = await openArticle(panel);
  await expect(article).toContainText(EDITED_PERIOD);
  await expect(article).toContainText(provisionCopy.badgeUser);

  // Deleting the record takes the dates with it, also when the search tab was not opened.
  await page.goto(APP_PATH);
  await deleteAllInSettings(page);
  expect(await page.evaluate((key) => localStorage.getItem(key), SEARCH_VERSION_EDITS_KEY)).toBeNull();

  // The same document added again starts from its own dates.
  panel = await openTab(page, tabLabels.search);
  await expect(panel.getByRole('heading', { level: 2, name: startCopy.title })).toBeVisible();
  await pick(page, panel, DOC, buttonCopy.pickFiles);
  article = await openArticle(panel);
  await expect(article).toContainText(AUTO_PERIOD);
  await expect(article).not.toContainText(provisionCopy.badgeUser);

  panel = await openSearch(page);
  await expect(await openArticle(panel)).toContainText(AUTO_PERIOD);
});

test('edited dates belong to one version of a name', async ({ page }) => {
  let panel = await openSearch(page);
  await pick(page, panel, DOC, buttonCopy.pickFiles);
  await editArticleDates(page, panel, await openArticle(panel));

  const rebuilt = page.waitForResponse((res) => new URL(res.url()).pathname === '/api/docindex/build');
  await pick(page, panel, NEWER_DOC, buttonCopy.addFiles);
  await rebuilt;
  await expect(await openArticle(panel)).toContainText(AUTO_PERIOD);

  panel = await openSearch(page);
  await expect(await openArticle(panel)).toContainText(AUTO_PERIOD);
});
