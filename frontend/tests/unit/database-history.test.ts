import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { describe, test } from 'node:test';
import {
  baselineIdsChanged,
  baselinesDiffer,
  collectRequestFiles,
  collectedFailedIds,
  collectedRejectedEntries,
  fallbackFiles,
  fallbackToMemoryFiles,
  filesToStoreAgain,
  historyFromFiles,
  historyRetryFailure,
  historyUnavailableNotice,
  historyVersionTooLargeError,
  isSameStoredVersion,
  keepPendingHistoryBefore,
  mergeRestoredFiles,
  missingPinnedVersions,
  pickHistoryVersion,
  pinsFromListing,
  planHistoryRestore,
  requestFilesAfterAdd,
  restoreReady,
  savedBaselineChanged,
  saveHistoryFiles,
  sentFilesAfterAdd,
  sentFilesAfterAddWithReserved,
  unreadableVersionError,
} from '../../src/features/database/history.ts';
import { initialHistoryState, type HistoryState } from '../../src/lib/historyList.ts';
import { databaseReducer, initialDatabaseState, type DatabaseFileItemWithHistory } from '../../src/features/database/state.ts';
import { normalizeAnalyzeResponse } from '../../src/features/database/api.ts';
import { AppError } from '../../src/lib/errors.ts';
import { resolveVersion, setPinned } from '../../src/lib/fileHistory.ts';
import {
  MAX_TOTAL_UPLOAD_BYTES,
  buildRejectedFilesError,
  checkDatabaseFile,
} from '../../src/features/database/formats.ts';
import { checkTotalUploadBytes, prepareTabUploadBatch } from '../../src/lib/tabFormats.ts';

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

  test('a failed read sends the older version the screen holds and drops only the failed one', async () => {
    // The screen holds an older version; the newest placeholder cannot be read.
    const files = [item('a1', 'customers.csv', 1_000), item('a2', 'customers.csv', 2_000, '', 'server')];
    const error = new AppError({ kind: 'server', what: 'a', why: 'b', how: 'c', status: 500 });

    const collected = await collectRequestFiles(files, initialHistoryState, () => Promise.reject(error));

    // The older version's own content is sent; the failed version is named.
    assert.equal(collected.type, 'ready');
    if (collected.type !== 'ready') return;
    assert.deepEqual(collected.unreadable, ['customers.csv']);
    assert.deepEqual(collected.failed, [{ name: 'customers.csv', id: 'a2' }]);
    assert.equal(await collected.files[0]?.file.text(), 'id,name\na1');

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

  test('a newest placeholder that fails falls back to the older version the screen holds', async () => {
    // The newest version is gone from the server (404); an older version of
    // the same name is still on screen with its content.
    const files = [
      item('old', 'customers.csv', 1_000, '1,old'),
      item('new', 'customers.csv', 2_000, '', 'server'),
    ];
    const missing = new AppError({ kind: 'server', what: 'a', why: 'b', how: 'c', status: 404 });
    const asked: string[] = [];

    const collected = await collectRequestFiles(files, initialHistoryState, (version) => {
      asked.push(version.versionId);
      return Promise.reject(missing);
    });

    // Only the newest was read; the older version's own content is sent.
    assert.deepEqual(asked, ['v-new']);
    assert.equal(collected.type, 'ready');
    if (collected.type !== 'ready') return;
    assert.deepEqual(
      collected.files.map((file) => file.id),
      ['old'],
    );
    assert.deepEqual(collected.unreadable, ['customers.csv']);
    assert.deepEqual(collected.failed, [{ name: 'customers.csv', id: 'new' }]);
  });

  test('a version read before a 409 is kept, only the names not read fall back', async () => {
    // The pin makes the newest b.csv placeholder its baseline, so it is read
    // after a.csv and answers 409; a.csv's version was read first and stays.
    const files = [
      item('a1', 'a.csv', 1_000, '', 'server'),
      item('b1', 'b.csv', 2_000, '1,old'),
      item('b2', 'b.csv', 3_000, '', 'server'),
    ];
    const state: HistoryState = { ...initialHistoryState, pins: { 'b.csv': 'v-b2' } };
    const conflict = new AppError({ kind: 'request', what: 'a', why: 'b', how: 'c', status: 409 });

    const collected = await collectRequestFiles(files, state, (version) => {
      if (version.name === 'a.csv') return Promise.resolve(csv('a.csv', '1,a'));
      return Promise.reject(conflict);
    });

    assert.equal(collected.type, 'ready');
    if (collected.type !== 'ready') return;
    assert.equal(collected.unavailableStatus, 409);
    // a.csv was read from the server and stays; b.csv falls back to the
    // version the screen holds instead of the placeholder that failed.
    assert.deepEqual(
      collected.files.map((file) => `${file.id}:${file.file.size > 0 ? 'content' : 'empty'}`),
      ['a1:content', 'b1:content'],
    );
  });

  test('a version that failed before a 409 is still named in the notice', async () => {
    const files = [
      item('a1', 'a.csv', 1_000, '', 'server'),
      item('b1', 'b.csv', 2_000, '1,old'),
      item('b2', 'b.csv', 3_000, '', 'server'),
    ];
    const state: HistoryState = { ...initialHistoryState, pins: { 'b.csv': 'v-b2' } };
    const missing = new AppError({ kind: 'server', what: 'a', why: 'b', how: 'c', status: 404 });
    const conflict = new AppError({ kind: 'request', what: 'a', why: 'b', how: 'c', status: 409 });

    const collected = await collectRequestFiles(files, state, (version) => {
      if (version.name === 'a.csv') return Promise.reject(missing);
      return Promise.reject(conflict);
    });

    assert.equal(collected.type, 'ready');
    if (collected.type !== 'ready') return;
    // a.csv had no other version, so it stays in the notice; b.csv keeps the
    // copy on screen.
    assert.deepEqual(collected.unreadable, ['a.csv']);
    assert.deepEqual(collected.failed, [{ name: 'a.csv', id: 'a1' }]);
    assert.deepEqual(
      collected.files.map((file) => file.id),
      ['b1'],
    );
  });

  test('a name whose versions all fail leaves the list', async () => {
    const files = [
      item('a1', 'a.csv', 1_000),
      item('b1', 'b.csv', 2_000, '', 'server'),
      item('b2', 'b.csv', 3_000, '', 'server'),
    ];
    const missing = new AppError({ kind: 'server', what: 'a', why: 'b', how: 'c', status: 404 });

    const collected = await collectRequestFiles(files, initialHistoryState, () => Promise.reject(missing));

    assert.equal(collected.type, 'ready');
    if (collected.type !== 'ready') return;
    assert.deepEqual(
      collected.files.map((file) => file.id),
      ['a1'],
    );
    // Both versions of b.csv were tried and both are named and dropped.
    assert.deepEqual(collected.failed, [
      { name: 'b.csv', id: 'b2' },
      { name: 'b.csv', id: 'b1' },
    ]);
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

  test('a name whose newest version fails reads the older version once and stops', async () => {
    // Both versions of a.csv are placeholders: a2 (newest) and a1 (older).
    // a2 answers 404, so the name is picked again and a1 is read once.
    const files = [item('a1', 'a.csv', 1_000, '', 'server'), item('a2', 'a.csv', 2_000, '', 'server')];
    const missing = new AppError({ kind: 'server', what: 'a', why: 'b', how: 'c', status: 404 });
    const asked: string[] = [];
    const fetchContent = (version: { versionId: string }) => {
      asked.push(version.versionId);
      if (asked.length > 10) return Promise.reject(new Error('read loop'));
      return version.versionId === 'v-a1'
        ? Promise.resolve(csv('a.csv', '1,a1'))
        : Promise.reject(missing);
    };

    const collected = await collectRequestFiles(files, initialHistoryState, fetchContent);

    assert.deepEqual(asked, ['v-a2', 'v-a1']);
    assert.equal(collected.type, 'ready');
    if (collected.type !== 'ready') return;
    // Only a1 is named: a2's version was decided when the name was re-picked.
    assert.deepEqual(collected.unreadable, ['a.csv']);
    assert.deepEqual(
      collected.files.map((file) => file.id),
      ['a1'],
    );
    assert.equal(await collected.files[0]?.file.text(), 'id,name\n1,a1');
  });

  test('content the screen holds is sent once per name while every version fails', async () => {
    // a0 is held in memory while a2 is a placeholder of the same name; b1 and
    // b2 are placeholders. Every read answers 404.
    const files = [
      item('a0', 'a.csv', 1_000, '1,a0'),
      item('a2', 'a.csv', 2_000, '', 'server'),
      item('b1', 'b.csv', 3_000, '', 'server'),
      item('b2', 'b.csv', 4_000, '', 'server'),
    ];
    const missing = new AppError({ kind: 'server', what: 'a', why: 'b', how: 'c', status: 404 });
    let reads = 0;

    const collected = await collectRequestFiles(files, initialHistoryState, () => {
      reads += 1;
      if (reads > 10) return Promise.reject(new Error('read loop'));
      return Promise.reject(missing);
    });

    assert.ok(reads <= 4);
    assert.equal(collected.type, 'ready');
    if (collected.type !== 'ready') return;
    const names = collected.files.map((file) => file.name);
    assert.deepEqual(names, ['a.csv']);
    assert.equal(new Set(names).size, names.length);
    // a0 was sent as the re-picked version of a.csv; a2, b2 and b1 failed.
    assert.deepEqual(collected.unreadable, ['a.csv', 'b.csv', 'b.csv']);
  });

  test('a name already sent is not sent again when another name fails later', async () => {
    // a.csv's newest version fails, so its older copy on screen is sent. Then
    // b.csv's placeholder fails too: a.csv must not be picked a second time.
    const files = [
      item('a1', 'a.csv', 1_000),
      item('a2', 'a.csv', 2_000, '', 'server'),
      item('b1', 'b.csv', 3_000, '', 'server'),
      item('b2', 'b.csv', 4_000, '', 'server'),
    ];
    const missing = new AppError({ kind: 'server', what: 'a', why: 'b', how: 'c', status: 404 });

    const collected = await collectRequestFiles(files, initialHistoryState, () => Promise.reject(missing));

    assert.equal(collected.type, 'ready');
    if (collected.type !== 'ready') return;
    // One baseline version per name: the request never carries a.csv twice.
    assert.deepEqual(
      collected.files.map((file) => file.id),
      ['a1'],
    );
    assert.deepEqual(
      collected.failed.map((version) => version.id),
      ['a2', 'b2', 'b1'],
    );
  });

  test('an NFC pin is honored for an NFD name, and a failed pinned version falls back', async () => {
    // The server lists the name composed (NFC); the screen shows it decomposed
    // (NFD). The pin is stored under the listing's spelling and names the
    // OLDER version, so it is only followed when the two spellings meet: the
    // tab default (latest) would pick the newer, held version without a read.
    const name = 'caf\u00e9.csv'.normalize('NFD');
    assert.notEqual(name, 'caf\u00e9.csv');
    const files = [item('a1', name, 1_000, '', 'server'), item('a2', name, 2_000)];
    const state: HistoryState = { ...initialHistoryState, pins: { 'caf\u00e9.csv': 'v-a1' } };
    const missing = new AppError({ kind: 'server', what: 'a', why: 'b', how: 'c', status: 404 });
    const asked: string[] = [];

    const collected = await collectRequestFiles(files, state, (version) => {
      asked.push(version.versionId);
      return Promise.reject(missing);
    });

    // The pinned version is read first. It fails, so the name is picked again
    // among the versions left, and the newer held version is sent.
    assert.deepEqual(asked, ['v-a1']);
    assert.equal(collected.type, 'ready');
    if (collected.type !== 'ready') return;
    assert.deepEqual(
      collected.files.map((file) => file.id),
      ['a2'],
    );
  });

  test('an NFD pin is honored for an NFC name, and a failed pinned version falls back', async () => {
    // The mirror of the case above: the listing reported the name decomposed
    // (NFD), so the pin key is NFD while the screen's file name is NFC.
    const nfc = 'caf\u00e9.csv';
    const nfd = nfc.normalize('NFD');
    assert.notEqual(nfd, nfc);
    const files = [item('a1', nfc, 1_000, '', 'server'), item('a2', nfc, 2_000)];
    const state: HistoryState = { ...initialHistoryState, pins: { [nfd]: 'v-a1' } };
    const missing = new AppError({ kind: 'server', what: 'a', why: 'b', how: 'c', status: 404 });
    const asked: string[] = [];

    const collected = await collectRequestFiles(files, state, (version) => {
      asked.push(version.versionId);
      return Promise.reject(missing);
    });

    assert.deepEqual(asked, ['v-a1']);
    assert.equal(collected.type, 'ready');
    if (collected.type !== 'ready') return;
    assert.deepEqual(
      collected.files.map((file) => file.id),
      ['a2'],
    );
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
    test(`a ${status} fallback sends one version per name, keeping what was already read`, async () => {
      // Two versions of one name are on screen and a third version is a
      // placeholder that triggers the 403/409: the fallback sends the newest
      // version the screen holds of the first name once, plus the other name.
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

  test('a name the screen holds is one group even when its spelling differs', () => {
    // The same Korean name, once composed (NFC) and once decomposed (NFD).
    const composed = '한글.csv'.normalize('NFC');
    const decomposed = '한글.csv'.normalize('NFD');
    // The newest version is the decomposed placeholder whose content cannot
    // be read; the screen holds only the older composed version.
    const files = [item('n1', composed, 1_000), item('n2', decomposed, 2_000, '', 'server')];

    // Both spellings are one name, so the version the screen holds is sent
    // instead of the name dropping out.
    assert.deepEqual(
      fallbackFiles(files, initialHistoryState).map((file) => file.id),
      ['n1'],
    );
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

describe('a version another window pinned joins the screen', () => {
  const listing = listingOf([
    {
      name: 'report.csv',
      pinned: 'v3',
      versions: [
        { versionId: 'v1', name: 'report.csv', insertDateMs: 1_000 },
        { versionId: 'v2', name: 'report.csv', insertDateMs: 2_000 },
        { versionId: 'v3', name: 'report.csv', insertDateMs: 3_000 },
      ],
    },
    { name: 'orders.csv', versions: [{ versionId: 'v9', name: 'orders.csv', insertDateMs: 9_000 }] },
  ]);

  test('only the pinned version this screen lacks is added', () => {
    const shown = item('history-v1', 'report.csv', 1_000, 'stored', 'server');
    shown.serverVersionId = 'v1';
    const missing = missingPinnedVersions([shown], listing);
    // Unpinned versions this screen never loaded (v2, v9) stay off the screen.
    assert.deepEqual(
      missing.map((file) => file.serverVersionId),
      ['v3'],
    );
    const state: HistoryState = { policy: 'latest', pins: pinsFromListing(listing) };
    assert.equal(pickHistoryVersion([shown, ...missing], state)[0]?.serverVersionId, 'v3');
  });

  test('a pinned version already on screen is not added again', () => {
    const shown = item('history-v3', 'report.csv', 3_000, 'stored', 'server');
    shown.serverVersionId = 'v3';
    assert.deepEqual(missingPinnedVersions([shown], listing), []);
  });

  test('the DB tab adds the missing pinned version before it compares baselines', () => {
    const source = readFileSync(
      new URL('../../src/features/database/DatabaseTab.tsx', import.meta.url),
      'utf8',
    );
    const sync = source.slice(
      source.indexOf('const syncPinsFromServer = '),
      source.indexOf('const consumedHandoffId = '),
    );
    assert.match(
      sync,
      /missingPinnedVersions\(stateRef\.current\.files, listing\)[^]*type: 'restoreHistory', items: missing[^]*missing\.length > 0 \|\| baselineIdsChanged/,
    );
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
    // The saved file keeps the version id the server reported, as `markFilesSaved` sets it.
    const saved = { ...item('f1', 'report.csv', 1_000, '1,a'), serverVersionId: 'v1' };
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

describe('DB tab history shows one row per stored version', () => {
  test('the list returning the saved version after a save keeps one row', () => {
    let state = databaseReducer(initialDatabaseState, {
      type: 'mergeFiles',
      items: [item('f1', 'report.csv', 1_500)],
    });
    state = databaseReducer(state, {
      type: 'markFilesSaved',
      mappings: [{ id: 'f1', insertDateMs: 9_000, versionId: 'v9' }],
    });
    const listing = listingOf([
      { name: 'report.csv', versions: [{ versionId: 'v9', name: 'report.csv', insertDateMs: 9_000 }] },
    ]);

    const merged = mergeRestoredFiles(state.files, listing);

    assert.deepEqual(
      merged.map((file) => file.id),
      ['f1'],
    );
  });

  test('a placeholder that arrives before the save leaves one row with content', () => {
    let state = databaseReducer(initialDatabaseState, {
      type: 'mergeFiles',
      items: [item('f1', 'report.csv', 1_500)],
    });
    const listing = listingOf([
      { name: 'report.csv', versions: [{ versionId: 'v9', name: 'report.csv', insertDateMs: 9_000 }] },
    ]);
    // The list is applied first, so its placeholder is on screen too.
    state = databaseReducer(state, { type: 'restoreHistory', items: mergeRestoredFiles(state.files, listing) });
    assert.equal(state.files.length, 2);

    state = databaseReducer(state, {
      type: 'markFilesSaved',
      mappings: [{ id: 'f1', insertDateMs: 9_000, versionId: 'v9' }],
    });

    assert.deepEqual(
      state.files.map((file) => file.id),
      ['f1'],
    );
    const [kept] = state.files;
    assert.ok(kept && kept.file.size > 0);
    assert.equal(kept?.serverVersionId, 'v9');
  });
});

describe('DB tab history duplicate detection by server version', () => {
  function unsaved(name: string, rows: string) {
    return item(`unsaved-${name}`, name, 1_000, rows);
  }

  function listingAt(name: string, versionId: string) {
    return listingOf([{ name, versions: [{ versionId, name, insertDateMs: 1_000 }] }]);
  }

  test('an unsaved file and a stored version at the same time are both kept when merging', () => {
    const unsavedFile = unsaved('a.csv', '1,one');
    const merged = mergeRestoredFiles([unsavedFile], listingAt('a.csv', 'v-x'));

    assert.equal(merged.length, 2);
    assert.deepEqual(merged.map((file) => file.id).sort(), [`history-v-x`, unsavedFile.id].sort());
  });

  test('two files with the same server version id keep only one when merging', () => {
    const stored = {
      ...item('s1', 'a.csv', 2_000),
      serverVersionId: 'v-x',
    };
    const merged = mergeRestoredFiles([stored], listingAt('a.csv', 'v-x'));

    assert.deepEqual(
      merged.map((file) => file.id),
      ['s1'],
    );
  });

  test('an unsaved file and a stored version at the same time are both kept when restoring', () => {
    const unsavedFile = unsaved('a.csv', '1,one');
    const stored = {
      id: 'history-v-x',
      file: new File([], 'a.csv', { type: 'text/csv' }),
      name: 'a.csv',
      size: 10,
      insertedAt: 1_000,
      source: 'server' as const,
      serverVersionId: 'v-x',
    };
    let state = databaseReducer(initialDatabaseState, {
      type: 'mergeFiles',
      items: [unsavedFile],
    });
    state = databaseReducer(state, { type: 'restoreHistory', items: [stored] });

    assert.equal(state.files.length, 2);
    assert.deepEqual(
      state.files.map((file) => file.id).sort(),
      [stored.id, unsavedFile.id].sort(),
    );
  });

  test('two files with the same server version id keep only one when restoring', () => {
    const first = {
      id: 'history-v-x',
      file: new File([], 'a.csv', { type: 'text/csv' }),
      name: 'a.csv',
      size: 10,
      insertedAt: 1_000,
      source: 'server' as const,
      serverVersionId: 'v-x',
    };
    const second = { ...first, id: 'history-v-x-copy', insertedAt: 3_000 };
    let state = databaseReducer(initialDatabaseState, {
      type: 'mergeFiles',
      items: [item('f1', 'b.csv', 500)],
    });
    state = databaseReducer(state, { type: 'restoreHistory', items: [first, second] });

    assert.deepEqual(
      state.files.map((file) => file.id),
      ['f1', 'history-v-x'],
    );
  });

  test('a version that only joins a name keeps the analysis on screen current', () => {
    const newest = item('f1', 'a.csv', 2_000);
    const older = {
      id: 'history-v-x',
      file: new File([], 'a.csv', { type: 'text/csv' }),
      name: 'a.csv',
      size: 10,
      insertedAt: 1_000,
      source: 'server' as const,
      serverVersionId: 'v-x',
    };
    const before = databaseReducer(initialDatabaseState, { type: 'mergeFiles', items: [newest] });
    const joined = databaseReducer(before, { type: 'restoreHistory', items: [older], sameBaseline: true });
    assert.deepEqual(
      joined.files.map((file) => file.id),
      ['history-v-x', 'f1'],
    );
    assert.equal(joined.fileRevision, before.fileRevision);
    // Without the promise the request may send another file, so the analysis is old.
    const other = databaseReducer(before, { type: 'restoreHistory', items: [older] });
    assert.equal(other.fileRevision, before.fileRevision + 1);
  });
});

describe('DB tab history compares by server version id first', () => {
  test('an unsaved file and a stored version at the same time stay apart in both paths', () => {
    const unsaved = item('u1', 'a.csv', 1_000, '1,one');
    const listing = listingOf([
      { name: 'a.csv', versions: [{ versionId: 'v-x', name: 'a.csv', insertDateMs: 1_000 }] },
    ]);
    // A file without a version id is never the same version as a stored one,
    // even at the same name and insert time.
    assert.equal(isSameStoredVersion(unsaved, { name: 'a.csv', insertedAt: 1_000, serverVersionId: 'v-x' }), false);
    assert.equal(isSameStoredVersion({ name: 'a.csv', insertedAt: 1_000, serverVersionId: 'v-x' }, unsaved), false);

    assert.equal(mergeRestoredFiles([unsaved], listing).length, 2);

    const stored = {
      id: 'history-v-x',
      file: new File([], 'a.csv', { type: 'text/csv' }),
      name: 'a.csv',
      size: 10,
      insertedAt: 1_000,
      source: 'server' as const,
      serverVersionId: 'v-x',
    };
    let state = databaseReducer(initialDatabaseState, { type: 'mergeFiles', items: [unsaved] });
    state = databaseReducer(state, { type: 'restoreHistory', items: [stored] });
    assert.equal(state.files.length, 2);
  });

  test('a stored copy next to an unsaved pick is not matched by name and time either way', () => {
    // The existing file carries an id and the incoming one does not: the id
    // side decides, so the two are not one version.
    const saved = { ...item('s1', 'a.csv', 1_000, '1,a'), serverVersionId: 'v-x' };
    const incoming = { name: 'a.csv', insertedAt: 1_000 };
    assert.equal(isSameStoredVersion(saved, incoming), false);
    assert.equal(isSameStoredVersion(incoming, saved), false);
  });

  test('the same server version id is one version, whatever the name or time', () => {
    assert.equal(
      isSameStoredVersion(
        { name: 'a.csv', insertedAt: 1_000, serverVersionId: 'v-x' },
        { name: 'b.csv', insertedAt: 9_000, serverVersionId: 'v-x' },
      ),
      true,
    );
    assert.equal(
      isSameStoredVersion(
        { name: 'a.csv', insertedAt: 1_000, serverVersionId: 'v-x' },
        { name: 'a.csv', insertedAt: 1_000, serverVersionId: 'v-y' },
      ),
      false,
    );
  });
});

describe('DB tab history keeps the history from before a reanalyze', () => {
  test('a defer and a reanalyze keep it for the later merge, a restore and none do not', () => {
    assert.equal(keepPendingHistoryBefore('defer'), true);
    assert.equal(keepPendingHistoryBefore('reanalyze'), true);
    assert.equal(keepPendingHistoryBefore('restore'), false);
    assert.equal(keepPendingHistoryBefore('none'), false);
  });
});

describe('DB tab history saves', () => {
  /** The file each `read` call was handed, in the order the run processed them. */
  function saveDeps(overrides: Partial<Parameters<typeof saveHistoryFiles>[1]> = {}) {
    const saved: Array<{ id: string; insertDateMs: number; versionId: string }> = [];
    const readNames: string[] = [];
    const unavailable: Array<number | null> = [];
    const deps: Parameters<typeof saveHistoryFiles>[1] = {
      isClosed: () => false,
      read: (file: File) => {
        readNames.push(file.name);
        return Promise.resolve(`content:${file.name}`);
      },
      add: (request) =>
        Promise.resolve({ insertDateMs: 9_000, versionId: `v-${request.contentBase64}` }),
      saved: (mapping) => saved.push({ id: mapping.id, insertDateMs: mapping.insertDateMs, versionId: mapping.versionId }),
      unavailable: (status) => unavailable.push(status),
      ...overrides,
    };
    return { deps, saved, readNames, unavailable };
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

  test('a server failure is named once at the end, without blocking the rest', async () => {
    const failed: string[][] = [];
    const { deps, saved } = saveDeps({
      failed: (names) => failed.push([...names]),
      add: async (request) => {
        if (request.contentBase64 === 'content:a.csv') {
          throw new AppError({ kind: 'server', what: 'a', why: 'b', how: 'c', status: 500 });
        }
        return { insertDateMs: 9_000, versionId: `v-${request.contentBase64}` };
      },
    });

    await saveHistoryFiles([item('a1', 'a.csv', 1_000), item('b1', 'b.csv', 1_100)], deps);

    // Only the file that failed is named, in one notice; the next file is stored.
    assert.deepEqual(failed, [['a.csv']]);
    assert.deepEqual(
      saved.map((entry) => entry.id),
      ['b1'],
    );
    assert.equal(saved[0]?.versionId, 'v-content:b.csv');
  });

  test('a server error status also reports the screen ids of the failed files', async () => {
    const failedIds: string[][] = [];
    const { deps } = saveDeps({
      failed: (_names, ids) => failedIds.push([...ids]),
      add: async (request) => {
        if (request.contentBase64 !== 'content:b.csv') {
          throw new AppError({ kind: 'server', what: 'a', why: 'b', how: 'c', status: 500 });
        }
        return { insertDateMs: 9_000, versionId: 'v-b' };
      },
    });

    // Two files of one name fail: each keeps its own id for the next try.
    await saveHistoryFiles(
      [item('a1', 'a.csv', 1_000), item('b1', 'b.csv', 1_100), item('a2', 'a.csv', 1_200)],
      deps,
    );

    assert.deepEqual(failedIds, [['a1', 'a2']]);
  });

  test('a file whose answer never arrived is named but not tried again', async () => {
    // The server may have stored it before the answer was lost; sending it
    // again would store a second, newer version of the same content.
    const failed: Array<{ names: string[]; ids: string[] }> = [];
    const { deps } = saveDeps({
      failed: (names, ids) => failed.push({ names: [...names], ids: [...ids] }),
      add: async (request) => {
        if (request.contentBase64 === 'content:a.csv') throw new Error('network down');
        // An answer without a version is as unknown as a lost one.
        throw new AppError({ kind: 'server', what: 'a', why: 'b', how: 'c' });
      },
    });

    await saveHistoryFiles([item('a1', 'a.csv', 1_000), item('b1', 'b.csv', 1_100)], deps);

    assert.deepEqual(failed, [{ names: ['a.csv', 'b.csv'], ids: [] }]);
  });

  test('a file whose content could not be read is tried again', async () => {
    const failedIds: string[][] = [];
    const { deps } = saveDeps({
      failed: (_names, ids) => failedIds.push([...ids]),
      read: () => Promise.reject(new Error('read failed')),
    });

    await saveHistoryFiles([item('a1', 'a.csv', 1_000)], deps);

    assert.deepEqual(failedIds, [['a1']]);
  });
});

/*
 * The tab component needs a DOM, so the two wiring rules below are checked as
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
});

/*
 * The upload size check runs inside `addFiles` in the tab component, so the
 * rule is checked as source text, as the wiring rules above are: the check is
 * fed `sentFilesAfterAdd(files, newItems)`, every file the server receives for
 * the add (all new files stored in the history plus the analyze baseline).
 */
describe('DB tab upload size check', () => {
  const source = readFileSync(
    new URL('../../src/features/database/DatabaseTab.tsx', import.meta.url),
    'utf8',
  );

  test('the size check measures every file the server receives for the add', () => {
    assert.match(
      source,
      /sentFilesAfterAdd\(\s*stateRef\.current\.files,\s*newItems as readonly DatabaseFileItemWithHistory\[\],\s*historyRef\.current,\s*\)/,
    );
    assert.match(
      source,
      /sentFilesAfterAddWithReserved\(\s*stateRef\.current\.files,\s*newItems as readonly DatabaseFileItemWithHistory\[\],\s*reserved,\s*historyRef\.current,\s*\)/,
    );
    // The check must never see the whole `incoming` batch, which includes the
    // files validation turned down.
    assert.doesNotMatch(source, /sentFilesAfterAdd\(\s*stateRef\.current\.files,\s*incoming/);
    assert.match(source, /checkCombinedSizeForItems: \(_combined, newItems\) =>/);
    assert.match(source, /prepareTabUploadBatch\(incoming, \[\],/);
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

  test('two same-name files added together are both counted toward the limit', () => {
    const limit = 100;
    // Each file is under the single-file limit, but together they exceed the
    // combined limit once the history store is counted.
    const first = item('new-1', 'report.csv', 1_000);
    first.size = 60;
    const second = item('new-2', 'report.csv', 2_000);
    second.size = 60;

    // The analyze request sends only the newest baseline of the name.
    const analyzed = requestFilesAfterAdd([], [first, second], initialHistoryState);
    assert.deepEqual(
      analyzed.map((file) => file.id),
      ['new-2'],
    );
    assert.equal(checkTotalUploadBytes(analyzed, limit), null);

    // Both files are also stored in the history, so both are sent.
    const sent = sentFilesAfterAdd([], [first, second], initialHistoryState);
    assert.deepEqual(
      sent.map((file) => file.id),
      ['new-2', 'new-1'],
    );
    assert.ok(checkTotalUploadBytes(sent, limit) !== null);
  });

  test('a batch of same-name files over the limit is rejected before they join', () => {
    const incoming = [new File(['a'], 'report.csv'), new File(['b'], 'report.csv')];
    let next = 0;
    const batch = prepareTabUploadBatch(incoming, [], {
      currentTab: 'database',
      hasActiveResult: false,
      fromHandoff: false,
      validateFile: () => null,
      createItem: (file: File): DatabaseFileItemWithHistory => {
        next += 1;
        return {
          id: `new-${next}`,
          file,
          name: file.name,
          size: 60,
          insertedAt: next * 1_000,
          source: 'memory',
        };
      },
      buildRejectedError: buildRejectedFilesError,
      checkCombinedSizeForItems: (_combined, newItems) =>
        checkTotalUploadBytes(sentFilesAfterAdd([], newItems, initialHistoryState), 100),
    });

    assert.equal(batch.kind, 'rejected');
    if (batch.kind !== 'rejected') return;
    assert.equal(batch.error.kind, 'tooLarge');
  });

  test('a same-name new file under `oldest` is counted too because the history stores it', () => {
    const limit = 100;
    const existing = item('a1', 'customers.csv', 1_000);
    existing.size = 35;
    const other = item('b1', 'orders.csv', 2_000);
    other.size = 35;
    const newest = item('new-1', 'customers.csv', 3_000);
    newest.size = 35;

    // `oldest` and a pin keep the older baseline for analysis, but the new
    // same-name file is still stored in the history, so it is counted.
    const oldest: HistoryState = { ...initialHistoryState, policy: 'oldest' };
    const sentOldest = sentFilesAfterAdd([existing, other], [newest], oldest);
    assert.deepEqual(
      sentOldest.map((file) => file.id),
      ['a1', 'b1', 'new-1'],
    );
    assert.ok(checkTotalUploadBytes(sentOldest, limit) !== null);

    const pinned: HistoryState = { ...initialHistoryState, pins: { 'customers.csv': 'a1' } };
    assert.deepEqual(
      sentFilesAfterAdd([existing, other], [newest], pinned).map((file) => file.id),
      ['a1', 'b1', 'new-1'],
    );

    // Under `latest` the new file is both the baseline and the history entry:
    // it is counted once.
    const sentLatest = sentFilesAfterAdd([existing, other], [newest], initialHistoryState);
    assert.deepEqual(
      sentLatest.map((file) => file.id),
      ['new-1', 'b1'],
    );
    assert.equal(checkTotalUploadBytes(sentLatest, limit), null);
  });

  test('reserved handoff files are counted once they will be stored in the history', () => {
    const limit = 100;
    const existing = item('a1', 'customers.csv', 1_000);
    existing.size = 70;
    const handoff = new File([new Uint8Array(40)], 'customers.csv');
    const oldest: HistoryState = { ...initialHistoryState, policy: 'oldest' };

    // The handoff file is not the `oldest` baseline, but it will be stored in
    // the history, so the reserved check counts it with the baseline.
    const reserved = sentFilesAfterAddWithReserved([existing], [], [handoff], oldest);
    assert.deepEqual(
      reserved.map((file) => file.size),
      [70, 40],
    );
    assert.ok(checkTotalUploadBytes(reserved, limit) !== null);
    // No reserved handoff files: the same as the direct add.
    assert.deepEqual(
      sentFilesAfterAddWithReserved([existing], [], [], oldest).map((file) => file.id),
      ['a1'],
    );
  });

  test('a rejected same-batch file does not make the accepted files too large', () => {
    // The size check receives the accepted items only (`newItems`), so a file
    // that is too large on its own is skipped instead of rejecting a.csv.
    const small = new File([new Uint8Array(1_000)], 'a.csv');
    const tooBig = new File([new Uint8Array(MAX_TOTAL_UPLOAD_BYTES + 1)], 'big.csv');
    // What the check received, to show it saw the accepted file only.
    let checkedNames: string[] = [];
    const batch = prepareTabUploadBatch([small, tooBig], [], {
      currentTab: 'database',
      hasActiveResult: false,
      fromHandoff: false,
      validateFile: checkDatabaseFile,
      createItem: (file: File): DatabaseFileItemWithHistory => ({
        id: `new-${file.name}`,
        file,
        name: file.name,
        size: file.size,
        insertedAt: 1_000,
        source: 'memory',
      }),
      buildRejectedError: buildRejectedFilesError,
      checkCombinedSize: (files) => {
        checkedNames = files.map((file) => String('name' in file ? file.name : ''));
        return null;
      },
    });

    assert.deepEqual(checkedNames, ['a.csv']);

    assert.equal(batch.kind, 'accepted');
    if (batch.kind !== 'accepted') return;
    assert.deepEqual(
      batch.newItems.map((file) => file.name),
      ['a.csv'],
    );
    assert.deepEqual(
      batch.rejected.map((entry) => entry.name),
      ['big.csv'],
    );
  });
});

describe('DB tab history version size limit', () => {
  function placeholder(id: string, name: string, insertedAt: number, size: number): DatabaseFileItemWithHistory {
    return {
      id: `history-${id}`,
      file: new File([], name, { type: 'text/csv' }),
      name,
      size,
      insertedAt,
      source: 'server',
      serverVersionId: id,
    };
  }

  test('a listed version over the limit is reported with its size and never fetched', async () => {
    const huge = placeholder('v1', 'big.csv', 1_000, 60 * 1024 * 1024);
    const asked: string[] = [];
    const collected = await collectRequestFiles([huge], initialHistoryState, (version) => {
      asked.push(version.versionId);
      return Promise.resolve(new File(['x'], 'big.csv'));
    });

    assert.deepEqual(asked, []);
    assert.equal(collected.type, 'empty');
    if (collected.type !== 'empty') return;
    assert.deepEqual(collected.tooLarge, [
      { name: 'big.csv', id: huge.id, size: 60 * 1024 * 1024 },
    ]);
    assert.deepEqual(collected.unreadable, []);
    assert.equal(collected.failed.length, 0);
  });

  test('the listed size is checked against the limit before fetching', async () => {
    const maxBytes = 1_000;
    const atLimit = placeholder('v1', 'at.csv', 1_000, maxBytes);
    const over = placeholder('v2', 'over.csv', 2_000, maxBytes + 1);
    const asked: string[] = [];
    const collected = await collectRequestFiles(
      [atLimit, over],
      initialHistoryState,
      (version) => {
        asked.push(version.versionId);
        return Promise.resolve(new File(['ok'], version.name));
      },
      maxBytes,
    );

    assert.deepEqual(asked, ['v1']);
    assert.equal(collected.type, 'ready');
    if (collected.type !== 'ready') return;
    assert.deepEqual(
      collected.files.map((file) => file.name),
      ['at.csv'],
    );
    assert.deepEqual(
      collected.tooLarge.map((version) => version.name),
      ['over.csv'],
    );
  });

  test('when the pinned version is over the limit, another version of the name is sent instead', async () => {
    const huge = placeholder('v1', 'customers.csv', 1_000, 60 * 1024 * 1024);
    const small = placeholder('v2', 'customers.csv', 2_000, 1_000);
    const state: HistoryState = { ...initialHistoryState, pins: { 'customers.csv': 'v1' } };
    const asked: string[] = [];
    const collected = await collectRequestFiles([huge, small], state, (version) => {
      asked.push(version.versionId);
      return Promise.resolve(new File(['ok'], version.name));
    });

    assert.deepEqual(asked, ['v2']);
    assert.equal(collected.type, 'ready');
    if (collected.type !== 'ready') return;
    assert.deepEqual(
      collected.files.map((file) => file.serverVersionId),
      ['v2'],
    );
    assert.deepEqual(
      collected.tooLarge.map((version) => version.id),
      [huge.id],
    );
  });

  test('the too-large reason names the file and the size limit', () => {
    const version = { name: 'big.csv', id: 'history-v1', size: 60 * 1024 * 1024 };
    const entries = collectedRejectedEntries({ unreadable: [], tooLarge: [version] });
    assert.equal(entries.length, 1);
    assert.equal(entries[0]?.name, 'big.csv');
    const error = entries[0]?.error;
    assert.ok(error !== undefined);
    assert.equal(error.kind, 'tooLarge');
    assert.ok(error.what.includes('big.csv'));
    assert.ok(error.why.includes('50MB'));
    assert.deepEqual(
      collectedFailedIds({ failed: [{ name: 'a.csv', id: 'history-a' }], tooLarge: [version] }),
      ['history-a', 'history-v1'],
    );
    const smallLimit = historyVersionTooLargeError([version], 100);
    assert.ok(smallLimit.why.includes('100B'));
  });

  test('a request with nothing to send reports the too-large version', () => {
    const version = { name: 'big.csv', id: 'history-v1', size: 60 * 1024 * 1024 };
    const fallback = new AppError({ kind: 'unreadable', what: 'a', why: 'b', how: 'c' });
    const error = historyRetryFailure([], fallback, null, [version]);
    assert.equal(error.kind, 'tooLarge');
    assert.ok(error.what.includes('big.csv'));
  });
});

describe('DB tab history save failure notice', () => {
  const source = readFileSync(
    new URL('../../src/features/database/DatabaseTab.tsx', import.meta.url),
    'utf8',
  );

  test('a history save failure sends the transient notice, not the sticky one', () => {
    assert.match(
      source,
      /failed: \(names, retryIds\) => \{\s*for \(const id of retryIds\) historyFailedIdsRef\.current\.add\(id\);\s*dispatchSynced\(\{ type: 'showTransientNoticeError', error: historySaveFailedNotice\(names\) \}\);/,
    );
    assert.doesNotMatch(source, /updateNoticeError', error: historySaveFailedNotice/);
  });
});

describe('DB tab history restore readiness', () => {
  test('a save, an analysis, a revalidation, or a download holds the merge', () => {
    assert.equal(restoreReady({ savingDb: true, phase: 'ready', autoDownloading: false }), false);
    assert.equal(restoreReady({ savingDb: false, phase: 'analyzing', autoDownloading: false }), false);
    assert.equal(restoreReady({ savingDb: false, phase: 'revalidating', autoDownloading: false }), false);
    assert.equal(restoreReady({ savingDb: false, phase: 'ready', autoDownloading: true }), false);
  });

  test('an idle screen merges right away', () => {
    assert.equal(restoreReady({ savingDb: false, phase: 'ready', autoDownloading: false }), true);
    assert.equal(restoreReady({ savingDb: false, phase: 'idle', autoDownloading: false }), true);
    assert.equal(restoreReady({ savingDb: false, phase: 'error', autoDownloading: false }), true);
  });
});

describe('DB tab history baseline change', () => {
  const files = [item('a1', 'customers.csv', 1_000), item('a2', 'customers.csv', 2_000)];

  test('a new policy that changes the picked version is a change', () => {
    assert.equal(baselineIdsChanged(files, initialHistoryState, initialHistoryState), false);
    const oldest: HistoryState = { ...initialHistoryState, policy: 'oldest' };
    assert.equal(baselineIdsChanged(files, initialHistoryState, oldest), true);
    assert.equal(baselineIdsChanged(files, oldest, initialHistoryState), true);
    assert.equal(baselineIdsChanged(files, oldest, oldest), false);
  });

  test('a new pin on a present version is a change, a pin on a missing one is not', () => {
    const pinned: HistoryState = { ...initialHistoryState, pins: { 'customers.csv': 'a1' } };
    assert.equal(baselineIdsChanged(files, initialHistoryState, pinned), true);
    const missing: HistoryState = { ...initialHistoryState, pins: { 'customers.csv': 'zzz' } };
    // A pin that is not on screen leaves the baseline as it is.
    assert.equal(baselineIdsChanged(files, initialHistoryState, missing), false);
  });

  test('a list change moves the baseline only when a request would send other files', () => {
    const state = initialHistoryState;
    const newest = item('f1', 'a.csv', 2_000);
    const before = { files: [newest], state };
    const withOlder = [item('f0', 'a.csv', 1_000), newest];
    assert.equal(baselinesDiffer(before, { files: withOlder, state }), false);
    assert.equal(baselinesDiffer(before, { files: withOlder, state: { ...state, policy: 'oldest' } }), true);
    assert.equal(baselinesDiffer(before, { files: [newest, item('f2', 'a.csv', 3_000)], state }), true);
    assert.equal(baselinesDiffer(before, { files: [newest, item('f3', 'b.csv', 3_000)], state }), true);
    assert.equal(baselinesDiffer(before, { files: [], state }), true);
  });
});

describe('DB tab Set press and DB save do not overlap', () => {
  const source = readFileSync(
    new URL('../../src/features/database/DatabaseTab.tsx', import.meta.url),
    'utf8',
  );

  /** The body of one function declared with `const <name> = ...`. */
  function functionBody(name: string, next: string): string {
    const start = source.indexOf(`const ${name} = `);
    const end = source.indexOf(next, start);
    assert.ok(start !== -1 && end > start, `${name} is still declared before ${next}`);
    return source.slice(start, end);
  }

  test('a save does not start while a Set press waits for the server', () => {
    // The analysis stays `ready` during a Set press, so the save guard passed:
    // the save went out with the baseline from before the answer, and the Set
    // answer then re-analyzed a baseline the saved file did not use.
    assert.match(
      functionBody('executeSaveDb', 'const handleRequestSaveDb'),
      /setBusyNameRef\.current !== null/,
    );
  });

  test('a Set press is refused while the DB saves, and the box goes back', () => {
    const body = functionBody('handleToggleSet', 'const revalidateForSettings');
    assert.match(body, /setBusyNameRef\.current !== null \|\| stateRef\.current\.savingDb/);
    // The refused press settles the box, so it does not stay in the asked state.
    const guard = body.slice(0, body.indexOf('const decision = decidePin'));
    assert.match(guard, /setPressSeq\(\(value\) => value \+ 1\);/);
  });

  test('the Set answer is applied to the history at answer time, not to the clicked snapshot', () => {
    const body = functionBody('handleToggleSet', 'const revalidateForSettings');
    // The answer is applied to the current history, not a snapshot taken when
    // the user clicked, so a pin another action cleared meanwhile stays cleared.
    assert.match(body, /const current = historyRef\.current;/);
    assert.match(body, /applyServerPin\(current, press\.name, outcome\.pinned\)/);
    assert.doesNotMatch(body, /applyServerPin\(before,/);
    // The baseline change is measured against that same applied state.
    assert.match(body, /baselineIdsChanged\(stateRef\.current\.files, current, next\)/);
    assert.doesNotMatch(body, /const before = historyRef\.current;/);
  });

  test('a changed baseline moves the file revision on before the new analysis starts', () => {
    const body = functionBody('handleToggleSet', 'const revalidateForSettings');
    const changedAt = body.indexOf('if (!baselineIdsChanged(');
    assert.ok(changedAt !== -1, 'the baseline check is still there');
    const afterChange = body.slice(changedAt);
    const invalidateAt = afterChange.indexOf("type: 'invalidateForBaseline'");
    const analyzeAt = afterChange.indexOf('runUploadAnalyze(');
    // The stale analysis is invalidated first; the new one reads the result.
    assert.ok(invalidateAt !== -1 && analyzeAt > invalidateAt, 'invalidate before analyze');
  });

  test('a changed baseline analyzes again with no previous analysis to filter against', () => {
    // The columns of the new baseline are only known after its analysis, so
    // filtering with the old analysis drops a rename whose column that
    // analysis lacks: the same `null` the stored-version restore passes.
    const body = functionBody('handleToggleSet', 'const revalidateForSettings');
    const changedAt = body.indexOf('if (!baselineIdsChanged(');
    assert.ok(changedAt !== -1, 'the baseline check is still there');
    const afterChange = body.slice(changedAt);
    const analyzeAt = afterChange.indexOf('runUploadAnalyze(');
    assert.ok(analyzeAt !== -1, 'the new analysis starts after the baseline change');
    const args = afterChange.slice(analyzeAt + 'runUploadAnalyze('.length);
    const closeAt = args.indexOf(')');
    assert.ok(closeAt !== -1, 'the new analysis call closes');
    const passed = args
      .slice(0, closeAt)
      .split(',')
      .map((arg) => arg.trim())
      .filter((arg) => arg.length > 0);
    assert.equal(passed[5], 'null');
  });
});

describe('DB tab history revalidation after a pending restore', () => {
  const source = readFileSync(
    new URL('../../src/features/database/DatabaseTab.tsx', import.meta.url),
    'utf8',
  );

  test('a restore that starts no analysis falls through to the revalidation', () => {
    // `takePendingRestore` reports whether it started an analysis, and the
    // caller returns early only in that case, so a restore with no file to add
    // still revalidates the analysis that just succeeded.
    assert.match(source, /const takePendingRestore = \([^)]*\): boolean =>/);
    // The early return and the revalidation are two sibling statements of the
    // same block: the revalidation is not inside the restore branch.
    assert.match(
      source,
      /if \(pendingRestoreRef\.current !== null && takePendingRestore\(\)\) return false;\s*const latest = stateRef\.current;\s*if \(/,
    );
    // The restore branch is not followed by an unconditional return.
    assert.doesNotMatch(
      source,
      /if \(pendingRestoreRef\.current !== null\) \{\s*takePendingRestore\(\);\s*return false;\s*\}/,
    );
  });

  test('a listing that changes the baseline is analyzed again with no file to add', () => {
    // The listing keeps the history state from before it arrived, and the
    // merge compares the baseline against it, so a new pin or policy starts an
    // analysis even when the listing adds no file to the screen.
    assert.match(source, /const pendingHistoryBeforeRef = useRef<HistoryState \| null>\(null\);/);
    assert.match(source, /pendingHistoryBeforeRef\.current = historyBefore;/);
    assert.match(
      source,
      /if \(added\.length === 0 && !baselineIdsChanged\(cur\.files, before, historyRef\.current\)\) \{\s*return false;\s*\}/,
    );
  });

  test('a reanalyze that has to wait records the history from before the listing', () => {
    // `takePendingRestore(historyBefore)` runs while the analysis is still
    // going and returns false; the history from before the listing is recorded
    // so the argument-less call after the analysis compares against it.
    assert.match(
      source,
      /if \(keepPendingHistoryBefore\(plan\)\) pendingHistoryBeforeRef\.current = historyBefore;/,
    );
    assert.match(
      source,
      /const before = historyBefore \?\? pendingHistoryBeforeRef\.current \?\? historyRef\.current;/,
    );
  });
});

describe('DB tab reports what a handoff would add to', () => {
  const source = readFileSync(
    new URL('../../src/features/database/DatabaseTab.tsx', import.meta.url),
    'utf8',
  );

  test('each name is reported once, with whether a same-name file joins it', () => {
    const report = source.slice(
      source.indexOf('onUploadFilesChangeRef.current = onUploadFilesChange;'),
      source.indexOf('useEffect(() => {', source.indexOf('}, [state.files, pinsRevision]);')),
    );
    assert.match(report, /pickHistoryVersion\(state\.files, history\)/);
    assert.match(
      report,
      /keptOnSameName: history\.policy === 'oldest' \|\| pinnedIdOf\(history, f\.name\) !== null/,
    );
    assert.match(report, /\}, \[state\.files, pinsRevision\]\);/);
  });
});

describe('DB tab column drafts after a baseline change', () => {
  const source = readFileSync(
    new URL('../../src/features/database/DatabaseTab.tsx', import.meta.url),
    'utf8',
  );

  /** The top-level arguments of every call to `name` in the source. */
  function callArguments(name: string): string[][] {
    const calls: string[][] = [];
    let from = source.indexOf(`${name}(`);
    while (from !== -1) {
      let depth = 0;
      let current = '';
      const args: string[] = [];
      for (let index = from + name.length; index < source.length; index += 1) {
        const char = source[index]!;
        if (char === '(' || char === '[' || char === '{') depth += 1;
        if (char === ')' || char === ']' || char === '}') depth -= 1;
        if (depth === 0) break;
        if (depth === 1 && char === ',') {
          args.push(current.trim());
          current = '';
        } else if (!(depth === 1 && char === '(' && current === '')) {
          current += char;
        }
      }
      if (current.trim() !== '') args.push(current.trim());
      calls.push(args);
      from = source.indexOf(`${name}(`, from + name.length);
    }
    return calls;
  }

  test('no upload analysis measures the drafts against an analysis a baseline change made stale', () => {
    // A settings change or a retry while the new baseline is still being
    // analyzed passed the previous baseline's analysis, which dropped a draft
    // for a column only the new baseline has.
    const calls = callArguments('runUploadAnalyze').filter((args) => args.length >= 6);
    assert.ok(calls.length >= 8, 'the upload analysis calls are still found');
    for (const args of calls) {
      assert.doesNotMatch(args[5]!, /\.analysis$/, `previous analysis passed as ${args[5]}`);
    }
    assert.match(source, /previousAnalysis: AnalyzeResult \| null = analysisForDrafts\(stateRef\.current\)/);
  });
});

describe('a stored file whose server time moves the baseline', () => {
  function saved(file: DatabaseFileItemWithHistory, insertedAt: number, versionId: string) {
    return databaseReducer(
      { ...initialDatabaseState, files: [file, ...[]] },
      { type: 'markFilesSaved', mappings: [{ id: file.id, insertDateMs: insertedAt, versionId }] },
    ).files[0]!;
  }

  test('the newest version on this screen becomes older than a stored one once saved', () => {
    // This screen's clock is ahead of the server's: the new file looked newest
    // until the server reported its own, earlier insert time.
    const stored = item('history-v1', 'report.csv', 5_000, 'stored', 'server');
    stored.serverVersionId = 'v1';
    const picked = item('mem', 'report.csv', 9_000, 'picked');
    const before = [stored, picked];
    const after = [stored, saved(picked, 4_000, 'v2')];
    assert.equal(pickHistoryVersion(before, initialHistoryState)[0]?.id, 'mem');
    assert.equal(savedBaselineChanged(before, after, initialHistoryState), true);
  });

  test('a save that keeps the order keeps the baseline', () => {
    const stored = item('history-v1', 'report.csv', 5_000, 'stored', 'server');
    stored.serverVersionId = 'v1';
    const picked = item('mem', 'report.csv', 9_000, 'picked');
    const after = [stored, saved(picked, 9_001, 'v2')];
    assert.equal(savedBaselineChanged([stored, picked], after, initialHistoryState), false);
  });

  test('under Oldest the saved file can become the baseline', () => {
    const oldest: HistoryState = { ...initialHistoryState, policy: 'oldest' };
    const stored = item('history-v1', 'report.csv', 5_000, 'stored', 'server');
    stored.serverVersionId = 'v1';
    const picked = item('mem', 'report.csv', 9_000, 'picked');
    const after = [stored, saved(picked, 4_000, 'v2')];
    assert.equal(savedBaselineChanged([stored, picked], after, oldest), true);
  });

  test('the placeholder of the same stored version is the same baseline as the saved file', () => {
    // The list restored the version while it was being saved; the reducer then
    // keeps the saved file and drops the placeholder.
    const picked = item('mem', 'report.csv', 9_000, 'picked');
    const placeholder = item('history-v2', 'report.csv', 9_000, '', 'server');
    placeholder.serverVersionId = 'v2';
    const state = databaseReducer(
      { ...initialDatabaseState, files: [placeholder, picked] },
      { type: 'markFilesSaved', mappings: [{ id: 'mem', insertDateMs: 9_000, versionId: 'v2' }] },
    );
    assert.deepEqual(state.files.map((file) => file.id), ['mem']);
    assert.equal(savedBaselineChanged([placeholder, picked], state.files, initialHistoryState), false);
  });
});

describe('files a history save could not store', () => {
  test('the next DB save stores again only the failed files still on screen without a stored version', () => {
    const failed = item('f1', 'a.csv', 1_000);
    const storedSince = { ...item('f2', 'b.csv', 1_100), serverVersionId: 'v-b', source: 'server' as const };
    const placeholder = { ...item('history-v9', 'c.csv', 1_200, '', 'server'), serverVersionId: 'v9' };
    const fine = item('f4', 'd.csv', 1_300);
    const again = filesToStoreAgain(
      [failed, storedSince, placeholder, fine],
      new Set(['f1', 'f2', 'history-v9', 'gone']),
    );
    assert.deepEqual(again.map((file) => file.id), ['f1']);
  });

  test('nothing is stored again when no save failed', () => {
    assert.deepEqual(filesToStoreAgain([item('f1', 'a.csv', 1_000)], new Set()), []);
  });
});

describe('DB tab stores failed history files again on the next DB save', () => {
  const source = readFileSync(
    new URL('../../src/features/database/DatabaseTab.tsx', import.meta.url),
    'utf8',
  );

  test('a DB save tries the failed files once more, and a 403/409 is never tried again', () => {
    const start = source.indexOf('const executeSaveDb = ');
    const body = source.slice(start, source.indexOf('const runSaveWithSession', start));
    assert.match(body, /dispatchSynced\(\{ type: 'startSaveDb'[^]*storeFailedHistoryAgain\(\);/);
    const retry = source.slice(
      source.indexOf('const storeFailedHistoryAgain = '),
      source.indexOf('const analyzeAfterSavedReorder = '),
    );
    assert.match(retry, /if \(historyUnavailableRef\.current !== null\) return;/);
    assert.match(retry, /historyFailedIdsRef\.current\.clear\(\);/);
    assert.match(source, /for \(const id of retryIds\) historyFailedIdsRef\.current\.add\(id\);/);
  });
});
