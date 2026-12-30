/** [예제로 해보기] on the start screens: practice files for someone with no file at hand. */
import type { Page } from '@playwright/test';
import { errorCopy, sampleCopy, tabLabels } from '../src/copy/common.ts';
import { resultCopy } from '../src/features/database/copy.ts';
import { tabPanel } from './support/app.ts';
import { expectNoAxeViolations } from './support/axe.ts';
import { expect, test } from './support/fixtures.ts';

async function pressSampleButton(page: Page, tab: 'extract' | 'database' | 'search') {
  // The first address, "/", is not the folder the files are in.
  await page.goto(`/#${tab}`);
  const panel = tabPanel(page, tabLabels[tab]);
  await panel.getByRole('button', { name: sampleCopy.button }).click();
  return panel;
}

test('the extract tab reads the practice report', async ({ page }) => {
  const panel = await pressSampleButton(page, 'extract');
  await expect(panel.getByRole('heading', { level: 2, name: '예제_고객상담_운영보고서.pdf' })).toBeVisible();
  await expect(panel.getByRole('button', { name: sampleCopy.button })).toHaveCount(0);
});

test('the DB tab links the three practice tables', async ({ page }) => {
  const panel = await pressSampleButton(page, 'database');
  for (const name of ['예제_지점.csv', '예제_고객.csv', '예제_주문.csv']) {
    await expect(panel.getByText(name).first()).toBeVisible();
  }
  // Orders point to customers and branches, and customers to branches.
  await expect(panel.getByRole('tab', { name: resultCopy.tabs.relations(3) })).toBeVisible({ timeout: 30_000 });
});

test('the search tab lists the three practice documents', async ({ page }) => {
  const panel = await pressSampleButton(page, 'search');
  for (const name of ['예제_개인정보_처리지침.pdf', '예제_문서관리_규정.docx', '예제_출장비_지급규정.docx']) {
    await expect(panel.getByText(name).first()).toBeVisible();
  }
});

test('says so when the practice files cannot be loaded', async ({ page }) => {
  await page.route('**/samples/**', (route) => route.abort());
  const panel = await pressSampleButton(page, 'extract');
  await expect(panel.getByRole('alert').filter({ hasText: errorCopy.network.what })).toBeVisible();
  await expect(panel.getByRole('button', { name: sampleCopy.button })).toBeEnabled();
  await expectNoAxeViolations(page);
});
