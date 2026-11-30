import { tabStatusHeight } from '../src/components/Workspace/statusHeight.ts';
import { exportCopy } from '../src/features/extract/copy.ts';
import { appCopy, tabLabels } from '../src/copy/common.ts';
import { openWithDocx, resultRegion, tabPanel } from './support/app.ts';
import { expect, test } from './support/fixtures.ts';

/**
 * The export bar stays with the status line at the bottom of the screen, so
 * [ZIP으로 저장하기] is reachable without scrolling past a long result.
 */
test('[ZIP으로 저장하기] stays in the first screen with long results', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await openWithDocx(page);

  const saveZip = page.getByRole('button', { name: exportCopy.saveZip });
  await expect(saveZip).toBeVisible();

  // A result several screens tall, as a long document gives.
  await resultRegion(page).evaluate((region) => {
    const filler = document.createElement('div');
    filler.style.height = '3000px';
    filler.setAttribute('data-test-filler', '');
    region.append(filler);
  });
  await page.evaluate(() => window.scrollTo(0, 0));

  expect(await page.evaluate(() => window.scrollY)).toBe(0);

  const windowHeight = await page.evaluate(() => window.innerHeight);
  const box = await saveZip.boundingBox();
  expect(box).not.toBeNull();
  if (!box) return;
  // Zoom and device scale can round a pixel or two; the point is "inside the first screen".
  expect(box.y).toBeGreaterThanOrEqual(0);
  expect(box.y + box.height).toBeLessThanOrEqual(windowHeight);

  const bottom = await page.locator('[data-sticky-bottom]').boundingBox();
  expect(bottom).not.toBeNull();
  if (!bottom) return;
  expect(bottom.y + bottom.height).toBeLessThanOrEqual(windowHeight + 1);
  // The sticky container holds the export row and wraps the button.
  expect(bottom.y).toBeLessThanOrEqual(box.y);
  expect(box.y + box.height).toBeLessThanOrEqual(bottom.y + bottom.height + 1);

  // The status row is below the export row, as it was before the rows were
  // wrapped in one container.
  const sticky = page.locator('[data-sticky-bottom]');
  const status = await sticky.locator('[role="status"]').first().boundingBox();
  expect(status).not.toBeNull();
  if (!status) return;
  expect(status.y).toBeGreaterThanOrEqual(box.y + box.height);

  // Sticky is the point: the button stays in the first screen after scrolling
  // through the long result.
  await page.evaluate(() => window.scrollTo(0, 1500));
  expect(await page.evaluate(() => window.scrollY)).toBeGreaterThan(0);
  const scrolled = await saveZip.boundingBox();
  expect(scrolled).not.toBeNull();
  if (!scrolled) return;
  expect(scrolled.y).toBeGreaterThanOrEqual(0);
  expect(scrolled.y + scrolled.height).toBeLessThanOrEqual(windowHeight);
});

test('the export bar sits above the status row instead of covering it', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await openWithDocx(page);

  // A result several screens tall, as a long document gives, then scroll to
  // the end, where the sticky rows are pinned together.
  await resultRegion(page).evaluate((region) => {
    const filler = document.createElement('div');
    filler.style.height = '3000px';
    filler.setAttribute('data-test-filler', '');
    region.append(filler);
  });
  await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));

  const saveZip = page.getByRole('button', { name: exportCopy.saveZip });
  await expect(saveZip).toBeVisible();
  // The tab's own status row, outside the workspace's sticky block. The file
  // list keeps a hidden <p role="status"> mounted, so take the row by its
  // wrapper (data-tab-status) instead of the first status element.
  const status = tabPanel(page, tabLabels.extract).locator('[data-tab-status]');
  await expect(status).toBeVisible();

  const saved = await saveZip.boundingBox();
  const statusBox = await status.boundingBox();
  expect(saved).not.toBeNull();
  expect(statusBox).not.toBeNull();
  if (!saved || !statusBox) return;
  // No overlap: the button ends before the status text starts.
  expect(saved.y + saved.height).toBeLessThanOrEqual(statusBox.y);

  // The rows are still inside the screen, not pushed off by the lift.
  const windowHeight = await page.evaluate(() => window.innerHeight);
  expect(saved.y + saved.height).toBeLessThanOrEqual(windowHeight + 1);
  expect(statusBox.y + statusBox.height).toBeLessThanOrEqual(windowHeight + 1);

  // The tab sets --tab-status-height on its own root, and the sticky container
  // inherits it to lift itself above the status row. Read the inherited value
  // from the sticky block in the visible panel, as the CSS does.
  const sticky = tabPanel(page, tabLabels.extract).locator('[data-sticky-bottom]');
  const measured = await sticky.evaluate((element, name) => {
    return parseFloat(getComputedStyle(element).getPropertyValue(name));
  }, tabStatusHeight);
  expect(Number.isNaN(measured)).toBe(false);
  // Zoom and device scale can round a pixel; the point is that the lift
  // matches the row the sticky bar has to clear.
  expect(Math.abs(measured - statusBox.height)).toBeLessThanOrEqual(1);
});

test('the search tab renders no sticky bottom block', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await openWithDocx(page);

  const tabList = page.getByRole('tablist', { name: appCopy.tabListLabel });
  await tabList.getByRole('tab', { name: tabLabels.search }).click();

  // The search tab has neither an export bar nor a workspace status row. The
  // earlier tabs keep their panels mounted but hidden, so count only inside
  // the visible search panel.
  const panel = tabPanel(page, tabLabels.search);
  await expect(panel.locator('[data-sticky-bottom]')).toHaveCount(0);
  // Its own status line is still there and sticky.
  const status = panel.locator('[data-tab-status]');
  await expect(status).toBeVisible();
  expect(await status.evaluate((element) => getComputedStyle(element).position)).toBe('sticky');
});

test('sticky bottom rows give way on very short screens', async ({ page }) => {
  // Roughly 400% zoom on a 320px-wide phone: the rows must not cover the screen.
  await page.setViewportSize({ width: 320, height: 200 });
  await openWithDocx(page);

  const bottom = page.locator('[data-sticky-bottom]');
  await expect(bottom).toBeVisible();
  expect(await bottom.evaluate((element) => getComputedStyle(element).position)).toBe('static');

  const windowHeight = await page.evaluate(() => window.innerHeight);
  const box = await bottom.boundingBox();
  expect(box).not.toBeNull();
  if (!box) return;
  expect(box.height).toBeLessThanOrEqual(windowHeight);

  // Not sticky: the rows sit at the end of the content, so they leave the
  // first screen while the result scrolls, instead of covering it.
  await page.evaluate(() => window.scrollTo(0, 0));
  const atTop = await bottom.boundingBox();
  expect(atTop).not.toBeNull();
  if (!atTop) return;
  expect(atTop.y).toBeGreaterThanOrEqual(windowHeight);
});
