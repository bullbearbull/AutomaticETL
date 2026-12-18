/**
 * The `test` every spec uses. Two guards run around each test:
 *
 * - CSP: a `securitypolicyviolation` listener, installed before any page
 *   script runs, must collect nothing.
 * - Network: every request the page makes stays on the local server
 *   (`data:` and `blob:` URLs are allowed).
 *
 * Tests read `requests` to check which URLs the page asked for.
 *
 * Each test also starts with an empty history folder and the default
 * same-name baseline, so nothing an earlier test stored or chose shows up in
 * this one.
 */
import { test as base, expect } from '@playwright/test';
import type { Dialog } from '@playwright/test';
import { ORIGIN } from './server.ts';

export interface CspViolation {
  directive: string;
  blockedURI: string;
  sourceFile: string;
}

export interface PageLog {
  /** Every URL the page requested, in order. */
  requests: string[];
  cspViolations: CspViolation[];
}

function isLocal(url: string): boolean {
  return url.startsWith(`${ORIGIN}/`) || url.startsWith('data:') || url.startsWith('blob:');
}

export const test = base.extend<{ pageLog: PageLog }>({
  pageLog: [
    async ({ page, request }, use) => {
      // The `request` context sends the same token header as the page; the
      // server refuses a call without it, so a non-2xx here fails the test.
      const response = await request.post('/api/history/delete-all', { data: {} });
      if (!response.ok()) {
        throw new Error(`history delete-all failed: ${response.status()} ${await response.text()}`);
      }
      // Deleting the files keeps the same-name baseline setting, so it goes
      // back to the server default (`latest`) as well.
      const policy = await request.post('/api/history/policy', { data: { policy: 'latest' } });
      if (!policy.ok()) {
        throw new Error(`history policy reset failed: ${policy.status()} ${await policy.text()}`);
      }

      const log: PageLog = { requests: [], cspViolations: [] };
      page.on('request', (request) => log.requests.push(request.url()));
      // The screen asks before it leaves while it holds a result, and a
      // dialog nobody answers stops the page for the rest of the test. A test
      // that checks the confirmation opens its own page instead.
      const answerLeave = (dialog: Dialog) => {
        if (dialog.type() === 'beforeunload') void dialog.accept();
      };
      page.on('dialog', answerLeave);
      await page.exposeFunction('__reportCspViolation', (violation: CspViolation) => {
        log.cspViolations.push(violation);
      });
      await page.addInitScript(() => {
        document.addEventListener('securitypolicyviolation', (event) => {
          const report = (window as unknown as { __reportCspViolation: (v: unknown) => void }).__reportCspViolation;
          report({ directive: event.violatedDirective, blockedURI: event.blockedURI, sourceFile: event.sourceFile });
        });
      });

      await use(log);

      page.off('dialog', answerLeave);
      expect(log.cspViolations, 'Content-Security-Policy violations').toEqual([]);
      expect(log.requests.filter((url) => !isLocal(url)), 'requests that left the local server').toEqual([]);
    },
    { auto: true },
  ],
});

export { expect };
