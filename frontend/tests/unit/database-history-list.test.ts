import assert from 'node:assert/strict';
import { describe, test } from 'node:test';
import {
  announceFor,
  appliedPeriodText,
  applyServerPin,
  baselineTotalBytes,
  decidePin,
  fileHistoryRows,
  groupsOf,
  pinnedIdOf,
  pinnedStateFor,
  pickBaseline,
  resolveBaseline,
  serverIdsOf,
  versionOrdinal,
  type ListHistory,
  type ListingHistoryVersion,
} from '../../src/features/database/historyList.ts';
import { pickHistoryVersion, type HistoryState } from '../../src/features/database/history.ts';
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

  test('clicking an unsaved row of a pinned name leaves the pin in place', () => {
    // v1 is pinned; the screen also holds a file the server has not kept yet.
    // Its box asks for "off", but it names no server version, so the press must
    // not be read as an unpin of the name.
    const pinned = state({ 'report.csv': 'v1' });
    const press = decidePin(pinned, { name: 'report.csv', serverId: null, next: false });
    assert.equal(press.type, 'inert');
    assert.equal(pinnedIdOf(pinned, 'report.csv'), 'v1');
  });

  test('a press whose state the server already holds changes nothing', () => {
    const current = state({ 'report.csv': 'srv-a' });
    assert.equal(decidePin(current, { name: 'report.csv', serverId: 'srv-a', next: true }).type, 'inert');
    assert.equal(decidePin(state(), { name: 'report.csv', serverId: 'srv-a', next: false }).type, 'inert');
  });

  test('two spellings of one name share the pin', () => {
    const nfd = 'report.csv'.normalize('NFD');
    const pins = pinnedStateFor(state({}, ), 'report.csv', 'srv-a');
    assert.equal(pinnedIdOf(pins, nfd), 'srv-a');
    assert.deepEqual(pinnedStateFor(pins, nfd, null).pins, {});
  });

  test('an NFD name shares the pin, so the box, the row and the request pick the same version', () => {
    const nfc = 'résumé.csv';
    const nfd = nfc.normalize('NFD');
    assert.notEqual(nfd, nfc);
    const files = [
      file('a', nfd, 100, { serverId: 'srv-a' }),
      file('b', nfc, 300, { serverId: 'srv-b' }),
    ];

    // Set the earlier version, pressed from the row named in NFC.
    const press = decidePin(state(), { name: nfc, serverId: 'srv-a', next: true });
    assert.equal(press.type, 'pin');
    const afterPress = press.type === 'pin' ? press.nextState : state();

    // The box that is on, the row's baseline, and the version analyze sends
    // are all the earlier version.
    const rows = fileHistoryRows(files, afterPress, NO_LISTING, null, 0);
    assert.equal(rows[0]?.versions.find((version) => version.isSet)?.id, 'srv-a');
    assert.equal(rows[0]?.versions.find((version) => version.isBaseline)?.id, 'srv-a');
    assert.deepEqual(
      pickHistoryVersion(files, afterPress).map((entry) => entry.serverVersionId),
      ['srv-a'],
    );

    // A press from the other spelling finds and clears the same pin.
    assert.equal(pinnedIdOf(afterPress, nfd), 'srv-a');
    assert.deepEqual(pinnedStateFor(afterPress, nfd, null).pins, {});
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

  test('the server answer applies to the pins captured at press time, not to a later state', () => {
    // The press happened while a.csv was pinned; that pin was then removed.
    const before = state({ 'a.csv': 'v1' });
    const now = state({});
    const answer = applyServerPin(before, 'b.csv', 'v2');
    assert.deepEqual(answer.pins, { 'a.csv': 'v1', 'b.csv': 'v2' });
    // Reading the current pins instead of `before` would put only b.csv in.
    assert.notDeepEqual(answer.pins, applyServerPin(now, 'b.csv', 'v2').pins);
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
