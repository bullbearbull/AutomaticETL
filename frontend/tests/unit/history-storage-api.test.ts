import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  deleteAllHistory,
  deleteHistoryVersion,
  fetchHistoryListing,
  fetchHistoryUsage,
  normalizeHistoryListing,
  normalizeHistoryUsage,
} from '../../src/features/settings/historyStorageApi.ts';
import { AppError } from '../../src/lib/errors.ts';

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json; charset=utf-8' },
  });
}

test('usage keeps the folder, file count and total bytes and fills missing fields', () => {
  const full = normalizeHistoryUsage({
    path: '/home/user/.autoetl/history',
    file_count: 2,
    total_bytes: 2048,
  });
  assert.deepEqual(full, {
    path: '/home/user/.autoetl/history',
    file_count: 2,
    total_bytes: 2048,
  });

  for (const payload of [null, undefined, 'text', 42, [], {}]) {
    assert.deepEqual(normalizeHistoryUsage(payload), { path: '', file_count: 0, total_bytes: 0 });
  }
  assert.deepEqual(normalizeHistoryUsage({ path: 5, file_count: -1, total_bytes: 'big' }), {
    path: '',
    file_count: 0,
    total_bytes: 0,
  });
});

test('the listing keeps names, versions and pins and drops groups without a version', () => {
  const version = {
    version_id: 'v1',
    name: 'report.csv',
    insert_date_ms: 1766000000000,
    size: 1024,
    sha256: 'abc',
    stored_file: 'stored-1.csv',
    effective_start_date: '2026-12-18',
    effective_end_date: '2999-12-31',
    effective_start_set: true,
    effective_end_set: false,
  };
  const listing = normalizeHistoryListing({
    policy: 'oldest',
    settings: { policy: 'oldest' },
    names: [
      { name: 'report.csv', name_key: 'report.csv', pinned: 'v1', versions: [version] },
      { name: 'empty.csv', name_key: 'empty.csv', pinned: null, versions: [] },
      { name: '   ', name_key: 'blank', pinned: null, versions: [version] },
      {
        name: 'bad-version.csv',
        name_key: 'bad-version.csv',
        pinned: '',
        versions: [{ version_id: '' }, null],
      },
    ],
  });

  assert.equal(listing.policy, 'oldest');
  assert.equal(listing.names.length, 1);
  assert.equal(listing.names[0]?.name, 'report.csv');
  assert.equal(listing.names[0]?.pinned, 'v1');
  assert.equal(listing.names[0]?.versions.length, 1);
  assert.equal(listing.names[0]?.versions[0]?.version_id, 'v1');
  assert.equal(listing.names[0]?.versions[0]?.effective_start_set, true);
  assert.equal(listing.names[0]?.versions[0]?.effective_end_set, false);

  assert.deepEqual(normalizeHistoryListing(null), {
    names: [],
    policy: 'latest',
    broken_index_copies: 0,
  });
  assert.deepEqual(normalizeHistoryListing({ names: 'no', policy: 7 }), {
    names: [],
    policy: 'latest',
    broken_index_copies: 0,
  });
  assert.equal(normalizeHistoryListing({ broken_index_copies: 2 }).broken_index_copies, 2);
  assert.equal(normalizeHistoryListing({ broken_index_copies: -1 }).broken_index_copies, 0);
});

test('fetchHistoryUsage reads GET /api/history/usage', async () => {
  const calls: string[] = [];
  const fetchImpl = (async (url: string) => {
    calls.push(url);
    return jsonResponse(200, { path: '/hist', file_count: 2, total_bytes: 100 });
  }) as unknown as typeof fetch;

  const usage = await fetchHistoryUsage({ fetchImpl });
  assert.deepEqual(usage, { path: '/hist', file_count: 2, total_bytes: 100 });
  assert.deepEqual(calls, ['/api/history/usage']);
});

test('fetchHistoryListing reads GET /api/history', async () => {
  const calls: string[] = [];
  const fetchImpl = (async (url: string) => {
    calls.push(url);
    return jsonResponse(200, {
      names: [
        {
          name: 'report.csv',
          name_key: 'report.csv',
          pinned: null,
          versions: [{ version_id: 'v1', name: 'report.csv', insert_date_ms: 1, size: 10 }],
        },
      ],
      policy: 'latest',
    });
  }) as unknown as typeof fetch;

  const listing = await fetchHistoryListing({ fetchImpl });
  assert.equal(listing.names.length, 1);
  assert.equal(listing.names[0]?.versions[0]?.version_id, 'v1');
  assert.deepEqual(calls, ['/api/history']);
});

test('deleteHistoryVersion posts the version id and reads deleted', async () => {
  const sent: { url: string; body: unknown }[] = [];
  const fetchImpl = (async (url: string, init: RequestInit) => {
    sent.push({ url, body: JSON.parse(String(init.body)) });
    return jsonResponse(200, { deleted: true });
  }) as unknown as typeof fetch;

  const deleted = await deleteHistoryVersion('v1', { fetchImpl });
  assert.equal(deleted, true);
  assert.deepEqual(sent, [{ url: '/api/history/delete', body: { version_id: 'v1' } }]);
});

test('deleteHistoryVersion reports false when the server deleted nothing', async () => {
  const fetchImpl = (async () => jsonResponse(200, { deleted: false })) as unknown as typeof fetch;
  assert.equal(await deleteHistoryVersion('gone', { fetchImpl }), false);
  const empty = (async () => jsonResponse(200, {})) as unknown as typeof fetch;
  assert.equal(await deleteHistoryVersion('gone', { fetchImpl: empty }), false);
});

test('deleteAllHistory posts an empty body to /api/history/delete-all', async () => {
  const sent: { url: string; body: unknown }[] = [];
  const fetchImpl = (async (url: string, init: RequestInit) => {
    sent.push({ url, body: JSON.parse(String(init.body)) });
    return jsonResponse(200, {});
  }) as unknown as typeof fetch;

  await deleteAllHistory({ fetchImpl });
  assert.deepEqual(sent, [{ url: '/api/history/delete-all', body: {} }]);
});

test('a refused history call rejects with an AppError carrying its status', async () => {
  const fetchImpl = (async () =>
    jsonResponse(409, { error: '파일 이력 폴더를 읽을 수 없다.' })) as unknown as typeof fetch;

  await assert.rejects(
    () => fetchHistoryUsage({ fetchImpl }),
    (error: unknown) => error instanceof AppError && error.status === 409,
  );
  await assert.rejects(
    () => deleteAllHistory({ fetchImpl }),
    (error: unknown) => error instanceof AppError && error.status === 409,
  );
});
