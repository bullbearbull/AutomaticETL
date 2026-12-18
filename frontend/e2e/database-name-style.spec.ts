import type { Locator, Page } from '@playwright/test';
import { appCopy, tabLabels, workspaceCopy } from '../src/copy/common.ts';
import {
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

/** Korean column names, so the default (original) names are the file's own names. */
const KOREAN_CSV = csvPayload(
  '고객명단.csv',
  '고객번호,고객이름,전화번호\n101,김민수,010-1234-5678\n102,이서연,010-9876-5432\n',
);

async function openDatabaseTab(page: Page): Promise<Locator> {
  await openApp(page);
  const tabList = page.getByRole('tablist', { name: appCopy.tabListLabel });
  await tabList.getByRole('tab', { name: tabLabels.database }).click();
  const panel = page.getByRole('tabpanel', { name: tabLabels.database, exact: true });
  await expect(panel.getByRole('heading', { level: 2, name: startCopy.title })).toBeVisible();
  return panel;
}

async function pickFiles(panel: Locator, page: Page, files: ReturnType<typeof csvPayload>[]) {
  const chooser = page.waitForEvent('filechooser');
  await panel.getByRole('button', { name: /파일 고르기/ }).click();
  await (await chooser).setFiles(files);
}

function analyzePosts(page: Page): string[] {
  const bodies: string[] = [];
  page.on('request', (req) => {
    if (req.url().endsWith('/api/analyze-tables') && req.method() === 'POST') {
      bodies.push(req.postData() ?? '');
    }
  });
  return bodies;
}

test('shows the files own Korean names first, and switches to English names on request', async ({
  page,
}) => {
  const panel = await openDatabaseTab(page);
  const posts = analyzePosts(page);
  await pickFiles(panel, page, [KOREAN_CSV]);

  const result = panel.getByRole('region', { name: workspaceCopy.result, exact: true });
  const koreanName = result.getByRole('textbox', { name: '고객이름의 DB 열 이름' });
  await expect(koreanName).toHaveValue('고객이름', { timeout: 20_000 });
  // The first request carries no name_style, so the server keeps the original names.
  expect(posts[0] ?? '').not.toContain('"name_style"');
  await expectNoAxeViolations(page);

  await panel.getByRole('button', { name: settingsCopy.heading }).click();
  const englishToggle = panel.getByRole('checkbox', { name: settingsCopy.nameStyle.label });
  await expect(englishToggle).not.toBeChecked();

  const englishRes = page.waitForResponse(
    (res) =>
      res.url().endsWith('/api/analyze-tables') &&
      res.request().method() === 'POST' &&
      (res.request().postData() ?? '').includes('"name_style":"english"'),
  );
  await panel.getByText(settingsCopy.nameStyle.label, { exact: true }).click();
  expect((await englishRes).status()).toBe(200);
  await expect(englishToggle).toBeChecked();

  // The English re-analysis replaces the names; the column keeps its identity.
  await expect(result.getByRole('textbox', { name: '고객이름의 DB 열 이름' })).not.toHaveValue(
    '고객이름',
  );
  await expectNoAxeViolations(page);

  const originalRes = page.waitForResponse(
    (res) =>
      res.url().endsWith('/api/analyze-tables') &&
      res.request().method() === 'POST' &&
      !(res.request().postData() ?? '').includes('"name_style"'),
  );
  await panel.getByText(settingsCopy.nameStyle.label, { exact: true }).click();
  expect((await originalRes).status()).toBe(200);
  await expect(englishToggle).not.toBeChecked();
  await expect(result.getByRole('textbox', { name: '고객이름의 DB 열 이름' })).toHaveValue('고객이름');
});

test('a manual DB name survives switching to English names and back', async ({ page }) => {
  const panel = await openDatabaseTab(page);
  await pickFiles(panel, page, [KOREAN_CSV]);

  const result = panel.getByRole('region', { name: workspaceCopy.result, exact: true });
  const nameInput = result.getByRole('textbox', { name: '고객이름의 DB 열 이름' });
  await expect(nameInput).toHaveValue('고객이름', { timeout: 20_000 });

  const typedRes = page.waitForResponse(
    (res) =>
      res.url().endsWith('/api/analyze-tables') &&
      res.request().method() === 'POST' &&
      (res.request().postData() ?? '').includes('"target_column":"customer_name"'),
  );
  await nameInput.fill('customer_name');
  await nameInput.press('Enter');
  expect((await typedRes).status()).toBe(200);
  await expect(nameInput).toHaveValue('customer_name');

  await panel.getByRole('button', { name: settingsCopy.heading }).click();
  const toggle = panel.getByRole('checkbox', { name: settingsCopy.nameStyle.label });

  // On: the override is sent with the English request and still wins.
  const onRes = page.waitForResponse(
    (res) =>
      res.url().endsWith('/api/analyze-tables') &&
      res.request().method() === 'POST' &&
      (res.request().postData() ?? '').includes('"name_style":"english"'),
  );
  await panel.getByText(settingsCopy.nameStyle.label, { exact: true }).click();
  expect((await onRes).status()).toBe(200);
  await expect(toggle).toBeChecked();
  await expect(
    result.getByRole('textbox', { name: '고객이름의 DB 열 이름' }),
  ).toHaveValue('customer_name');

  // Off: the Korean analysis comes back, and the override is still there.
  const offRes = page.waitForResponse(
    (res) =>
      res.url().endsWith('/api/analyze-tables') &&
      res.request().method() === 'POST' &&
      !(res.request().postData() ?? '').includes('"name_style"'),
  );
  await panel.getByText(settingsCopy.nameStyle.label, { exact: true }).click();
  const offRequest = (await offRes).request();
  expect(offRequest.postData() ?? '').toContain('"source_column":"고객이름"');
  expect(offRequest.postData() ?? '').toContain('"target_column":"customer_name"');
  expect((await offRes).status()).toBe(200);
  await expect(toggle).not.toBeChecked();
  await expect(
    result.getByRole('textbox', { name: '고객이름의 DB 열 이름' }),
  ).toHaveValue('customer_name');
});

test('says the reason next to the cell that blocks the save', async ({ page }) => {
  const panel = await openDatabaseTab(page);
  await pickFiles(panel, page, [KOREAN_CSV]);

  const result = panel.getByRole('region', { name: workspaceCopy.result, exact: true });
  const nameInput = result.getByRole('textbox', { name: '고객이름의 DB 열 이름' });
  await expect(nameInput).toHaveValue('고객이름', { timeout: 20_000 });

  // Korean names are accepted by the name rule.
  await nameInput.fill('고객이름_새');
  await nameInput.press('Enter');
  await expect(result.getByRole('alert')).toHaveCount(0);

  // A character outside letters·digits·`_` says the character rule, in the cell.
  await nameInput.fill('고객 이름');
  await expect(result.getByRole('alert')).toHaveText(validationCopy.identifierPatternReason);
  await expect(nameInput).toHaveAttribute('aria-invalid', 'true');

  // Too many bytes says the byte count and the limit, in the same cell.
  await nameInput.fill('가'.repeat(22));
  await expect(result.getByRole('alert')).toHaveText(
    validationCopy.identifierTooLongReason(66, 63),
  );

  // A valid name clears the reason.
  await nameInput.fill('고객번호');
  await expect(result.getByRole('alert')).toHaveCount(0);
  await expectNoAxeViolations(page);

  // Emptying the box keeps it empty while typing, with no reason shown:
  // an empty name means the automatic one.
  await nameInput.fill('');
  await expect(nameInput).toHaveValue('');
  await expect(result.getByRole('alert')).toHaveCount(0);
  await nameInput.pressSequentially('id');
  await expect(nameInput).toHaveValue('id');
});
