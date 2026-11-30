import type { Page } from '@playwright/test';
import { appCopy, tabIds, tabLabels, type TabId } from '../src/copy/common.ts';
import { startCopy as databaseStartCopy } from '../src/features/database/copy.ts';
import { startCopy } from '../src/features/extract/copy.ts';
import { startCopy as searchStartCopy } from '../src/features/search/copy.ts';
import { settingsCopy } from '../src/features/settings/copy.ts';
import { openApp } from './support/app.ts';
import { expect, test } from './support/fixtures.ts';

async function expectSelected(page: Page, selected: TabId) {
  const tabList = page.getByRole('tablist', { name: appCopy.tabListLabel });
  for (const id of tabIds) {
    await expect(tabList.getByRole('tab', { name: tabLabels[id] })).toHaveAttribute(
      'aria-selected',
      id === selected ? 'true' : 'false',
    );
  }
  const tab = tabList.getByRole('tab', { name: tabLabels[selected] });
  await expect(tab).toBeFocused();

  // Exactly one panel is shown, and it belongs to the selected tab.
  const panel = page.getByRole('tabpanel', { name: tabLabels[selected], exact: true });
  await expect(panel).toBeVisible();
  await expect(panel).toHaveAttribute('aria-labelledby', (await tab.getAttribute('id')) ?? '');
  const startTitle = page.getByRole('heading', { name: startCopy.title });
  if (selected === 'extract') {
    await expect(panel.getByRole('heading', { name: startCopy.title })).toBeVisible();
  } else if (selected === 'database') {
    await expect(startTitle).toBeHidden();
    await expect(panel.getByRole('heading', { name: databaseStartCopy.title })).toBeVisible();
  } else if (selected === 'search') {
    await expect(startTitle).toBeHidden();
    await expect(panel.getByRole('heading', { name: searchStartCopy.title })).toBeVisible();
  } else {
    await expect(startTitle).toBeHidden();
    await expect(panel.getByRole('heading', { name: settingsCopy.title })).toBeVisible();
  }
}

test('the four tabs move with arrow keys, Home and End', async ({ page }) => {
  await openApp(page);
  const tabList = page.getByRole('tablist', { name: appCopy.tabListLabel });
  await expect(tabList.getByRole('tab')).toHaveText(tabIds.map((id) => tabLabels[id]));

  await tabList.getByRole('tab', { name: tabLabels.extract }).focus();
  await expectSelected(page, 'extract');

  await page.keyboard.press('ArrowRight');
  await expectSelected(page, 'database');
  await page.keyboard.press('ArrowRight');
  await expectSelected(page, 'search');
  await page.keyboard.press('End');
  await expectSelected(page, 'settings');
  await page.keyboard.press('ArrowLeft');
  await expectSelected(page, 'search');
  await page.keyboard.press('Home');
  await expectSelected(page, 'extract');
});

test('old per-tab addresses open that tab', async ({ page }) => {
  for (const id of ['database', 'search', 'settings'] as const) {
    await page.goto(`/next/${id}`);
    await expect(page).toHaveURL(new RegExp(`/next/#${id}$`));
    const tabList = page.getByRole('tablist', { name: appCopy.tabListLabel });
    await expect(tabList.getByRole('tab', { name: tabLabels[id] })).toHaveAttribute('aria-selected', 'true');
    await expect(page.getByRole('tabpanel', { name: tabLabels[id], exact: true })).toBeVisible();
  }
  // An unknown fragment falls back to the extract tab. Leave the page first:
  // a fragment-only change is not a new page load.
  await page.goto('about:blank');
  await page.goto('/next/#nowhere');
  await expect(page.getByRole('heading', { level: 2, name: startCopy.title })).toBeVisible();
});

test.describe('a browser set to a locale the bundle does not carry', () => {
  test.use({ locale: 'de-DE' });

  test('still renders the tabs without errors', async ({ page }) => {
    const errors: string[] = [];
    page.on('pageerror', (error) => errors.push(error.message));
    await openApp(page);
    const tabList = page.getByRole('tablist', { name: appCopy.tabListLabel });
    await tabList.getByRole('tab', { name: tabLabels.database }).click();
    await expect(page.getByRole('heading', { name: databaseStartCopy.title })).toBeVisible();
    expect(errors).toEqual([]);
  });
});

test('the settings tab shows what this computer can do', async ({ page }) => {
  await openApp(page);
  const tabList = page.getByRole('tablist', { name: appCopy.tabListLabel });
  await tabList.getByRole('tab', { name: tabLabels.settings }).click();
  const panel = page.getByRole('tabpanel', { name: tabLabels.settings, exact: true });
  await expect(panel.getByRole('heading', { name: settingsCopy.title })).toBeVisible();

  // The status list replaces the loading line and names at least one action.
  const list = panel.getByRole('list').first();
  await expect(list).toBeVisible();
  const firstItem = list.getByRole('listitem').first();
  await expect(firstItem).toContainText(/가능|아직 안 돼요|없어도 돼요/);

  // Every check, known ones included, lists its component name inside 자세히,
  // next to the easy action name on the top line.
  await firstItem.getByRole('button', { name: '자세히' }).click();
  const nameLabel = firstItem.locator('dt', { hasText: settingsCopy.fields.name }).first();
  await expect(nameLabel).toBeVisible();
  await expect(nameLabel.locator('xpath=following-sibling::dd[1]')).toHaveText(/\S/);

  await expect(panel.getByRole('alert')).toHaveCount(0);
});
