import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  addVersions,
  formatInsertDate,
  groupByName,
  nameKey,
  removeVersion,
  resolveAll,
  resolveVersion,
  setPinned,
  type FileHistory,
  type FileVersion,
} from '../../src/lib/fileHistory.ts';

const T0 = 1_700_000_000_000;

function version(id: string, name: string, offsetMs: number): FileVersion {
  const file = new File([id], name, { type: 'text/plain' });
  return { id, name, insertedAt: T0 + offsetMs, file };
}

function emptyHistory(): FileHistory {
  return { versions: [], pinned: {} };
}

function historyOf(...items: FileVersion[]): FileHistory {
  return addVersions(emptyHistory(), items);
}

function ids(items: readonly FileVersion[]): string[] {
  return items.map((item) => item.id);
}

test('addVersions keeps three versions of the same name', () => {
  const a = version('v1', 'plan.txt', 0);
  const b = version('v2', 'plan.txt', 10);
  const c = version('v3', 'plan.txt', 20);
  const history = historyOf(a, b, c);

  assert.deepEqual(ids(history.versions), ['v1', 'v2', 'v3']);
  assert.equal(history.versions.length, 3);
  assert.deepEqual(history.pinned, {});
});

test('addVersions never overwrites an existing id', () => {
  const original = version('v1', 'plan.txt', 0);
  const replacement = version('v1', 'plan.txt', 50);
  const history = historyOf(original);
  const next = addVersions(history, [replacement]);

  assert.equal(next, history);
  assert.equal(next.versions[0], original);
});

test('addVersions orders by insertedAt across calls', () => {
  const late = version('late', 'plan.txt', 30);
  const early = version('early', 'plan.txt', 5);
  const history = addVersions(historyOf(late), [early]);

  assert.deepEqual(ids(history.versions), ['early', 'late']);
});

test('addVersions preserves insertion order for identical milliseconds', () => {
  const first = version('a', 'plan.txt', 7);
  const second = version('b', 'plan.txt', 7);
  const third = version('c', 'plan.txt', 7);
  const history = historyOf(first, second, third);

  assert.deepEqual(ids(history.versions), ['a', 'b', 'c']);

  const fourth = version('d', 'plan.txt', 7);
  const appended = addVersions(history, [fourth]);
  assert.deepEqual(ids(appended.versions), ['a', 'b', 'c', 'd']);
});

test('addVersions does not mutate its inputs', () => {
  const items = [version('v2', 'plan.txt', 20), version('v1', 'plan.txt', 10)];
  const snapshot = items.slice();
  const history = emptyHistory();
  const next = addVersions(history, items);

  assert.deepEqual(items, snapshot);
  assert.equal(history.versions.length, 0);
  assert.notEqual(next.versions, history.versions);
});

test('groupByName lists versions most recent first with latest and oldest ids', () => {
  const history = historyOf(
    version('old', 'plan.txt', 0),
    version('mid', 'plan.txt', 10),
    version('new', 'plan.txt', 20),
  );
  const groups = groupByName(history);

  assert.equal(groups.length, 1);
  const group = groups[0];
  assert.ok(group);
  assert.deepEqual(ids(group.versions), ['new', 'mid', 'old']);
  assert.equal(group.latestId, 'new');
  assert.equal(group.oldestId, 'old');
});

test('groupByName keeps first insertion order of names', () => {
  const history = historyOf(
    version('b1', 'b.txt', 0),
    version('a1', 'a.txt', 10),
    version('b2', 'b.txt', 20),
  );
  const groups = groupByName(history);

  assert.deepEqual(
    groups.map((group) => group.name),
    ['b.txt', 'a.txt'],
  );
  assert.deepEqual(ids(groups[0]?.versions ?? []), ['b2', 'b1']);
});

test('resolveVersion picks latest and oldest when not pinned', () => {
  const history = historyOf(
    version('v1', 'plan.txt', 0),
    version('v2', 'plan.txt', 10),
  );

  assert.equal(resolveVersion(history, 'plan.txt', 'latest')?.id, 'v2');
  assert.equal(resolveVersion(history, 'plan.txt', 'oldest')?.id, 'v1');
});

test('resolveVersion returns null for an unknown name', () => {
  const history = historyOf(version('v1', 'plan.txt', 0));

  assert.equal(resolveVersion(history, 'missing.txt', 'latest'), null);
  assert.equal(resolveVersion(history, 'missing.txt', 'oldest'), null);
  assert.equal(resolveVersion(history, 'missing.txt', 'latest', T0), null);
});

test('setPinned overrides the policy and unpinning restores it', () => {
  const history = historyOf(
    version('v1', 'plan.txt', 0),
    version('v2', 'plan.txt', 10),
    version('v3', 'plan.txt', 20),
  );

  const pinned = setPinned(history, 'v1', 'plan.txt');
  assert.equal(resolveVersion(pinned, 'plan.txt', 'latest')?.id, 'v1');
  assert.equal(resolveVersion(pinned, 'plan.txt', 'oldest')?.id, 'v1');
  assert.deepEqual(pinned.pinned, { 'plan.txt': 'v1' });

  const unpinned = setPinned(pinned, null, 'plan.txt');
  assert.deepEqual(unpinned.pinned, {});
  assert.equal(resolveVersion(unpinned, 'plan.txt', 'latest')?.id, 'v3');
  assert.equal(resolveVersion(unpinned, 'plan.txt', 'oldest')?.id, 'v1');
});

test('setPinned ignores a version of another name and unknown names', () => {
  const history = historyOf(
    version('a1', 'a.txt', 0),
    version('b1', 'b.txt', 10),
  );

  assert.equal(setPinned(history, 'b1', 'a.txt'), history);
  assert.equal(setPinned(history, 'a1', 'missing.txt'), history);
  assert.equal(setPinned(history, null, 'missing.txt'), history);
});

test('setPinned does not mutate the input history', () => {
  const history = historyOf(version('v1', 'plan.txt', 0));
  const pinned = setPinned(history, 'v1', 'plan.txt');

  assert.deepEqual(history.pinned, {});
  assert.notEqual(pinned.pinned, history.pinned);
});

test('removeVersion unpins the name when the pinned version goes away', () => {
  const history = historyOf(
    version('v1', 'plan.txt', 0),
    version('v2', 'plan.txt', 10),
  );
  const pinned = setPinned(history, 'v1', 'plan.txt');
  const next = removeVersion(pinned, 'v1');

  assert.deepEqual(ids(next.versions), ['v2']);
  assert.deepEqual(next.pinned, {});
  assert.equal(resolveVersion(next, 'plan.txt', 'latest')?.id, 'v2');
  assert.equal(resolveVersion(next, 'plan.txt', 'oldest')?.id, 'v2');
});

test('removeVersion keeps a pin that points at a remaining version', () => {
  const history = historyOf(
    version('v1', 'plan.txt', 0),
    version('v2', 'plan.txt', 10),
  );
  const pinned = setPinned(history, 'v2', 'plan.txt');
  const next = removeVersion(pinned, 'v1');

  assert.deepEqual(ids(next.versions), ['v2']);
  assert.deepEqual(next.pinned, { 'plan.txt': 'v2' });
  assert.equal(resolveVersion(next, 'plan.txt', 'latest')?.id, 'v2');
});

test('removeVersion drops the name when its last version goes away', () => {
  const history = historyOf(
    version('v1', 'plan.txt', 0),
    version('o1', 'other.txt', 10),
  );
  const next = removeVersion(history, 'v1');

  assert.deepEqual(ids(next.versions), ['o1']);
  assert.deepEqual(groupByName(next).map((group) => group.name), ['other.txt']);
  assert.equal(resolveVersion(next, 'plan.txt', 'latest'), null);
});

test('removeVersion ignores unknown ids and does not mutate', () => {
  const history = historyOf(version('v1', 'plan.txt', 0));

  assert.equal(removeVersion(history, 'missing'), history);
  removeVersion(history, 'v1');
  assert.equal(history.versions.length, 1);
});

test('resolveVersion returns the version at exactly the given insert date', () => {
  const history = historyOf(
    version('v1', 'plan.txt', 0),
    version('v2', 'plan.txt', 10),
    version('v3', 'plan.txt', 20),
  );

  assert.equal(resolveVersion(history, 'plan.txt', 'latest', T0 + 10)?.id, 'v2');
  assert.equal(resolveVersion(history, 'plan.txt', 'oldest', T0 + 20)?.id, 'v3');
  assert.equal(resolveVersion(history, 'plan.txt', 'latest', T0 + 15), null);
});

test('resolveVersion prefers the insert date over a pin', () => {
  const history = setPinned(
    historyOf(
      version('v1', 'plan.txt', 0),
      version('v2', 'plan.txt', 10),
    ),
    'v1',
    'plan.txt',
  );

  assert.equal(resolveVersion(history, 'plan.txt', 'latest', T0 + 10)?.id, 'v2');
  assert.equal(resolveVersion(history, 'plan.txt', 'latest')?.id, 'v1');
});

test('resolveVersion finds the date through a changed but equivalent name', () => {
  const history = historyOf(
    version('v1', 'plan.txt', 0),
    version('v2', ' plan.txt ', 10),
  );

  assert.equal(resolveVersion(history, 'plan.txt', 'oldest', T0)?.id, 'v1');
  assert.equal(resolveVersion(history, 'plan.txt', 'oldest', T0 + 10)?.id, 'v2');
});

test('resolveAll returns one version per name in first insertion order', () => {
  const history = historyOf(
    version('b1', 'b.txt', 0),
    version('a1', 'a.txt', 10),
    version('b2', 'b.txt', 20),
    version('a2', 'a.txt', 30),
  );

  assert.deepEqual(ids(resolveAll(history, 'latest')), ['b2', 'a2']);
  assert.deepEqual(ids(resolveAll(history, 'oldest')), ['b1', 'a1']);
});

test('resolveAll applies pins per name and returns an empty list when empty', () => {
  const history = setPinned(
    historyOf(
      version('b1', 'b.txt', 0),
      version('a1', 'a.txt', 10),
      version('b2', 'b.txt', 20),
    ),
    'b1',
    'b.txt',
  );

  assert.deepEqual(ids(resolveAll(history, 'latest')), ['b1', 'a1']);
  assert.deepEqual(resolveAll(emptyHistory(), 'latest'), []);
});

test('NFC and surrounding whitespace refer to the same name', () => {
  const decomposed = 'cafe\u0301.txt';
  const composed = 'caf\u00e9.txt';
  assert.equal(nameKey(`  ${decomposed}  `), composed);
  assert.equal(nameKey('\tplan.txt\n'), 'plan.txt');

  const history = historyOf(
    version('v1', decomposed, 0),
    version('v2', `  ${composed} `, 10),
  );
  assert.equal(groupByName(history).length, 1);
  assert.equal(resolveVersion(history, composed, 'latest')?.id, 'v2');

  const pinned = setPinned(history, 'v1', ` ${decomposed} `);
  assert.deepEqual(pinned.pinned, { [composed]: 'v1' });
  assert.equal(resolveVersion(pinned, `  ${composed}  `, 'latest')?.id, 'v1');
});

function dated(
  id: string,
  name: string,
  offsetMs: number,
  start: string,
  end: string,
): FileVersion {
  return { ...version(id, name, offsetMs), effectiveStartDate: start, effectiveEndDate: end };
}

test('resolveVersion by asOf picks the version whose range contains the day', () => {
  const history = historyOf(
    dated('jan', 'plan.txt', 0, '2024-01-01', '2024-01-31'),
    dated('feb', 'plan.txt', 10, '2024-02-01', '2024-02-29'),
  );

  assert.equal(resolveVersion(history, 'plan.txt', 'latest', undefined, '2024-01-15')?.id, 'jan');
  assert.equal(resolveVersion(history, 'plan.txt', 'latest', undefined, '2024-02-15')?.id, 'feb');
});

test('resolveVersion by asOf returns null outside every range', () => {
  const history = historyOf(
    dated('jan', 'plan.txt', 0, '2024-01-01', '2024-01-31'),
    dated('feb', 'plan.txt', 10, '2024-02-01', '2024-02-29'),
  );

  assert.equal(resolveVersion(history, 'plan.txt', 'latest', undefined, '2023-12-31'), null);
  assert.equal(resolveVersion(history, 'plan.txt', 'latest', undefined, '2024-03-01'), null);
});

test('resolveVersion by asOf treats the end date as inclusive', () => {
  const history = historyOf(dated('v1', 'plan.txt', 0, '2024-01-01', '2024-01-31'));

  assert.equal(resolveVersion(history, 'plan.txt', 'latest', undefined, '2024-01-01')?.id, 'v1');
  assert.equal(resolveVersion(history, 'plan.txt', 'latest', undefined, '2024-01-31')?.id, 'v1');
});

test('resolveVersion by asOf prefers the later start date on overlapping ranges', () => {
  const history = historyOf(
    dated('base', 'plan.txt', 20, '2024-01-01', '2024-12-31'),
    dated('override', 'plan.txt', 10, '2024-06-01', '2024-06-30'),
  );

  assert.equal(resolveVersion(history, 'plan.txt', 'latest', undefined, '2024-06-15')?.id, 'override');
  assert.equal(resolveVersion(history, 'plan.txt', 'latest', undefined, '2024-07-15')?.id, 'base');
});

test('resolveVersion by asOf breaks a start date tie by the later insert', () => {
  const history = historyOf(
    dated('early', 'plan.txt', 0, '2024-01-01', '2024-12-31'),
    dated('late', 'plan.txt', 10, '2024-01-01', '2024-12-31'),
  );

  assert.equal(resolveVersion(history, 'plan.txt', 'latest', undefined, '2024-01-01')?.id, 'late');
  assert.equal(resolveVersion(history, 'plan.txt', 'oldest', undefined, '2024-01-01')?.id, 'late');
});

test('resolveVersion by asOf skips versions without dates', () => {
  const history = historyOf(
    version('undated', 'plan.txt', 20),
    dated('dated', 'plan.txt', 0, '2024-01-01', '2024-12-31'),
  );

  assert.equal(resolveVersion(history, 'plan.txt', 'latest', undefined, '2024-06-01')?.id, 'dated');

  const onlyUndated = historyOf(version('undated', 'plan.txt', 0));
  assert.equal(resolveVersion(onlyUndated, 'plan.txt', 'latest', undefined, '2024-06-01'), null);

  const halfDated = historyOf({ ...version('half', 'plan.txt', 0), effectiveStartDate: '2024-01-01' });
  assert.equal(resolveVersion(halfDated, 'plan.txt', 'latest', undefined, '2024-06-01'), null);
});

test('resolveVersion prefers the insert date over asOf', () => {
  const history = historyOf(
    dated('jan', 'plan.txt', 0, '2024-01-01', '2024-01-31'),
    dated('feb', 'plan.txt', 10, '2024-02-01', '2024-02-29'),
  );

  assert.equal(resolveVersion(history, 'plan.txt', 'latest', T0, '2024-02-15')?.id, 'jan');
  assert.equal(resolveVersion(history, 'plan.txt', 'latest', T0 + 99, '2024-02-15'), null);
});

test('resolveVersion prefers asOf over a pin and over the policy', () => {
  const history = setPinned(
    historyOf(
      dated('pinned', 'plan.txt', 0, '2024-01-01', '2024-01-31'),
      dated('later', 'plan.txt', 10, '2024-02-01', '2024-02-29'),
    ),
    'pinned',
    'plan.txt',
  );

  assert.equal(resolveVersion(history, 'plan.txt', 'latest')?.id, 'pinned');
  assert.equal(resolveVersion(history, 'plan.txt', 'latest', undefined, '2024-02-15')?.id, 'later');
  assert.equal(resolveVersion(history, 'plan.txt', 'oldest', undefined, '2024-02-15')?.id, 'later');
});

test('formatInsertDate prints zero-padded local time with milliseconds', () => {
  const ms = new Date(2024, 2, 5, 4, 6, 7, 8).getTime();
  assert.equal(formatInsertDate(ms), '2024-03-05 04:06:07.008');

  const late = new Date(2031, 11, 31, 23, 59, 58, 909).getTime();
  assert.equal(formatInsertDate(late), '2031-12-31 23:59:58.909');

  const pad = (value: number, width = 2) => String(value).padStart(width, '0');
  const now = new Date(2026, 0, 1, 0, 0, 0, 0);
  assert.equal(
    formatInsertDate(now.getTime()),
    `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())} ` +
      `${pad(now.getHours())}:${pad(now.getMinutes())}:${pad(now.getSeconds())}.000`,
  );
});
