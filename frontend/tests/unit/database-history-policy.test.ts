import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { databaseReducer, initialDatabaseState } from '../../src/features/database/state.ts';
import {
  baselineTotalBytes,
  fileHistoryRows,
  pickBaseline,
} from '../../src/features/database/historyList.ts';
import type { HistoryState } from '../../src/lib/historyList.ts';

/**
 * The settings tab and the DB tab are wired together by reading each other's
 * values: a change to one without the other leaves the rows on the old
 * baseline. These checks fail when the connection is reverted, not only when
 * the values are written.
 */

/** Two versions of one name on the DB tab, the first inserted first. */
function twoVersions() {
  const first = new File(['id,name\n1,first\n'], 'report.csv', { type: 'text/csv' });
  const second = new File(['id,name\n1,updated\n'], 'report.csv', { type: 'text/csv' });
  const state = databaseReducer(initialDatabaseState, {
    type: 'mergeFiles',
    items: [
      { id: 'f1', file: first, name: 'report.csv', size: first.size, insertedAt: 1_000, source: 'memory' },
      { id: 'f2', file: second, name: 'report.csv', size: second.size, insertedAt: 2_000, source: 'memory' },
    ],
  });
  return state.files;
}

/** Which of the two versions ("first" or "second") the DB tab would send for the name. */
function baselineName(state: HistoryState): string {
  const picked = pickBaseline(twoVersions(), state);
  assert.equal(picked.length, 1);
  return picked[0]?.insertedAt === 1_000 ? 'first' : 'second';
}

/** The row the DB tab draws for the name, with the baseline it marks. */
function markedBaselineRow(state: HistoryState) {
  const rows = fileHistoryRows(twoVersions(), state, [], null, 0);
  assert.equal(rows.length, 1);
  return rows[0];
}

test('the default and the saved oldest value pick the first version on the DB tab', () => {
  assert.equal(baselineName({ policy: 'latest', pins: {} }), 'second');
  assert.equal(baselineName({ policy: 'oldest', pins: {} }), 'first');
  // The total size follows the same pick, so the limit check agrees.
  assert.ok(baselineTotalBytes(twoVersions(), { policy: 'oldest', pins: {} }) > 0);
});

test('a pin keeps its version whatever the same-name value says', () => {
  const pinned: HistoryState = { policy: 'latest', pins: { 'report.csv': 'f1' } };
  assert.equal(baselineName(pinned), 'first');
  assert.equal(baselineName({ ...pinned, policy: 'oldest' }), 'first');
});

test('the DB tab reads the policy from the stored list it was handed', () => {
  // `historyRef` is filled from `GET /api/history` and from the settings tab's
  // event; the row's baseline comes from `state.policy` of that same value.
  const row = markedBaselineRow({ policy: 'oldest', pins: {} });
  assert.notEqual(row, undefined);
  assert.equal(row?.baselineIsLatest, false);
  assert.equal(markedBaselineRow({ policy: 'latest', pins: {} })?.baselineIsLatest, true);
});

const databaseTab = readFileSync(
  new URL('../../src/features/database/DatabaseTab.tsx', import.meta.url),
  'utf8',
);
const settingsTab = readFileSync(
  new URL('../../src/features/settings/SettingsTab.tsx', import.meta.url),
  'utf8',
);
const settingsApi = readFileSync(
  new URL('../../src/features/settings/api.ts', import.meta.url),
  'utf8',
);

/** The text from `start` to `end` in `source`; both markers must be present. */
function slice(source: string, start: string, end: string): string {
  const from = source.indexOf(start);
  const to = source.indexOf(end, from + start.length);
  assert.ok(from !== -1 && to > from, `${start} sits before ${end}`);
  return source.slice(from, to);
}

/** The body of the same-name event listener the settings tab's value arrives on. */
function eventListener(source: string): string {
  const start = source.indexOf('const onPicked = (event: Event)');
  assert.ok(start !== -1, 'the DB tab listens for the saved value');
  const opening = source.indexOf('{', source.indexOf('=>', start));
  const end = source.indexOf('};', opening);
  assert.ok(end > opening, 'the listener closes');
  return source.slice(start, end);
}

test('the settings tab saves the value to the server and reads it back', () => {
  assert.match(settingsApi, /postJson<unknown>\('\/api\/history\/policy', \{ policy \}/);
  assert.match(settingsApi, /getJson<unknown>\('\/api\/history'/);
  const section = slice(settingsTab, 'function usePolicyLoad', 'function toAppError');
  assert.match(section, /fetchHistoryPolicy\(/, 'the saved value is read on open');
  assert.match(section, /saveHistoryPolicy\(wanted\)/, 'a press saves the chosen value');
});

test('a saved value tells the DB tab, and the DB tab lists it again', () => {
  assert.match(settingsTab, /announcePickedPolicy\(kept\)/);
  const listener = eventListener(databaseTab);
  assert.match(listener, /pickedPolicyFrom\(event\)/, 'the event carries the new value');
  assert.match(listener, /listingWorkRef\.current = refreshHistoryBaseline/);
  const refresh = slice(databaseTab, 'const refreshHistoryBaseline = () =>', 'const pushHistoryFiles');
  assert.match(refresh, /applyPolicy\(wanted\)/, 'the tab state takes the saved value');
  assert.match(refresh, /applyPolicy\(listing\.policy\)/, 'or the value the server reports');
  // Only the policy changes, on the history as it is when the answer arrives,
  // so a pin set while the read was in flight stays.
  const apply = slice(refresh, 'const applyPolicy', 'void fetchDatabaseHistoryListing');
  assert.match(apply, /const before = historyRef\.current;/);
  assert.match(apply, /\{ \.\.\.before, policy \}/);
  assert.match(apply, /baselineIdsChanged\(stateRef\.current\.files, before, settled\)/);
  assert.match(refresh, /fetchDatabaseHistoryListing\(/, 'and the stored value is read again');
});

test('a refused save shows the reason and switches the choice off', () => {
  const section = slice(settingsTab, 'function usePolicySave', 'function policyLabel');
  // StrictMode runs the setup twice: the second setup must reopen the hook,
  // or every answer after the first mount is ignored.
  assert.match(section, /closed\.current = false;/);
  assert.match(section, /revertedPolicy\(/, 'a refused save changes the section');
  assert.match(settingsTab, /saveFailed \? <ErrorNotice/);
  assert.match(settingsTab, /isDisabled=\{model\.state === null \|\| model\.unavailable/);
});
