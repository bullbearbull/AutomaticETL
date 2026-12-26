import { execFileSync } from 'node:child_process';
import { readFile } from 'node:fs/promises';
import type { Locator, Page } from '@playwright/test';
import { appCopy, buttonCopy, errorCopy, tabLabels, workspaceCopy } from '../src/copy/common.ts';
import {
  databaseErrorCopy,
  exportCopy,
  maskingKeyCopy,
  piiDialogCopy,
  purposeCopy,
  resultCopy,
  settingsCopy,
  startCopy,
  validationCopy,
} from '../src/features/database/copy.ts';
import { openApp } from './support/app.ts';
import { expectNoAxeViolations } from './support/axe.ts';
import { expect, test } from './support/fixtures.ts';

function csvPayload(name: string, content: string) {
  return { name, mimeType: 'text/csv', buffer: Buffer.from(content, 'utf-8') };
}

const BRANCHES_CSV = csvPayload(
  'branches.csv',
  'branch_code,branch_name\nB01,강남점\nB02,서초점\n',
);

const CUSTOMERS_CSV = csvPayload(
  'customers.csv',
  'customer_id,customer_name,phone,email,grade\n' +
    '101,김민수,010-1234-5678,minsu@example.com,VIP\n' +
    '102,이서연,010-9876-5432,seoyeon@example.com,일반\n',
);

const ORDERS_CSV = csvPayload(
  'orders.csv',
  'order_id,customer_id,order_date,amount\n' +
    '1001,101,2026-11-01,12000\n' +
    '1002,102,2026-11-02,24000\n',
);

const LOGS_PATTERN_CSV = csvPayload(
  'logs.csv',
  'item_code,category,note\n' +
    'ORD-2026-SEOUL-001,A,x\n' +
    'ORD-2026-SEOUL-001,A,x\n' +
    'ORD-2026-BUSAN-002,B,y\n' +
    'ORD-2026-DAEGU-003,A,z\n' +
    'ORD-2026-INCHEON-004,B,w\n' +
    'ORD-2025-SEOUL-005,A,x\n' +
    'ORD-2025-BUSAN-006,B,y\n',
);

async function openDatabaseTab(page: Page): Promise<Locator> {
  await openApp(page);
  const tabList = page.getByRole('tablist', { name: appCopy.tabListLabel });
  await tabList.getByRole('tab', { name: tabLabels.database }).click();
  const panel = page.getByRole('tabpanel', { name: tabLabels.database, exact: true });
  await expect(panel.getByRole('heading', { level: 2, name: startCopy.title })).toBeVisible();
  return panel;
}

async function pickDatabaseFiles(panel: Locator, page: Page, files: ReturnType<typeof csvPayload>[]) {
  const chooser = page.waitForEvent('filechooser');
  await panel.getByRole('button', { name: buttonCopy.pickFiles }).click();
  await (await chooser).setFiles(files);
}

async function addMoreDatabaseFiles(panel: Locator, page: Page, files: ReturnType<typeof csvPayload>[]) {
  const chooser = page.waitForEvent('filechooser');
  await panel.getByRole('button', { name: buttonCopy.addFiles }).click();
  await (await chooser).setFiles(files);
}

async function expectNoSidewaysScroll(page: Page) {
  const { scrollWidth, viewportWidth } = await page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    viewportWidth: window.innerWidth,
  }));
  expect(scrollWidth).toBeLessThanOrEqual(viewportWidth);
}

test('auto-analyzes CSVs, re-validates inline edits, and masks PII via ConfirmDialog before saving SQLite', async ({
  page,
}, testInfo) => {
  const panel = await openDatabaseTab(page);
  await expectNoAxeViolations(page);

  await pickDatabaseFiles(panel, page, [BRANCHES_CSV, CUSTOMERS_CSV, ORDERS_CSV]);

  await expect(panel.getByRole('button', { name: exportCopy.saveDb })).toBeVisible({ timeout: 20_000 });
  await expect(panel.getByRole('button', { name: /변경 내용 반영/ })).toHaveCount(0);
  await expect(panel.locator('[aria-current="step"]')).toContainText('확인·다듬기');

  const listRegion = panel.getByRole('region', { name: workspaceCopy.list, exact: true });
  await listRegion.getByRole('option', { name: /customers/i }).click();

  const evidenceRegion = panel.getByRole('region', { name: workspaceCopy.evidence, exact: true });
  await expect(evidenceRegion).toContainText('찾은 이유');
  await expect(evidenceRegion).toContainText('김*수');
  await expect(evidenceRegion).toContainText('010-****-5678');

  const result = panel.getByRole('region', { name: workspaceCopy.result, exact: true });
  const gradeInput = result.getByRole('textbox', { name: 'grade의 DB 열 이름' });
  await gradeInput.fill('2bad');
  // The reason stands next to the cell, so the user does not have to hunt for it.
  await expect(result.getByText(validationCopy.identifierPatternReason)).toBeVisible();

  let revalCount = 0;
  page.on('request', (req) => {
    if (
      req.url().endsWith('/api/analyze-tables') &&
      req.method() === 'POST' &&
      (req.postData() ?? '').includes('session_id')
    ) {
      revalCount += 1;
    }
  });

  const revalReq = page.waitForRequest(
    (req) =>
      req.url().endsWith('/api/analyze-tables') &&
      req.method() === 'POST' &&
      (req.postData() ?? '').includes('session_id'),
  );
  await gradeInput.fill('customer_tier');
  await gradeInput.press('Enter');
  const req = await revalReq;
  expect(req.postData() ?? '').toContain('"target_column":"customer_tier"');

  // Focusing elsewhere (blur after Enter) must not trigger a duplicate revalidation.
  await gradeInput.blur();
  await expect(result.getByRole('textbox', { name: 'grade의 DB 열 이름' })).toHaveValue('customer_tier');
  expect(revalCount).toBe(1);
  await expectNoAxeViolations(page);

  // ConfirmDialog opens -> Esc cancels -> [가리고 저장하기] downloads masked SQLite.
  await panel.getByRole('button', { name: exportCopy.saveDb }).click();
  const dialog = page.getByRole('alertdialog');
  await expect(dialog).toBeVisible();
  await expect(dialog).toContainText(piiDialogCopy.title(3));
  const maskSaveBtn = dialog.getByRole('button', { name: piiDialogCopy.primaryAction });
  await expect(maskSaveBtn).toBeFocused();
  await expectNoAxeViolations(page);

  await page.keyboard.press('Escape');
  await expect(dialog).toHaveCount(0);
  await expect(panel.locator('[aria-current="step"]')).toContainText('확인·다듬기');

  await panel.getByRole('button', { name: exportCopy.saveDb }).click();
  const downloadPromise = page.waitForEvent('download');
  await page.getByRole('alertdialog').getByRole('button', { name: piiDialogCopy.primaryAction }).click();
  const download = await downloadPromise;
  expect(download.suggestedFilename()).toBe('autoetl_data_masked.sqlite');

  const sqlitePath = testInfo.outputPath('downloaded.sqlite');
  await download.saveAs(sqlitePath);
  const bytes = await readFile(sqlitePath);
  expect(bytes.subarray(0, 15).toString('ascii')).toBe('SQLite format 3');

  const dumped = execFileSync(
    'python3',
    [
      '-c',
      'import json, sqlite3, sys; c=sqlite3.connect(sys.argv[1]); rows=c.execute("SELECT customer_name, phone, customer_tier FROM customers ORDER BY customer_id").fetchall(); print(json.dumps(rows, ensure_ascii=False))',
      sqlitePath,
    ],
    { encoding: 'utf-8' },
  );
  expect(JSON.parse(dumped)).toEqual([
    ['김*수', '010-****-5678', 'VIP'],
    ['이*연', '010-****-5432', '일반'],
  ]);

  await expect(panel.locator('[aria-current="step"]')).toContainText('내보내기');
  await expect(result).toContainText('customer_name');
  await expect(result).toContainText('phone');
});

test('renders surrogate PK and decomposed string slot rows as read-only with default decomposeStrings=true', async ({
  page,
}) => {
  const panel = await openDatabaseTab(page);
  await pickDatabaseFiles(panel, page, [LOGS_PATTERN_CSV]);

  const result = panel.getByRole('region', { name: workspaceCopy.result, exact: true });
  await expect(result.getByText(resultCopy.surrogateSourceLabel)).toBeVisible({ timeout: 20_000 });

  // Surrogate key row shows [대표 키] badge and has no editable DB name textbox.
  const surrogateRow = result.locator('tr', { hasText: resultCopy.surrogateSourceLabel });
  await expect(surrogateRow).toContainText(resultCopy.badges.primaryKey);
  await expect(surrogateRow).toContainText(resultCopy.readOnlySurrogateNote);
  await expect(surrogateRow.getByRole('textbox')).toHaveCount(0);

  // Decomposed slot rows (e.g. item_code에서 나눈 열) are read-only and do not collide with item_code input.
  await expect(result.getByText(resultCopy.decomposedSourceLabel('item_code')).first()).toBeVisible();
  await expect(result.getByRole('textbox', { name: 'item_code의 DB 열 이름' })).toHaveCount(1);
});

test('keeps focus in column name input across debounced revalidation and disables settings while saving DB', async ({
  page,
}) => {
  const panel = await openDatabaseTab(page);
  await pickDatabaseFiles(panel, page, [CUSTOMERS_CSV]);

  const result = panel.getByRole('region', { name: workspaceCopy.result, exact: true });
  const gradeInput = result.getByRole('textbox', { name: 'grade의 DB 열 이름' });
  await expect(gradeInput).toBeVisible({ timeout: 20_000 });

  // Type slowly enough for the 400ms debounced revalidation to fire and return, then ensure focus stays in input.
  const firstRevalRes = page.waitForResponse(
    (res) =>
      res.url().endsWith('/api/analyze-tables') &&
      res.request().method() === 'POST' &&
      (res.request().postData() ?? '').includes('"target_column":"customer_t"'),
  );
  await gradeInput.click();
  await gradeInput.press('ControlOrMeta+a');
  await gradeInput.pressSequentially('customer_t');
  expect((await firstRevalRes).status()).toBe(200);
  await expect(gradeInput).toBeFocused();
  await expect(gradeInput).toHaveValue('customer_t');

  const secondRevalRes = page.waitForResponse(
    (res) =>
      res.url().endsWith('/api/analyze-tables') &&
      res.request().method() === 'POST' &&
      (res.request().postData() ?? '').includes('"target_column":"customer_tier"'),
  );
  await page.keyboard.type('ier');
  await page.keyboard.press('Enter');
  expect((await secondRevalRes).status()).toBe(200);
  await expect(gradeInput).toHaveValue('customer_tier');

  // Switch purpose to archive and expand 세부 설정 so settings controls are visible before saving.
  const archiveRevalRes = page.waitForResponse(
    (res) =>
      res.url().endsWith('/api/analyze-tables') &&
      res.request().method() === 'POST' &&
      (res.request().postData() ?? '').includes('"purpose":"archive"'),
  );
  await panel.getByText('원본 보관용', { exact: true }).click();
  expect((await archiveRevalRes).status()).toBe(200);
  await panel.getByRole('button', { name: settingsCopy.heading }).click();

  const engineSelect = panel.getByLabel(settingsCopy.dbEngine.label);
  const notesInput = panel.getByLabel(settingsCopy.notes.label);
  const archiveRadio = panel.getByRole('radio', { name: /원본 보관용/ });

  let releaseLoad!: () => void;
  const loadHeld = new Promise<void>((resolve) => {
    releaseLoad = resolve;
  });
  let loadIntercepted = false;
  await page.route('**/api/etl/load-db', async (route) => {
    loadIntercepted = true;
    await loadHeld;
    await route.continue();
  });

  const downloadPromise = page.waitForEvent('download');
  await panel.getByRole('button', { name: exportCopy.saveDb }).click();
  await expect.poll(() => loadIntercepted).toBe(true);

  await expect(panel.getByRole('button', { name: exportCopy.savingDb })).toBeDisabled();
  await expect(archiveRadio).toBeDisabled();
  await expect(engineSelect).toBeDisabled();
  await expect(notesInput).toBeDisabled();

  releaseLoad();
  const download = await downloadPromise;
  expect(download.suggestedFilename()).toBe('autoetl_data_unmasked.sqlite');
  await expect(result.getByText(resultCopy.saved.unmaskedHeading(3))).toBeVisible({
    timeout: 20_000,
  });
  await expect(engineSelect).toBeEnabled();
  await expect(notesInput).toBeEnabled();
  await expect(panel.getByRole('button', { name: exportCopy.saveDb })).toBeEnabled();

  const maskedDownloadPromise = page.waitForEvent('download');
  await result.getByRole('button', { name: resultCopy.saved.maskAndResave }).click();
  const maskedDownload = await maskedDownloadPromise;
  expect(maskedDownload.suggestedFilename()).toBe('autoetl_data_masked.sqlite');
  await expect(result.getByText(resultCopy.saved.heading)).toBeVisible({ timeout: 20_000 });
});

test('blocks saving while replacement analysis fails or is in progress, and supports save-as-is', async ({
  page,
}, testInfo) => {
  const panel = await openDatabaseTab(page);
  await pickDatabaseFiles(panel, page, [CUSTOMERS_CSV]);
  const saveBtn = panel.getByRole('button', { name: exportCopy.saveDb });
  await expect(saveBtn).toBeEnabled({ timeout: 20_000 });

  // Fail the next analyze call when adding a second file -> wait for error alert, verify save stays disabled.
  await page.route('**/api/analyze-tables', (route) => route.abort('failed'));
  await addMoreDatabaseFiles(panel, page, [ORDERS_CSV]);
  const result = panel.getByRole('region', { name: workspaceCopy.result, exact: true });
  await expect(result.getByRole('alert')).toBeVisible({ timeout: 20_000 });
  await expect(panel.getByText(exportCopy.staleNotice)).toBeVisible();
  await expect(saveBtn).toBeDisabled();

  // Recover by clicking [표 다시 살펴보기] after unrouting -> save becomes enabled again.
  await page.unroute('**/api/analyze-tables');
  await panel.getByRole('button', { name: exportCopy.reanalyze }).click();
  await expect(saveBtn).toBeEnabled({ timeout: 20_000 });

  // Confirm [그대로 저장하기] leaves values unmasked in SQLite.
  await saveBtn.click();
  const downloadPromise = page.waitForEvent('download');
  await page.getByRole('alertdialog').getByRole('button', { name: piiDialogCopy.secondaryAction }).click();
  const download = await downloadPromise;
  const sqlitePath = testInfo.outputPath('unmasked.sqlite');
  await download.saveAs(sqlitePath);
  const dumped = execFileSync(
    'python3',
    [
      '-c',
      'import json, sqlite3, sys; c=sqlite3.connect(sys.argv[1]); print(json.dumps(c.execute("SELECT customer_name FROM customers ORDER BY customer_id").fetchall(), ensure_ascii=False))',
      sqlitePath,
    ],
    { encoding: 'utf-8' },
  );
  expect(JSON.parse(dumped)).toEqual([['김민수'], ['이서연']]);
});

test('shows reject_all failure warnings and recovers expired sessions transparently on save', async ({
  page,
}) => {
  const panel = await openDatabaseTab(page);
  // Duplicate order_id in customers prevents reverse FK; 19 matching rows + 1 orphan row triggers reject_all failure.
  const customers = csvPayload(
    'customers.csv',
    'cust_no,order_id\n' +
      '1,1001\n2,1001\n3,1002\n4,1002\n5,1003\n' +
      '6,1003\n7,1004\n8,1004\n9,1005\n10,1005\n' +
      '11,1001\n12,1002\n13,1003\n14,1004\n15,1005\n' +
      '16,1001\n17,1002\n18,1003\n19,1004\n20,9999\n',
  );
  const orders = csvPayload(
    'orders.csv',
    'order_id,amount\n1001,100\n1002,200\n1003,300\n1004,400\n1005,500\n',
  );
  await pickDatabaseFiles(panel, page, [customers, orders]);
  await expect(panel.getByRole('button', { name: exportCopy.saveDb })).toBeEnabled({ timeout: 20_000 });

  // Switch orphan policy to reject_all.
  await panel.getByRole('button', { name: settingsCopy.heading }).click();
  await panel.getByLabel(settingsCopy.orphanPolicy.label).selectOption('reject_all');

  // Force the next /api/etl/load-db to return 404 expired once to verify auto-recovery.
  let intercepted = false;
  await page.route('**/api/etl/load-db', async (route) => {
    if (!intercepted) {
      intercepted = true;
      await route.fulfill({
        status: 404,
        contentType: 'application/json',
        body: JSON.stringify({ error: '분석 세션을 찾을 수 없다: expired' }),
      });
      return;
    }
    await route.continue();
  });

  await panel.getByRole('button', { name: exportCopy.saveDb }).click();
  const result = panel.getByRole('region', { name: workspaceCopy.result, exact: true });
  await expect(result.getByText(resultCopy.saved.failedTitle)).toBeVisible({ timeout: 20_000 });
  await expect(result.getByText(resultCopy.saved.warningsHeading)).toBeVisible();
  await expect(panel.locator('[aria-current="step"]')).toContainText('확인·다듬기');
});

test('archive purpose shows inline notice immediately and skips the PII confirmation dialog', async ({
  page,
}) => {
  const panel = await openDatabaseTab(page);

  await panel.getByText('원본 보관용', { exact: true }).click();
  await expect(panel.getByRole('radio', { name: /원본 보관용/ })).toBeChecked();
  await expect(panel.getByText(purposeCopy.archiveNotice)).toBeVisible();

  await pickDatabaseFiles(panel, page, [CUSTOMERS_CSV]);
  await expect(panel.getByRole('button', { name: exportCopy.saveDb })).toBeVisible({ timeout: 20_000 });
  await expect(panel.getByText(purposeCopy.archiveNotice)).toBeVisible();

  const downloadPromise = page.waitForEvent('download');
  await panel.getByRole('button', { name: exportCopy.saveDb }).click();
  await expect(page.getByRole('alertdialog')).toHaveCount(0);
  const download = await downloadPromise;
  expect(download.suggestedFilename()).toBe('autoetl_data_unmasked.sqlite');
});

test('rejects legacy .xls locally with actionable guidance and keeps axe clean on error', async ({
  page,
  pageLog,
}) => {
  const panel = await openDatabaseTab(page);
  const beforeRequests = pageLog.requests.length;

  await pickDatabaseFiles(panel, page, [
    { name: 'legacy_data.xls', mimeType: 'application/vnd.ms-excel', buffer: Buffer.from('xls') },
  ]);

  const alert = panel.getByRole('region', { name: workspaceCopy.result, exact: true }).getByRole('alert');
  await expect(alert).toContainText(errorCopy.unsupportedFile.what);
  await expect(alert).toContainText(errorCopy.unsupportedFile.xlsWhy);
  // The title is about the format: the tab never looked at a table here.
  const result = panel.getByRole('region', { name: workspaceCopy.result, exact: true });
  await expect(result.getByText(resultCopy.unsupportedTitle)).toBeVisible();
  await expect(result.getByText(resultCopy.errorTitle)).toHaveCount(0);
  expect(
    pageLog.requests.slice(beforeRequests).filter((u) => u.includes('/api/analyze-tables')),
  ).toEqual([]);
  await expectNoAxeViolations(page);
});

const VISIT_ROWS = Array.from({ length: 24 }, (_, index) => `V${100 + index},홍길동,010-0000-${1000 + index}`);

const STOPPED_CSVS = [
  {
    title: 'a quote that is never closed',
    // The quote opens on line 4 and swallows every line after it.
    file: csvPayload(
      '방문 (1). 최종.csv',
      ['번호,이름,전화', ...VISIT_ROWS.slice(0, 2), 'V900,"홍길동,010-0000-2000', ...VISIT_ROWS.slice(2)].join('\n'),
    ),
    copy: databaseErrorCopy.csvQuoteOpen('방문 (1). 최종.csv', '4'),
  },
  {
    title: 'rows with more cells than the header row',
    file: csvPayload('방문.csv', ['번호,이름', ...VISIT_ROWS].join('\n')),
    copy: databaseErrorCopy.csvCellsDiffer(
      '방문.csv',
      '제목 줄은 2칸인데 자료는 대부분 3칸이라',
      '제목 줄에 빠진 이름이 없는지, 제목 줄 위에 다른 글이 없는지, 쉼표나 줄바꿈이 든 칸을 큰따옴표로 묶었는지, ' +
        '줄 끝에 쉼표가 하나씩 더 있지 않은지',
    ),
  },
];

for (const { title, file, copy } of STOPPED_CSVS) {
  test(`says what to fix in a CSV with ${title}, not to save it again`, async ({ page }) => {
    const panel = await openDatabaseTab(page);
    await pickDatabaseFiles(panel, page, [file]);

    const alert = panel.getByRole('region', { name: workspaceCopy.result, exact: true }).getByRole('alert');
    await expect(alert).toContainText(copy.what, { timeout: 20_000 });
    await expect(alert).toContainText(copy.why);
    await expect(alert).toContainText(copy.how);
    await expect(alert).not.toContainText(errorCopy.unreadable.how);
    await expectNoAxeViolations(page);
  });
}

test.describe('database tab at 320px wide', () => {
  test.use({ viewport: { width: 320, height: 640 } });

  test('has no sideways scroll or axe violations on start and result screens', async ({ page }) => {
    const panel = await openDatabaseTab(page);
    await expectNoSidewaysScroll(page);
    await expectNoAxeViolations(page);

    await pickDatabaseFiles(panel, page, [CUSTOMERS_CSV]);
    await expect(panel.getByRole('button', { name: exportCopy.saveDb })).toBeVisible({ timeout: 20_000 });
    await expectNoSidewaysScroll(page);
    await expectNoAxeViolations(page);
  });
});

test('keeps valid files in mixed/header-only upload, jumps to invalid column, warns on unmasked save, uses display names, and supports masking key backup', async ({
  page,
}, testInfo) => {
  await page.route('**/api/etl/masking-key/status', (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ exists: false }),
    }),
  );

  const panel = await openDatabaseTab(page);
  const koreanCsv = csvPayload(
    '고객.csv',
    '고객번호,고객명,전화번호,지점코드\nC01,김민수,010-1234-5678,B01\nC02,이서연,010-9876-5432,B02\n',
  );
  const headerOnlyCsv = csvPayload('report (1). 헤더.csv', 'col_a,col_b\n');
  const legacyXls = {
    name: '예전목록.xls',
    mimeType: 'application/vnd.ms-excel',
    buffer: Buffer.from('xls'),
  };

  // Mixed upload: valid CSV + header-only CSV + .xls -> valid CSV loads, rejected files named in notice.
  await pickDatabaseFiles(panel, page, [koreanCsv, BRANCHES_CSV, headerOnlyCsv, legacyXls]);

  const result = panel.getByRole('region', { name: workspaceCopy.result, exact: true });
  await expect(panel.getByRole('button', { name: exportCopy.saveDb })).toBeVisible({ timeout: 20_000 });
  await expect(result).toContainText('예전목록.xls');
  await expect(result).toContainText('report (1). 헤더.csv');
  await expect(panel.getByRole('region', { name: workspaceCopy.list, exact: true })).toContainText('고객.csv');

  // Display name (고객.csv, branches.csv) appears instead of internal table_1 in relations & plan.
  await result.getByRole('tab', { name: /표 연결/ }).click();
  await expect(result).toContainText('고객.csv');
  await expect(result).not.toContainText(/\btable_1\b/);
  await result.getByRole('tab', { name: resultCopy.tabs.schema }).click();

  // Select 고객.csv and choose hash masking -> secret key notice appears.
  const listRegion = panel.getByRole('region', { name: workspaceCopy.list, exact: true });
  await listRegion.getByRole('option', { name: /고객\.csv/i }).click();
  const phoneMaskSelect = result.getByRole('combobox', { name: '전화번호 열 저장할 때 가리기 방식' });
  await phoneMaskSelect.selectOption('hash');
  await expect(result.getByText(maskingKeyCopy.hashSelectedTitle)).toBeVisible({ timeout: 20_000 });

  // Korean identifiers are valid; a digit-leading name remains invalid. Switching to branches.csv
  // makes ExportBar explain the reason, and [그 열로 가기] focuses the invalid input.
  const nameColInput = result.getByRole('textbox', { name: '고객명의 DB 열 이름' });
  await nameColInput.fill('이름');
  await expect(nameColInput).not.toHaveAttribute('aria-invalid', 'true');
  await nameColInput.fill('1이름');
  await expect(nameColInput).toHaveAttribute('aria-invalid', 'true');
  await listRegion.getByRole('option', { name: /branches\.csv/i }).click();
  await expect(panel.getByText(/고객\.csv의 DB 열 이름 1곳을 고쳐 주세요/).first()).toBeVisible();
  const jumpBtn = panel.getByRole('button', { name: exportCopy.jumpToInvalidColumn });
  await jumpBtn.click();
  await expect(nameColInput).toBeFocused();

  // Fix column name -> typing/revalidation in another column must NOT jump focus back to 고객명.
  await nameColInput.fill('customer_name');
  await nameColInput.press('Enter');
  const phoneColInput = result.getByRole('textbox', { name: '전화번호의 DB 열 이름' });
  const phoneRevalRes = page.waitForResponse(
    (res) =>
      res.url().endsWith('/api/analyze-tables') &&
      res.request().method() === 'POST' &&
      (res.request().postData() ?? '').includes('"target_column":"phone_num"'),
  );
  await phoneColInput.click();
  await phoneColInput.fill('phone_num');
  expect((await phoneRevalRes).status()).toBe(200);
  await expect(phoneColInput).toBeFocused();
  await expect(nameColInput).not.toBeFocused();
  await expect(panel.getByRole('button', { name: exportCopy.saveDb })).toBeEnabled({ timeout: 20_000 });

  await page.route('**/api/etl/load-db', (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        download_token: 'tok-e2e-stub',
        download_filename: 'autoetl_data.sqlite',
        masking_key_created: true,
        masking_key_available: true,
        load_result: {
          batch_id: 'b-stub',
          loaded_at: '2026-11-29T00:00:00Z',
          db_engine: 'sqlite',
          status: 'succeeded',
          tables: [
            {
              target_table: 'table_1',
              dataset_kind: 'entity',
              source_name: '고객.csv',
              rows_read: 2,
              rows_loaded: 2,
              rows_quarantined: 0,
              masked_columns: ['전화번호'],
              skipped_duplicate_file: false,
            },
          ],
          total_rows_read: 2,
          total_rows_loaded: 2,
          total_rows_quarantined: 0,
          warnings: ['새 가리기 비밀 키를 만들었습니다 (/tmp/stub.json). `autoetl key export <파일>`로 백업해 두세요.'],
        },
        catalog: { quarantine: [] },
        management_ddl_sql: '',
      }),
    }),
  );
  await page.route('**/api/download/tok-e2e-stub', (route) =>
    route.fulfill({
      status: 200,
      headers: {
        'Content-Type': 'application/vnd.sqlite3',
        'Content-Disposition': 'attachment; filename="autoetl_data.sqlite"',
      },
      body: Buffer.from('SQLite format 3\0stub', 'utf-8'),
    }),
  );
  await page.route('**/api/etl/masking-key/export', (route) =>
    route.fulfill({
      status: 200,
      headers: {
        'Content-Type': 'application/json',
        'Content-Disposition': 'attachment; filename="autoetl_masking_key_k_stub1234.json"',
      },
      body: JSON.stringify({ version: 1, key_id: 'k_stub1234', key: '0'.repeat(64), created_at: '2026-11-29T00:00:00Z' }),
    }),
  );

  await panel.getByRole('button', { name: exportCopy.saveDb }).click();
  const dialog = page.getByRole('alertdialog');
  await expect(dialog).toContainText('고객.csv');
  await expect(dialog).not.toContainText(/\btable_1\b/);
  const dbDlPromise = page.waitForEvent('download');
  await dialog.getByRole('button', { name: piiDialogCopy.secondaryAction }).click();
  await dbDlPromise;

  await expect(result.getByText(resultCopy.saved.unmaskedHeading(1))).toBeVisible({ timeout: 10_000 });
  await expect(result.getByRole('button', { name: resultCopy.saved.maskAndResave })).toBeVisible();
  await expect(result.getByText(maskingKeyCopy.newKeyCreatedTitle)).toBeVisible();

  const keyDlPromise = page.waitForEvent('download');
  await result.getByRole('button', { name: maskingKeyCopy.backupButton }).click();
  const keyDl = await keyDlPromise;
  expect(keyDl.suggestedFilename()).toBe('autoetl_masking_key_k_stub1234.json');
  const exportedKeyText = await readFile((await keyDl.path()) ?? testInfo.outputPath('missing'), 'utf-8');
  expect(exportedKeyText).toContain('k_stub1234');
  await expectNoAxeViolations(page);
});

test('mask-and-save completes revalidation when notes change during DB download', async ({ page }) => {
  const panel = await openDatabaseTab(page);
  await pickDatabaseFiles(panel, page, [CUSTOMERS_CSV]);
  const saveDbButton = panel.getByRole('button', { name: exportCopy.saveDb });
  const saveZipButton = panel.getByRole('button', { name: exportCopy.saveZip });
  await expect(saveDbButton).toBeEnabled({ timeout: 20_000 });

  await panel.getByRole('button', { name: settingsCopy.heading }).click();
  const gate: { release: (() => void) | null; started: (() => void) | null } = {
    release: null,
    started: null,
  };
  const downloadStarted = new Promise<void>((resolve) => {
    gate.started = resolve;
  });
  let interceptNextDownload = true;

  await page.route('**/api/download/*', async (route) => {
    if (!interceptNextDownload) {
      await route.continue();
      return;
    }
    interceptNextDownload = false;
    gate.started?.();
    await new Promise<void>((resolve) => {
      gate.release = resolve;
    });
    await route.continue();
  });

  await saveDbButton.click();
  const dialog = page.getByRole('alertdialog');
  await dialog.getByRole('button', { name: piiDialogCopy.primaryAction }).click();

  await downloadStarted;
  await panel.getByLabel(settingsCopy.notes.label).fill('다운로드 중 메모 변경');
  gate.release?.();

  await expect(saveDbButton).toBeEnabled({ timeout: 10_000 });
  await expect(saveZipButton).toBeEnabled({ timeout: 10_000 });
});

test('mask-and-save failure followed by expired-session reupload keeps save failure notice', async ({
  page,
}) => {
  const panel = await openDatabaseTab(page);
  await pickDatabaseFiles(panel, page, [CUSTOMERS_CSV]);
  const saveDbButton = panel.getByRole('button', { name: exportCopy.saveDb });
  await expect(saveDbButton).toBeEnabled({ timeout: 20_000 });

  let failLoadOnce = true;
  await page.route('**/api/etl/load-db', async (route) => {
    if (failLoadOnce) {
      failLoadOnce = false;
      await route.fulfill({
        status: 500,
        contentType: 'application/json',
        body: JSON.stringify({ error: '일시적 DB 저장 실패' }),
      });
      return;
    }
    await route.continue();
  });

  let expireRevalidateOnce = true;
  let uploadAnalyzeCount = 0;
  await page.route('**/api/analyze-tables', async (route) => {
    const raw = route.request().postData() ?? '';
    const parsed = raw ? (JSON.parse(raw) as { session_id?: unknown; files?: unknown }) : {};
    if (expireRevalidateOnce && typeof parsed.session_id === 'string') {
      expireRevalidateOnce = false;
      await route.fulfill({
        status: 404,
        contentType: 'application/json',
        body: JSON.stringify({ error: '분석 세션을 찾을 수 없다.' }),
      });
      return;
    }
    if (Array.isArray(parsed.files)) {
      uploadAnalyzeCount += 1;
    }
    await route.continue();
  });

  await saveDbButton.click();
  const dialog = page.getByRole('alertdialog');
  await dialog.getByRole('button', { name: piiDialogCopy.primaryAction }).click();

  await expect.poll(() => uploadAnalyzeCount, { timeout: 10_000 }).toBeGreaterThanOrEqual(1);
  await expect(saveDbButton).toBeEnabled({ timeout: 10_000 });
  const result = panel.getByRole('region', { name: workspaceCopy.result, exact: true });
  await expect(result).toContainText(errorCopy.server.what);
});

test('scopes reset button per table, lists ZIP contents, and uses plain Korean notes', async ({
  page,
}) => {
  const panel = await openDatabaseTab(page);
  await pickDatabaseFiles(panel, page, [CUSTOMERS_CSV, ORDERS_CSV]);
  await expect(panel.getByRole('button', { name: exportCopy.saveDb })).toBeEnabled({ timeout: 20_000 });

  // ZIP contents disclosure expands cleanly and lists expected filenames.
  await panel.getByRole('button', { name: exportCopy.zipContentsSummary }).click();
  await expect(panel.getByText(/analysis_report\.md/)).toBeVisible();
  await expect(panel.getByText(/ddl\.sql/)).toBeVisible();

  const listRegion = panel.getByRole('region', { name: workspaceCopy.list, exact: true });
  const result = panel.getByRole('region', { name: workspaceCopy.result, exact: true });

  // Edit customers.csv -> [원래대로 되돌리기] appears on customers only, not on orders.
  await listRegion.getByRole('option', { name: /customers/i }).click();
  const gradeInput = result.getByRole('textbox', { name: 'grade의 DB 열 이름' });
  await gradeInput.fill('vip_grade');
  await expect(result.getByRole('button', { name: resultCopy.resetOverrides })).toBeVisible();

  await listRegion.getByRole('option', { name: /orders/i }).click();
  await expect(result.getByRole('button', { name: resultCopy.resetOverrides })).toHaveCount(0);
  await expect(result.getByRole('button', { name: resultCopy.resetOverridesSingle })).toHaveCount(0);

  // Edit orders.csv -> [이 표 설정 되돌리기] resets only orders while preserving customers edit.
  const orderColInput = result.getByRole('textbox', { name: 'amount의 DB 열 이름' });
  await orderColInput.fill('order_amount_custom');
  await expect(result.getByRole('button', { name: resultCopy.resetOverridesSingle })).toBeVisible();
  await result.getByRole('button', { name: resultCopy.resetOverridesSingle }).click();

  await expect(result.getByRole('button', { name: resultCopy.resetOverridesSingle })).toHaveCount(0);
  await expect(orderColInput).not.toHaveValue('order_amount_custom');
  await listRegion.getByRole('option', { name: /customers/i }).click();
  await expect(result.getByRole('textbox', { name: 'grade의 DB 열 이름' })).toHaveValue('vip_grade');

  // Evidence panel omits internal pattern mask jargon on main surface.
  const evidence = panel.getByRole('region', { name: workspaceCopy.evidence, exact: true });
  await expect(evidence).not.toContainText('값 모양:');
});
