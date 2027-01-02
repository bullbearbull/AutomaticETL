/** What the specs of the "내 자료" tab share. */
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import type { APIRequestContext, Locator, Page } from '@playwright/test';
import { tabLabels } from '../../src/copy/common.ts';
import { folderCopy } from '../../src/features/folder/copy.ts';
import { tabPanel } from './app.ts';
import { expect, test as base } from './fixtures.ts';
import { APP_PATH, ORIGIN } from './server.ts';

/** A file is read once it stopped changing, so its result takes a few seconds. */
export const TIDIED = { timeout: 30_000 };

export async function choose(request: APIRequestContext, folder: string): Promise<void> {
  const response = await request.post('/api/folder/choose', { headers: { Origin: ORIGIN }, data: { folder } });
  expect(response.ok(), await response.text()).toBe(true);
}

/** Each test has a folder of its own, so nothing an earlier test put in shows up. */
export const test = base.extend<{ folder: string }>({
  folder: async ({ request }, use) => {
    const before = (await (await request.get('/api/folder')).json()) as { folder: string };
    const folder = await mkdtemp(join(tmpdir(), 'autoetl-e2e-files-'));
    await choose(request, folder);
    await use(folder);
    await choose(request, before.folder);
    await rm(folder, { recursive: true, force: true });
  },
});

export async function openFolderTab(page: Page): Promise<Locator> {
  await page.goto(`${APP_PATH}folder`);
  const panel = tabPanel(page, tabLabels.folder);
  await expect(panel.getByRole('button', { name: folderCopy.open })).toBeVisible();
  return panel;
}

/** A titled list of the tab. */
export function section(panel: Locator, title: string): Locator {
  return panel.getByRole('region', { name: new RegExp(`^${title}`) });
}
