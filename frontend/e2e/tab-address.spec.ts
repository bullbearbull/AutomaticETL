import type { Page } from '@playwright/test';
import { tabFromHash } from '../src/app/tabAddress.ts';
import { appCopy, tabIds, tabLabels, type TabId } from '../src/copy/common.ts';
import { openApp, tabPanel } from './support/app.ts';
import { expect, test } from './support/fixtures.ts';
import { APP_PATH } from './support/server.ts';

/** A missing or unknown fragment opens the extract tab. */
const extractLabel = tabLabels[tabFromHash('')];

async function expectTab(page: Page, id: TabId) {
  const tabList = page.getByRole('tablist', { name: appCopy.tabListLabel });
  await expect(tabList.getByRole('tab', { name: tabLabels[id] })).toHaveAttribute('aria-selected', 'true');
  await expect(tabPanel(page, tabLabels[id])).toBeVisible();
}

async function expectTitle(page: Page, id: TabId) {
  await expect(page).toHaveTitle(`${tabLabels[id]} · ${appCopy.name}`);
}

test('the first load names the extract tab in the address and the title', async ({ page }) => {
  await openApp(page);
  await expect(page).toHaveURL(new RegExp(`#${tabFromHash('')}$`));
  await expectTitle(page, 'extract');
  await expect(tabPanel(page, extractLabel).getByRole('heading', { level: 2 })).toBeVisible();
});

test('picking a tab changes the address and the title, and back returns', async ({ page }) => {
  await openApp(page);
  await expect(page).toHaveURL(/#extract$/);
  const tabList = page.getByRole('tablist', { name: appCopy.tabListLabel });

  await tabList.getByRole('tab', { name: tabLabels.database }).click();
  await expect(page).toHaveURL(/#database$/);
  await expectTab(page, 'database');
  await expectTitle(page, 'database');

  // Only back and forward step through the tabs: one click adds one entry.
  await page.goBack();
  await expect(page).toHaveURL(/#extract$/);
  await expectTab(page, 'extract');
  await expectTitle(page, 'extract');

  await page.goForward();
  await expect(page).toHaveURL(/#database$/);
  await expectTab(page, 'database');
  await expectTitle(page, 'database');
});

test('a fragment in the address opens that tab on first load', async ({ page }) => {
  await page.goto(`${APP_PATH}#search`);
  await expect(page).toHaveURL(/#search$/);
  await expectTab(page, 'search');
  await expectTitle(page, 'search');
});

test('an unknown fragment opens the extract tab and is rewritten in place', async ({ page }) => {
  await page.goto(`${APP_PATH}#nope`);
  await expect(page).toHaveURL(/#extract$/);
  await expectTab(page, 'extract');
  await expectTitle(page, 'extract');
});

test('an address typed on the open tab is repaired without adding an entry', async ({ page }) => {
  await openApp(page);
  const tabList = page.getByRole('tablist', { name: appCopy.tabListLabel });
  await tabList.getByRole('tab', { name: tabLabels.database }).click();
  await expectTab(page, 'database');

  // An unknown fragment falls back to the extract tab, which is open already.
  await page.evaluate(() => {
    location.hash = 'nope';
  });
  await expect(page).toHaveURL(/#extract$/);
  await expectTab(page, 'extract');
  await expectTitle(page, 'extract');

  // The address change took the place of the earlier change, so one back press
  // returns to the database tab instead of staying on the extract screen.
  await page.goBack();
  await expect(page).toHaveURL(/#database$/);
  await expectTab(page, 'database');
  await expectTitle(page, 'database');
});

test('back and forward step through each tab that was picked', async ({ page }) => {
  await openApp(page);
  const tabList = page.getByRole('tablist', { name: appCopy.tabListLabel });
  await tabList.getByRole('tab', { name: tabLabels.database }).click();
  await expectTab(page, 'database');
  await tabList.getByRole('tab', { name: tabLabels.search }).click();
  await expectTab(page, 'search');

  await page.goBack();
  await expect(page).toHaveURL(/#database$/);
  await expectTab(page, 'database');
  await page.goBack();
  await expect(page).toHaveURL(/#extract$/);
  await expectTab(page, 'extract');

  // The forward entries survive the two back presses.
  await page.goForward();
  await expect(page).toHaveURL(/#database$/);
  await expectTab(page, 'database');
});

test('every tab shows its own label in the title', async ({ page }) => {
  await openApp(page);
  const tabList = page.getByRole('tablist', { name: appCopy.tabListLabel });
  for (const id of tabIds) {
    await tabList.getByRole('tab', { name: tabLabels[id] }).click();
    await expect(page).toHaveURL(new RegExp(`#${id}$`));
    await expectTab(page, id);
    await expectTitle(page, id);
  }
});
