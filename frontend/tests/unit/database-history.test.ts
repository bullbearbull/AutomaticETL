import assert from 'node:assert/strict';
import { describe, test } from 'node:test';
import {
  collectRequestFiles,
  fallbackToMemoryFiles,
  historyFromFiles,
  historyUnavailableNotice,
  initialHistoryState,
  pickHistoryVersion,
  pinsFromListing,
  type HistoryState,
} from '../../src/features/database/history.ts';
import { databaseReducer, initialDatabaseState, type DatabaseFileItemWithHistory } from '../../src/features/database/state.ts';
import { normalizeAnalyzeResponse } from '../../src/features/database/api.ts';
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

function sampleHistoryAnalysis() {
  return normalizeAnalyzeResponse({
    session_id: 's1',
    tables: [
      {
        source: { table_id: 't1', table_name: 'customers', display_name: 'customers.csv' },
        profiles: [],
        classifications: [],
      },
    ],
  });
}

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

  test('a saved file keeps the content this screen holds and is never read back', async () => {
    // Saved: the server has a copy, but this screen still holds the original.
    const saved = item('f1', 'customers.csv', 5_000, '1,홍길동');
    saved.source = 'server';
    saved.serverVersionId = 'v1';
    const placeholder = item('f2', 'orders.csv', 6_000, '', 'server');

    const collected = await collectRequestFiles([saved, placeholder], initialHistoryState, (version) => {
      // Only the placeholder's content is missing here.
      assert.equal(version.name, 'orders.csv');
      return Promise.resolve(csv('orders.csv', '1,홍길동'));
    });

    assert.equal(collected.type, 'ready');
    if (collected.type !== 'ready') return;
    assert.deepEqual(
      collected.files.map((file) => file.id),
      ['f1', 'f2'],
    );
    assert.equal(await collected.files[0]?.file.text(), 'id,name\n1,홍길동');
    assert.deepEqual(collected.unreadable, []);
  });

  test('files this screen holds stay usable when the server cannot serve history', () => {
    const saved = item('f1', 'customers.csv', 5_000, '1,홍길동');
    saved.source = 'server';
    saved.serverVersionId = 'v1';
    const placeholder = item('f2', 'orders.csv', 6_000, '', 'server');
    const picked = item('f3', 'branches.csv', 7_000, 'id,name\n1,강남');

    assert.deepEqual(
      fallbackToMemoryFiles([saved, placeholder, picked]).map((file) => file.id),
      ['f1', 'f3'],
    );
  });

  test('markFilesSaved pairs by id and adopts the server insert time', () => {
    let state = databaseReducer(initialDatabaseState, {
      type: 'mergeFiles',
      items: [item('f1', 'customers.csv', 1_000, '1,홍길동')],
    });
    const before = state.files[0];
    assert.ok(before);

    state = databaseReducer(state, {
      type: 'markFilesSaved',
      mappings: [{ id: 'f1', insertDateMs: 9_000, versionId: 'v1' }],
    });

    const after = state.files[0];
    assert.ok(after);
    assert.equal(after.insertedAt, 9_000);
    assert.equal(after.source, 'server');
    assert.equal(after.serverVersionId, 'v1');
    // The content this screen already read stays; only its version id changes.
    assert.equal(after.file, before.file);
    assert.equal(after.file.size, before.file.size);
  });

  test('two files of one name added together get their own version ids', () => {
    // Same name, same millisecond: pairing by name and time would give both
    // files the last version id.
    let state = databaseReducer(initialDatabaseState, {
      type: 'mergeFiles',
      items: [item('f1', 'customers.csv', 1_000), item('f2', 'customers.csv', 1_000)],
    });

    state = databaseReducer(state, {
      type: 'markFilesSaved',
      mappings: [
        { id: 'f1', insertDateMs: 8_000, versionId: 'v1' },
        { id: 'f2', insertDateMs: 8_001, versionId: 'v2' },
      ],
    });

    assert.deepEqual(
      state.files.map((file) => [file.id, file.serverVersionId, file.insertedAt]),
      [
        ['f1', 'v1', 8_000],
        ['f2', 'v2', 8_001],
      ],
    );
  });

  for (const status of [404, 500]) {
    test(`a version the server answers ${status} for is named, not silently dropped`, async () => {
      const files = [item('a1', 'customers.csv', 1_000, '', 'server'), item('a2', 'orders.csv', 2_000)];
      const error = new AppError({ kind: 'server', what: 'a', why: 'b', how: 'c', status });

      const collected = await collectRequestFiles(files, initialHistoryState, (version) =>
        version.name === 'customers.csv' ? Promise.reject(error) : Promise.resolve(csv(version.name, '1,x')),
      );

      assert.equal(collected.type, 'ready');
      if (collected.type !== 'ready') return;
      assert.deepEqual(collected.unreadable, ['customers.csv']);
      assert.deepEqual(
        collected.files.map((file) => file.id),
        ['a2'],
      );
    });
  }

  test('a dropped connection while reading a version is named too', async () => {
    const files = [item('a1', 'customers.csv', 1_000, '', 'server')];
    const collected = await collectRequestFiles(files, initialHistoryState, () =>
      Promise.reject(new Error('network down')),
    );

    assert.equal(collected.type, 'ready');
    if (collected.type !== 'ready') return;
    assert.deepEqual(collected.unreadable, ['customers.csv']);
    // Nothing is left to analyze; the caller reports the error instead of
    // waiting in the analyzing state.
    assert.equal(collected.files.length, 0);
  });

  test('the notice that this PC cannot keep history survives a successful analysis', () => {
    const notice = historyUnavailableNotice(403);
    let state = databaseReducer(initialDatabaseState, {
      type: 'mergeFiles',
      items: [item('f1', 'customers.csv', 1_000)],
    });
    // The add fails while the analysis is already running; the notice is set
    // from that failure, not by the analysis.
    state = databaseReducer(state, { type: 'updateNoticeError', error: notice });
    state = databaseReducer(state, { type: 'startAnalyze', mode: 'initial', now: 10 });
    assert.equal(state.noticeError, notice);
    state = databaseReducer(state, {
      type: 'analyzeSucceeded',
      result: sampleHistoryAnalysis(),
      fileRevision: state.fileRevision,
      now: 20,
    });

    assert.equal(state.phase, 'ready');
    assert.equal(state.noticeError, notice);
    state = databaseReducer(state, { type: 'dismissNoticeError' });
    assert.equal(state.noticeError, null);
  });

  test('a failed revalidation notice still clears after the next success', () => {
    let state = databaseReducer(initialDatabaseState, {
      type: 'mergeFiles',
      items: [item('f1', 'customers.csv', 1_000)],
    });
    state = databaseReducer(state, {
      type: 'analyzeSucceeded',
      result: sampleHistoryAnalysis(),
      fileRevision: state.fileRevision,
      now: 10,
    });
    const failure = new AppError({ kind: 'network', what: 'net', why: 'why', how: 'how' });
    state = databaseReducer(state, { type: 'analyzeFailed', error: failure, now: 20 });
    assert.equal(state.noticeError, failure);

    state = databaseReducer(state, {
      type: 'analyzeSucceeded',
      result: sampleHistoryAnalysis(),
      fileRevision: state.fileRevision,
      now: 30,
    });
    assert.equal(state.noticeError, null);
  });
});
