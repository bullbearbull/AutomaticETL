import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  fetchHistoryPolicy,
  historyPolicyFailure,
  normalizeHistoryPolicyListing,
  saveHistoryPolicy,
} from '../../src/features/settings/api.ts';
import { AppError } from '../../src/lib/errors.ts';

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json; charset=utf-8' },
  });
}

test('the saved baseline is read from settings.policy of GET /api/history', () => {
  // A full listing body: only the setting matters, the names are ignored.
  const listing = normalizeHistoryPolicyListing({
    settings: { policy: 'oldest', pinned: {} },
    names: [{ name: 'report.csv', pinned: null, versions: [] }],
  });
  assert.deepEqual(listing, { policy: 'oldest' });
});

test('a body without a known value falls back to the default latest', () => {
  for (const payload of [null, undefined, 'text', 42, [], {}, { settings: null }, { settings: {} }]) {
    assert.deepEqual(normalizeHistoryPolicyListing(payload), { policy: 'latest' });
  }
  assert.deepEqual(normalizeHistoryPolicyListing({ settings: { policy: 'newest' } }), {
    policy: 'latest',
  });
});

test('fetchHistoryPolicy reads GET /api/history', async () => {
  const calls: string[] = [];
  const fetchImpl = (async (url: string) => {
    calls.push(url);
    return jsonResponse(200, { settings: { policy: 'oldest' }, names: [] });
  }) as unknown as typeof fetch;

  const listing = await fetchHistoryPolicy({ fetchImpl });
  assert.equal(listing.policy, 'oldest');
  assert.deepEqual(calls, ['/api/history']);
});

test('saveHistoryPolicy posts the value and keeps the one the server reports', async () => {
  const sent: { url: string; body: unknown }[] = [];
  const fetchImpl = (async (url: string, init: RequestInit) => {
    sent.push({ url, body: JSON.parse(String(init.body)) });
    return jsonResponse(200, { policy: 'oldest' });
  }) as unknown as typeof fetch;

  const kept = await saveHistoryPolicy('oldest', { fetchImpl });
  assert.equal(kept, 'oldest');
  assert.deepEqual(sent, [{ url: '/api/history/policy', body: { policy: 'oldest' } }]);
});

test('a save answer without a value keeps the value that was sent', async () => {
  const fetchImpl = (async () => jsonResponse(200, {})) as unknown as typeof fetch;
  assert.equal(await saveHistoryPolicy('oldest', { fetchImpl }), 'oldest');
});

test('a refused save rejects with an AppError and keeps its status', async () => {
  const fetchImpl = (async () =>
    jsonResponse(409, { error: '파일 이력 폴더를 읽을 수 없다.' })) as unknown as typeof fetch;

  await assert.rejects(
    () => saveHistoryPolicy('oldest', { fetchImpl }),
    (error: unknown) => {
      assert.ok(error instanceof AppError);
      assert.equal(error.status, 409);
      return true;
    },
  );
});

test('403 and 409 stop the choice, any other failure does not', () => {
  const appError = (status: number) =>
    new AppError({ kind: 'request', what: 'a', why: 'b', how: 'c', status });
  assert.deepEqual(historyPolicyFailure(appError(403)), { kind: 'forbidden', unavailable: true });
  assert.deepEqual(historyPolicyFailure(appError(409)), { kind: 'conflict', unavailable: true });
  assert.deepEqual(historyPolicyFailure(appError(500)), { kind: 'unknown', unavailable: false });
  assert.deepEqual(historyPolicyFailure(new Error('network')), {
    kind: 'unknown',
    unavailable: false,
  });
});
