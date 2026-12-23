import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  addHistoryFile,
  brokenListNotice,
  fetchHistoryFile,
  fetchHistoryListing,
  filesGoneFromListing,
  isHistoryUnavailable,
  listingForTab,
  normalizeHistoryListing,
  pinHistoryVersion,
  storedVersionIds,
} from '../../src/lib/historyApi.ts';
import { AppError } from '../../src/lib/errors.ts';

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json; charset=utf-8' },
  });
}

test('normalizeHistoryListing keeps names, versions, pins and policy', () => {
  const listing = normalizeHistoryListing({
    policy: 'oldest',
    names: [
      {
        name: 'report.csv',
        pinned: 'v1',
        versions: [
          { version_id: 'v2', name: 'report.csv', insert_date_ms: 2000, size: 20 },
          {
            version_id: 'v1',
            name: 'report.csv',
            insert_date_ms: 1000,
            size: 10,
            effective_start_date: '2026-01-01',
            effective_end_date: '2026-12-31',
          },
          { name: 'broken.csv' },
        ],
      },
    ],
  });

  assert.equal(listing.policy, 'oldest');
  assert.equal(listing.names[0]?.pinned, 'v1');
  assert.deepEqual(
    listing.names[0]?.versions.map((version) => version.versionId),
    ['v2', 'v1'],
  );
  assert.equal(listing.names[0]?.versions[1]?.effectiveStartDate, '2026-01-01');
});

test('a list set aside as broken is told only while nothing has been kept since', () => {
  const lost = normalizeHistoryListing({ policy: 'latest', names: [], broken_index_copies: 1 });
  assert.equal(lost.listBroken, true);
  assert.match(brokenListNotice(lost)?.what ?? '', /불러오지 못했어요/);

  const names = [{ name: 'a.csv', pinned: null, versions: [] }];
  const goneOn = normalizeHistoryListing({ policy: 'latest', names, broken_index_copies: 1 });
  assert.equal(brokenListNotice(goneOn), null);
  assert.equal(brokenListNotice(normalizeHistoryListing({ policy: 'latest', names: [] })), null);
});

test('fetchHistoryListing reads GET /api/history', async () => {
  const fetchImpl = (async () =>
    jsonResponse(200, {
      policy: 'latest',
      names: [{ name: 'a.csv', pinned: null, versions: [{ version_id: 'v1', name: 'a.csv', insert_date_ms: 5 }] }],
    })) as unknown as typeof fetch;

  const listing = await fetchHistoryListing({ fetchImpl });
  assert.equal(listing.names[0]?.name, 'a.csv');
  assert.equal(listing.names[0]?.versions[0]?.insertDateMs, 5);
});

test('addHistoryFile posts the file and returns the stored version', async () => {
  const sent: { url: string; body: unknown }[] = [];
  const fetchImpl = (async (url: string, init: RequestInit) => {
    sent.push({ url, body: JSON.parse(String(init.body)) });
    return jsonResponse(200, {
      version: { version_id: 'v9', name: 'report.csv', insert_date_ms: 9000, size: 12 },
    });
  }) as unknown as typeof fetch;

  const version = await addHistoryFile({ filename: 'report.csv', contentBase64: 'aWQsMQ==' }, { fetchImpl });
  assert.equal(version.versionId, 'v9');
  assert.equal(sent[0]?.url, '/api/history/add');
  assert.deepEqual(sent[0]?.body, { filename: 'report.csv', content_base64: 'aWQsMQ==' });
});

test('fetchHistoryFile asks for one insert time and rebuilds the file', async () => {
  const bodies: unknown[] = [];
  const fetchImpl = (async (_url: string, init: RequestInit) => {
    bodies.push(JSON.parse(String(init.body)));
    return jsonResponse(200, {
      version: { version_id: 'v1', name: 'report.csv', insert_date_ms: 1000, size: 5 },
      content_base64: Buffer.from('id,name\n1,x\n', 'utf-8').toString('base64'),
    });
  }) as unknown as typeof fetch;

  const file = await fetchHistoryFile({ name: 'report.csv', insertDateMs: 1000 }, { fetchImpl });
  assert.deepEqual(bodies[0], { name: 'report.csv', insert_date_ms: 1000 });
  assert.equal(file.name, 'report.csv');
  assert.equal(await file.text(), 'id,name\n1,x\n');
});

test('403 and 409 are the two history failures that fall back to this screen', () => {
  const forbidden = new AppError({ kind: 'forbidden', what: 'a', why: 'b', how: 'c', status: 403 });
  const conflict = new AppError({ kind: 'request', what: 'a', why: 'b', how: 'c', status: 409 });
  const server = new AppError({ kind: 'server', what: 'a', why: 'b', how: 'c', status: 500 });
  assert.equal(isHistoryUnavailable(forbidden), true);
  assert.equal(isHistoryUnavailable(conflict), true);
  assert.equal(isHistoryUnavailable(server), false);
  assert.equal(isHistoryUnavailable(new Error('network')), false);
});

test('pinHistoryVersion posts the name and version, and null unpins', async () => {
  const bodies: unknown[] = [];
  const fetchImpl = (async (_url: string, init?: RequestInit) => {
    bodies.push(JSON.parse(String(init?.body)));
    return jsonResponse(200, { name: 'a.csv', pinned: 'v2' });
  }) as unknown as typeof fetch;

  const answer = await pinHistoryVersion({ name: 'a.csv', versionId: 'v2' }, { fetchImpl });
  assert.deepEqual(bodies[0], { name: 'a.csv', version_id: 'v2' });
  assert.deepEqual(answer, { name: 'a.csv', pinned: 'v2' });

  await pinHistoryVersion({ name: 'a.csv', versionId: null }, { fetchImpl });
  assert.deepEqual(bodies[1], { name: 'a.csv', version_id: null });
});

test('pinHistoryVersion reports a refused Set as an AppError with its status', async () => {
  const fetchImpl = (async () =>
    jsonResponse(409, { error: '파일 이력 폴더를 읽을 수 없다.' })) as unknown as typeof fetch;

  await assert.rejects(
    () => pinHistoryVersion({ name: 'a.csv', versionId: 'v2' }, { fetchImpl }),
    (error: unknown) => {
      assert.ok(error instanceof AppError);
      assert.equal(error.status, 409);
      return true;
    },
  );
});

test('each tab keeps only the stored names of the formats it opens', () => {
  const version = (name: string) => ({ versionId: `id-${name}`, name, insertDateMs: 1, size: 3 });
  const listing = {
    policy: 'oldest' as const,
    names: ['report.csv', 'notes.PDF', 'sheet.xlsx', 'data.tsv', 'slides.pptx', 'README'].map((name) => ({
      name,
      versions: [version(name)],
      pinned: name === 'notes.PDF' ? `id-${name}` : null,
    })),
  };
  assert.deepEqual(
    listingForTab(listing, 'database').names.map((group) => group.name),
    ['report.csv', 'sheet.xlsx', 'data.tsv'],
  );
  assert.deepEqual(
    listingForTab(listing, 'search').names.map((group) => group.name),
    ['notes.PDF', 'sheet.xlsx', 'slides.pptx'],
  );
  // The tab default is the store's, whatever names are left out.
  assert.equal(listingForTab(listing, 'database').policy, 'oldest');
  // The listing given in is not changed.
  assert.equal(listing.names.length, 6);
});

test('filesGoneFromListing names the screen files whose known stored version left the list', () => {
  const listing = {
    names: [
      {
        name: 'a.csv',
        versions: [{ versionId: 'v-kept', name: 'a.csv', insertDateMs: 2, size: 1 }],
        pinned: null,
      },
    ],
    policy: 'latest' as const,
  };
  const files = [
    { id: 'kept', serverVersionId: 'v-kept' },
    { id: 'deleted', serverVersionId: 'v-deleted' },
    // Stored after the list was asked for: not in the list yet, and not known.
    { id: 'new', serverVersionId: 'v-new' },
    // Only on screen: never stored.
    { id: 'memory' },
  ];
  const known = storedVersionIds(files.slice(0, 2));
  assert.deepEqual([...known].sort(), ['v-deleted', 'v-kept']);
  assert.deepEqual(filesGoneFromListing(files, listing, known), ['deleted']);
  assert.deepEqual(filesGoneFromListing(files, { names: [], policy: 'latest' }, known), ['kept', 'deleted']);
});
