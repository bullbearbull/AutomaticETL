import assert from 'node:assert/strict';
import { describe, test } from 'node:test';
import {
  baselineTotalBytes,
  fileHistoryRows,
  pickBaseline,
  serverIdsOf,
} from '../../src/features/database/historyList.ts';
import {
  announceFor,
  appliedPeriodText,
  applyServerPin,
  decidePin,
  groupsOf,
  pinnedIdOf,
  pinnedStateFor,
  resolveBaseline,
  versionOrdinal,
  type HistoryState,
  type ListHistory,
  type ListingHistoryVersion,
  pinsAfterListing,
  sendPinPress,
  serverPinOf,
} from '../../src/lib/historyList.ts';
import { fileHistoryCopy } from '../../src/copy/fileHistory.ts';
import { formatInsertDate } from '../../src/lib/fileHistory.ts';
import type { DatabaseFileItemWithHistory } from '../../src/features/database/state.ts';
import { removeVersion, setPinned } from '../../src/lib/fileHistory.ts';

function csv(name: string, rows: string): File {
  return new File([`id,name\n${rows}`], name, { type: 'text/csv' });
}

/** One on-screen file; `serverVersionId` marks a version the server kept. */
function file(
  id: string,
  name: string,
  insertedAt: number,
  options: { serverId?: string; rows?: string } = {},
): DatabaseFileItemWithHistory {
  const content = csv(name, options.rows ?? id);
  return {
    id,
    file: content,
    name,
    size: content.size,
    insertedAt,
    source: options.serverId === undefined ? 'memory' : 'server',
    ...(options.serverId === undefined ? {} : { serverVersionId: options.serverId }),
  };
}

function state(pins: Record<string, string> = {}, policy: 'latest' | 'oldest' = 'latest'): HistoryState {
  return { policy, pins };
}

const NO_LISTING: ListingHistoryVersion[] = [];

describe('the remove buttons of one name can be told apart', () => {
  test('every version names its remove button with its own insert time', () => {
    const rows = fileHistoryRows(
      [file('a', 'report.csv', 100), file('b', 'report.csv', 300)],
      state(),
      NO_LISTING,
      null,
      0,
    );
    assert.deepEqual(
      rows[0]?.versions.map((version) => version.removeLabel),
      [300, 100].map((insertedAt) => fileHistoryCopy.removeLabel('report.csv', formatInsertDate(insertedAt))),
    );
  });
});

describe('the file list shows one row per name with the baseline version', () => {
  test('the baseline is the newest version by default, and the name has one row', () => {
    const rows = fileHistoryRows(
      [file('a', 'report.csv', 100), file('b', 'report.csv', 300), file('c', 'orders.csv', 200)],
      state(),
      NO_LISTING,
      null,
      0,
    );
    assert.equal(rows.length, 2);
    assert.equal(rows[0]?.name, 'report.csv');
    // Newest first inside the row, and the newest is the shown baseline.
    assert.deepEqual(
      rows[0]?.versions.map((version) => version.id),
      ['b', 'a'],
    );
    assert.equal(rows[0]?.versions[0]?.isBaseline, true);
    assert.equal(rows[0]?.baselineIsLatest, true);
    assert.equal(rows[1]?.name, 'orders.csv');
  });

  test('the tab default Oldest shows the oldest version and drops the latest tag', () => {
    const rows = fileHistoryRows(
      [file('a', 'report.csv', 100), file('b', 'report.csv', 300)],
      state({}, 'oldest'),
      NO_LISTING,
      null,
      0,
    );
    assert.equal(rows[0]?.versions[0]?.isBaseline, false);
    assert.equal(rows[0]?.versions[1]?.isBaseline, true);
    assert.equal(rows[0]?.baselineIsLatest, false);
  });

  test('the insert time is the shared format and the applied period comes from the listing', () => {
    const rows = fileHistoryRows(
      [file('a', 'report.csv', Date.UTC(2026, 0, 2, 3, 4, 5, 6))],
      state(),
      [
        {
          versionId: 'a',
          name: 'report.csv',
          insertDateMs: Date.UTC(2026, 0, 2, 3, 4, 5, 6),
          effectiveStartDate: '2026-01-02',
          effectiveEndDate: '2026-01-09',
        },
      ],
      null,
      0,
    );
    assert.match(rows[0]?.baselineDateText ?? '', /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3}$/);
    assert.equal(rows[0]?.versions[0]?.periodText, '쓰는 기간: 2026-01-02 ~ 2026-01-09');
  });

  test('a version without server dates says the period is not set yet', () => {
    assert.equal(
      appliedPeriodText({ id: 'a', name: 'a.csv', insertedAt: 1 }),
      '쓰는 기간: 아직 없어요',
    );
    assert.equal(
      appliedPeriodText({ id: 'a', name: 'a.csv', insertedAt: 1, effectiveStartDate: '2026-01-02' }),
      '쓰는 기간: 2026-01-02부터',
    );
  });

  test('the open end of the server is not shown as a date', () => {
    const version = { id: 'a', name: 'a.csv', insertedAt: 1, effectiveStartDate: '2026-01-02' };
    assert.equal(
      appliedPeriodText({ ...version, effectiveEndDate: '2999-12-31' }),
      '쓰는 기간: 2026-01-02 ~ 끝나는 날 없음',
    );
  });

  test('a version replaced on its own first day says so instead of ending before it starts', () => {
    const version = { id: 'a', name: 'a.csv', insertedAt: 1, effectiveStartDate: '2026-01-02' };
    assert.equal(appliedPeriodText({ ...version, effectiveEndDate: '2026-01-01' }), fileHistoryCopy.appliedReplaced);
    // A version used for exactly one day keeps both dates.
    assert.equal(
      appliedPeriodText({ ...version, effectiveEndDate: '2026-01-02' }),
      '쓰는 기간: 2026-01-02 ~ 2026-01-02',
    );
  });

  test('a version the listing knows but the screen does not hold is not listed', () => {
    const rows = fileHistoryRows([file('a', 'report.csv', 100)], state(), [
      { versionId: 'gone', name: 'report.csv', insertDateMs: 50 },
    ], null, 0);
    assert.deepEqual(
      rows[0]?.versions.map((version) => version.id),
      ['a'],
    );
  });

  test('an empty list has no rows and totals zero bytes', () => {
    assert.deepEqual(fileHistoryRows([], state(), NO_LISTING, null, 0), []);
    assert.equal(baselineTotalBytes([], state()), 0);
  });
});

describe('the Set box pins one version per name', () => {
  test('a Set press pins the pressed version and unpins when pressed again', () => {
    const files = [
      file('a', 'report.csv', 100, { serverId: 'srv-a' }),
      file('b', 'report.csv', 300, { serverId: 'srv-b' }),
    ];

    const pinned = decidePin(state(), { name: 'report.csv', serverId: 'srv-a', next: true });
    assert.equal(pinned.type, 'pin');
    assert.equal(pinned.type === 'pin' ? pinned.versionId : undefined, 'srv-a');
    const afterPin = pinned.type === 'pin' ? pinned.nextState : state();
    assert.equal(pinnedIdOf(afterPin, 'report.csv'), 'srv-a');

    // The pinned version is the row's baseline, so analyze sends the old one.
    // A saved version's model id is the server id.
    const rows = fileHistoryRows(files, afterPin, NO_LISTING, null, 0);
    assert.equal(rows[0]?.versions.find((version) => version.isSet)?.id, 'srv-a');
    assert.equal(rows[0]?.versions.find((version) => version.isBaseline)?.id, 'srv-a');

    const unpinned = decidePin(afterPin, { name: 'report.csv', serverId: 'srv-a', next: false });
    assert.equal(unpinned.type, 'pin');
    assert.equal(unpinned.type === 'pin' ? unpinned.versionId : undefined, null);
    assert.equal(
      pinnedIdOf(unpinned.type === 'pin' ? unpinned.nextState : afterPin, 'report.csv'),
      null,
    );
  });

  test('pressing Set on another version replaces the pin, so one name keeps one Set', () => {
    const first = decidePin(state(), { name: 'report.csv', serverId: 'srv-a', next: true });
    const second = decidePin(first.type === 'pin' ? first.nextState : state(), {
      name: 'report.csv',
      serverId: 'srv-b',
      next: true,
    });
    const pins = second.type === 'pin' ? second.nextState.pins : {};
    assert.deepEqual(Object.values(pins), ['srv-b']);
  });

  test('a version with no server id cannot be set', () => {
    const press = decidePin(state(), { name: 'report.csv', serverId: null, next: true });
    assert.equal(press.type, 'inert');
    assert.equal(press.type === 'inert' ? press.versionId : 'x', null);
  });

  test('an unsaved row pressed while a name is pinned keeps the pin', () => {
    // The unsaved row has no server id, so the press can only be inert: it
    // must not fall through to the unpin path and clear the v1 pin.
    const pinned = state({ 'report.csv': 'srv-v1' });
    const press = decidePin(pinned, { name: 'report.csv', serverId: null, next: false });
    assert.equal(press.type, 'inert');
    assert.equal(press.type === 'inert' ? press.versionId : null, null);
    assert.equal(pinnedIdOf(pinned, 'report.csv'), 'srv-v1');
  });

  test('a press whose state the server already holds changes nothing', () => {
    const current = state({ 'report.csv': 'srv-a' });
    assert.equal(decidePin(current, { name: 'report.csv', serverId: 'srv-a', next: true }).type, 'inert');
    assert.equal(decidePin(state(), { name: 'report.csv', serverId: 'srv-a', next: false }).type, 'inert');
  });

  test('two spellings of one name share the pin', () => {
    // An ASCII name has one spelling only, so use a Korean name whose NFD form
    // differs from its NFC form.
    const nfc = '보고서.csv'.normalize('NFC');
    const nfd = '보고서.csv'.normalize('NFD');
    assert.notEqual(nfd, nfc);
    const pins = pinnedStateFor(state(), nfc, 'srv-a');
    assert.equal(pinnedIdOf(pins, nfd), 'srv-a');
    assert.deepEqual(pinnedStateFor(pins, nfd, null).pins, {});

    // A pin the listing reported under the NFD spelling is replaced, not kept
    // beside the new one, so the name still has exactly one pin.
    const listed = state({ [nfd]: 'srv-a' });
    assert.deepEqual(pinnedStateFor(listed, nfc, 'srv-b').pins, { [nfc]: 'srv-b' });
    assert.deepEqual(pinnedStateFor(listed, nfc, null).pins, {});
  });

  test('a pin on a decomposed (NFD) name picks the same row baseline and sent version', () => {
    // macOS sends Korean file names decomposed; the server keeps the spelling
    // it was given. Setting a version and reading it back must stay one pin.
    const nfd = '보고서.csv'.normalize('NFD');
    const nfc = '보고서.csv'.normalize('NFC');
    assert.notEqual(nfd, nfc);
    const files = [
      file('a', nfd, 100, { serverId: 'srv-a' }),
      file('b', nfd, 300, { serverId: 'srv-b' }),
    ];

    // Setting: the pin is stored under the NFC key.
    const pinned = decidePin(state(), { name: nfd, serverId: 'srv-a', next: true });
    assert.equal(pinned.type, 'pin');
    const afterPin = pinned.type === 'pin' ? pinned.nextState : state();
    assert.deepEqual(afterPin.pins, { [nfc]: 'srv-a' });

    // Reading back: the row, the Set box and the total agree with analyze,
    // which normalizes the same pins (`historyFromFiles`).
    const rows = fileHistoryRows(files, afterPin, NO_LISTING, null, 0);
    assert.equal(rows[0]?.versions.find((version) => version.isBaseline)?.id, 'srv-a');
    assert.equal(rows[0]?.versions.find((version) => version.isSet)?.id, 'srv-a');
    assert.deepEqual(
      pickBaseline(files, afterPin).map((entry) => entry.id),
      ['a'],
    );
    assert.equal(baselineTotalBytes(files, afterPin), files[0]?.size);

    // A pin the listing reports under the decomposed spelling finds the row too.
    const fromListing = state({ [nfd]: 'srv-a' });
    assert.equal(
      fileHistoryRows(files, fromListing, NO_LISTING, null, 0)[0]?.versions.find(
        (version) => version.isBaseline,
      )?.id,
      'srv-a',
    );
    assert.equal(pinnedIdOf(fromListing, nfc), 'srv-a');
  });

  test('a failed press leaves the pins as they were, so the box goes back', () => {
    // The tab only updates its pins from the server answer; a refusal keeps
    // this state, and the row still shows the old baseline.
    const before = state({ 'report.csv': 'srv-a' });
    const rows = fileHistoryRows(
      [
        file('a', 'report.csv', 100, { serverId: 'srv-a' }),
        file('b', 'report.csv', 300, { serverId: 'srv-b' }),
      ],
      before,
      NO_LISTING,
      null,
      0,
    );
    assert.equal(rows[0]?.versions.find((version) => version.isSet)?.id, 'srv-a');
    assert.equal(rows[0]?.versions.find((version) => version.isBaseline)?.id, 'srv-a');
  });
});

describe('removing the pinned version unpins the name (shared model rule)', () => {
  test('the shared model drops the pin with its version and the row falls back', () => {
    const history = {
      versions: [
        { id: 'a', name: 'report.csv', insertedAt: 100, file: csv('report.csv', 'a') },
        { id: 'b', name: 'report.csv', insertedAt: 300, file: csv('report.csv', 'b') },
      ],
      pinned: {} as Record<string, string>,
    };
    const pinned = setPinned(history, 'a', 'report.csv');
    assert.equal(pinned.pinned['report.csv'], 'a');
    const after = removeVersion(pinned, 'a');
    assert.deepEqual(after.pinned, {});
    assert.deepEqual(
      after.versions.map((version) => version.id),
      ['b'],
    );
  });

  test('a pin for a version the screen no longer holds is ignored, so the default shows', () => {
    const rows = fileHistoryRows(
      [file('a', 'report.csv', 100, { serverId: 'srv-a' }), file('b', 'report.csv', 300, { serverId: 'srv-b' })],
      state({ 'report.csv': 'srv-removed' }),
      NO_LISTING,
      null,
      0,
    );
    assert.equal(rows[0]?.versions.some((version) => version.isSet), false);
    assert.equal(rows[0]?.versions.find((version) => version.isBaseline)?.id, 'srv-b');
  });
});

describe('the baseline the list shows is the one analyze sends', () => {
  test('pickBaseline returns the pinned version, then the tab default', () => {
    const files = [
      file('a', 'report.csv', 100, { serverId: 'srv-a' }),
      file('b', 'report.csv', 300, { serverId: 'srv-b' }),
    ];
    assert.deepEqual(
      pickBaseline(files, state()).map((entry) => entry.id),
      ['b'],
    );
    assert.deepEqual(
      pickBaseline(files, state({ 'report.csv': 'srv-a' })).map((entry) => entry.id),
      ['a'],
    );
    assert.deepEqual(
      pickBaseline(files, state({}, 'oldest')).map((entry) => entry.id),
      ['a'],
    );
  });

  test('the total size counts one version per name', () => {
    const files = [
      file('a', 'report.csv', 100, { rows: 'a' }),
      file('b', 'report.csv', 300, { rows: 'bbbb' }),
    ];
    assert.equal(baselineTotalBytes(files, state()), files[1]?.size);
  });

  test('resolution and ordinal follow the grouping', () => {
    const history: ListHistory = {
      versions: [
        { id: 'a', name: 'report.csv', insertedAt: 100 },
        { id: 'b', name: 'report.csv', insertedAt: 300 },
      ],
      pinned: {},
    };
    const groups = groupsOf(history);
    assert.equal(groups.length, 1);
    assert.equal(groups[0]?.latestId, 'b');
    assert.equal(groups[0]?.oldestId, 'a');
    assert.equal(resolveBaseline(history, 'report.csv', 'latest')?.id, 'b');
    assert.equal(resolveBaseline(history, 'report.csv', 'oldest')?.id, 'a');
    assert.equal(resolveBaseline(history, 'missing.csv', 'latest'), null);
    assert.equal(versionOrdinal(groups[0]?.versions ?? [], 'a'), 1);
    assert.equal(versionOrdinal(groups[0]?.versions ?? [], 'zzz'), -1);
  });

  test('only a saved file has a server version id to pin', () => {
    const ids = serverIdsOf(
      [
        file('screen', 'report.csv', 100),
        file('saved', 'report.csv', 200, { serverId: 'srv-b' }),
      ],
      [{ versionId: 'srv-old', name: 'report.csv', insertDateMs: 50 }],
    );
    // Model ids are the server ids of saved files, so `saved` is keyed by 'srv-b'.
    assert.equal(ids.get('screen'), undefined);
    assert.equal(ids.get('srv-b'), 'srv-b');
    assert.equal(ids.get('srv-old'), 'srv-old');
  });
});

describe('the server answer and the spoken text', () => {
  test('applyServerPin keeps one pin per name from the server answer', () => {
    const before = state({ 'report.csv': 'srv-a' });
    assert.deepEqual(applyServerPin(before, 'report.csv', 'srv-b').pins, { 'report.csv': 'srv-b' });
    assert.deepEqual(applyServerPin(before, 'report.csv', null).pins, {});
    // Another name's pin is untouched.
    const two = state({ 'a.csv': 'v1', 'b.csv': 'v2' });
    assert.deepEqual(applyServerPin(two, 'b.csv', null).pins, { 'a.csv': 'v1' });
  });

  test('applyServerPin keeps a change another action made while the press waited', () => {
    // The press for report.csv started with only that pin. While it waited,
    // a version of orders.csv left the list and its pin was cleared.
    const before = state({ 'report.csv': 'srv-a', 'orders.csv': 'srv-o' });
    const atAnswer = pinnedStateFor(before, 'orders.csv', null);
    assert.deepEqual(applyServerPin(atAnswer, 'report.csv', 'srv-b').pins, {
      'report.csv': 'srv-b',
    });
    // Applying to the snapshot would have put the removed pin back.
    assert.deepEqual(applyServerPin(before, 'report.csv', 'srv-b').pins, {
      'orders.csv': 'srv-o',
      'report.csv': 'srv-b',
    });
  });

  test('announceFor names the latest version and the pinned baseline', () => {
    assert.equal(announceFor({ kind: 'latest', name: 'report.csv' }), 'report.csv는 가장 최근에 넣은 버전이에요');
    assert.equal(
      announceFor({ kind: 'pin', name: 'report.csv', set: true }),
      'report.csv를 기준 버전으로 골랐어요',
    );
    assert.equal(
      announceFor({ kind: 'pin', name: 'report.csv', set: false }),
      'report.csv는 기준 버전을 풀고 기본 버전을 다시 써요',
    );
  });
});

describe('a stored list that arrives after a Set answer', () => {
  const answered: HistoryState = { policy: 'latest', pins: { '보고서.csv': 'v-new' } };

  test('the name a newer Set answer pinned keeps that pin', () => {
    // The list was asked for before the Set answer, so it still names the old pin.
    const pins = pinsAfterListing({ '보고서.csv': 'v-old' }, answered, new Set(['보고서.csv']));
    assert.deepEqual(pins, { '보고서.csv': 'v-new' });
  });

  test('the name a newer Set answer cleared stays cleared', () => {
    const cleared: HistoryState = { policy: 'latest', pins: {} };
    const pins = pinsAfterListing({ '보고서.csv': 'v-old' }, cleared, new Set(['보고서.csv']));
    assert.deepEqual(pins, {});
  });

  test('every other name takes the pin the list reports', () => {
    const pins = pinsAfterListing(
      { '보고서.csv': 'v-old', 'orders.csv': 'o-2' },
      { policy: 'latest', pins: { '보고서.csv': 'v-new', 'orders.csv': 'o-1' } },
      new Set(['보고서.csv']),
    );
    assert.deepEqual(pins, { '보고서.csv': 'v-new', 'orders.csv': 'o-2' });
  });

  test('with no newer answer the list wins for every name', () => {
    const pins = pinsAfterListing({ '보고서.csv': 'v-old' }, answered, new Set());
    assert.deepEqual(pins, { '보고서.csv': 'v-old' });
  });

  test('two spellings of the pressed name are the same name', () => {
    const nfd = '보고서.csv'.normalize('NFD');
    assert.notEqual(nfd, '보고서.csv');
    const pins = pinsAfterListing({ [nfd]: 'v-old' }, answered, new Set([nfd]));
    assert.deepEqual(pins, { '보고서.csv': 'v-new' });
  });
});

describe('a Set press when another window changed the pin', () => {
  type Listing = { names: Array<{ name: string; pinned: string | null }> };
  function deps(listing: Listing) {
    const pinned: Array<{ name: string; versionId: string | null }> = [];
    let listed = 0;
    return {
      pinned,
      listed: () => listed,
      deps: {
        list: async () => {
          listed += 1;
          return listing;
        },
        pin: async (request: { name: string; versionId: string | null }) => {
          pinned.push(request);
          return { pinned: request.versionId };
        },
      },
    };
  }

  test('an unpin is not sent when the server pins another version than the one shown', async () => {
    const other = { names: [{ name: 'report.csv', pinned: 'v-other' }] };
    const run = deps(other);
    const outcome = await sendPinPress({ name: 'report.csv', versionId: null, shown: 'v-mine' }, run.deps);
    assert.deepEqual(outcome, { kind: 'changed', listing: other });
    assert.deepEqual(run.pinned, []);
  });

  test('an unpin is sent when the server still pins the version shown', async () => {
    const run = deps({ names: [{ name: 'report.csv', pinned: 'v-mine' }] });
    const outcome = await sendPinPress({ name: 'report.csv', versionId: null, shown: 'v-mine' }, run.deps);
    assert.deepEqual(outcome, { kind: 'answer', pinned: null });
    assert.deepEqual(run.pinned, [{ name: 'report.csv', versionId: null }]);
  });

  test('an unpin is not sent when another window already cleared the pin', async () => {
    const cleared = { names: [{ name: 'report.csv', pinned: null }] };
    const run = deps(cleared);
    const outcome = await sendPinPress({ name: 'report.csv', versionId: null, shown: 'v-mine' }, run.deps);
    assert.equal(outcome.kind, 'changed');
    assert.deepEqual(run.pinned, []);
  });

  test('a pin is sent without reading the list first', async () => {
    const run = deps({ names: [] });
    const outcome = await sendPinPress({ name: 'report.csv', versionId: 'v-2', shown: null }, run.deps);
    assert.deepEqual(outcome, { kind: 'answer', pinned: 'v-2' });
    assert.equal(run.listed(), 0);
  });

  test('the server pin is found for either spelling of the name', () => {
    const nfd = '보고서.csv'.normalize('NFD');
    assert.equal(serverPinOf({ names: [{ name: nfd, pinned: 'v-1' }] }, '보고서.csv'), 'v-1');
    assert.equal(serverPinOf({ names: [] }, '보고서.csv'), null);
  });
});
