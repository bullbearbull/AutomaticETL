import AxeBuilder from '@axe-core/playwright';
import type { Page } from '@playwright/test';
import { expect } from './fixtures.ts';

const WCAG_TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'];

/**
 * Waits until the running transitions end: halfway through one, a button's
 * colors are a mix that axe would measure. Endless ones (a spinner) are left.
 */
async function waitForTransitions(page: Page): Promise<void> {
  await page.evaluate(async () => {
    const ending = document
      .getAnimations()
      .filter(
        (animation) =>
          animation.playState === 'running' &&
          animation.effect?.getComputedTiming().endTime !== Infinity,
      );
    await Promise.allSettled(ending.map((animation) => animation.finished));
  });
}

/**
 * While a button waits, React Aria reads it out through a hidden element that
 * points at the button. The element stays for a few seconds, also when the
 * button is gone by then, and axe would miss its name.
 */
const SPOKEN = '[data-live-announcer] [role="img"]';

/** Runs axe on the whole page and expects no violations, listing any it finds by rule and element. */
export async function expectNoAxeViolations(page: Page): Promise<void> {
  await waitForTransitions(page);
  const results = await new AxeBuilder({ page }).withTags(WCAG_TAGS).exclude(SPOKEN).analyze();
  const found = results.violations.map((violation) => ({
    rule: violation.id,
    impact: violation.impact,
    help: violation.help,
    targets: violation.nodes.map((node) => node.target.join(' ')),
  }));
  expect(found).toEqual([]);
}
