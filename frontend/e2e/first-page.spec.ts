/**
 * The server opens this screen at "/", the address `autoetl ui` starts with.
 */
import { tabLabels } from '../src/copy/common.ts';
import { expectDocxRead, pickFile, resultRegion, tabPanel } from './support/app.ts';
import { expectNoAxeViolations } from './support/axe.ts';
import { docxFile, docxText } from './support/docx.ts';
import { expect, test } from './support/fixtures.ts';
import { ORIGIN } from './support/server.ts';

test('the first address opens this screen and reads a document', async ({ page }) => {
  await page.goto('/');
  await expect(page).toHaveURL(`${ORIGIN}/#extract`);

  await pickFile(page, docxFile());
  await expectDocxRead(page);
  await expect(resultRegion(page).getByText(docxText.paragraph)).toBeVisible();
});

test('a fragment after the first address opens that tab', async ({ page }) => {
  await page.goto('/#database');
  await expect(tabPanel(page, tabLabels.database)).toBeVisible();
  await expect(page).toHaveURL(`${ORIGIN}/#database`);
});

// "/classic" had the earlier screen, so people may still have it bookmarked.
for (const address of ['/no-such-screen', '/classic']) {
  test(`${address} has no screen, says so and leads back to the first one`, async ({ page }) => {
    const response = await page.goto(address);
    expect(response?.status()).toBe(404);
    await expect(page.getByRole('heading', { name: '이 주소에는 화면이 없어요' })).toBeVisible();
    await expectNoAxeViolations(page);
    await page.getByRole('link').click();
    await expect(page).toHaveURL(`${ORIGIN}/#extract`);
  });
}
