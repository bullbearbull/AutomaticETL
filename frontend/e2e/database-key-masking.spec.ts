import { execFileSync } from 'node:child_process';
import type { Locator, Page } from '@playwright/test';
import { appCopy, buttonCopy, tabLabels, workspaceCopy } from '../src/copy/common.ts';
import {
  evidenceCopy,
  exportCopy,
  maskingCopy,
  piiDialogCopy,
  resultCopy,
  startCopy,
} from '../src/features/database/copy.ts';
import { openApp } from './support/app.ts';
import { expectNoAxeViolations } from './support/axe.ts';
import { expect, test } from './support/fixtures.ts';

// Made-up people. The server picks a key column from these lists, so the
// rows follow a fixed pattern that keeps every name, phone and email unique.
const NAMES = ['김가온', '이나래', '박다온', '최라온', '정마루', '강바다', '조사랑', '윤아름', '장자람', '임차온', '한카이', '오타래'];
const phoneOf = (i: number) => `010-${4000 + i * 37}-${1000 + i * 91}`;
const emailOf = (i: number) => `member${String(i).padStart(2, '0')}@example.com`;
const indexes = NAMES.map((_, i) => i);

function csvPayload(name: string, header: string, rows: readonly string[]) {
  return { name, mimeType: 'text/csv', buffer: Buffer.from(`${[header, ...rows].join('\n')}\n`, 'utf-8') };
}

// No number column: the server makes 이름 the table's key.
const APPLICANTS_CSV = csvPayload(
  '신청자_명단.csv',
  '이름,전화번호,이메일,신청일',
  indexes.map((i) => `${NAMES[i]},${phoneOf(i)},${emailOf(i)},2026-11-${String(i + 1).padStart(2, '0')}`),
);
// Linked to the list above by 전화번호.
const CONSULTS_CSV = csvPayload(
  '상담_기록.csv',
  '전화번호,상담일,상담 내용,처리 상태',
  Array.from({ length: 20 }, (_, n) => `${phoneOf(n % 12)},2026-12-${String(n + 1).padStart(2, '0')},문의 ${n + 1}번,${n % 3 === 0 ? '진행' : '완료'}`),
);
// Linked by 이메일.
const MEMBERS_CSV = csvPayload(
  '회원.csv',
  '이메일,이름,가입일',
  indexes.map((i) => `${emailOf(i)},${NAMES[i]},2026-10-${String(i + 1).padStart(2, '0')}`),
);
const PURCHASES_CSV = csvPayload(
  '구매.csv',
  '주문번호,이메일,상품,금액',
  Array.from({ length: 20 }, (_, n) => `P${String(n + 1).padStart(3, '0')},${emailOf(n % 12)},상품${(n % 5) + 1},${(n + 3) * 1000}`),
);

// Every file name holds an applicant's name, and that name links the row to the applicants.
const FILES_CSV = csvPayload(
  '제출_파일.csv',
  '접수번호,파일명,쪽수',
  Array.from(
    { length: 24 },
    (_, n) => `F-${String(n + 1).padStart(3, '0')},신청서_${NAMES[n % 12]}_${(n % 3) + 1}.pdf,${(n % 4) + 1}`,
  ),
);

const ORIGINAL_VALUES = indexes.flatMap((i) => [NAMES[i], phoneOf(i), emailOf(i)]);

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

/** Every cell of every table in the saved SQLite file, the `_etl_` management tables included. */
function storedCells(sqlitePath: string): string[] {
  const out = execFileSync(
    'python3',
    [
      '-c',
      [
        'import json, sqlite3, sys',
        'c = sqlite3.connect(sys.argv[1])',
        "names = [r[0] for r in c.execute(\"SELECT name FROM sqlite_master WHERE type='table'\") if not r[0].startswith('sqlite')]",
        "cells = [str(v) for n in names for row in c.execute(f'SELECT * FROM \"{n}\"') for v in row if v is not None]",
        'print(json.dumps({"tables": names, "cells": cells}, ensure_ascii=False))',
      ].join('\n'),
      sqlitePath,
    ],
    { encoding: 'utf-8' },
  );
  const parsed = JSON.parse(out) as { tables: string[]; cells: string[] };
  expect(parsed.tables.length).toBeGreaterThan(0);
  return parsed.cells;
}

function countRows(sqlitePath: string, sql: string): number {
  const out = execFileSync(
    'python3',
    ['-c', 'import sqlite3, sys; print(sqlite3.connect(sys.argv[1]).execute(sys.argv[2]).fetchone()[0])', sqlitePath, sql],
    { encoding: 'utf-8' },
  );
  return Number(out.trim());
}

function expectNoOriginalValues(cells: readonly string[]) {
  const leaked = ORIGINAL_VALUES.filter((value) => cells.some((cell) => cell.includes(value)));
  expect(leaked).toEqual([]);
}

async function maskAndSave(page: Page, panel: Locator, keyLine: RegExp, sqlitePath: string) {
  await panel.getByRole('button', { name: exportCopy.saveDb }).click();
  const dialog = page.getByRole('alertdialog');
  await expect(dialog).toBeVisible();
  // The dialog says which key columns change into codes instead, and why.
  await expect(dialog).toContainText(keyLine);
  const downloadPromise = page.waitForEvent('download');
  await dialog.getByRole('button', { name: piiDialogCopy.primaryAction }).click();
  const download = await downloadPromise;
  await download.saveAs(sqlitePath);
}

/** Nothing was left with its original value, so the save reads as done. */
async function expectSavedAsDone(panel: Locator) {
  const result = panel.getByRole('region', { name: workspaceCopy.result, exact: true });
  await expect(result.getByText(resultCopy.saved.heading)).toBeVisible({ timeout: 20_000 });
}

test('masks a list whose key is a name: the key column is changed into codes', async ({ page }, testInfo) => {
  const panel = await openDatabaseTab(page);
  await pickDatabaseFiles(panel, page, [APPLICANTS_CSV]);
  await expect(panel.getByRole('button', { name: exportCopy.saveDb })).toBeEnabled({ timeout: 20_000 });

  // The key column cannot be partly masked: that choice is closed and the reason is said in place.
  const result = panel.getByRole('region', { name: workspaceCopy.result, exact: true });
  const nameSelect = result.getByRole('combobox', { name: resultCopy.maskingInputLabel('이름') });
  await expect(nameSelect.locator('option', { hasText: resultCopy.keyMaskOptionLabel })).toBeDisabled();
  await expect(result.getByText(resultCopy.keyMaskingHint('primary'))).toBeVisible();

  const sqlitePath = testInfo.outputPath('applicants.sqlite');
  await maskAndSave(page, panel, /신청자_명단\.csv의 이름 열은 표의 대표 키라서/, sqlitePath);
  expectNoOriginalValues(storedCells(sqlitePath));
  expect(countRows(sqlitePath, 'SELECT COUNT(*) FROM "신청자_명단"')).toBe(12);
  await expectSavedAsDone(panel);
});

test('masks two lists linked by phone number and keeps every link', async ({ page }, testInfo) => {
  const panel = await openDatabaseTab(page);
  await pickDatabaseFiles(panel, page, [APPLICANTS_CSV, CONSULTS_CSV]);
  await expect(panel.getByRole('button', { name: exportCopy.saveDb })).toBeEnabled({ timeout: 20_000 });

  const sqlitePath = testInfo.outputPath('consults.sqlite');
  await maskAndSave(page, panel, /전화번호 열은 표의 대표 키나 다른 표와 잇는 열이라/, sqlitePath);
  expectNoOriginalValues(storedCells(sqlitePath));
  // Both sides of the link got the same codes, so every consult still finds its applicant.
  expect(
    countRows(sqlitePath, 'SELECT COUNT(*) FROM "상담_기록" c JOIN "신청자_명단" a ON c."전화번호" = a."전화번호"'),
  ).toBe(20);
  await expectSavedAsDone(panel);
});

test('masks two lists linked by email, and a save as-is names the columns left unchanged', async ({
  page,
}, testInfo) => {
  const panel = await openDatabaseTab(page);
  await pickDatabaseFiles(panel, page, [MEMBERS_CSV, PURCHASES_CSV]);
  const saveBtn = panel.getByRole('button', { name: exportCopy.saveDb });
  await expect(saveBtn).toBeEnabled({ timeout: 20_000 });

  // Saved as-is first: the result says at the top which columns kept their original values.
  await saveBtn.click();
  const asIsDownload = page.waitForEvent('download');
  await page.getByRole('alertdialog').getByRole('button', { name: piiDialogCopy.secondaryAction }).click();
  await asIsDownload;
  const result = panel.getByRole('region', { name: workspaceCopy.result, exact: true });
  await expect(result.getByText(resultCopy.saved.unmaskedHeading(3))).toBeVisible({ timeout: 20_000 });
  await expect(result.getByText(resultCopy.saved.unmaskedColumnsLine('회원.csv', ['이메일', '이름']))).toBeVisible();
  await expect(result.getByText(resultCopy.saved.unmaskedColumnsLine('구매.csv', ['이메일']))).toBeVisible();

  const sqlitePath = testInfo.outputPath('purchases.sqlite');
  await maskAndSave(page, panel, /이메일 열은 표의 대표 키나 다른 표와 잇는 열이라/, sqlitePath);
  expectNoOriginalValues(storedCells(sqlitePath));
  expect(
    countRows(sqlitePath, 'SELECT COUNT(*) FROM "구매" p JOIN "회원" m ON p."이메일" = m."이메일"'),
  ).toBe(20);
  await expectSavedAsDone(panel);
});

test('masks a list whose names are also inside another list: the whole text changes and the link stays', async ({
  page,
}, testInfo) => {
  const panel = await openDatabaseTab(page);
  await pickDatabaseFiles(panel, page, [APPLICANTS_CSV, FILES_CSV]);
  await expect(panel.getByRole('button', { name: exportCopy.saveDb })).toBeEnabled({ timeout: 20_000 });

  // The evidence says why a file name counts as personal data.
  await panel.getByRole('option', { name: /제출_파일\.csv/ }).click();
  await expect(panel.getByText(evidenceCopy.textReasonText('파일명', ['이름']))).toBeVisible();

  const sqlitePath = testInfo.outputPath('files.sqlite');
  await panel.getByRole('button', { name: exportCopy.saveDb }).click();
  const dialog = page.getByRole('alertdialog');
  await expect(dialog).toContainText(piiDialogCopy.textLine(['제출_파일.csv의 파일명'], ['이름']));
  await expect(dialog).toContainText(piiDialogCopy.foundOnlyNote);
  await dialog.getByRole('button', { name: buttonCopy.cancel }).click();
  await maskAndSave(page, panel, /신청자_명단\.csv의 이름 열은 표의 대표 키라서/, sqlitePath);

  expectNoOriginalValues(storedCells(sqlitePath));
  expect(countRows(sqlitePath, 'SELECT COUNT(*) FROM "제출_파일"')).toBe(24);
  expect(
    countRows(sqlitePath, 'SELECT COUNT(*) FROM "제출_파일" f JOIN "신청자_명단" a ON f."이름" = a."이름"'),
  ).toBe(24);
  await expectSavedAsDone(panel);

  const result = panel.getByRole('region', { name: workspaceCopy.result, exact: true });
  await expect(result.getByRole('tab', { name: resultCopy.tabs.relations(1) })).toBeVisible();
  // The choice shows that the text changed because of the name, not on its own.
  await result.getByRole('tab', { name: resultCopy.tabs.schema }).click();
  const textSelect = result.getByRole('combobox', { name: resultCopy.maskingInputLabel('파일명') });
  await expect(textSelect).toHaveValue('none');
  await expect(textSelect.locator('option:checked')).toHaveText(resultCopy.textFollowOptionLabel);
  await expect(result.getByText(resultCopy.textFollowHint(['이름']))).toBeVisible();
});

test('protecting a text by hand takes its link out of the links the DB gets', async ({ page }, testInfo) => {
  const panel = await openDatabaseTab(page);
  await pickDatabaseFiles(panel, page, [APPLICANTS_CSV, FILES_CSV]);
  const saveBtn = panel.getByRole('button', { name: exportCopy.saveDb });
  await expect(saveBtn).toBeEnabled({ timeout: 20_000 });

  const result = panel.getByRole('region', { name: workspaceCopy.result, exact: true });
  await expect(result.getByRole('tab', { name: resultCopy.tabs.relations(1) })).toBeVisible();
  await panel.getByRole('option', { name: /제출_파일\.csv/ }).click();
  await result
    .getByRole('combobox', { name: resultCopy.maskingInputLabel('파일명') })
    .selectOption({ label: maskingCopy.mask.label });

  const relationsTab = result.getByRole('tab', { name: resultCopy.tabs.relations(0), exact: true });
  await expect(relationsTab).toBeVisible({ timeout: 20_000 });
  await relationsTab.click();
  await expect(result.getByText(resultCopy.relations.fkNoneSaved)).toBeVisible();
  await expect(result.getByText(resultCopy.relations.droppedHeading)).toBeVisible();
  await expect(result.getByText(resultCopy.relations.droppedReason('파일명'))).toBeVisible();
  await expectNoAxeViolations(page);

  // The saved DB agrees: the table has no column that points at the applicants.
  await expect(saveBtn).toBeEnabled({ timeout: 20_000 });
  const sqlitePath = testInfo.outputPath('files-by-hand.sqlite');
  await maskAndSave(page, panel, /신청자_명단\.csv의 이름 열은 표의 대표 키라서/, sqlitePath);
  expectNoOriginalValues(storedCells(sqlitePath));
  expect(countRows(sqlitePath, `SELECT COUNT(*) FROM pragma_foreign_key_list('제출_파일')`)).toBe(0);
  await expectSavedAsDone(panel);
});

/**
 * Opens the database tab of the earlier screen and analyzes `files`. That
 * screen answers at `/classic` once the new one takes over `/`.
 */
async function analyzeOnEarlierScreen(page: Page, files: ReturnType<typeof csvPayload>[]) {
  const response = await page.goto('/classic');
  if (response?.status() === 404) await page.goto('/');
  await page.getByRole('button', { name: '엑셀·CSV 구조 분석' }).click();
  await page.locator('#etlFileInput').setInputFiles(files);
  await page.locator('#etlRunBtn').click();
  await expect(page.locator('#etlColumnsTable tbody tr').first()).toBeVisible({ timeout: 20_000 });
}

/** The row of one source column in the earlier screen's table of columns. */
function earlierRow(page: Page, column: string): Locator {
  return page
    .locator('#etlColumnsTable tbody tr')
    .filter({ has: page.getByRole('cell', { name: column, exact: true }) });
}

async function protectOnEarlierScreen(page: Page, column: string, policy: string) {
  await earlierRow(page, column).getByLabel(`${column} 개인정보 보호`).selectOption({ label: policy });
}

async function applyOnEarlierScreen(page: Page) {
  const answer = page.waitForResponse((res) => res.url().endsWith('/api/analyze-tables'));
  await page.locator('#etlApplyOverridesBtn').click();
  expect((await answer).ok()).toBe(true);
  await expect(page.locator('#etlApplyOverridesBtn')).toBeEnabled();
}

test('the earlier screen says a key is protected only when the server changed it', async ({ page }) => {
  await analyzeOnEarlierScreen(page, [APPLICANTS_CSV]);
  const name = earlierRow(page, '이름');
  const phone = earlierRow(page, '전화번호');
  const advice = '보호하려면 "익명 해시"를 골라 주세요';
  await expect(name).toContainText('개인정보 주의');
  await expect(name).toContainText(advice);
  await expect(phone.getByText(advice)).toBeHidden();

  // The server cannot mask part of a key, so it leaves the names as they are.
  await protectOnEarlierScreen(page, '이름', '마스킹 (홍*동)');
  await protectOnEarlierScreen(page, '전화번호', '마스킹 (홍*동)');
  await applyOnEarlierScreen(page);
  await expect(phone).toContainText('보호 설정됨');
  await expect(name).toContainText('개인정보 주의');
  await expect(name.getByText(advice)).toBeVisible();

  await protectOnEarlierScreen(page, '이름', '익명 해시');
  // Chosen but not sent yet: still not protected, and nothing more to advise.
  await expect(name).toContainText('개인정보 주의');
  await expect(name.getByText(advice)).toBeHidden();
  await applyOnEarlierScreen(page);
  await expect(name).toContainText('보호 설정됨');

  // Taking the choice back is not protected either, even before it is sent.
  await protectOnEarlierScreen(page, '전화번호', '그대로');
  await expect(phone).toContainText('개인정보 주의');
});

test('the earlier screen keeps the link of a text that changes together with a name', async ({
  page,
}, testInfo) => {
  await analyzeOnEarlierScreen(page, [APPLICANTS_CSV, FILES_CSV]);
  const tables = page.locator('#etlTableSelect');
  const showTable = async (name: RegExp) => {
    const label = (await tables.locator('option').allInnerTexts()).find((text) => name.test(text));
    await tables.selectOption({ label: label ?? '' });
  };
  await showTable(/신청자_명단/);
  await protectOnEarlierScreen(page, '이름', '익명 해시');
  await protectOnEarlierScreen(page, '전화번호', '마스킹 (홍*동)');
  await protectOnEarlierScreen(page, '이메일', '마스킹 (홍*동)');
  await applyOnEarlierScreen(page);

  await showTable(/제출_파일/);
  const text = earlierRow(page, '파일명');
  await expect(text).toContainText('보호 설정됨');
  await expect(text.locator('option:checked').first()).toHaveText('함께 익명 해시 (자동)');
  // Renaming the column does not turn the automatic change into a choice of its own.
  await text.getByLabel('파일명 DB 저장 이름').fill('첨부_이름');
  await applyOnEarlierScreen(page);
  await expect(text).toContainText('보호 설정됨');

  await page.locator('[data-etl-tab=etlTabSaveDb]').click();
  await page.locator('#etlSaveDbBtn').click();
  const downloadLink = page.locator('#etlDbDownloadBtn');
  await expect(downloadLink).toBeVisible({ timeout: 20_000 });
  const downloadPromise = page.waitForEvent('download');
  await downloadLink.click();
  const sqlitePath = testInfo.outputPath('earlier-screen.sqlite');
  await (await downloadPromise).saveAs(sqlitePath);
  expectNoOriginalValues(storedCells(sqlitePath));
  expect(countRows(sqlitePath, `SELECT COUNT(*) FROM "제출_파일" WHERE "첨부_이름" LIKE 'h!_%' ESCAPE '!'`)).toBe(24);
  expect(
    countRows(sqlitePath, 'SELECT COUNT(*) FROM "제출_파일" f JOIN "신청자_명단" a ON f."이름" = a."이름"'),
  ).toBe(24);
});
