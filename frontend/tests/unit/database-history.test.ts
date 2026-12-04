import assert from 'node:assert/strict';
import { describe, test } from 'node:test';
import {
  collectRequestFiles,
  historyFromFiles,
  historyUnavailableNotice,
  initialHistoryState,
  pickHistoryVersion,
  pinsFromListing,
  type HistoryState,
} from '../../src/features/database/history.ts';
import { databaseReducer, initialDatabaseState, type DatabaseFileItemWithHistory } from '../../src/features/database/state.ts';
import { AppError } from '../../src/lib/errors.ts';
import { resolveVersion, setPinned } from '../../src/lib/fileHistory.ts';

function csv(name: string, rows: string): File {
  return new File([`id,name\n${rows}`], name, { type: 'text/csv' });
}

function item(
  id: string,
  name: string,
  insertedAt: number,
  rows = id,
  source: 'memory' | 'server' = 'memory',
): DatabaseFileItemWithHistory {
  const file = source === 'server' ? new File([], name, { type: 'text/csv' }) : csv(name, rows);
  return {
    id,
    file,
    name,
    size: file.size,
    insertedAt,
    source,
    ...(source === 'server' ? { serverVersionId: `v-${id}` } : {}),
  };
}

function listingOf(
  groups: Array<{ name: string; pinned?: string | null; versions: Array<{ versionId: string; name: string; insertDateMs: number }> }>,
): Parameters<typeof pinsFromListing>[0] {
  return {
    policy: 'latest',
    names: groups.map((group) => ({
      name: group.name,
      pinned: group.pinned ?? null,
      versions: group.versions.map((version) => ({ ...version, size: 10 })),
    })),
  };
}

const noFetch = () => Promise.reject(new Error('content should not be fetched'));

describe('DB tab history', () => {
  test('adding the same name twice keeps two versions', () => {
    let state = databaseReducer(initialDatabaseState, {
      type: 'mergeFiles',
      items: [item('a1', 'customers.csv', 1_000)],
    });
    state = databaseReducer(state, {
      type: 'mergeFiles',
      items: [item('a2', 'customers.csv', 2_000)],
    });

    assert.equal(state.files.length, 2);
    assert.deepEqual(
      state.files.map((file) => file.id),
      ['a1', 'a2'],
    );
  });

  test('analysis gets exactly one version per name, the most recent by default', async () => {
    const files = [item('a1', 'customers.csv', 1_000), item('a2', 'customers.csv', 2_000)];
    const history = historyFromFiles(files, initialHistoryState);
    const picked = pickHistoryVersion(files, initialHistoryState);

    assert.equal(picked.length, 1);
    assert.equal(picked[0]?.id, 'a2');
    assert.equal(resolveVersion(history, 'customers.csv', 'latest')?.id, 'a2');

    const collected = await collectRequestFiles(files, initialHistoryState, noFetch);
    assert.equal(collected.type, 'ready');
    if (collected.type !== 'ready') return;
    assert.equal(collected.files.length, 1);
    assert.equal(collected.files[0]?.name, 'customers.csv');
    assert.equal(collected.files[0]?.insertedAt, 2_000);
  });

  test('a pinned version beats the tab default', () => {
    const files = [item('a1', 'customers.csv', 1_000), item('a2', 'customers.csv', 2_000)];
    let state: HistoryState = { ...initialHistoryState };
    state = { ...state, pins: { 'customers.csv': 'a1' } };

    assert.equal(pickHistoryVersion(files, state)[0]?.id, 'a1');
    assert.equal(pickHistoryVersion(files, { ...state, policy: 'oldest' })[0]?.id, 'a1');
  });

  test('tab default oldest picks the first insert when nothing is pinned', () => {
    const files = [item('a2', 'customers.csv', 2_000), item('a1', 'customers.csv', 1_000)];
    const picked = pickHistoryVersion(files, { ...initialHistoryState, policy: 'oldest' });
    assert.equal(picked[0]?.id, 'a1');
  });

  test('pins reported by GET /api/history are applied by name', () => {
    const pins = pinsFromListing(
      listingOf([
        {
          name: 'customers.csv',
          pinned: 'a1',
          versions: [
            { versionId: 'a2', name: 'customers.csv', insertDateMs: 2_000 },
            { versionId: 'a1', name: 'customers.csv', insertDateMs: 1_000 },
          ],
        },
      ]),
    );
    const files = [item('a1', 'customers.csv', 1_000), item('a2', 'customers.csv', 2_000)];
    assert.equal(pickHistoryVersion(files, { ...initialHistoryState, pins })[0]?.id, 'a1');
  });

  test('a file stored only on the server gets its content only for the request', async () => {
    const files = [item('a2', 'orders.csv', 2_000, '', 'server')];
    assert.equal(files[0]?.file.size, 0);
    const asked: Array<{ name: string; insertDateMs: number }> = [];

    const collected = await collectRequestFiles(files, initialHistoryState, (version) => {
      asked.push(version);
      return Promise.resolve(csv('orders.csv', '1,홍길동'));
    });

    assert.deepEqual(asked, [{ name: 'orders.csv', insertDateMs: 2_000, versionId: 'v-a2' }]);
    assert.equal(collected.type, 'ready');
    if (collected.type !== 'ready') return;
    assert.ok((collected.files[0]?.file.size ?? 0) > 0);
  });

  for (const status of [403, 409]) {
    test(`a ${status} from the history API falls back to this screen and analysis still runs`, async () => {
      const files = [item('a1', 'customers.csv', 1_000), item('a2', 'customers.csv', 2_000, '', 'server')];
      const error = new AppError({
        kind: status === 403 ? 'forbidden' : 'request',
        what: 'not saved',
        why: 'why',
        how: 'how',
        status,
      });

      const collected = await collectRequestFiles(files, initialHistoryState, () => Promise.reject(error));

      assert.equal(collected.type, 'unavailable');
      if (collected.type !== 'unavailable') return;
      assert.equal(collected.status, status);

      const notice = historyUnavailableNotice(collected.status);
      assert.equal(notice.what, '이 PC에 기록을 남기지 못했어요');
      assert.equal(notice.status, status);

      // The file this screen still holds can be analyzed without the server.
      const local = files.filter((file) => file.source === 'memory');
      const fallback = await collectRequestFiles(local, initialHistoryState, noFetch);
      assert.equal(fallback.type, 'ready');
      if (fallback.type !== 'ready') return;
      assert.equal(fallback.files.length, 1);
    });
  }

  test('a pin whose version is not on screen is ignored', () => {
    const files = [item('a1', 'customers.csv', 1_000), item('a2', 'customers.csv', 2_000)];
    const state = { ...initialHistoryState, pins: { 'customers.csv': 'gone' } };
    assert.equal(pickHistoryVersion(files, state)[0]?.id, 'a2');
  });

  test('setPinned in the shared model resolves the same version the tab picks', () => {
    const files = [item('a1', 'customers.csv', 1_000), item('a2', 'customers.csv', 2_000)];
    const history = setPinned(historyFromFiles(files, initialHistoryState), 'a1', 'customers.csv');
    assert.equal(resolveVersion(history, 'customers.csv', 'latest')?.id, 'a1');
    assert.equal(pickHistoryVersion(files, { ...initialHistoryState, pins: { 'customers.csv': 'a1' } })[0]?.id, 'a1');
  });
});
