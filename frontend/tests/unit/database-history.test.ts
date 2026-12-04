import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { describe, test } from 'node:test';
import {
  collectRequestFiles,
  dropStaleHistoryEntries,
  fallbackFiles,
  fallbackToMemoryFiles,
  historyAfterRemoval,
  historyFromFiles,
  historyInsertError,
  historyRetryFailure,
  historyUnavailableNotice,
  initialHistoryState,
  mergeRestoredFiles,
  pickHistoryVersion,
  pinsFromListing,
  planHistoryRestore,
  saveHistoryFiles,
  unreadableVersionError,
  type HistoryState,
} from '../../src/features/database/history.ts';
import { databaseReducer, initialDatabaseState, type DatabaseFileItemWithHistory } from '../../src/features/database/state.ts';
import { normalizeAnalyzeResponse } from '../../src/features/database/api.ts';
import { MAX_TOTAL_UPLOAD_BYTES } from '../../src/features/database/formats.ts';
import { AppError } from '../../src/lib/errors.ts';
import { resolveVersion, setPinned } from '../../src/lib/fileHistory.ts';
import { checkTotalUploadBytes } from '../../src/lib/tabFormats.ts';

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

      assert.equal(collected.type, 'ready');
      if (collected.type !== 'ready') return;
      assert.equal(collected.unavailableStatus, status);
      // The newest version is a placeholder that cannot be read, so the older
      // version this screen holds is sent; one version, never both.
      assert.deepEqual(
        collected.files.map((file) => file.id),
        ['a1'],
      );

      const notice = historyUnavailableNotice(collected.unavailableStatus);
      assert.equal(notice.what, '이 PC에 기록을 남기지 못했어요');
      assert.equal(notice.status, status);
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

  test('a cancelled read is rethrown and names no version', async () => {
    // A newer analysis cancels this one while its placeholder is read back.
    const files = [item('a1', 'customers.csv', 1_000, '', 'server')];
    const aborted = new AppError({ kind: 'aborted', what: 'cancelled', why: 'why', how: 'how' });

    await assert.rejects(
      collectRequestFiles(files, initialHistoryState, () => Promise.reject(aborted)),
      (error: unknown) => error === aborted,
    );
  });

  test('a failed read drops only that version, not an earlier version of the name', async () => {
    // The screen holds an older version; the newest placeholder cannot be read.
    const files = [item('a1', 'customers.csv', 1_000, '1,old', 'server'), item('a2', 'customers.csv', 2_000, '', 'server')];
    const error = new AppError({ kind: 'server', what: 'a', why: 'b', how: 'c', status: 500 });

    const collected = await collectRequestFiles(files, initialHistoryState, () => Promise.reject(error));

    assert.equal(collected.type, 'empty');
    if (collected.type !== 'empty') return;
    assert.deepEqual(collected.unreadable, ['customers.csv']);
    assert.deepEqual(collected.failed, [{ name: 'customers.csv', id: 'a2' }]);

    let state = databaseReducer(initialDatabaseState, { type: 'mergeFiles', items: files });
    state = databaseReducer(state, {
      type: 'dropFailedFiles',
      ids: collected.failed.map((version) => version.id),
      notice: unreadableVersionError(collected.unreadable),
    });
    assert.deepEqual(
      state.files.map((file) => file.id),
      ['a1'],
    );
  });

  test('a dropped connection while reading a version is named too', async () => {
    const files = [item('a1', 'customers.csv', 1_000, '', 'server')];
    const collected = await collectRequestFiles(files, initialHistoryState, () =>
      Promise.reject(new Error('network down')),
    );

    assert.equal(collected.type, 'empty');
    if (collected.type !== 'empty') return;
    assert.deepEqual(collected.unreadable, ['customers.csv']);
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

describe('DB tab history fallback when history is unavailable', () => {
  function unavailable(status: number) {
    return new AppError({
      kind: status === 403 ? 'forbidden' : 'request',
      what: 'not saved',
      why: 'why',
      how: 'how',
      status,
    });
  }

  for (const status of [403, 409]) {
    test(`a ${status} fallback sends one baseline version per name`, async () => {
      // Two versions of one name are on screen and a third version is a
      // placeholder that triggers the 403/409: the fallback sends the tab
      // default of the first name once, plus the other name as it is.
      const files = [
        item('a1', 'customers.csv', 1_000),
        item('b1', 'orders.csv', 1_500),
        item('a2', 'customers.csv', 2_000),
        item('c1', 'branches.csv', 2_500, '', 'server'),
      ];

      const collected = await collectRequestFiles(files, initialHistoryState, () =>
        Promise.reject(unavailable(status)),
      );

      assert.equal(collected.type, 'ready');
      if (collected.type !== 'ready') return;
      assert.equal(collected.unavailableStatus, status);
      assert.deepEqual(
        collected.files.map((file) => `${file.name}#${file.id}`),
        ['customers.csv#a2', 'orders.csv#b1'],
      );
      // The pure helper the caller uses on screen agrees.
      assert.deepEqual(
        fallbackFiles(files, initialHistoryState).map((file) => file.id),
        ['a2', 'b1'],
      );
    });
  }

  test('a pinned version is the one the fallback sends', () => {
    const files = [item('a1', 'customers.csv', 1_000), item('a2', 'customers.csv', 2_000)];
    const state: HistoryState = { ...initialHistoryState, pins: { 'customers.csv': 'a1' } };
    assert.deepEqual(
      fallbackFiles(files, state).map((file) => file.id),
      ['a1'],
    );
  });

  test('the fallback drops restore placeholders, which the server would refuse', async () => {
    const files = [
      item('a1', 'customers.csv', 1_000, '', 'server'),
      item('b1', 'orders.csv', 2_000, '1,강남'),
    ];
    const collected = await collectRequestFiles(files, initialHistoryState, () =>
      Promise.reject(unavailable(403)),
    );

    assert.equal(collected.type, 'ready');
    if (collected.type !== 'ready') return;
    assert.deepEqual(
      collected.files.map((file) => file.id),
      ['b1'],
    );
  });

  test('a fallback with nothing to send reports no file instead of an empty request', async () => {
    const files = [item('a1', 'customers.csv', 1_000, '', 'server'), item('b1', 'orders.csv', 2_000, '', 'server')];

    const collected = await collectRequestFiles(files, initialHistoryState, () =>
      Promise.reject(unavailable(403)),
    );

    assert.equal(collected.type, 'ready');
    if (collected.type !== 'ready') return;
    assert.equal(collected.files.length, 0);
  });
});

describe('DB tab history retry errors', () => {
  test('an empty retry ends in an error the user can act on', () => {
    const notice = historyRetryFailure(
      ['customers.csv'],
      new AppError({ kind: 'expired', what: 'expired', why: 'e', how: 'e' }),
    );
    assert.equal(notice.kind, 'unreadable');
    assert.equal(notice.what, 'customers.csv 파일을 이 PC에서 불러오지 못했어요');

    // No unreadable version but still nothing to send: the retry's own error,
    // never an empty request that leaves the screen "analyzing".
    const expired = new AppError({ kind: 'expired', what: 'expired', why: 'e', how: 'e' });
    assert.equal(historyRetryFailure([], expired), expired);

    // History is unavailable and only placeholders are left: the user is asked
    // to add the files again instead of seeing a request with no file.
    const nothing = historyRetryFailure([], expired, 403);
    assert.equal(nothing.what, '보낼 수 있는 파일이 없어요');
    assert.equal(nothing.status, 403);
    assert.match(nothing.how, /다시 넣어 주세요/);
  });
});

describe('DB tab history save recovery', () => {
  test('an expired session recovers with one baseline version per name, placeholders read back', async () => {
    const saved = item('f1', 'customers.csv', 5_000, '1,홍길동');
    saved.source = 'server';
    saved.serverVersionId = 'v1';
    const newer = item('f2', 'customers.csv', 6_000, '', 'server');
    const placeholder = item('f3', 'orders.csv', 7_000, '', 'server');
    const asked: string[] = [];

    const collected = await collectRequestFiles([saved, newer, placeholder], initialHistoryState, (version) => {
      asked.push(version.name);
      return Promise.resolve(csv(version.name, '1,x'));
    });

    assert.equal(collected.type, 'ready');
    if (collected.type !== 'ready') return;
    // The newest version of each name is sent once; the saved copy's own
    // content is not read back, only the newer placeholder's.
    assert.deepEqual(
      collected.files.map((file) => file.id),
      ['f2', 'f3'],
    );
    assert.deepEqual(asked, ['customers.csv', 'orders.csv']);
    for (const file of collected.files) assert.ok(file.file.size > 0);
  });
});

describe('DB tab history restore while a list is loading', () => {
  test('files picked before the list arrives keep the stored versions', () => {
    const picked = item('f1', 'report.csv', 1_500, '1,new');
    const listing = listingOf([
      {
        name: 'report.csv',
        versions: [{ versionId: 'v1', name: 'report.csv', insertDateMs: 1_000 }],
      },
      { name: 'orders.csv', versions: [{ versionId: 'v2', name: 'orders.csv', insertDateMs: 2_000 }] },
    ]);

    assert.equal(planHistoryRestore({ restoredCount: 2, fileCount: 1, savingDb: false }), 'reanalyze');

    const merged = mergeRestoredFiles([picked], listing);
    assert.deepEqual(
      merged.map((file) => `${file.name}@${file.insertedAt}`),
      ['report.csv@1000', 'report.csv@1500', 'orders.csv@2000'],
    );
    // Both versions of the stored name are on screen, and the newest pick is
    // the one the request would send.
    assert.equal(pickHistoryVersion(merged, initialHistoryState).length, 2);
  });

  test('the same version is not listed twice', () => {
    const saved = item('f1', 'report.csv', 1_000, '1,a');
    const listing = listingOf([
      { name: 'report.csv', versions: [{ versionId: 'v1', name: 'report.csv', insertDateMs: 1_000 }] },
    ]);
    assert.deepEqual(
      mergeRestoredFiles([saved], listing).map((file) => file.id),
      ['f1'],
    );
  });

  test('a list arriving during a save is merged after the save settles', () => {
    assert.equal(planHistoryRestore({ restoredCount: 1, fileCount: 0, savingDb: true }), 'defer');
    assert.equal(planHistoryRestore({ restoredCount: 0, fileCount: 3, savingDb: false }), 'none');
    assert.equal(planHistoryRestore({ restoredCount: 1, fileCount: 0, savingDb: false }), 'restore');
  });
});

describe('DB tab history saves', () => {
  /** The file each `read` call was handed, in the order the run processed them. */
  function saveDeps(overrides: Partial<Parameters<typeof saveHistoryFiles>[1]> = {}) {
    const saved: Array<{ id: string; insertDateMs: number; versionId: string }> = [];
    const readNames: string[] = [];
    const unavailable: Array<number | null> = [];
    const rejected: Array<{ name: string; error: AppError }> = [];
    const deps: Parameters<typeof saveHistoryFiles>[1] = {
      isClosed: () => false,
      read: (file: File) => {
        readNames.push(file.name);
        return Promise.resolve(`content:${file.name}`);
      },
      add: (request) =>
        Promise.resolve({ insertDateMs: 9_000, versionId: `v-${request.contentBase64}` }),
      saved: (mapping) => saved.push({ id: mapping.id, insertDateMs: mapping.insertDateMs, versionId: mapping.versionId }),
      rejected: (file, error) => rejected.push({ name: file.name, error }),
      unavailable: (status) => unavailable.push(status),
      ...overrides,
    };
    return { deps, saved, readNames, unavailable, rejected };
  }

  test('a later add does not cancel an earlier one, and each saved file is recorded', async () => {
    // The first batch's second file waits for the second batch to start, as a
    // slow server would make it: the old batch-wide sequence check dropped it.
    let releaseFirst = () => {};
    const firstGate = new Promise<void>((resolve) => (releaseFirst = resolve));
    const { deps, saved } = saveDeps({
      add: async (request) => {
        if (request.contentBase64 === 'content:b.csv') await firstGate;
        return { insertDateMs: 9_000, versionId: `v-${request.contentBase64}` };
      },
    });

    const first = saveHistoryFiles([item('a1', 'a.csv', 1_000), item('a2', 'b.csv', 1_100)], deps);
    await new Promise((resolve) => setImmediate(resolve));
    const second = saveHistoryFiles([item('c1', 'c.csv', 1_200)], deps);
    await new Promise((resolve) => setImmediate(resolve));
    releaseFirst();
    await Promise.all([first, second]);

    assert.deepEqual(
      saved.map((entry) => `${entry.id}:${entry.versionId}`).sort(),
      ['a1:v-content:a.csv', 'a2:v-content:b.csv', 'c1:v-content:c.csv'],
    );
  });

  test('a closed tab stops the remaining saves', async () => {
    let closed = false;
    let adds = 0;
    const { deps, saved, readNames } = saveDeps({
      isClosed: () => closed,
      add: async (request) => {
        adds += 1;
        if (request.contentBase64 === 'content:a.csv') closed = true;
        return { insertDateMs: 8_000, versionId: `v-${request.contentBase64}` };
      },
    });

    await saveHistoryFiles([item('a1', 'a.csv', 1_000), item('a2', 'b.csv', 1_100)], deps);

    assert.deepEqual(readNames, ['a.csv']);
    assert.equal(adds, 1);
    // The server stored a.csv, but the tab is gone: no screen update is posted.
    assert.deepEqual(saved, []);
  });

  test('one failing file does not stop the rest, a 403 does', async () => {
    const { deps, saved, readNames, unavailable } = saveDeps({
      add: async (request) => {
        if (request.contentBase64 === 'content:a.csv') throw new Error('network down');
        if (request.contentBase64 === 'content:b.csv') {
          throw new AppError({ kind: 'forbidden', what: 'a', why: 'b', how: 'c', status: 403 });
        }
        return { insertDateMs: 9_000, versionId: `v-${request.contentBase64}` };
      },
    });

    await saveHistoryFiles(
      [item('a1', 'a.csv', 1_000), item('a2', 'b.csv', 1_100), item('c1', 'c.csv', 1_200)],
      deps,
    );

    // a.csv is retried by the next add, b.csv ends the run with one notice.
    assert.deepEqual(readNames, ['a.csv', 'b.csv']);
    assert.deepEqual(unavailable, [403]);
    assert.deepEqual(saved, []);
  });

  test('a file over the analysis size limit is never read or sent', async () => {
    const big = item('big', 'big.csv', 1_000);
    big.size = MAX_TOTAL_UPLOAD_BYTES + 1;
    const { deps, saved, readNames, rejected } = saveDeps();

    await saveHistoryFiles([big, item('ok', 'ok.csv', 1_100)], deps);

    assert.deepEqual(readNames, ['ok.csv']);
    assert.deepEqual(
      saved.map((entry) => entry.id),
      ['ok'],
    );
    assert.equal(rejected.length, 1);
    assert.equal(rejected[0]?.name, 'big.csv');
    assert.equal(rejected[0]?.error.kind, 'tooLarge');
    assert.match(rejected[0]?.error.why ?? '', /50MB/);
  });

  test('a file exactly at the limit is still saved', async () => {
    const atLimit = item('limit', 'limit.csv', 1_000);
    atLimit.size = MAX_TOTAL_UPLOAD_BYTES;
    const { deps, saved, rejected } = saveDeps();

    await saveHistoryFiles([atLimit], deps);

    assert.deepEqual(rejected, []);
    assert.deepEqual(
      saved.map((entry) => entry.id),
      ['limit'],
    );
  });
});

describe('DB tab history insert size', () => {
  test('the history uses the same limit as the analysis path', () => {
    assert.equal(historyInsertError(MAX_TOTAL_UPLOAD_BYTES), null);
    assert.equal(historyInsertError(0), null);
    const error = historyInsertError(MAX_TOTAL_UPLOAD_BYTES + 1);
    assert.equal(error?.kind, 'tooLarge');
    assert.equal(error?.what, '파일이 너무 커서 읽을 수 없어요');
    assert.match(error?.why ?? '', /50MB/);
    assert.match(error?.how ?? '', /주세요/);
  });
});

describe('DB tab history removal', () => {
  // Stored copies have a server version id different from their screen id.
  function serverFile(id: string, name: string, insertedAt: number, versionId: string) {
    return { ...item(id, name, insertedAt, '', 'server'), serverVersionId: versionId };
  }

  test('a pin that pointed at a removed version is dropped', () => {
    const files = [item('c1', 'customers.csv', 1_000), item('c2', 'customers.csv', 2_000)];
    // c2 is the pinned version and the one being removed.
    const state = historyAfterRemoval(
      { ...initialHistoryState, pins: { 'customers.csv': 'c2' } },
      new Set(['c2']),
    );
    const remaining = files.filter((file) => file.id !== 'c2');

    assert.deepEqual(state.pins, {});
    // The name still uses c1 instead of pointing at the deleted version.
    assert.equal(pickHistoryVersion(remaining, state)[0]?.id, 'c1');
  });

  test('a pin on a version that stays keeps the other names intact', () => {
    const state: HistoryState = {
      ...initialHistoryState,
      pins: { 'customers.csv': 'a1', 'orders.csv': 'o1' },
    };
    assert.equal(historyAfterRemoval(state, new Set(['a2'])), state);
  });

  test('the pin of the removed name is dropped and other names keep theirs', () => {
    const state: HistoryState = {
      ...initialHistoryState,
      pins: { 'customers.csv': 'a2', 'orders.csv': 'o1' },
    };
    const next = historyAfterRemoval(state, new Set(['a2']));

    assert.deepEqual(next.pins, { 'orders.csv': 'o1' });
  });

  test('reload falls back to the newest remaining version instead of a deleted one', () => {
    const files = [item('c1', 'customers.csv', 1_000), item('c3', 'customers.csv', 3_000)];
    // The stored pin still names the deleted c2; it is not on screen any more,
    // so the tab default picks the newest version that is.
    const state: HistoryState = { ...initialHistoryState, pins: { 'customers.csv': 'c2' } };
    assert.equal(pickHistoryVersion(files, state)[0]?.id, 'c3');
    assert.equal(resolveVersion(historyFromFiles(files, state), 'customers.csv', 'latest')?.id, 'c3');
  });

  test('a removed stored copy leaves the screen, a copy with content loses its version', () => {
    const storedOnly = serverFile('r1', 'orders.csv', 3_000, 'v-orders');
    const keptWithContent = { ...item('m1', 'items.csv', 4_000, '1,x'), serverVersionId: 'v-items' };
    const untouched = item('m2', 'other.csv', 5_000);

    const next = dropStaleHistoryEntries(
      [storedOnly, keptWithContent, untouched],
      new Set(['v-orders', 'v-items']),
    );

    assert.deepEqual(
      next.map((file) => file.id),
      ['m1', 'm2'],
    );
    // The deleted version id must not be sent or read back again.
    assert.equal(next[0]?.serverVersionId, undefined);
    assert.ok(next[0]!.file.size > 0);
  });

  test('files are returned unchanged when no version was removed', () => {
    const files = [item('a1', 'customers.csv', 1_000), item('a2', 'customers.csv', 2_000)];
    assert.equal(dropStaleHistoryEntries(files, new Set()), files);
  });
});

/*
 * The tab component needs a DOM, so the wiring rules below are checked as
 * source text, the way dataTable-source.test.ts checks its component. The
 * behaviour each rule depends on is covered by the tests above.
 */
describe('DB tab history wiring', () => {
  const source = readFileSync(
    new URL('../../src/features/database/DatabaseTab.tsx', import.meta.url),
    'utf8',
  );

  test('adding files saves every batch to completion instead of cancelling earlier ones', () => {
    // A batch-wide sequence check dropped a file whose save was still in flight
    // when the next batch started.
    assert.doesNotMatch(source, /historyPushSeq/);
    assert.match(source, /saveHistoryFiles\(items,/);
  });

  test('an expired session while saving rebuilds the request like an analysis does', () => {
    const start = source.indexOf("error.kind === 'expired'");
    const end = source.indexOf('const refreshed = await analyzeTables', start);
    assert.ok(start !== -1 && end > start, 'the expired-save branch is still present');
    const branch = source.slice(start, end);
    // Placeholders have empty content, so encoding every on-screen file sent the
    // server nothing usable and sent duplicate versions of one name.
    assert.doesNotMatch(branch, /latest\.files\.map\(/);
    assert.match(branch, /collectForRequest\(latest\.files/);
  });

  test('a file over the size limit is refused before it joins the list', () => {
    // The same limit the analysis path uses decides, and the save run reports
    // it instead of reading the file.
    const addStart = source.indexOf('const addFiles = (');
    const addEnd = source.indexOf('const handleHandoffOffer', addStart);
    assert.ok(addStart !== -1 && addEnd > addStart, 'addFiles is still present');
    const addFiles = source.slice(addStart, addEnd);
    assert.match(addFiles, /historyInsertError\(file\.size\)/);
    assert.match(addFiles, /prepareTabUploadBatch\(accepted,/);
    assert.match(source, /rejected: \(file, error\) =>/);
  });

  test('removing a version drops any pin that pointed at it', () => {
    const removeStart = source.indexOf('const removeFile = (');
    const removeEnd = source.indexOf('const revalidateForSettings', removeStart);
    assert.ok(removeStart !== -1 && removeEnd > removeStart, 'removeFile is still present');
    assert.match(source.slice(removeStart, removeEnd), /historyAfterRemoval\(historyRef\.current/);
  });
});

/*
 * The upload size check runs inside `addFiles` in the tab component, so the
 * rule is checked as source text, as the wiring rules above are: the check is
 * fed `pickHistoryVersion(files)`, one baseline version per name, instead of
 * every version on screen.
 */
describe('DB tab upload size check', () => {
  const source = readFileSync(
    new URL('../../src/features/database/DatabaseTab.tsx', import.meta.url),
    'utf8',
  );

  test('the size check measures one baseline version per name', () => {
    assert.match(
      source,
      /const baselineFiles = pickHistoryVersion\(stateRef\.current\.files, historyRef\.current\);/,
    );
    assert.match(source, /prepareTabUploadBatch\(accepted, baselineFiles,/);
  });

  test('one baseline per name fits while every version of the name would not', () => {
    const limit = MAX_TOTAL_UPLOAD_BYTES;
    const older = item('a1', 'customers.csv', 1_000);
    older.size = Math.floor(limit * 0.6);
    const newer = item('a2', 'customers.csv', 2_000);
    newer.size = Math.floor(limit * 0.6);

    // Only the version a request sends is measured: adding the name again is
    // not blocked by the older version that stays on screen.
    const baseline = pickHistoryVersion([older, newer], initialHistoryState);
    assert.deepEqual(
      baseline.map((file) => file.id),
      ['a2'],
    );
    assert.equal(checkTotalUploadBytes(baseline, limit), null);
    assert.ok(checkTotalUploadBytes([older, newer], limit) !== null);
  });
});
