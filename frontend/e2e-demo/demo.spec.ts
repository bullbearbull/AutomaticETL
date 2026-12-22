/**
 * The in-browser demo end to end: the engine starts in a worker, each sample
 * button runs its tab on the bundled sample files, and no file content is
 * sent anywhere (the page makes no POST request at all).
 */
import { readFile } from 'node:fs/promises';
import { expect, test, type Page, type Request } from '@playwright/test';
import { appCopy, errorTemplateCopy, tabLabels, workspaceCopy } from '../src/copy/common.ts';
import { fileStorageCopy } from '../src/copy/fileHistory.ts';
import { demoCopy } from '../src/demo/copy.ts';
import { exportCopy as databaseExportCopy, piiDialogCopy } from '../src/features/database/copy.ts';
import { exportCopy as extractExportCopy, listCopy, startCopy, statusText } from '../src/features/extract/copy.ts';
import { resultCopy as searchResultCopy } from '../src/features/search/copy.ts';
import { hwpxFile } from '../e2e/support/hwpx.ts';
import { DEMO_ORIGIN } from '../playwright.demo.config.ts';

test.describe.configure({ mode: 'serial' });

let page: Page;
const problems: string[] = [];
const requests: Request[] = [];

function panel(label: string) {
  return page.getByRole('tabpanel', { name: label, exact: true });
}

test.beforeAll(async ({ browser }) => {
  page = await browser.newPage();
  page.on('pageerror', (error) => problems.push(`pageerror: ${error.message}`));
  page.on('console', (message) => {
    if (message.type() === 'error') problems.push(`console: ${message.text()}`);
  });
  page.on('request', (request) => requests.push(request));
  page.on('dialog', (dialog) => void dialog.accept());
  await page.addInitScript(() => {
    document.addEventListener('securitypolicyviolation', (event) => {
      console.error(`CSP violation: ${event.violatedDirective} ${event.blockedURI}`);
    });
  });
  await page.goto('/');
  await expect(page.getByRole('status').filter({ hasText: demoCopy.ready })).toBeVisible({ timeout: 200_000 });
});

test.afterAll(async () => {
  await page.close();
});

test('starts the engine under a strict page policy', async () => {
  await expect(page.getByRole('region', { name: demoCopy.regionLabel })).toContainText(demoCopy.lead);
  await expect(page.getByRole('heading', { level: 1, name: appCopy.name })).toBeVisible();
  // The demo keeps no file after a reload, so it does not say that files stay on this PC.
  await expect(panel(tabLabels.extract).getByRole('heading', { level: 2, name: startCopy.title })).toBeVisible();
  await expect(page.getByText(fileStorageCopy.beforeAdd)).toHaveCount(0);
  const policy = await page.locator('meta[http-equiv="Content-Security-Policy"]').getAttribute('content');
  // WebAssembly may compile, but no JavaScript eval.
  expect(policy).toContain("script-src 'self' 'wasm-unsafe-eval';");
  expect(policy).not.toContain("'unsafe-eval'");
  expect(problems).toEqual([]);
});

test('extracts the sample PDF and saves the ZIP', async () => {
  await page.getByRole('button', { name: demoCopy.sampleButton.extract }).click();
  const extract = panel(tabLabels.extract);
  await expect(
    extract.getByRole('status').filter({ hasText: statusText.doneOne('고객상담_운영보고서.pdf', 2, 0) }),
  ).toBeVisible({ timeout: 60_000 });
  const result = extract.getByRole('region', { name: workspaceCopy.result, exact: true });
  await expect(result.getByText('2027년 고객 상담 운영 결과 보고서').first()).toBeVisible();

  const download = page.waitForEvent('download');
  await extract.getByRole('button', { name: extractExportCopy.saveZip }).click();
  const zip = await readFile(await (await download).path());
  expect(zip.subarray(0, 2).toString('ascii')).toBe('PK');
  // A file with no scanned page downloads nothing for scan reading.
  expect(requests.filter((request) => request.url().startsWith(`${DEMO_ORIGIN}/ocr/`))).toEqual([]);
});

test('reads the text of the scanned sample PDF in this browser', async () => {
  await page.getByRole('button', { name: demoCopy.sampleButton.scan }).click();
  const extract = panel(tabLabels.extract);
  // The tab already holds the sample PDF, so it reports both files and shows the new one.
  await expect(extract.getByRole('status').filter({ hasText: statusText.doneAll(2) })).toBeVisible({
    timeout: 120_000,
  });
  const result = extract.getByRole('region', { name: workspaceCopy.result, exact: true });
  await expect(result.getByRole('heading', { level: 2, name: '고객상담_운영보고서_스캔본.pdf' })).toBeVisible();
  // The page is only a picture, so this text on the screen was read from it.
  await expect(result.getByText('2027년 고객 상담 운영 결과 보고서').first()).toBeVisible();
  await expect(result.getByText(/합계 45,765/).first()).toBeVisible();
  // The ZIP is the second answer's: the engine dropped the first one's when it was asked again.
  const download = page.waitForEvent('download');
  await extract.getByRole('button', { name: extractExportCopy.saveZip }).click();
  const zip = await readFile(await (await download).path());
  expect(zip.subarray(0, 2).toString('ascii')).toBe('PK');
  // Only the engine's line is left in the demo strip: the scan-reading line is gone.
  await expect(page.getByRole('region', { name: demoCopy.regionLabel }).getByRole('status')).toHaveCount(1);
  // The models came from this site's own ocr/ folder.
  expect(requests.some((request) => request.url() === `${DEMO_ORIGIN}/ocr/models/rec_korean.onnx`)).toBe(true);
  expect(problems).toEqual([]);
});

test('turns the sample CSVs into a masked SQLite file', async () => {
  await page.getByRole('button', { name: demoCopy.sampleButton.database }).click();
  const database = panel(tabLabels.database);
  const save = database.getByRole('button', { name: databaseExportCopy.saveDb });
  await expect(save).toBeEnabled({ timeout: 90_000 });

  await save.click();
  const dialog = page.getByRole('alertdialog');
  await expect(dialog).toBeVisible();
  const download = page.waitForEvent('download');
  await dialog.getByRole('button', { name: piiDialogCopy.primaryAction }).click();
  const file = await download;
  expect(file.suggestedFilename()).toMatch(/\.sqlite$/);
  const bytes = await readFile(await file.path());
  expect(bytes.subarray(0, 15).toString('ascii')).toBe('SQLite format 3');
  // Masked, not empty: the branch names are kept, and no customer's name,
  // phone number or e-mail address from the sample is stored as it was.
  for (const branch of ['강남점', '분당점', '해운대점']) expect(bytes.includes(branch)).toBe(true);
  const customers = await readFile(new URL('../demo-public/samples/customers.csv', import.meta.url), 'utf-8');
  const [header = '', ...rows] = customers.trim().split(/\r?\n/);
  const personal = ['고객명', '전화번호', '이메일'].map((name) => header.split(',').indexOf(name));
  expect(personal).not.toContain(-1);
  expect(rows).toHaveLength(20);
  const values = rows.flatMap((row) => personal.map((index) => row.split(',')[index] ?? ''));
  expect(values.filter((value) => value === '' || bytes.includes(value))).toEqual([]);
});

test('searches the sample documents', async () => {
  await page.getByRole('button', { name: demoCopy.sampleButton.search }).click();
  const search = panel(tabLabels.search);
  const box = search.getByRole('searchbox', { name: searchResultCopy.searchForm.label });
  await expect(box).toBeVisible({ timeout: 90_000 });
  await box.fill('보관 기간');
  await search.getByRole('button', { name: searchResultCopy.searchForm.submitButton }).click();
  const result = search.getByRole('region', { name: workspaceCopy.result, exact: true });
  await expect(result.getByText(/보관 기간/).first()).toBeVisible({ timeout: 60_000 });
});

test('explains that HWP files need the installed version', async () => {
  await page.getByRole('tab', { name: tabLabels.extract }).click();
  const extract = panel(tabLabels.extract);
  await extract.locator('input[type="file"]').first().setInputFiles(hwpxFile('예시.hwpx'));
  // The list shows one row per name; the picker above it chooses whose result shows.
  await expect(extract.locator('[data-file-history-row]').filter({ hasText: '예시.hwpx' })).toHaveCount(1);
  await extract.getByRole('combobox', { name: listCopy.viewingFileLabel }).selectOption({ label: '예시.hwpx' });
  const result = extract.getByRole('region', { name: workspaceCopy.result, exact: true });
  const notice = result.getByRole('alert');
  await expect(notice).toBeVisible({ timeout: 60_000 });
  await notice.getByRole('button', { name: errorTemplateCopy.rawDetail }).click();
  await expect(notice.getByText(demoCopy.hwpUnsupported)).toBeVisible();
});

test('sends no file anywhere: no POST, and nothing outside this site', async () => {
  expect(requests.filter((request) => request.method() !== 'GET').map((r) => r.url())).toEqual([]);
  const outside = requests
    .map((request) => request.url())
    .filter((url) => !url.startsWith(`${DEMO_ORIGIN}/`) && !url.startsWith('data:') && !url.startsWith('blob:'));
  expect(outside).toEqual([]);
  // Pyodide came from the site too, from its own folder.
  expect(requests.some((request) => request.url() === `${DEMO_ORIGIN}/py/pyodide/pyodide.asm.wasm`)).toBe(true);
  expect(problems).toEqual([]);
});

test('keeps the engine worker under the page policy, so it cannot reach another site', async () => {
  // Last on purpose: the blocked attempt shows up as a request and a console error.
  const [engineWorker] = page.workers();
  expect(engineWorker.url()).toMatch(/^blob:/);
  const outcome = await engineWorker.evaluate(async () => {
    const blocked = new Promise<string>((resolve) => {
      self.addEventListener('securitypolicyviolation', (event) => resolve(event.effectiveDirective), { once: true });
    });
    const settled = fetch('https://example.com/', { method: 'POST', body: 'x' }).then(
      () => 'sent',
      () => 'failed without a policy violation',
    );
    // A blocked fetch also fails; give the violation event a moment to win.
    const late = settled.then((result) => new Promise<string>((resolve) => setTimeout(() => resolve(result), 1_000)));
    return Promise.race([blocked, late]);
  });
  expect(outcome).toBe('connect-src');
});

/** Tries to start a worker from `url` and reports the policy directive that stopped it, if one did. */
async function tryFileWorker(url: string): Promise<string> {
  const blocked = new Promise<string>((resolve) => {
    self.addEventListener('securitypolicyviolation', (event) => resolve(event.effectiveDirective), { once: true });
  });
  let started = 'started';
  try {
    new Worker(url, { type: 'module' }).terminate();
  } catch (error) {
    started = `refused without a policy violation: ${String(error)}`;
  }
  const late = new Promise<string>((resolve) => setTimeout(() => resolve(started), 1_000));
  return Promise.race([blocked, late]);
}

test('lets neither the page nor the engine start a worker from a file, which would not take the policy', async () => {
  const fileWorker = `${DEMO_ORIGIN}/py/pyodide/pyodide.mjs`;
  const [engineWorker] = page.workers();
  expect(await engineWorker.evaluate(tryFileWorker, fileWorker)).toBe('worker-src');
  expect(await page.evaluate(tryFileWorker, fileWorker)).toBe('worker-src');
});
