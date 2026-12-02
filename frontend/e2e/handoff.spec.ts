import { buttonCopy, errorCopy, tabLabels, workspaceCopy } from '../src/copy/common.ts';
import { statusText as extractStatusText } from '../src/features/extract/copy.ts';
import { openApp, statusLine, tabPanel } from './support/app.ts';
import { expectNoAxeViolations } from './support/axe.ts';
import { expect, test } from './support/fixtures.ts';
import { HWPX_NAME, HWPX_PARAGRAPH, hwpxFile } from './support/hwpx.ts';

function csvFile(name: string, content: string) {
  return { name, mimeType: 'text/csv', buffer: Buffer.from(content, 'utf-8') };
}

test('DB tab guides .hwpx to extract tab and hands off file via keyboard Enter', async ({ page }) => {
  await openApp(page);
  const tabList = page.getByRole('tablist');
  await tabList.getByRole('tab', { name: tabLabels.database }).click();

  const dbPanel = tabPanel(page, tabLabels.database);
  const chooser = page.waitForEvent('filechooser');
  await dbPanel.getByRole('button', { name: buttonCopy.pickFiles }).click();
  await (await chooser).setFiles(hwpxFile());

  const alert = dbPanel.getByRole('alert');
  await expect(alert).toContainText(errorCopy.unsupportedFile.otherTabWhat(tabLabels.extract));
  await expectNoAxeViolations(page);

  const goButton = alert.getByRole('button', {
    name: errorCopy.unsupportedFile.goToTab(tabLabels.extract),
  });
  await expect(goButton).toBeVisible();
  await goButton.focus();
  await expect(goButton).toBeFocused();
  await page.keyboard.press('Enter');

  await expect(page).toHaveURL(/\/next\/#extract$/);
  await expect(page).toHaveTitle(/문서 글·표 추출/);

  const extractPanel = tabPanel(page, tabLabels.extract);
  await expect(statusLine(page, extractStatusText.doneOne(HWPX_NAME, 0, 0))).toBeVisible();
  await expect(extractPanel.getByText(HWPX_PARAGRAPH)).toBeVisible();
  await expect(dbPanel.getByRole('alert')).toHaveCount(0);
  await expectNoAxeViolations(page);
});

test('Extract tab guides .csv to DB tab and analyzes it cleanly', async ({ page }) => {
  await openApp(page);
  const extractPanel = tabPanel(page, tabLabels.extract);
  const chooser = page.waitForEvent('filechooser');
  await extractPanel.getByRole('button', { name: buttonCopy.pickFiles }).click();
  await (
    await chooser
  ).setFiles(csvFile('handoff_sales.csv', 'order_id,amount\n101,5000\n102,7500\n'));

  const alert = extractPanel.getByRole('alert');
  await expect(alert).toContainText(errorCopy.unsupportedFile.otherTabWhat(tabLabels.database));
  await expectNoAxeViolations(page);

  await alert
    .getByRole('button', { name: errorCopy.unsupportedFile.goToTab(tabLabels.database) })
    .click();

  await expect(page).toHaveURL(/\/next\/#database$/);
  await expect(page).toHaveTitle(/엑셀·CSV로 DB 만들기/);

  const dbPanel = tabPanel(page, tabLabels.database);
  await expect(
    dbPanel.getByRole('heading', { level: 2, name: 'handoff_sales.csv' }),
  ).toBeVisible();
  await expectNoAxeViolations(page);
});

test('Mixed batch in DB tab keeps .csv and hands off only .hwpx to extract tab', async ({ page }) => {
  await openApp(page);
  await page.getByRole('tablist').getByRole('tab', { name: tabLabels.database }).click();
  const dbPanel = tabPanel(page, tabLabels.database);

  const chooser = page.waitForEvent('filechooser');
  await dbPanel.getByRole('button', { name: buttonCopy.pickFiles }).click();
  await (
    await chooser
  ).setFiles([
    csvFile('customers.csv', 'id,name\n1,Kim\n2,Lee\n'),
    hwpxFile(),
  ]);

  await expect(dbPanel.getByRole('heading', { level: 2, name: 'customers.csv' })).toBeVisible();
  const dbAlert = dbPanel.getByRole('alert');
  await expect(dbAlert).toContainText(HWPX_NAME);

  await dbAlert
    .getByRole('button', { name: errorCopy.unsupportedFile.goToTab(tabLabels.extract) })
    .click();

  await expect(page).toHaveURL(/\/next\/#extract$/);
  const extractPanel = tabPanel(page, tabLabels.extract);
  await expect(statusLine(page, extractStatusText.doneOne(HWPX_NAME, 0, 0))).toBeVisible();
  await expect(extractPanel.getByText(HWPX_PARAGRAPH)).toBeVisible();

  await page.getByRole('tablist').getByRole('tab', { name: tabLabels.database }).click();
  const dbList = dbPanel.getByRole('region', { name: workspaceCopy.list, exact: true });
  await expect(dbList.getByRole('option', { name: /customers\.csv/ })).toBeVisible();
  await expect(dbPanel.getByRole('alert')).toHaveCount(0);
});
