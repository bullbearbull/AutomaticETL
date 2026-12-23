import type { Locator, Page } from '@playwright/test';
import { appCopy, buttonCopy, errorCopy, tabLabels, workspaceCopy } from '../src/copy/common.ts';
import {
  evidenceCopy,
  listCopy,
  provisionCopy,
  resultCopy,
  searchErrorCopy,
  settingsCopy,
  startCopy,
} from '../src/features/search/copy.ts';
import { openApp } from './support/app.ts';
import { expectNoAxeViolations } from './support/axe.ts';
import { expect, test } from './support/fixtures.ts';
import { ORIGIN } from './support/server.ts';
import { storeZip } from './support/zip.ts';

function escapeXml(text: string): string {
  return text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

function paragraph(text: string, heading = false): string {
  const props = heading ? '<w:pPr><w:pStyle w:val="Heading1"/><w:outlineLvl w:val="0"/></w:pPr>' : '';
  return `<w:p>${props}<w:r><w:t>${escapeXml(text)}</w:t></w:r></w:p>`;
}

function docxTable(rows: readonly (readonly string[])[]): string {
  const width = rows[0]?.length ?? 0;
  const grid = `<w:tblGrid>${'<w:gridCol w:w="2400"/>'.repeat(width)}</w:tblGrid>`;
  const body = rows
    .map((row) => `<w:tr>${row.map((cell) => `<w:tc>${paragraph(cell)}</w:tc>`).join('')}</w:tr>`)
    .join('');
  return `<w:tbl><w:tblPr><w:tblW w:w="0" w:type="auto"/></w:tblPr>${grid}${body}</w:tbl>`;
}

function buildDocxPayload(
  name: string,
  sections: ReadonlyArray<{ heading: string; body: string; table?: readonly (readonly string[])[] }>,
) {
  const xmlParts = sections
    .map((sec) => paragraph(sec.heading, true) + paragraph(sec.body) + (sec.table ? docxTable(sec.table) : ''))
    .join('');
  return packDocxXml(name, xmlParts);
}

function packDocxXml(name: string, xmlParts: string) {
  const xml =
    '<?xml version="1.0" encoding="UTF-8"?>' +
    `<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>${xmlParts}</w:body></w:document>`;
  return {
    name,
    mimeType: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    buffer: storeZip([{ name: 'word/document.xml', data: xml }]),
  };
}

function buildLinesDocxPayload(name: string, lines: readonly string[]) {
  return packDocxXml(name, lines.map((line) => paragraph(line)).join(''));
}

const EDUCATION_DOC = buildDocxPayload('인사_및_교육규정.docx', [
  {
    heading: '제1장 총칙',
    body: '이 규정은 사내 직무 교육과 수료 기준에 관한 일반 원칙을 정한다.',
  },
  {
    heading: '제4조 교육 이수 기록의 보관 기간',
    body: '직원 교육 이수 기록과 수료증 사본의 보관 기간은 작성일로부터 5년으로 정한다. 보관 기간 동안 인사팀이 원본을 안전하게 관리한다.',
  },
]);

const SECURITY_DOC = buildDocxPayload('보안_및_자료관리규정.docx', [
  {
    heading: '제9조 접속 기록의 보관 기간',
    body: '시스템 접속 기록과 접근 이력의 보관 기간은 최소 3년으로 정한다. 보관 기간이 지난 로그는 분기마다 점검해 안전하게 파기한다.',
    table: [
      ['항목', '보유 연한', '책임 부서'],
      ['접속 기록', '3년', '정보보호팀'],
      ['승인 이력', '5년', '감사팀'],
    ],
  },
]);

const CLUB_DOC = buildDocxPayload('복리후생_및_동호회안내.docx', [
  {
    heading: '제5조 사내 동호회 활동비 지원',
    body: '사내 동호회 운영비와 영수증 증빙은 참고용으로 잠깐 보관한다. 연간 예산 신청서와 활동 결과표는 매년 12월에 제출한다.',
  },
]);

async function openSearchTab(page: Page): Promise<Locator> {
  await openApp(page);
  const tabList = page.getByRole('tablist', { name: appCopy.tabListLabel });
  await tabList.getByRole('tab', { name: tabLabels.search }).click();
  const panel = page.getByRole('tabpanel', { name: tabLabels.search, exact: true });
  await expect(panel.getByRole('heading', { level: 2, name: startCopy.title })).toBeVisible();
  return panel;
}

async function pickSearchFiles(
  panel: Locator,
  page: Page,
  files: ReturnType<typeof buildDocxPayload>[],
) {
  const chooser = page.waitForEvent('filechooser');
  await panel.getByRole('button', { name: buttonCopy.pickFiles }).click();
  await (await chooser).setFiles(files);
}

async function addMoreSearchFiles(
  panel: Locator,
  page: Page,
  files: ReturnType<typeof buildDocxPayload>[],
) {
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

test('auto-prepares multiple docs, highlights matches cleanly, folds low relevance, and copies citation to Step 3', async ({
  page,
  context,
}) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write'], { origin: ORIGIN });
  const panel = await openSearchTab(page);
  await expectNoAxeViolations(page);

  await pickSearchFiles(panel, page, [EDUCATION_DOC, SECURITY_DOC, CLUB_DOC]);

  const searchInput = panel.getByRole('searchbox', { name: resultCopy.searchForm.label });
  await expect(searchInput).toBeVisible({ timeout: 20_000 });
  await expect(panel.getByRole('button', { name: /검색 준비하기/ })).toHaveCount(0);
  // The documents are ready to search, so putting them in is over.
  await expect(panel.locator('[aria-current="step"]')).toContainText('확인·다듬기');

  // Search "보관 기간": exact regulation hits are primary, weak "보관" hit is folded.
  await searchInput.fill('보관 기간');
  await panel.getByRole('button', { name: resultCopy.searchForm.submitButton }).click();

  const result = panel.getByRole('region', { name: workspaceCopy.result, exact: true });
  await expect(panel.locator('[aria-current="step"]')).toContainText('확인·다듬기');
  await expect(result.getByText('제4조 교육 이수 기록의 보관 기간').first()).toBeVisible({ timeout: 20_000 });
  await expect(result.getByText('제9조 접속 기록의 보관 기간').first()).toBeVisible();
  await expect(result.getByRole('button', { name: /관련도가 낮은 결과 1개 더 보기/ })).toBeVisible();
  await expect(result.getByText('제5조 사내 동호회 활동비 지원')).toBeHidden();
  await expect(result).not.toContainText(/관련도\s+\d+%/);

  // <mark> uses bold + underline without background color fill.
  const firstMark = result.locator('mark').first();
  await expect(firstMark).toBeVisible();
  const markStyles = await firstMark.evaluate((el) => {
    const cs = getComputedStyle(el);
    return { bg: cs.backgroundColor, decoration: cs.textDecorationLine };
  });
  expect(markStyles.bg).toBe('rgba(0, 0, 0, 0)');
  expect(markStyles.decoration).toContain('underline');

  // Evidence panel shows source file, estimated page, surrounding passage, and [찾은 부분 복사하기] advances Step 3.
  const evidence = panel.getByRole('region', { name: workspaceCopy.evidence, exact: true });
  await expect(evidence).toContainText('인사_및_교육규정.docx');
  await expect(evidence).toContainText('약 1쪽');
  await page.evaluate(() => navigator.clipboard.writeText('-'));
  await evidence.getByRole('button', { name: evidenceCopy.copyPassage }).click();

  const copied = await page.evaluate(() => navigator.clipboard.readText());
  expect(copied).toContain('인사_및_교육규정.docx');
  expect(copied).toContain('약 1쪽');
  expect(copied).toContain('보관 기간');
  await expect(panel.locator('[aria-current="step"]')).toContainText('내보내기');
  await expectNoAxeViolations(page);

  // Switch to outline tab -> inspect sections via /api/docindex/section (OS directory order independent).
  await result.getByRole('tab', { name: /목차/ }).click();
  await result.getByRole('button', { name: /제9조 접속 기록의 보관 기간/ }).click();
  await expect(result.getByText('접속 기록과 접근 이력의 보관 기간은 최소 3년')).toBeVisible({ timeout: 10_000 });
  await result.getByRole('button', { name: /제1장 총칙/ }).click();
  await expect(result.getByText('이 규정은 사내 직무 교육과 수료 기준에 관한 일반 원칙을 정한다.')).toBeVisible({ timeout: 10_000 });

  // Switch to tables tab -> run custom SQL via /api/docindex/table-sql.
  await result.getByRole('tab', { name: /문서 속 표/ }).click();
  await expect(result.getByRole('cell', { name: '정보보호팀' })).toBeVisible({ timeout: 10_000 });
  await result.getByRole('button', { name: resultCopy.tables.sqlSummary }).click();
  const condition = result.getByRole('textbox', { name: resultCopy.tables.sqlLabel });
  await expect(condition).toHaveValue('');
  await condition.fill('SELECT 항목, "책임 부서" FROM tbl WHERE 항목 = \'승인 이력\'');
  await result.getByRole('button', { name: resultCopy.tables.runSql }).click();
  await expect(result.getByRole('cell', { name: '감사팀' })).toBeVisible({ timeout: 10_000 });
  await expect(result.getByRole('cell', { name: '정보보호팀' })).toHaveCount(0);

  // An empty condition shows the whole table again.
  await condition.fill('');
  await result.getByRole('button', { name: resultCopy.tables.runSql }).click();
  await expect(result.getByRole('cell', { name: '정보보호팀' })).toBeVisible({ timeout: 10_000 });
});

test('supports synonyms and document filter, blocks stale search on failed rebuild, and recovers expired index', async ({
  page,
}) => {
  const panel = await openSearchTab(page);
  await pickSearchFiles(panel, page, [EDUCATION_DOC]);

  const searchInput = panel.getByRole('searchbox', { name: resultCopy.searchForm.label });
  await expect(searchInput).toBeEnabled({ timeout: 20_000 });

  // Add second document with a synonym phrase ("보유 연한" via synonym "보유=보관") while build fails first.
  await page.route('**/api/docindex/build', (route) => route.abort('failed'));
  await addMoreSearchFiles(panel, page, [SECURITY_DOC]);

  const result = panel.getByRole('region', { name: workspaceCopy.result, exact: true });
  await expect(result.getByRole('alert')).toBeVisible({ timeout: 20_000 });
  await expect(result.getByText(resultCopy.staleNotice)).toBeVisible();
  await expect(searchInput).toBeDisabled();

  // Unroute and recover via [다시 준비하기].
  await page.unroute('**/api/docindex/build');
  await result.getByRole('button', { name: resultCopy.retryPrepare }).click();
  await expect(searchInput).toBeEnabled({ timeout: 20_000 });

  // Configure synonym and filter to SECURITY_DOC via ListBox, then recover transparently from a 404 expired query.
  await panel.getByRole('button', { name: settingsCopy.heading }).click();
  await panel.getByRole('textbox', { name: settingsCopy.synonyms.label }).fill('보존=보관');

  const listRegion = panel.getByRole('region', { name: workspaceCopy.list, exact: true });
  await listRegion.getByRole('option', { name: /보안_및_자료관리규정\.docx/ }).click();

  let expiredOnce = false;
  await page.route('**/api/docindex/query', async (route) => {
    if (!expiredOnce) {
      expiredOnce = true;
      await route.fulfill({
        status: 404,
        contentType: 'application/json',
        body: JSON.stringify({ error: '문서 인덱스를 찾을 수 없다(만료되었거나 잘못된 index_id).' }),
      });
      return;
    }
    await route.continue();
  });

  await searchInput.fill('보존');
  await result.getByRole('button', { name: resultCopy.searchForm.submitButton }).click();
  await expect(result.getByText('제9조 접속 기록의 보관 기간').first()).toBeVisible({ timeout: 20_000 });
  await expect(result.getByText('제4조 교육 이수 기록의 보관 기간')).toHaveCount(0);

  // Switching scope to EDUCATION_DOC while viewing outline refreshes the outline body instead of leaking SECURITY_DOC.
  await result.getByRole('tab', { name: /목차/ }).click();
  await expect(result.getByText('접속 기록과 접근 이력의 보관 기간은 최소 3년')).toBeVisible({ timeout: 10_000 });
  await listRegion.getByRole('option', { name: /인사_및_교육규정\.docx/ }).click();
  await expect(result.getByText('이 규정은 사내 직무 교육과 수료 기준에 관한 일반 원칙을 정한다.')).toBeVisible({ timeout: 10_000 });
  await expect(result.getByText('접속 기록과 접근 이력의 보관 기간은 최소 3년')).toHaveCount(0);
});

test('rejects legacy .xls locally with actionable guidance and keeps axe clean on error', async ({
  page,
  pageLog,
}) => {
  const panel = await openSearchTab(page);
  const beforeRequests = pageLog.requests.length;

  const chooser = page.waitForEvent('filechooser');
  await panel.getByRole('button', { name: buttonCopy.pickFiles }).click();
  await (await chooser).setFiles([
    { name: '예전규정.xls', mimeType: 'application/vnd.ms-excel', buffer: Buffer.from('xls') },
  ]);

  const alert = panel.getByRole('region', { name: workspaceCopy.result, exact: true }).getByRole('alert');
  await expect(alert).toContainText(errorCopy.unsupportedFile.what);
  await expect(alert).toContainText(errorCopy.unsupportedFile.xlsWhy);
  expect(
    pageLog.requests.slice(beforeRequests).filter((u) => u.includes('/api/docindex/build')),
  ).toEqual([]);
  await expectNoAxeViolations(page);
});

test('an .xls added to a list with documents offers another file right there', async ({ page }) => {
  const panel = await openSearchTab(page);
  await pickSearchFiles(panel, page, [EDUCATION_DOC]);
  const result = panel.getByRole('region', { name: workspaceCopy.result, exact: true });
  await expect(result.getByRole('searchbox', { name: resultCopy.searchForm.label })).toBeEnabled({ timeout: 20_000 });

  await addMoreSearchFiles(panel, page, [
    { name: '예전규정.xls', mimeType: 'application/vnd.ms-excel', buffer: Buffer.from('xls') },
  ]);
  const alert = result.getByRole('alert');
  await expect(alert).toContainText(errorCopy.unsupportedFile.what);

  const chooser = page.waitForEvent('filechooser');
  await alert.getByRole('button', { name: resultCopy.pickOtherFiles }).click();
  await (await chooser).setFiles([SECURITY_DOC]);
  await expect(alert).toHaveCount(0);
  const list = panel.getByRole('region', { name: workspaceCopy.list, exact: true });
  await expect(list.locator('[data-file-history-row]')).toHaveCount(2);
});

test.describe('search tab at 320px wide', () => {
  test.use({ viewport: { width: 320, height: 640 } });

  test('has no sideways scroll or axe violations on start and result screens', async ({ page }) => {
    const panel = await openSearchTab(page);
    await expectNoSidewaysScroll(page);
    await expectNoAxeViolations(page);

    await pickSearchFiles(panel, page, [EDUCATION_DOC]);
    const searchInput = panel.getByRole('searchbox', { name: resultCopy.searchForm.label });
    await expect(searchInput).toBeEnabled({ timeout: 20_000 });
    await expectNoSidewaysScroll(page);
    await expectNoAxeViolations(page);
  });
});

test('real-engine scoring keeps full matches primary, hides 2-gram fragments, shows full table truncation, and clears stale table on SQL error', async ({
  page,
}) => {
  const securityWithPw = buildDocxPayload('보안_및_비밀번호규정.docx', [
    {
      heading: '제9조 접속 기록의 보관 기간',
      body: '시스템 접속 기록과 접근 이력의 보관 기간은 최소 3년으로 정한다.',
      table: [
        ['항목', '보유 연한', '책임 부서'],
        ['접속 기록', '3년', '정보보호팀'],
      ],
    },
    {
      heading: '제12조 비밀번호 관리',
      body: '사용자 비밀번호는 90일마다 변경해야 하며 타인과 공유할 수 없다.',
    },
  ]);
  const receiptDoc = buildDocxPayload('지출_증빙규정.docx', [
    {
      heading: '제3조 지출 증빙 관리',
      body: '부서 운영비 지출 내역은 매월 정산하며 영수증 보관 기간은 3년으로 정한다. 마감 후 회계팀에 제출한다.',
    },
  ]);
  const telDoc = buildDocxPayload('내선_연락안내.docx', [
    {
      heading: '제2조 내선 번호 안내',
      body: '부서별 대표 내선 번호는 사내 포털에서 확인한다. 비상 연락 번호 변경 시 총무팀에 통보한다.',
    },
  ]);
  const largeRows: [string, string][] = [
    ['순번', '구분'],
    ...Array.from({ length: 210 }, (_, idx): [string, string] => [
      String(idx + 1),
      idx % 2 === 0 ? '정규' : '수시',
    ]),
  ];
  const approvalDoc = buildDocxPayload('결재_승인절차.docx', [
    {
      heading: '제6조 결재 승인 절차',
      body: '예산 집행 전 팀장 승인을 받아야 한다. 긴급 건은 사후 승인을 신청할 수 있다.',
      table: largeRows,
    },
  ]);

  const panel = await openSearchTab(page);
  await pickSearchFiles(panel, page, [
    EDUCATION_DOC,
    securityWithPw,
    CLUB_DOC,
    receiptDoc,
    telDoc,
    approvalDoc,
  ]);

  const searchInput = panel.getByRole('searchbox', { name: resultCopy.searchForm.label });
  await expect(searchInput).toBeEnabled({ timeout: 20_000 });

  // SettingsPanel topK input lets user clear and type "8" without snapping to "18".
  await panel.getByRole('button', { name: settingsCopy.heading }).click();
  const topKInput = panel.getByRole('spinbutton', { name: settingsCopy.topK.label });
  await topKInput.fill('');
  await topKInput.type('8');
  await expect(topKInput).toHaveValue('8');
  await topKInput.blur();
  await expect(topKInput).toHaveValue('8');

  const result = panel.getByRole('region', { name: workspaceCopy.result, exact: true });
  const evidence = panel.getByRole('region', { name: workspaceCopy.evidence, exact: true });

  // Query 1: exact body match "영수증 보관 기간은 3년" stays primary even with low raw BM25, partial "보관" folds.
  await searchInput.fill('보관 기간');
  await result.getByRole('button', { name: resultCopy.searchForm.submitButton }).click();
  await expect(result.getByText('제4조 교육 이수 기록의 보관 기간').first()).toBeVisible({ timeout: 20_000 });
  await expect(result.getByText('제3조 지출 증빙 관리').first()).toBeVisible();
  await expect(result.getByText('제5조 사내 동호회 활동비 지원')).toBeHidden();

  // Query 1b (N1): compound query without spaces ("보관기간") still keeps spaced matches primary.
  await searchInput.fill('보관기간');
  await result.getByRole('button', { name: resultCopy.searchForm.submitButton }).click();
  await expect(panel.getByText('"보관기간" 검색을 마쳤어요')).toBeVisible({ timeout: 20_000 });
  await expect(result.getByText('제4조 교육 이수 기록의 보관 기간').first()).toBeVisible();
  await expect(result.getByText('제9조 접속 기록의 보관 기간').first()).toBeVisible();
  await expect(result.getByText('제3조 지출 증빙 관리').first()).toBeVisible();
  await expect(result.getByText('제5조 사내 동호회 활동비 지원')).toBeHidden();

  // Query 2: "비밀번호 승인" keeps full-word hits primary, folds 2-gram-only "번호", and cleans displayed terms.
  await searchInput.fill('비밀번호 승인');
  await result.getByRole('button', { name: resultCopy.searchForm.submitButton }).click();
  await expect(result.getByText('제12조 비밀번호 관리').first()).toBeVisible({ timeout: 20_000 });
  await expect(result.getByText('제6조 결재 승인 절차').first()).toBeVisible();
  await expect(result.getByText('제2조 내선 번호 안내')).toBeHidden();
  await expect(evidence).toContainText('일치한 단어: 비밀번호 ·');
  await expect(evidence).not.toContainText('비밀번호, 비밀');

  // Switch to tables tab: default SQL omits LIMIT 50, shows 200/210 truncation, and SQL 400 error clears old table rows.
  const capturedSqls: string[] = [];
  await page.route('**/api/docindex/table-sql', async (route) => {
    const body = route.request().postDataJSON() as { sql?: string };
    if (typeof body?.sql === 'string') capturedSqls.push(body.sql);
    await route.continue();
  });

  await result.getByRole('tab', { name: /문서 속 표/ }).click();
  const tableSelect = result.getByRole('combobox', { name: resultCopy.tables.selectLabel });
  await expect(tableSelect).toBeVisible({ timeout: 10_000 });

  // Open the small table first and confirm rows render.
  const secOption = await tableSelect.locator('option', { hasText: '보안_및_비밀번호규정.docx' }).getAttribute('value');
  const appOption = await tableSelect.locator('option', { hasText: '결재_승인절차.docx' }).getAttribute('value');
  expect(secOption).toBeTruthy();
  expect(appOption).toBeTruthy();

  await tableSelect.selectOption(secOption!);
  await expect(result.getByRole('cell', { name: '정보보호팀' })).toBeVisible({ timeout: 10_000 });

  // Switch to the 210-row table -> default SQL is SELECT * FROM tbl and shows 200-of-210 truncation.
  await tableSelect.selectOption(appOption!);
  await expect(result.getByText('총 210행 중 앞 200행만 보여 줘요')).toBeVisible({ timeout: 10_000 });
  expect(capturedSqls.every((sql) => sql === 'SELECT * FROM tbl')).toBe(true);
  await page.unroute('**/api/docindex/table-sql');

  // When switching back to secOption fails with 400, the previous 210-row table must not stay shown under the new header.
  await page.route('**/api/docindex/table-sql', (route) =>
    route.fulfill({
      status: 400,
      contentType: 'application/json',
      body: JSON.stringify({ error: 'SQL 구문 오류' }),
    }),
  );
  await tableSelect.selectOption(secOption!);
  const alert = result.getByRole('alert');
  await expect(alert).toContainText(searchErrorCopy.sqlFailed.what, { timeout: 10_000 });
  await expect(result.getByRole('cell', { name: '정규' })).toHaveCount(0);
  await expect(result.getByRole('button', { name: /엑셀용으로 복사하기/ })).toHaveCount(0);
  const resetTableBtn = result.getByRole('button', { name: resultCopy.tables.resetTable }).first();
  await expect(resetTableBtn).toBeVisible();
  // Switching to outline and back preserves the selected table error instead of resetting to table 1.
  await result.getByRole('tab', { name: /목차/ }).click();
  await result.getByRole('tab', { name: /문서 속 표/ }).click();
  await expect(alert).toContainText(searchErrorCopy.sqlFailed.what);
  await page.unroute('**/api/docindex/table-sql');
  await resetTableBtn.click();
  await expect(result.getByRole('cell', { name: '정보보호팀' })).toBeVisible({ timeout: 10_000 });
  await expect(tableSelect).toBeFocused();
});

test('cancels stale in-flight query on filter switch, clears old hits on failed re-search, and shares one rebuild on concurrent expiry', async ({
  page,
}) => {
  const panel = await openSearchTab(page);
  await pickSearchFiles(panel, page, [EDUCATION_DOC, SECURITY_DOC]);

  const searchInput = panel.getByRole('searchbox', { name: resultCopy.searchForm.label });
  await expect(searchInput).toBeEnabled({ timeout: 20_000 });

  const listRegion = panel.getByRole('region', { name: workspaceCopy.list, exact: true });
  const result = panel.getByRole('region', { name: workspaceCopy.result, exact: true });

  // 1. Change doc filter while initial query is in flight -> filtered result wins, all-docs hit never appears.
  let releaseFirstQuery!: () => void;
  const firstQueryGate = new Promise<void>((resolve) => {
    releaseFirstQuery = resolve;
  });
  let firstQueryHeld = false;
  await page.route('**/api/docindex/query', async (route) => {
    const body = route.request().postDataJSON() as { doc_id?: string | null };
    if (!firstQueryHeld && !body?.doc_id) {
      firstQueryHeld = true;
      await firstQueryGate;
      await route.continue().catch(() => {});
      return;
    }
    await route.continue();
  });

  await searchInput.fill('보관 기간');
  await result.getByRole('button', { name: resultCopy.searchForm.submitButton }).click();
  await expect.poll(() => firstQueryHeld).toBe(true);
  await listRegion.getByRole('option', { name: /보안_및_자료관리규정\.docx/ }).click();
  releaseFirstQuery();
  await expect(result.getByText('제9조 접속 기록의 보관 기간').first()).toBeVisible({ timeout: 10_000 });
  await expect(result.getByText('제4조 교육 이수 기록의 보관 기간')).toHaveCount(0);
  await page.unroute('**/api/docindex/query');

  // 2. If re-search fails after doc filter change, prior hits & related-table links must disappear.
  await page.route('**/api/docindex/query', (route) =>
    route.fulfill({
      status: 500,
      contentType: 'application/json',
      body: JSON.stringify({ error: '검색 서버 오류' }),
    }),
  );
  await listRegion.getByRole('option', { name: /인사_및_교육규정\.docx/ }).click();
  await expect(result.getByRole('alert')).toBeVisible({ timeout: 10_000 });
  await expect(result.getByText('제9조 접속 기록의 보관 기간')).toHaveCount(0);
  await expect(result.getByRole('button', { name: resultCopy.results.openTable })).toHaveCount(0);
  await page.unroute('**/api/docindex/query');

  // 3. Concurrent expiry while switching filter on outline tab with prior search results -> single rebuild recovers both.
  await searchInput.fill('보관 기간');
  await result.getByRole('button', { name: resultCopy.searchForm.submitButton }).click();
  await expect(result.getByText('제4조 교육 이수 기록의 보관 기간').first()).toBeVisible({ timeout: 10_000 });

  await result.getByRole('tab', { name: /목차/ }).click();
  await expect(result.getByText('이 규정은 사내 직무 교육과 수료 기준에 관한 일반 원칙을 정한다.')).toBeVisible({ timeout: 10_000 });

  let buildCalls = 0;
  let queryExpiredOnce = false;
  let sectionExpiredOnce = false;
  await page.route('**/api/docindex/build', async (route) => {
    buildCalls += 1;
    await route.continue();
  });
  await page.route('**/api/docindex/query', async (route) => {
    if (!queryExpiredOnce) {
      queryExpiredOnce = true;
      await route.fulfill({
        status: 404,
        contentType: 'application/json',
        body: JSON.stringify({ error: '문서 인덱스를 찾을 수 없다(만료되었거나 잘못된 index_id).' }),
      });
      return;
    }
    await route.continue();
  });
  await page.route('**/api/docindex/section', async (route) => {
    if (!sectionExpiredOnce) {
      sectionExpiredOnce = true;
      await route.fulfill({
        status: 404,
        contentType: 'application/json',
        body: JSON.stringify({ error: '문서 인덱스를 찾을 수 없다(만료되었거나 잘못된 index_id).' }),
      });
      return;
    }
    await route.continue();
  });

  await listRegion.getByRole('option', { name: /보안_및_자료관리규정\.docx/ }).click();
  await expect(result.getByText('시스템 접속 기록과 접근 이력의 보관 기간은 최소 3년')).toBeVisible({ timeout: 20_000 });
  await result.getByRole('tab', { name: /찾은 내용/ }).click();
  await expect(result.getByText('제9조 접속 기록의 보관 기간').first()).toBeVisible({ timeout: 10_000 });
  expect(buildCalls).toBe(1);
});

test('keeps valid docs in mixed upload, folds fragment-only top hits and sentence queries, and handles empty ONNX path inline', async ({
  page,
}) => {
  const telDoc = buildDocxPayload('접수_안내.docx', [
    {
      heading: '제2조 접수 번호 안내',
      body: '민원 접수 번호는 사내 포털에서 확인한다.',
    },
  ]);

  const panel = await openSearchTab(page);
  const result = panel.getByRole('region', { name: workspaceCopy.result, exact: true });
  const searchInput = panel.getByRole('searchbox', { name: resultCopy.searchForm.label });

  // Mixed batch: 2 valid docs + .xls -> valid docs prepare, .xls filename + [다른 파일 넣기] shown.
  const chooser = page.waitForEvent('filechooser');
  await panel.getByRole('button', { name: buttonCopy.pickFiles }).click();
  await (await chooser).setFiles([
    EDUCATION_DOC,
    telDoc,
    { name: 'old_list.xls', mimeType: 'application/vnd.ms-excel', buffer: Buffer.from('xls') },
  ]);

  await expect(searchInput).toBeEnabled({ timeout: 20_000 });
  await expect(result).toContainText('old_list.xls');
  await expect(result.getByRole('button', { name: resultCopy.pickOtherFiles })).toBeVisible();

  // Fragment-only query ("주민등록번호" -> only 2-gram "번호" in "접수 번호") folds ALL hits and warns cleanly.
  await searchInput.fill('주민등록번호');
  await result.getByRole('button', { name: resultCopy.searchForm.submitButton }).click();
  await expect(result.getByText(resultCopy.results.emptyTitle)).toBeVisible({ timeout: 20_000 });
  await expect(result.getByRole('button', { name: /비슷한 글자만 겹친 곳 1개 보기/ })).toBeVisible();
  await expect(panel.getByText(/주민등록번호와 일치하는 내용을 찾지 못했어요/)).toBeVisible();

  // Sentence query with particle/question ("보관 기간은 얼마인가요") finds exact hit without numeric raw scores in details.
  await searchInput.fill('보관 기간은 얼마인가요');
  await result.getByRole('button', { name: resultCopy.searchForm.submitButton }).click();
  await expect(result.getByText('제4조 교육 이수 기록의 보관 기간').first()).toBeVisible({ timeout: 20_000 });

  // ONNX empty model path shows inline field error, clears old search hits, and recovers when switched back to fast search.
  await panel.getByRole('button', { name: settingsCopy.heading }).click();
  await panel.getByLabel(settingsCopy.reranker.label).selectOption('onnx');
  await result.getByRole('button', { name: resultCopy.searchForm.submitButton }).click();

  await expect(panel.getByText(settingsCopy.rerankerModel.missingError)).toBeVisible();
  await expect(result.getByText('제4조 교육 이수 기록의 보관 기간')).toHaveCount(0);
  await panel.getByRole('button', { name: settingsCopy.rerankerModel.switchToFast }).click();
  await result.getByRole('button', { name: resultCopy.searchForm.submitButton }).click();
  await expect(result.getByText('제4조 교육 이수 기록의 보관 기간').first()).toBeVisible({ timeout: 20_000 });
  await expectNoAxeViolations(page);
});

test('deduplicates document scope/outline labels, prompts re-search on settings change, and opens evidence on 1000px hit click', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1000, height: 720 });
  const panel = await openSearchTab(page);
  await pickSearchFiles(panel, page, [EDUCATION_DOC, SECURITY_DOC]);

  const searchInput = panel.getByRole('searchbox', { name: resultCopy.searchForm.label });
  await expect(searchInput).toBeEnabled({ timeout: 20_000 });

  // "전체 문서" option does not repeat "전체 문서 · N개".
  const listRegion = panel.getByRole('region', { name: workspaceCopy.list, exact: true });
  const allDocsOpt = listRegion.getByRole('option', { name: /전체 문서/ });
  await expect(allDocsOpt).not.toContainText('전체 문서 ·');

  // Search "보관 기간", then click a hit -> medium (1000px) 근거 보기 disclosure opens automatically.
  await searchInput.fill('보관 기간');
  await panel.getByRole('button', { name: resultCopy.searchForm.submitButton }).click();
  const result = panel.getByRole('region', { name: workspaceCopy.result, exact: true });
  await expect(result.getByText('제4조 교육 이수 기록의 보관 기간').first()).toBeVisible({ timeout: 20_000 });

  const evidenceToggle = panel.getByRole('button', { name: workspaceCopy.showEvidence });
  await expect(evidenceToggle).toHaveAttribute('aria-expanded', 'false');
  // The folded panel says that the copy button is in it.
  await expect(evidenceToggle).toHaveText(evidenceCopy.showWithCopy);
  await result.getByRole('button', { name: /제9조 접속 기록의 보관 기간/ }).click();
  await expect(evidenceToggle).toHaveAttribute('aria-expanded', 'true');
  await expect(panel.getByRole('button', { name: evidenceCopy.copyPassage })).toBeVisible();

  // Outline tab groups by document once rather than repeating the filename inside each section button.
  await result.getByRole('tab', { name: /목차/ }).click();
  await expect(result.getByRole('button', { name: /제4조 교육 이수 기록의 보관 기간/ })).not.toContainText(
    '인사_및_교육규정.docx',
  );

  // Changing topK after a search shows an inline apply-and-search action.
  await panel.getByRole('button', { name: settingsCopy.heading }).click();
  const topKInput = panel.getByRole('spinbutton', { name: settingsCopy.topK.label });
  await topKInput.fill('3');
  await expect(panel.getByText(settingsCopy.changedNotice)).toBeVisible();
  const reSearchBtn = panel.getByRole('button', { name: settingsCopy.applyAndSearch });
  await expect(reSearchBtn).toBeVisible();
  await reSearchBtn.click();
  await expect(panel.getByText(settingsCopy.changedNotice)).toHaveCount(0);
});

test('selects document type, displays detection evidence and effective dates, rebuilds on override, and keeps the picked docType after a reload', async ({
  page,
}) => {
  const datedProvisionDoc = buildLinesDocxPayload('사내_도서대여_내규.docx', [
    '사내 도서 대여 내규',
    '제1조(목적) 이 내규는 도서 대여 절차를 정한다.',
    '제2조(대상) 임직원 누구나 도서를 빌릴 수 있다.',
    '제3조(기간) 대여 기간은 14일로 한다.',
    '제4조(반납) 반납 기한을 지키지 않으면 대여를 제한한다.',
    '부칙',
    '이 규정은 2041년 3월 1일부터 시행한다.',
    '이 규정은 2043년 2월 28일까지 효력을 가진다.',
  ]);
  const reviewNeededDoc = buildLinesDocxPayload('임시_회의실_내규.docx', [
    '임시 회의실 내규',
    '제1조(목적) 이 내규는 회의실 예약 기준을 정한다.',
    '제2조(예약) 사용 하루 전까지 예약한다.',
    '제3조(정리) 사용 후 책상을 정리한다.',
    '부칙',
    '이 규정은 공포한 날부터 시행한다.',
  ]);

  const seenDocTypes: Array<string | undefined> = [];
  page.on('request', (req) => {
    if (req.url().includes('/api/docindex/build') && req.method() === 'POST') {
      const payload = req.postDataJSON() as { doc_type?: string } | null;
      seenDocTypes.push(payload?.doc_type);
    }
  });

  const panel = await openSearchTab(page);
  const autoBuild = page.waitForResponse(
    (res) => res.url().includes('/api/docindex/build') && res.request().method() === 'POST',
  );
  await pickSearchFiles(panel, page, [datedProvisionDoc, reviewNeededDoc]);
  await autoBuild;

  const listRegion = panel.getByRole('region', { name: workspaceCopy.list, exact: true });
  const datedOption = listRegion.getByRole('option', { name: /사내_도서대여_내규\.docx/ });
  const reviewOption = listRegion.getByRole('option', { name: /임시_회의실_내규\.docx/ });

  await expect(datedOption).toContainText('조항별 시행 문서 (자동 판별)');
  await expect(datedOption).toContainText('조문 머리 4개, 부칙 있음, 시행일 문구 있음');
  await expect(datedOption).toContainText('2041-03-01');
  await expect(datedOption).toContainText('2043-02-28');
  await expect(datedOption).toContainText(listCopy.docAnalysis.badgeAuto);

  await expect(reviewOption).toContainText('조항별 시행 문서 (자동 판별)');
  await expect(reviewOption).toContainText('조문 머리 3개, 부칙 있음, 시행일 문구 있음');
  await expect(reviewOption).toContainText(listCopy.docAnalysis.dateMissing);
  await expect(reviewOption).toContainText(listCopy.docAnalysis.badgeReview);

  expect(seenDocTypes).toEqual(['auto']);
  await expectNoAxeViolations(page);

  // Changing docType in 세부 설정 triggers a rebuild with the new doc_type and keeps evidence visible.
  await panel.getByRole('button', { name: settingsCopy.heading }).click();
  const docTypeSelect = panel.getByLabel(settingsCopy.docType.label);
  await expect(docTypeSelect).toHaveValue('auto');

  const manualBuild = page.waitForResponse(
    (res) => res.url().includes('/api/docindex/build') && res.request().method() === 'POST',
  );
  await docTypeSelect.selectOption('general');
  await manualBuild;

  await expect(datedOption).toContainText('일반 문서 (직접 선택)');
  await expect(datedOption).toContainText('자동 판별: 조항별 시행 문서 (조문 머리 4개, 부칙 있음, 시행일 문구 있음)');
  expect(seenDocTypes).toEqual(['auto', 'general']);
  await expectNoAxeViolations(page);

  // The picked type comes back with the stored documents it was picked for.
  const reopen = async () => {
    const rebuilt = page.waitForResponse(
      (res) => res.url().includes('/api/docindex/build') && res.request().method() === 'POST',
    );
    await page.reload();
    const tabList = page.getByRole('tablist', { name: appCopy.tabListLabel });
    await tabList.getByRole('tab', { name: tabLabels.search }).click();
    await rebuilt;
    const reopened = page.getByRole('tabpanel', { name: tabLabels.search, exact: true });
    await reopened.getByRole('button', { name: settingsCopy.heading }).click();
    return reopened.getByLabel(settingsCopy.docType.label);
  };
  const reopenedSelect = await reopen();
  await expect(reopenedSelect).toHaveValue('general');
  await expect(datedOption).toContainText('일반 문서 (직접 선택)');
  expect(seenDocTypes).toEqual(['auto', 'general', 'general']);

  // Going back to automatic is kept too.
  const autoAgain = page.waitForResponse(
    (res) => res.url().includes('/api/docindex/build') && res.request().method() === 'POST',
  );
  await reopenedSelect.selectOption('auto');
  await autoAgain;
  await expect(await reopen()).toHaveValue('auto');
  expect(seenDocTypes.slice(3)).toEqual(['auto', 'auto']);
});

test('opens provision tree, navigates with keyboard and references, edits dates, and resets to auto', async ({
  page,
}) => {
  const provisionDoc = buildLinesDocxPayload('사내_도서대여_조항내규.docx', [
    '사내 도서 대여 내규',
    '제1장 대여 기준',
    '제1조(목적) 이 내규는 사내 도서 대여 기준을 정한다.',
    '① 임직원은 제2조에 따라 도서를 신청할 수 있다.',
    '1. 사내 도서관에서 빌리는 일반 도서',
    '2. 「도서관법」 제5조에 따른 전자도서',
    '제2조(대여 기간) 대여 기간은 14일로 한다.',
    '제3조(반납) 반납 기한을 지켜야 한다.',
    '부칙',
    '이 규정은 2041년 3월 1일부터 시행한다.',
  ]);
  const generalDoc = buildDocxPayload('일반_안내문.docx', [
    {
      heading: '도서 이용 안내',
      body: '평일 오전 9시부터 오후 6시까지 열람실을 이용할 수 있다.',
    },
  ]);

  const editPayloads: Array<{ start_date?: string | null; end_date?: string | null }> = [];
  page.on('request', (req) => {
    if (req.url().includes('/api/docindex/provision-dates') && req.method() === 'POST') {
      const payload = req.postDataJSON() as { start_date?: string | null; end_date?: string | null } | null;
      if (payload) editPayloads.push(payload);
    }
  });

  const panel = await openSearchTab(page);
  const buildDone = page.waitForResponse(
    (res) => res.url().includes('/api/docindex/build') && res.request().method() === 'POST',
  );
  await pickSearchFiles(panel, page, [provisionDoc, generalDoc]);
  await buildDone;

  // Only the provision document has [조항 보기]; general documents do not.
  const listRegion = panel.getByRole('region', { name: workspaceCopy.list, exact: true });
  const openProvisionBtn = listRegion.getByRole('button', {
    name: listCopy.provisions.openLabel('사내_도서대여_조항내규.docx'),
  });
  await expect(openProvisionBtn).toBeVisible();
  await expect(
    listRegion.getByRole('button', { name: listCopy.provisions.openLabel('일반_안내문.docx') }),
  ).toHaveCount(0);

  // Run a search first to verify opening the provision tree preserves search results.
  const resultRegion = panel.getByRole('region', { name: workspaceCopy.result, exact: true });
  await resultRegion.getByLabel(resultCopy.searchForm.label).fill('반납');
  await resultRegion.getByRole('button', { name: resultCopy.searchForm.submitButton }).click();
  await expect(resultRegion.getByRole('button', { name: /제3조.*반납/ })).toBeVisible();

  // Open provision tree from the left panel button.
  const loadProvisions = page.waitForResponse(
    (res) => res.url().includes('/api/docindex/provisions') && res.request().method() === 'POST',
  );
  await openProvisionBtn.click();
  await loadProvisions;

  const tree = resultRegion.getByRole('tree', { name: provisionCopy.treeLabel });
  await expect(tree).toBeVisible();
  await expect(tree.getByRole('treeitem', { name: /제1장 대여 기준/ })).toBeVisible();
  await expect(tree.getByRole('treeitem', { name: /제1조 목적/ })).toBeVisible();
  await expect(tree.getByRole('treeitem', { name: /제1항/ })).toBeVisible();
  await expect(tree.getByRole('treeitem', { name: /제1호/ })).toBeVisible();
  await expect(tree.getByRole('treeitem', { name: /제2호/ })).toBeVisible();
  await expect(tree.getByRole('treeitem', { name: /제2조 대여 기간/ })).toContainText(
    provisionCopy.openEnded,
  );
  await expect(tree.getByRole('treeitem', { name: /제3조 반납/ })).toBeVisible();
  await expect(tree.getByRole('treeitem', { name: /부칙/ })).toBeVisible();

  // Switching back to search results confirms search output remained intact.
  await resultRegion.getByRole('tab', { name: /찾은 내용/ }).click();
  await expect(resultRegion.getByRole('button', { name: /제3조.*반납/ })).toBeVisible();
  await resultRegion.getByRole('tab', { name: /조항 트리/ }).click();

  // Keyboard navigation on the tree: collapse/expand with Left/Right, move with Down, select with Enter.
  const chapterItem = tree.getByRole('treeitem', { name: /제1장 대여 기준/ });
  await chapterItem.focus();
  await expect(chapterItem).toHaveAttribute('aria-expanded', 'true');
  await page.keyboard.press('ArrowLeft');
  await expect(chapterItem).toHaveAttribute('aria-expanded', 'false');
  await page.keyboard.press('ArrowRight');
  await expect(chapterItem).toHaveAttribute('aria-expanded', 'true');
  await page.keyboard.press('ArrowDown');
  await page.keyboard.press('ArrowDown');
  await page.keyboard.press('Enter');

  // Detail pane shows 제1항 and its internal reference to 제2조; clicking jumps to 제2조.
  await expect(resultRegion.getByRole('heading', { level: 3, name: '제1항' })).toBeVisible();
  const refJumpBtn = resultRegion.getByRole('button', { name: /제2조/ });
  await expect(refJumpBtn).toBeVisible();
  await refJumpBtn.click();
  await expect(resultRegion.getByRole('heading', { level: 3, name: /제2조 대여 기간/ })).toBeVisible();
  await expect(tree.getByRole('treeitem', { name: /제2조 대여 기간/ })).toHaveAttribute(
    'aria-selected',
    'true',
  );

  // External law reference in 제2호 shows label + badge and is not interactive.
  await tree.getByRole('treeitem', { name: /제2호/ }).click();
  await expect(resultRegion.getByText('「도서관법」 제5조', { exact: true })).toBeVisible();
  await expect(resultRegion.getByText(provisionCopy.references.externalBadge)).toBeVisible();
  await expect(resultRegion.getByRole('button', { name: /도서관법/ })).toHaveCount(0);

  // Jump back to 제2조 and test inline client validation for malformed and reversed dates.
  await tree.getByRole('treeitem', { name: /제2조 대여 기간/ }).click();
  const startInput = resultRegion.getByLabel(provisionCopy.dates.startLabel);
  const endInput = resultRegion.getByLabel(provisionCopy.dates.endLabel);
  const saveBtn = resultRegion.getByRole('button', { name: provisionCopy.dates.saveButton });

  await startInput.fill('2041-02-30');
  await saveBtn.click();
  await expect(resultRegion.getByText(provisionCopy.dates.errors.invalidFormat)).toBeVisible();
  expect(editPayloads).toHaveLength(0);

  await startInput.fill('2041-04-01');
  await endInput.fill('2040-01-01');
  await saveBtn.click();
  await expect(resultRegion.getByText(provisionCopy.dates.errors.endBeforeStart)).toBeVisible();
  expect(editPayloads).toHaveLength(0);

  // Save valid dates, confirm reload updates tree & "직접 정함" + reset buttons.
  await endInput.fill('2042-03-31');
  const saveEditRes = page.waitForResponse(
    (res) => res.url().includes('/api/docindex/provision-dates') && res.request().method() === 'POST',
  );
  const reloadAfterSave = page.waitForResponse(
    (res) => res.url().includes('/api/docindex/provisions') && res.request().method() === 'POST',
  );
  await saveBtn.click();
  await saveEditRes;
  await reloadAfterSave;

  await expect(resultRegion.getByText(provisionCopy.dates.saved)).toBeVisible();
  await expect(tree.getByRole('treeitem', { name: /제2조 대여 기간/ })).toContainText(
    '2041-04-01 ~ 2042-03-31',
  );
  await expect(tree.getByRole('treeitem', { name: /제2조 대여 기간/ })).toContainText(
    provisionCopy.badgeUser,
  );

  // Adding another file rebuilds the index while replaying saved provision date overrides.
  const extraDoc = buildDocxPayload('추가_안내문.docx', [
    { heading: '추가 안내', body: '신규 추가 문서이다.' },
  ]);
  const rebuildDone = page.waitForResponse(
    (res) => res.url().includes('/api/docindex/build') && res.request().method() === 'POST',
  );
  const replayDone = page.waitForResponse(
    (res) => res.url().includes('/api/docindex/provision-dates') && res.request().method() === 'POST',
  );
  await addMoreSearchFiles(panel, page, [extraDoc]);
  await rebuildDone;
  await replayDone;

  const reopenProvisions = page.waitForResponse(
    (res) => res.url().includes('/api/docindex/provisions') && res.request().method() === 'POST',
  );
  await openProvisionBtn.click();
  await reopenProvisions;
  await tree.getByRole('treeitem', { name: /제2조 대여 기간/ }).click();
  await expect(tree.getByRole('treeitem', { name: /제2조 대여 기간/ })).toContainText(
    '2041-04-01 ~ 2042-03-31',
  );
  await expect(tree.getByRole('treeitem', { name: /제2조 대여 기간/ })).toContainText(
    provisionCopy.badgeUser,
  );

  // Reset both start and end dates back to auto using [자동으로 되돌리기] (sends null).
  const resetStartBtn = resultRegion.getByRole('button', {
    name: provisionCopy.dates.resetStartLabel,
  });
  await expect(resetStartBtn).toBeVisible();
  const resetStartEdit = page.waitForResponse(
    (res) => res.url().includes('/api/docindex/provision-dates') && res.request().method() === 'POST',
  );
  const reloadAfterStartReset = page.waitForResponse(
    (res) => res.url().includes('/api/docindex/provisions') && res.request().method() === 'POST',
  );
  await resetStartBtn.click();
  await resetStartEdit;
  await reloadAfterStartReset;

  const resetEndBtn = resultRegion.getByRole('button', {
    name: provisionCopy.dates.resetEndLabel,
  });
  await expect(resetEndBtn).toBeVisible();
  const resetEndEdit = page.waitForResponse(
    (res) => res.url().includes('/api/docindex/provision-dates') && res.request().method() === 'POST',
  );
  const reloadAfterEndReset = page.waitForResponse(
    (res) => res.url().includes('/api/docindex/provisions') && res.request().method() === 'POST',
  );
  await resetEndBtn.click();
  await resetEndEdit;
  await reloadAfterEndReset;

  expect(editPayloads).toEqual(
    [
      { start_date: '2041-04-01', end_date: '2042-03-31' },
      { start_date: '2041-04-01', end_date: '2042-03-31' },
      { start_date: null },
      { end_date: null },
    ].map((patch) => expect.objectContaining(patch) as never),
  );

  await expect(tree.getByRole('treeitem', { name: /제2조 대여 기간/ })).toContainText(
    `2041-03-01 ~ ${provisionCopy.openEnded}`,
  );
  await expect(resultRegion.getByRole('button', { name: provisionCopy.dates.resetButton })).toHaveCount(0);

  await expectNoAxeViolations(page);
  const overflows = await page.evaluate(
    () => document.documentElement.scrollWidth > window.innerWidth + 1,
  );
  expect(overflows).toBe(false);
});
