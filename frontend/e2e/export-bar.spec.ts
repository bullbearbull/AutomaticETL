import { exportCopy } from '../src/features/extract/copy.ts';
import { openWithDocx, resultRegion } from './support/app.ts';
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
  expect(bottom.y).toBeGreaterThan(box.y);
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
  // Not sticky, so it shrinks with the content and leaves the screen room to
  // scroll instead of covering it.
  expect(box.height).toBeLessThan(windowHeight / 2);
});
