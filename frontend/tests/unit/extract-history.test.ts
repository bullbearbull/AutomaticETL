import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { describe, test } from 'node:test';
import { extractErrorCopy, listCopy } from '../../src/features/extract/copy.ts';
import {
  fetchExtractHistoryListing,
  flattenListing,
  heldNewEntryIds,
  historyFilesUnreadableError,
  historySaveFailedNotice,
  historyUnavailableNotice,
  isSameStoredVersion,
  mergeRestoredEntries,
  missingPinnedEntries,
  modelId,
  newRestoredEntries,
  originalFile,
  planBaselineSync,
  restoredEntries,
  saveHistoryFiles,
  type HistorySaveDeps,
  type HistorySaveItem,
} from '../../src/features/extract/history.ts';
import {
  entryMeta,
  extractReducer,
  initialState,
  statusFor,
  type EntryStatus,
  type ExtractAction,
  type ExtractEntry,
  type ExtractState,
} from '../../src/features/extract/state.ts';
import { normalizeParseResponse } from '../../src/features/extract/api.ts';
import { errorFromResponse } from '../../src/lib/errors.ts';
import { listingForTab, type HistoryListing, type HistoryVersionInfo } from '../../src/lib/historyApi.ts';
import type { HistoryState } from '../../src/lib/historyList.ts';
import { sampleRaw } from './extract-sample.ts';

const RESULT = normalizeParseResponse(sampleRaw());

function version(
  versionId: string,
  name: string,
  insertDateMs: number,
  size = 10,
  extra: Partial<HistoryVersionInfo> = {},
): HistoryVersionInfo {
  return { versionId, name, insertDateMs, size, ...extra };
}

function listing(
  names: HistoryListing['names'],
  policy: HistoryListing['policy'] = 'latest',
): HistoryListing {
  return { names, policy };
}

function group(name: string, versions: HistoryVersionInfo[], pinned: string | null = null) {
  return { name, versions, pinned };
}

function entry(
  id: string,
  name: string,
  insertedAt: number,
  options: { status?: EntryStatus; serverId?: string; result?: typeof RESULT | null; empty?: boolean } = {},
): ExtractEntry {
  const file = options.empty === true ? new File([], name) : new File(['x'], name);
  return {
    id,
    file,
    name,
    size: file.size,
    status: options.status ?? 'stored',
    startedAt: null,
    endedAt: null,
    settings: null,
    result: options.result ?? null,
    error: null,
    exported: false,
    zipMark: 0,
    zipGone: false,
    insertedAt,
    source: options.serverId === undefined ? 'memory' : 'server',
    ...(options.serverId === undefined ? {} : { serverVersionId: options.serverId }),
  };
}

function historyState(pins: Record<string, string> = {}, policy: HistoryState['policy'] = 'latest'): HistoryState {
  return { policy, pins };
}

function apply(state: ExtractState, actions: readonly ExtractAction[]): ExtractState {
  return actions.reduce(extractReducer, state);
}

function jsonResponse(body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { 'Content-Type': 'application/json; charset=utf-8' },
  });
}

describe('the extract tab keeps only its own formats from the shared history listing', () => {
  test('the tab loader keeps only the extract formats from a mixed CSV and PDF listing', async () => {
    const fetchImpl = (async () =>
      jsonResponse({
        policy: 'oldest',
        names: [
          {
            name: 'report.csv',
            pinned: 'csv-2',
            versions: [
              { version_id: 'csv-2', name: 'report.csv', insert_date_ms: 200, size: 10 },
              { version_id: 'csv-1', name: 'report.csv', insert_date_ms: 100, size: 10 },
            ],
          },
          {
            name: '계약서.pdf',
            pinned: 'pdf-1',
            versions: [
              { version_id: 'pdf-2', name: '계약서.pdf', insert_date_ms: 400, size: 10 },
              { version_id: 'pdf-1', name: '계약서.pdf', insert_date_ms: 300, size: 10 },
            ],
          },
          {
            name: 'notes.tsv',
            pinned: null,
            versions: [{ version_id: 'tsv-1', name: 'notes.tsv', insert_date_ms: 50, size: 10 }],
          },
        ],
      })) as unknown as typeof fetch;

    const filtered = await fetchExtractHistoryListing({ fetchImpl });
    assert.deepEqual(
      filtered.names.map((item) => item.name),
      ['계약서.pdf'],
    );
    assert.deepEqual(
      filtered.names[0]?.versions.map((item) => item.versionId),
      ['pdf-2', 'pdf-1'],
    );
    assert.equal(filtered.names[0]?.pinned, 'pdf-1');
    assert.equal(filtered.policy, 'oldest');
    assert.deepEqual(
      restoredEntries(filtered).map((item) => item.name),
      ['계약서.pdf', '계약서.pdf'],
    );
  });

  test('names without a supported format are dropped, and the supported names keep their order', () => {
    const mixed = listing([
      group('data.xlsx', [version('x1', 'data.xlsx', 100)]),
      group('보고서.pdf', [version('p1', '보고서.pdf', 100), version('p2', '보고서.pdf', 200)]),
      group('rows.csv', [version('c1', 'rows.csv', 300)]),
      group('발표.PPTX', [version('s1', '발표.PPTX', 150)]),
    ]);
    const filtered = listingForTab(mixed, 'extract');
    assert.deepEqual(
      filtered.names.map((item) => item.name),
      ['data.xlsx', '보고서.pdf', '발표.PPTX'],
    );
    const onlyCsv = listingForTab(listing([group('rows.csv', [version('c1', 'rows.csv', 300)])]), 'extract');
    assert.deepEqual(onlyCsv.names, []);
  });

  test('the shared filter decides by name format and keeps every version of a kept name', () => {
    const listed = listing([
      group(
        '큰문서.pdf',
        [version('small', '큰문서.pdf', 100, 10), version('big', '큰문서.pdf', 200, 60 * 1024 * 1024)],
      ),
    ]);
    const filtered = listingForTab(listed, 'extract');
    assert.deepEqual(
      filtered.names[0]?.versions.map((item) => item.versionId),
      ['small', 'big'],
    );
  });
});

describe('restored versions from the listing', () => {
  test('each stored version becomes a waiting placeholder in insert order', () => {
    const restored = restoredEntries(
      listing([
        group('보고서.pdf', [version('v2', '보고서.pdf', 300, 20), version('v1', '보고서.pdf', 100, 10)]),
      ]),
    );
    assert.deepEqual(
      restored.map((item) => [item.id, item.serverVersionId, item.insertedAt, item.status, item.source, item.size]),
      [
        ['history-v1', 'v1', 100, 'stored', 'server', 10],
        ['history-v2', 'v2', 300, 'stored', 'server', 20],
      ],
    );
    assert.equal(restored[0]?.file.size, 0);
    assert.equal(modelId(restored[0]!), 'v1');
  });

  test('a stored version already on screen is not added twice', () => {
    const saved = entry('file-1', '보고서.pdf', 100, { serverId: 'v1', status: 'done', result: RESULT });
    const restored = listing([
      group('보고서.pdf', [
        version('v2', '보고서.pdf', 300),
        version('v1', '보고서.pdf', 100),
      ]),
    ]);
    assert.deepEqual(
      newRestoredEntries([saved], restored).map((item) => item.serverVersionId),
      ['v2'],
    );
    assert.deepEqual(
      mergeRestoredEntries([saved], restored).map((item) => item.id),
      ['file-1', 'history-v2'],
    );
  });

  test('an entry and a stored version are the same only with the same server version id', () => {
    const saved = entry('file-1', '보고서.pdf', 100, { serverId: 'v1' });
    const other = entry('file-2', '보고서.pdf', 100, { serverId: 'v2' });
    const local = entry('file-3', '보고서.pdf', 100);
    assert.equal(isSameStoredVersion(saved, { name: saved.name, insertedAt: saved.insertedAt, serverVersionId: 'v1' }), true);
    assert.equal(isSameStoredVersion(saved, other), false);
    assert.equal(isSameStoredVersion(local, other), false);
    assert.equal(isSameStoredVersion(local, { name: local.name, insertedAt: local.insertedAt }), true);
  });

  test('a pinned version another window stored joins the screen, but one already shown does not', () => {
    const saved = entry('file-1', '보고서.pdf', 100, { serverId: 'v1', status: 'done', result: RESULT });
    const restored = listing(
      [
        group(
          '보고서.pdf',
          [version('v2', '보고서.pdf', 300), version('v1', '보고서.pdf', 100)],
          'v2',
        ),
      ],
      'latest',
    );
    assert.deepEqual(
      missingPinnedEntries([saved], restored).map((item) => item.serverVersionId),
      ['v2'],
    );
    assert.deepEqual(missingPinnedEntries([saved], listing([group('보고서.pdf', [version('v1', '보고서.pdf', 100)], 'v1')])), []);
  });

  test('flattenListing keeps the listing ids and applied dates', () => {
    const flat = flattenListing(
      listing([
        group('보고서.pdf', [
          version('v1', '보고서.pdf', 100, 10, {
            effectiveStartDate: '2026-01-02',
            effectiveEndDate: '2026-01-09',
          }),
        ]),
      ]),
    );
    assert.deepEqual(flat, [
      {
        versionId: 'v1',
        name: '보고서.pdf',
        insertDateMs: 100,
        effectiveStartDate: '2026-01-02',
        effectiveEndDate: '2026-01-09',
      },
    ]);
  });
});

describe('the original of a version is fetched only when the screen lacks it', () => {
  test('a file picked on this screen is used as it is', async () => {
    let calls = 0;
    const local = entry('file-1', '보고서.pdf', 100);
    const content = await originalFile(local, async () => {
      calls += 1;
      return new File(['stored'], '보고서.pdf');
    });
    assert.equal(content, local.file);
    assert.equal(calls, 0);
  });

  test('a stored version on screen only as a placeholder is fetched by name and insert time', async () => {
    const placeholder = entry('history-v1', '보고서.pdf', 5000, { serverId: 'v1', empty: true });
    const requests: Array<{ name: string; insertDateMs: number }> = [];
    const signal = new AbortController().signal;
    const content = await originalFile(
      placeholder,
      async (request, options) => {
        requests.push(request);
        assert.equal(options?.signal, signal);
        return new File(['stored content'], '보고서.pdf');
      },
      signal,
    );
    assert.deepEqual(requests, [{ name: '보고서.pdf', insertDateMs: 5000 }]);
    assert.equal(await content.text(), 'stored content');
  });
});

describe('only the baseline of each name is read', () => {
  test('a new version under Latest is the baseline right away', () => {
    const existing = [entry('a', '보고서.pdf', 100, { serverId: 'v1', status: 'done', result: RESULT })];
    const added = [entry('b', '보고서.pdf', 300)];
    assert.deepEqual(heldNewEntryIds(existing, added, historyState()), []);
  });

  test('a new version is held under Oldest, under a Set pin, and when it is older than the newest', () => {
    const existing = [
      entry('a', '보고서.pdf', 100, { serverId: 'v1', status: 'done', result: RESULT }),
      entry('b', '보고서.pdf', 300, { serverId: 'v2', status: 'done', result: RESULT }),
    ];
    const newer = [entry('c', '보고서.pdf', 500)];
    assert.deepEqual(heldNewEntryIds(existing, newer, historyState({}, 'oldest')), ['c']);
    assert.deepEqual(heldNewEntryIds(existing, newer, historyState({ '보고서.pdf': 'v1' })), ['c']);
    const older = [entry('z', '보고서.pdf', 50)];
    assert.deepEqual(heldNewEntryIds(existing, older, historyState()), ['z']);
  });

  test('a new name always has its first version as the baseline', () => {
    const existing = [entry('a', '보고서.pdf', 100, { serverId: 'v1', status: 'done', result: RESULT })];
    assert.deepEqual(heldNewEntryIds(existing, [entry('x', '메모.docx', 200)], historyState({}, 'oldest')), []);
  });

  test('restored versions queue the baseline of each name and select the first name', () => {
    const entries = [
      entry('history-v1', '보고서.pdf', 100, { serverId: 'v1', empty: true }),
      entry('history-v2', '보고서.pdf', 300, { serverId: 'v2', empty: true }),
      entry('history-m1', '메모.docx', 200, { serverId: 'm1', empty: true }),
    ];
    const plan = planBaselineSync(entries, historyState());
    assert.deepEqual(plan.queueIds, ['history-v2', 'history-m1']);
    assert.deepEqual(plan.holdIds, []);
    assert.equal(plan.selectId, 'history-v2');

    const oldest = planBaselineSync(entries, historyState({}, 'oldest'));
    assert.deepEqual(oldest.queueIds, ['history-v1', 'history-m1']);
    assert.equal(oldest.selectId, 'history-v1');
  });

  test('the pinned version is the baseline and the entry to show', () => {
    const entries = [
      entry('history-v1', '보고서.pdf', 100, { serverId: 'v1', empty: true }),
      entry('history-v2', '보고서.pdf', 300, { serverId: 'v2', empty: true }),
    ];
    const plan = planBaselineSync(entries, historyState({ '보고서.pdf': 'v1' }));
    assert.deepEqual(plan.queueIds, ['history-v1']);
    assert.equal(plan.selectId, 'history-v1');
  });

  test('a baseline with a cached result is not queued again, and a waiting loser goes back on hold', () => {
    const entries = [
      entry('a', '보고서.pdf', 100, {
        serverId: 'v1',
        status: 'done',
        result: RESULT,
      }),
      entry('b', '보고서.pdf', 300, { serverId: 'v2', status: 'queued' }),
    ];
    const pinned = planBaselineSync(entries, historyState({ '보고서.pdf': 'v1' }), {
      activeEntryId: 'a',
    });
    assert.deepEqual(pinned.queueIds, []);
    assert.deepEqual(pinned.holdIds, ['b']);
    assert.equal(pinned.selectId, 'a');
  });

  test('when the active entry stops being the baseline, the result column moves to the new baseline', () => {
    const entries = [
      entry('a', '보고서.pdf', 100, { serverId: 'v1', status: 'done', result: RESULT }),
      entry('b', '보고서.pdf', 300, { serverId: 'v2', status: 'done', result: RESULT }),
    ];
    const plan = planBaselineSync(entries, historyState({ '보고서.pdf': 'v2' }), {
      activeEntryId: 'a',
    });
    assert.equal(plan.selectId, 'b');
    const oldest = planBaselineSync(entries, historyState({}, 'oldest'), { activeEntryId: 'b' });
    assert.equal(oldest.selectId, 'a');
  });

  test('pressing Set on a name shows that name even when another name was active', () => {
    const entries = [
      entry('a', '보고서.pdf', 100, { serverId: 'v1', status: 'done', result: RESULT }),
      entry('b', '메모.docx', 200, { serverId: 'm1', status: 'done', result: RESULT }),
      entry('c', '보고서.pdf', 300, { serverId: 'v2', status: 'done', result: RESULT }),
    ];
    const plan = planBaselineSync(entries, historyState({ '보고서.pdf': 'v1' }), {
      activeEntryId: 'b',
      preferName: '보고서.pdf',
    });
    assert.equal(plan.selectId, 'a');
  });
});

describe('saving added files into the server history', () => {
  function item(id: string, name: string): HistorySaveItem {
    return { id, name, file: new File(['x'], name) };
  }

  function saveDeps(overrides: Partial<HistorySaveDeps> = {}) {
    const events: string[] = [];
    const mappings: Array<{ id: string; insertDateMs: number; versionId: string }> = [];
    const deps: HistorySaveDeps = {
      isClosed: () => false,
      read: async () => 'eA==',
      add: async (request) => {
        events.push(`add:${request.filename}`);
        return { insertDateMs: 1000 + events.length, versionId: `srv-${request.filename}` };
      },
      saved: (mapping) => {
        events.push(`saved:${mapping.id}`);
        mappings.push(mapping);
      },
      unavailable: (status) => events.push(`unavailable:${status}`),
      failed: (names) => events.push(`failed:${names.join(',')}`),
      ...overrides,
    };
    return { deps, events, mappings };
  }

  test('each file is stored in order and the server time and id are reported', async () => {
    const { deps, events, mappings } = saveDeps();
    await saveHistoryFiles([item('a1', '보고서.pdf'), item('a2', '메모.docx')], deps);
    assert.deepEqual(events, [
      'add:보고서.pdf',
      'saved:a1',
      'add:메모.docx',
      'saved:a2',
    ]);
    assert.equal(mappings.length, 2);
    assert.equal(mappings[0]?.versionId, 'srv-보고서.pdf');
    assert.equal(typeof mappings[0]?.insertDateMs, 'number');
  });

  test('a 403 stops the run with one unavailable report and stores nothing more', async () => {
    const { deps, events } = saveDeps({
      add: async (request) => {
        events.push(`add:${request.filename}`);
        throw errorFromResponse(403, '원격 접속에서는 파일 이력을 남길 수 없다.');
      },
    });
    await saveHistoryFiles([item('a1', '보고서.pdf'), item('a2', '메모.docx')], deps);
    assert.deepEqual(events, ['add:보고서.pdf', 'unavailable:403']);
  });

  test('a 409 on a later file keeps what was stored and reports the status', async () => {
    let calls = 0;
    const { deps, events } = saveDeps({
      add: async (request) => {
        calls += 1;
        if (calls === 2) throw errorFromResponse(409, '파일 이력 폴더를 읽을 수 없다.');
        events.push(`add:${request.filename}`);
        return { insertDateMs: 1, versionId: 'v1' };
      },
    });
    await saveHistoryFiles([item('a1', '보고서.pdf'), item('a2', '메모.docx')], deps);
    assert.deepEqual(events, ['add:보고서.pdf', 'saved:a1', 'unavailable:409']);
  });

  test('a server failure leaves the file on screen and names every failed file once at the end', async () => {
    const { deps, events } = saveDeps({
      add: async (request) => {
        if (request.filename === '보고서.pdf') throw errorFromResponse(500, '이력을 저장하지 못했다.');
        events.push(`add:${request.filename}`);
        return { insertDateMs: 2, versionId: 'v2' };
      },
    });
    await saveHistoryFiles([item('a1', '보고서.pdf'), item('a2', '메모.docx')], deps);
    assert.deepEqual(events, ['add:메모.docx', 'saved:a2', 'failed:보고서.pdf']);
  });

  test('a file that cannot be read is reported as failed', async () => {
    const { deps, events } = saveDeps({
      read: async () => {
        throw new DOMException('locked', 'NotReadableError');
      },
    });
    await saveHistoryFiles([item('a1', '보고서.pdf')], deps);
    assert.deepEqual(events, ['failed:보고서.pdf']);
  });

  test('closing the tab stops the run between files', async () => {
    let closed = false;
    const { deps, events } = saveDeps({
      isClosed: () => closed,
      saved: (mapping) => {
        events.push(`saved:${mapping.id}`);
        closed = true;
      },
    });
    await saveHistoryFiles([item('a1', '보고서.pdf'), item('a2', '메모.docx')], deps);
    assert.deepEqual(events, ['add:보고서.pdf', 'saved:a1']);
  });

  test('the notices use the extract tab wording', () => {
    const unavailable = historyUnavailableNotice(403);
    assert.equal(unavailable.kind, 'forbidden');
    assert.equal(unavailable.what, extractErrorCopy.historyNotSaved.what);
    assert.equal(historyUnavailableNotice(409).kind, 'request');
    assert.equal(historySaveFailedNotice(['보고서.pdf']).what, '보고서.pdf 파일은 이 PC 이력에 남기지 못했어요');
    assert.equal(historySaveFailedNotice(['a.pdf', 'b.pdf']).what, '파일 2개는 이 PC 이력에 남기지 못했어요');
    assert.equal(historyFilesUnreadableError(['보고서.pdf']).kind, 'unreadable');
  });
});

describe('the extract reducer keeps stored versions in step with the history', () => {
  test('held files are stored but wait for their baseline', () => {
    const state = apply(initialState, [
      {
        type: 'add',
        files: [
          { id: 'a', file: new Blob(['a']), name: '보고서.pdf', size: 1, error: null, insertedAt: 100 },
          { id: 'b', file: new Blob(['b']), name: '보고서.pdf', size: 1, error: null, insertedAt: 200 },
        ],
        heldIds: ['a'],
      },
    ]);
    assert.deepEqual(
      state.entries.map((item) => [item.id, item.status]),
      [
        ['a', 'stored'],
        ['b', 'queued'],
      ],
    );
    assert.deepEqual(state.pendingBatchIds, ['b']);
    assert.equal(state.selectedId, 'b');
  });

  test('restoring history adds unseen versions and skips ones already on screen', () => {
    const saved = entry('file-1', '보고서.pdf', 100, { serverId: 'v1', status: 'done', result: RESULT });
    const restored = entry('history-v2', '보고서.pdf', 300, { serverId: 'v2', empty: true });
    const state = apply(
      { ...initialState, entries: [saved] },
      [{ type: 'restoreHistory', items: [saved, restored] }],
    );
    assert.deepEqual(
      state.entries.map((item) => item.id),
      ['file-1', 'history-v2'],
    );
  });

  test('markFilesSaved records the server id and time and drops a placeholder of the same version', () => {
    const local = entry('file-1', '보고서.pdf', 100, { status: 'done', result: RESULT });
    const placeholder = entry('history-v1', '보고서.pdf', 500, { serverId: 'v1', empty: true });
    const state = apply(
      { ...initialState, entries: [local, placeholder], selectedId: 'history-v1' },
      [{ type: 'markFilesSaved', mappings: [{ id: 'file-1', insertDateMs: 500, versionId: 'v1' }] }],
    );
    assert.deepEqual(
      state.entries.map((item) => [item.id, item.serverVersionId, item.insertedAt, item.source]),
      [['file-1', 'v1', 500, 'server']],
    );
    assert.equal(state.selectedId, 'file-1');
  });

  test('queue reads a waiting baseline and hold puts a waiting version back', () => {
    const waiting = entry('a', '보고서.pdf', 100, { status: 'stored' });
    const queued = apply({ ...initialState, entries: [waiting] }, [{ type: 'queue', ids: ['a'] }]);
    assert.equal(queued.entries[0]?.status, 'queued');
    const held = apply(
      { ...queued, pendingBatchIds: ['a'] },
      [{ type: 'hold', ids: ['a'] }],
    );
    assert.equal(held.entries[0]?.status, 'stored');
    assert.deepEqual(held.pendingBatchIds, []);
  });

  test('contentLoaded stores the fetched original on the placeholder', () => {
    const placeholder = entry('history-v1', '보고서.pdf', 500, { serverId: 'v1', empty: true });
    const state = apply(
      { ...initialState, entries: [placeholder] },
      [{ type: 'contentLoaded', id: 'history-v1', file: new File(['hello'], '보고서.pdf') }],
    );
    assert.equal(state.entries[0]?.file.size, 5);
    assert.equal(state.entries[0]?.size, 5);
  });

  test('the history notice stays once shown as sticky, and a transient notice clears on the next add', () => {
    const sticky = apply(initialState, [
      { type: 'showNotice', error: historyUnavailableNotice(403), sticky: true },
    ]);
    const replaced = apply(sticky, [
      { type: 'showNotice', error: historySaveFailedNotice(['보고서.pdf']), sticky: false },
    ]);
    assert.equal(replaced.noticeError?.what, extractErrorCopy.historyNotSaved.what);
    assert.equal(replaced.noticeSticky, true);

    const transient = apply(initialState, [
      { type: 'showNotice', error: historySaveFailedNotice(['보고서.pdf']), sticky: false },
    ]);
    assert.equal(transient.noticeSticky, false);
    assert.equal(transient.noticeError?.what, historySaveFailedNotice(['보고서.pdf']).what);
    const afterAdd = apply(transient, [
      {
        type: 'add',
        files: [{ id: 'a', file: new Blob(['a']), name: '보고서.pdf', size: 1, error: null }],
      },
    ]);
    assert.equal(afterAdd.noticeError, null);
    const afterAddSticky = apply(sticky, [
      {
        type: 'add',
        files: [{ id: 'a', file: new Blob(['a']), name: '보고서.pdf', size: 1, error: null }],
      },
    ]);
    assert.equal(afterAddSticky.noticeError?.what, extractErrorCopy.historyNotSaved.what);
    assert.equal(apply(sticky, [{ type: 'dismissNotice' }]).noticeError, null);
  });

  test('a waiting version does not count as a failed read in the status line', () => {
    const state: ExtractState = {
      ...initialState,
      entries: [
        entry('a', '보고서.pdf', 100, { status: 'stored' }),
        entry('b', '메모.docx', 200, { status: 'done', result: RESULT }),
      ],
      selectedId: 'b',
    };
    assert.equal(
      statusFor(state).message,
      '“메모.docx”를 다 읽었어요 · 표 1개 · 그림·차트 1개',
    );
    assert.equal(statusFor(state).tone, 'done');
    assert.equal(entryMeta(state.entries[0]!), listCopy.stored);
  });

  test('a waiting version is skipped when the next file to read is chosen', () => {
    const state = apply(initialState, [
      {
        type: 'add',
        files: [
          { id: 'a', file: new Blob(['a']), name: '보고서.pdf', size: 1, error: null, insertedAt: 100 },
          { id: 'b', file: new Blob(['b']), name: '메모.docx', size: 1, error: null, insertedAt: 200 },
        ],
        heldIds: ['a'],
      },
    ]);
    assert.equal(state.selectedId, 'b');
    assert.equal(statusFor(state).message, '“메모.docx”를 읽는 중이에요');
  });
});

test('the tab reopens its closed flag on every effect setup', () => {
  // Development mounts effects twice (StrictMode): a flag left closed after
  // the first cleanup would drop every history answer and save.
  const extractTab = readFileSync(new URL('../../src/features/extract/ExtractTab.tsx', import.meta.url), 'utf-8');
  const setup = extractTab.slice(extractTab.indexOf('// Stop a read or ZIP download in progress'));
  assert.match(setup, /useEffect\(\(\) => \{\n\s+closedRef\.current = false;\n\s+return \(\) => \{\n\s+closedRef\.current = true;/);
});
