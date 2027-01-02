/** "내 자료": the AI on this computer puts labels on, and the user confirms and corrects them. */
import { writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import type { APIRequestContext, Locator, Page, Route } from '@playwright/test';
import type { AiOffer, FolderAi, FolderQuestion, FolderView } from '../src/features/folder/api.ts';
import { aiCopy, folderCopy, labelCopy, sectionCopy } from '../src/features/folder/copy.ts';
import { expectNoAxeViolations } from './support/axe.ts';
import { linesDocxFile } from './support/docx.ts';
import { expect } from './support/fixtures.ts';
import { openFolderTab, section, test as base, TIDIED } from './support/folder.ts';
import { FULL_MODEL, SMALL_MODEL, startOllama, type FakeOllama } from './support/ollama.ts';
import { ORIGIN } from './support/server.ts';

const test = base.extend<{ ollama: FakeOllama }>({
  ollama: async ({ request }, use) => {
    const ollama = await startOllama();
    await use(ollama);
    await post(request, 'drop-ai', {});
    await ollama.close();
  },
});

async function post(request: APIRequestContext, action: string, data: unknown): Promise<void> {
  const response = await request.post(`/api/folder/${action}`, { headers: { Origin: ORIGIN }, data });
  expect(response.ok(), await response.text()).toBe(true);
}

async function putDocument(folder: string, name: string, ...lines: string[]): Promise<void> {
  await writeFile(join(folder, name), linesDocxFile(name, lines).buffer);
}

function aiPanel(panel: Locator): Locator {
  return section(panel, aiCopy.heading);
}

/** Opens the list of models, looks at the stand-in's address and takes one of its models. */
async function takeModel(panel: Locator, url: string, model: string): Promise<void> {
  const ai = aiPanel(panel);
  const open = ai.getByRole('button', { name: new RegExp(`${aiCopy.turnOn}|${aiCopy.change}`) });
  // The list is open already when an AI was found before the user has said whether to use one.
  const finder = ai.getByRole('button', { name: aiCopy.otherAddress });
  await expect(open.or(finder)).toBeVisible();
  if (await open.isVisible()) await open.click();
  await finder.click();
  await ai.getByLabel(aiCopy.address).fill(`${url}/v1`);
  await ai.getByRole('button', { name: aiCopy.find }).click();
  await ai.getByLabel(aiCopy.model).selectOption(`${url} ${model}`);
  await ai.getByRole('button', { name: aiCopy.use }).click();
  await expect(ai.getByText(model, { exact: true })).toBeVisible();
}

test('a small model suggests, and the user confirms everything at once', async ({ page, folder, ollama }) => {
  await putDocument(folder, '가.docx', '가나상사와 2041-03-05에 맺음');
  await putDocument(folder, '나.docx', '지어낸 글');
  const panel = await openFolderTab(page);
  await takeModel(panel, ollama.url, SMALL_MODEL);

  const card = panel.getByRole('region', { name: labelCopy.title(2) });
  const date = card.getByLabel(labelCopy.dateOf('가.docx'));
  await expect(date).toHaveValue('2041-03-05', TIDIED);
  await expect(card.getByLabel(labelCopy.typeOf('나.docx'))).toHaveValue('contract', TIDIED);
  await expect(aiPanel(panel)).toContainText(aiCopy.ready, TIDIED);
  await expectNoAxeViolations(page);

  // One of them is wrong, and one document has no date after all.
  await card.getByLabel(labelCopy.typeOf('나.docx')).selectOption({ label: '보고서' });
  await date.fill('');
  await card.getByRole('button', { name: labelCopy.use(2) }).click();
  await expect(card).toHaveCount(0);
  const documents = section(panel, sectionCopy.documents).getByRole('listitem');
  await expect(documents.filter({ hasText: '가.docx' })).toContainText('계약서');
  await expect(documents.filter({ hasText: '나.docx' })).toContainText('보고서');
  await expect(panel.getByText(labelCopy.byAi)).toHaveCount(0);
  await expect(panel.getByRole('heading', { name: folderCopy.title, exact: true })).toBeFocused();
});

test('labels from the AI are marked and can be corrected', async ({ page, folder, ollama }) => {
  await putDocument(folder, '가.docx', '가나상사와 2041-03-05에 맺음');
  const rows = Array.from({ length: 6 }, (_, n) => `${n + 1},가나다${n}`).join('\n');
  await writeFile(join(folder, 'class.csv'), `no,tch\n${rows}\n`);
  const panel = await openFolderTab(page);
  await takeModel(panel, ollama.url, FULL_MODEL);

  const document = section(panel, sectionCopy.documents).getByRole('listitem');
  await expect(document).toContainText(`계약서 ${labelCopy.byAi}`, TIDIED);
  const table = section(panel, sectionCopy.tables).getByRole('listitem');
  await expect(table).toContainText(`수강 명단 ${labelCopy.byAi}`, TIDIED);
  await expect(table).toContainText('no(번호), tch(강사 이름)');
  await expect(table).toContainText(labelCopy.hiddenByAi('tch'), TIDIED);
  await expectNoAxeViolations(page);

  const fixDocument = document.getByRole('button', { name: labelCopy.fixOf('가.docx') });
  await fixDocument.click();
  const form = document.getByRole('form');
  await form.getByLabel(labelCopy.type).selectOption({ label: '보고서' });
  await form.getByLabel(labelCopy.date).fill('2041-04-01');
  await expectNoAxeViolations(page);
  await form.getByRole('button', { name: labelCopy.save }).click();
  await expect(form).toHaveCount(0);
  await expect(fixDocument).toBeFocused();
  await expect(document).toContainText('보고서');
  await expect(document).toContainText('2041-04-01');
  await expect(document).not.toContainText(labelCopy.byAi);

  await table.getByRole('button', { name: labelCopy.fixOf('class') }).click();
  await table.getByLabel(labelCopy.tableName).fill('봄 학기 수업');
  await table.getByLabel(labelCopy.columnName('tch')).fill('담당');
  await table.getByLabel(labelCopy.hide('tch')).uncheck();
  await table.getByRole('button', { name: labelCopy.save }).click();
  await expect(table.getByRole('form')).toHaveCount(0);
  await expect(table).toContainText('봄 학기 수업');
  await expect(table).toContainText('tch(담당)');
  await expect(table).not.toContainText(labelCopy.hiddenByAi('tch'), TIDIED);

  // Nothing is asked again after the AI is put away, and the labels stay.
  await aiPanel(panel).getByRole('button', { name: aiCopy.stop }).click();
  await expect(aiPanel(panel)).toContainText(aiCopy.off);
  await expect(table).toContainText('봄 학기 수업');
});

test('a label that arrives while the form is open is not taken for a change', async ({ page, folder, ollama }) => {
  await putDocument(folder, '가.docx', '가나상사와 2041-03-05에 맺음');
  const panel = await openFolderTab(page);
  const document = section(panel, sectionCopy.documents).getByRole('listitem');
  await document.getByRole('button', { name: labelCopy.fixOf('가.docx') }).click(TIDIED);
  const form = document.getByRole('form');
  await expect(form.getByLabel(labelCopy.date)).toHaveValue('');
  await takeModel(panel, ollama.url, FULL_MODEL);
  await expect(document).toContainText(`2041-03-05 ${labelCopy.byAi}`, TIDIED);

  await expect(form.getByLabel(labelCopy.type)).toHaveValue('');
  await expect(form.getByLabel(labelCopy.date)).toHaveValue('');
  await form.getByLabel(labelCopy.type).selectOption({ label: '보고서' });
  await form.getByRole('button', { name: labelCopy.save }).click();
  await expect(form).toHaveCount(0);
  await expect(document).toContainText('보고서');
  await expect(document).toContainText(`2041-03-05 ${labelCopy.byAi}`);
});

function typeQuestion(number: number, suggested: string): FolderQuestion {
  const name = `문서 ${String(number).padStart(2, '0')}.docx`;
  return {
    id: `type-${number}`,
    kind: 'type',
    subject: name,
    title: '',
    items: [name],
    choices: [
      { value: 'contract', label: '계약서' },
      { value: 'report', label: '보고서' },
    ],
    suggested_name: '',
    suggested,
    suggested_by: suggested ? 'ai' : '',
    about: name,
  };
}

test('documents nobody can decide on do not keep the rest of a long list away', async ({ page, folder }) => {
  await putDocument(folder, '가.docx', '지어낸 글');
  const asked = Array.from({ length: 22 }, (_, n) => typeQuestion(n + 1, n < 20 ? '' : 'contract'));
  await page.route('**/api/folder', async (route) => {
    const view = (await (await page.request.get('/api/folder')).json()) as FolderView;
    await route.fulfill({ json: { ...view, report: view.report && { ...view.report, questions: asked } } });
  });
  const panel = await openFolderTab(page);
  const card = panel.getByRole('region', { name: labelCopy.title(22) });
  await expect(card.getByRole('combobox')).toHaveCount(20, TIDIED);
  await expect(card.getByRole('button', { name: labelCopy.use(0) })).toBeDisabled();
  await card.getByRole('button', { name: labelCopy.more(2) }).click();
  const first = card.getByLabel(labelCopy.typeOf('문서 21.docx'));
  await expect(first).toBeFocused();
  await expect(first).toHaveValue('contract');
  await expect(card.getByRole('button', { name: labelCopy.more(2) })).toHaveCount(0);

  const sent = page.waitForRequest('**/api/folder/answer*');
  await card.getByRole('button', { name: labelCopy.use(2) }).click();
  expect((await sent).postDataJSON()).toMatchObject({ answers: { 'type-21': 'contract', 'type-22': 'contract' } });
});

test('an AI that went away is said, and the folder goes on without it', async ({ page, folder, ollama }) => {
  const panel = await openFolderTab(page);
  await takeModel(panel, ollama.url, FULL_MODEL);
  await ollama.close();
  await putDocument(folder, '가.docx', '지어낸 글');
  const ai = aiPanel(panel);
  await expect(ai).toContainText(aiCopy.stopped, TIDIED);
  await expect(section(panel, sectionCopy.documents)).toContainText('가.docx');
  await expectNoAxeViolations(page);
  const again = page.waitForRequest('**/api/folder/ask-ai-again');
  await ai.getByRole('button', { name: aiCopy.retry }).click();
  await again;
  await expect(ai).toContainText(aiCopy.stopped, TIDIED);
});

test('an address outside this computer is refused', async ({ page, folder, ollama }) => {
  const panel = await openFolderTab(page);
  await expect(panel.getByText(folder)).toBeVisible();
  await takeModel(panel, ollama.url, SMALL_MODEL);
  const ai = aiPanel(panel);
  await ai.getByRole('button', { name: aiCopy.change }).click();
  await ai.getByRole('button', { name: aiCopy.otherAddress }).click();
  await ai.getByLabel(aiCopy.address).fill('http://192.0.2.1:11434');
  await ai.getByRole('button', { name: aiCopy.find }).click();
  await expect(ai.getByRole('alert')).toContainText('이 컴퓨터에 켜진 AI만');
});

const DOWNLOADS: AiOffer = {
  servers: [],
  suggested: null,
  advice: { title: '지어낸 모델', ollama_name: '' },
  downloads: [
    { name: '큰 모델', left_bytes: 5_200_000_000, is_full: true, is_suggested: false },
    { name: '맞는 모델', left_bytes: 3_370_000_000, is_full: true, is_suggested: true },
  ],
};

/**
 * Nothing is downloaded in the tests. The folder is the real one; what the
 * server says about the AI is replaced by `shown`, and each button changes it.
 */
async function pretendDownloads(page: Page): Promise<Partial<FolderAi>> {
  const shown: Partial<FolderAi> = { state: 'off', model: '', decided: false };
  const answer = async (route: Route) => {
    const view = (await (await page.request.get('/api/folder')).json()) as FolderView;
    await route.fulfill({ json: { ...view, ai: { ...view.ai, ...shown } } });
  };
  await page.route('**/api/folder', answer);
  await page.route('**/api/folder/offer-ai', (route) => route.fulfill({ json: DOWNLOADS }));
  await page.route('**/api/folder/get-ai', async (route) => {
    const { model } = route.request().postDataJSON() as { model: string };
    const getting = { done_bytes: 0, total_bytes: 3_370_000_000 };
    Object.assign(shown, { state: 'getting', model, decided: true, getting });
    await answer(route);
  });
  await page.route('**/api/folder/drop-ai', async (route) => {
    Object.assign(shown, { state: 'off', model: '', getting: null, spare_bytes: 1_200_000_000 });
    await answer(route);
  });
  await page.route('**/api/folder/remove-ai-files', async (route) => {
    Object.assign(shown, { spare_bytes: 0 });
    await answer(route);
  });
  return shown;
}

test('an AI is downloaded only when its button is pressed, and its files can be removed', async ({ page, folder }) => {
  const shown = await pretendDownloads(page);
  const panel = await openFolderTab(page);
  await expect(panel.getByText(folder)).toBeVisible();
  const ai = aiPanel(panel);
  // With nothing running, the panel stays small until the user opens it.
  await expect(ai).toContainText(aiCopy.lead);
  await ai.getByRole('button', { name: aiCopy.turnOn }).click();
  await expect(ai.getByLabel(aiCopy.downloadModel)).toHaveValue('맞는 모델');
  await expectNoAxeViolations(page);
  await ai.getByRole('button', { name: aiCopy.get('3.4GB') }).click();
  await expect(ai).toContainText(aiCopy.getting('0.0GB', '3.4GB', 0));
  shown.getting = { done_bytes: 1_200_000_000, total_bytes: 3_370_000_000 };
  await expect(ai).toContainText(aiCopy.getting('1.2GB', '3.4GB', 35));
  await expect(ai.getByRole('progressbar', { name: aiCopy.gettingLabel })).toBeVisible();
  await expectNoAxeViolations(page);

  await ai.getByRole('button', { name: aiCopy.stopGetting }).click();
  await expect(ai).toContainText(aiCopy.spare('1.2GB'));
  await ai.getByRole('button', { name: aiCopy.remove }).click();
  await expect(ai.getByRole('button', { name: aiCopy.remove })).toHaveCount(0);
  await expect(ai).toContainText(aiCopy.off);
});

test.describe('at 320px wide', () => {
  test.use({ viewport: { width: 320, height: 640 } });

  test('the AI and the labels fit the screen', async ({ page, folder, ollama }) => {
    const long = '아주_긴_이름의_계약_자료'.repeat(4);
    await putDocument(folder, `${long}.docx`, '가나상사와 2041-03-05에 맺음');
    const panel = await openFolderTab(page);
    await takeModel(panel, ollama.url, SMALL_MODEL);
    await expect(panel.getByRole('region', { name: labelCopy.title(1) })).toBeVisible(TIDIED);
    await panel.getByRole('button', { name: labelCopy.fixOf(`${long}.docx`) }).click();
    await aiPanel(panel).getByRole('button', { name: aiCopy.change }).click();
    const { scrollWidth, viewportWidth } = await page.evaluate(() => ({
      scrollWidth: document.documentElement.scrollWidth,
      viewportWidth: window.innerWidth,
    }));
    expect(scrollWidth).toBeLessThanOrEqual(viewportWidth);
    await expectNoAxeViolations(page);
  });
});
