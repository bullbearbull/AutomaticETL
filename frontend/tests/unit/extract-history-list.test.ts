import assert from 'node:assert/strict';
import { describe, test } from 'node:test';
import { fileHistoryCopy } from '../../src/copy/fileHistory.ts';
import { formatInsertDate } from '../../src/lib/fileHistory.ts';
import { modelId, pickBaseline } from '../../src/features/extract/history.ts';
import { baselineTotalBytes, fileHistoryRows } from '../../src/features/extract/historyList.ts';
import type { EntryStatus, ExtractEntry } from '../../src/features/extract/state.ts';
import type { HistoryState, ListingHistoryVersion } from '../../src/lib/historyList.ts';

function entry(
  id: string,
  name: string,
  insertedAt: number,
  options: { serverId?: string; status?: EntryStatus; size?: number } = {},
): ExtractEntry {
  const size = options.size ?? 10;
  const file = new File([new Uint8Array(size)], name);
  return {
    id,
    file,
    name,
    size,
    status: options.status ?? 'stored',
    startedAt: null,
    endedAt: null,
    settings: null,
    result: null,
    error: null,
    exported: false,
    zipMark: 0,
    zipGone: false,
    insertedAt,
    source: options.serverId === undefined ? 'memory' : 'server',
    ...(options.serverId === undefined ? {} : { serverVersionId: options.serverId }),
  };
}

function state(pins: Record<string, string> = {}, policy: HistoryState['policy'] = 'latest'): HistoryState {
  return { policy, pins };
}

const NO_LISTING: ListingHistoryVersion[] = [];

describe('the extract file list shows one row per name with the baseline version', () => {
  test('the baseline is the newest version by default, and the name has one row', () => {
    const rows = fileHistoryRows(
      [
        entry('a', '보고서.pdf', 100, { serverId: 'v1' }),
        entry('b', '보고서.pdf', 300, { serverId: 'v2' }),
        entry('c', '메모.docx', 200, { serverId: 'm1' }),
      ],
      state(),
      NO_LISTING,
      null,
      0,
    );
    assert.equal(rows.length, 2);
    assert.equal(rows[0]?.name, '보고서.pdf');
    assert.deepEqual(
      rows[0]?.versions.map((version) => version.id),
      ['v2', 'v1'],
    );
    assert.deepEqual(
      rows[0]?.versions.map((version) => version.fileId),
      ['b', 'a'],
    );
    assert.equal(rows[0]?.versions[0]?.isBaseline, true);
    assert.equal(rows[0]?.baselineIsLatest, true);
    assert.equal(rows[1]?.name, '메모.docx');
  });

  test('the tab default Oldest shows the oldest version and drops the latest tag', () => {
    const rows = fileHistoryRows(
      [entry('a', '보고서.pdf', 100), entry('b', '보고서.pdf', 300)],
      state({}, 'oldest'),
      NO_LISTING,
      null,
      0,
    );
    assert.equal(rows[0]?.versions[0]?.isBaseline, false);
    assert.equal(rows[0]?.versions[1]?.isBaseline, true);
    assert.equal(rows[0]?.baselineIsLatest, false);
  });

  test('the pinned version is the baseline and carries the Set mark', () => {
    const entries = [
      entry('a', '보고서.pdf', 100, { serverId: 'v1' }),
      entry('b', '보고서.pdf', 300, { serverId: 'v2' }),
    ];
    const rows = fileHistoryRows(entries, state({ '보고서.pdf': 'v1' }), NO_LISTING, null, 0);
    const pinned = rows[0]?.versions.find((version) => version.isSet);
    assert.equal(pinned?.id, 'v1');
    assert.equal(pinned?.fileId, 'a');
    assert.equal(rows[0]?.versions.find((version) => version.isBaseline)?.id, 'v1');
    assert.equal(rows[0]?.baselineIsLatest, false);
  });

  test('only a version the server stored can be set', () => {
    const local = entry('file-1', '보고서.pdf', 100);
    const rows = fileHistoryRows([local], state(), NO_LISTING, null, 0);
    assert.equal(rows[0]?.versions[0]?.serverId, null);
    assert.equal(modelId(local), 'file-1');
  });

  test('each version names its remove button with its own insert time', () => {
    const rows = fileHistoryRows(
      [entry('a', '보고서.pdf', 100), entry('b', '보고서.pdf', 300)],
      state(),
      NO_LISTING,
      null,
      0,
    );
    assert.deepEqual(
      rows[0]?.versions.map((version) => version.removeLabel),
      [300, 100].map((insertedAt) => fileHistoryCopy.removeLabel('보고서.pdf', formatInsertDate(insertedAt))),
    );
  });

  test('the insert time is the shared format and the applied period comes from the listing', () => {
    const rows = fileHistoryRows(
      [entry('a', '보고서.pdf', Date.UTC(2026, 0, 2, 3, 4, 5, 6), { serverId: 'v1' })],
      state(),
      [
        {
          versionId: 'v1',
          name: '보고서.pdf',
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

  test('a version the listing knows but the screen does not hold is not listed', () => {
    const rows = fileHistoryRows([entry('a', '보고서.pdf', 100)], state(), [
      { versionId: 'gone', name: '보고서.pdf', insertDateMs: 50 },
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

  test('the busy name marks its own row while a Set press waits', () => {
    const rows = fileHistoryRows(
      [entry('a', '보고서.pdf', 100), entry('b', '메모.docx', 200)],
      state(),
      NO_LISTING,
      '메모.docx',
      3,
    );
    assert.equal(rows[0]?.setBusy, false);
    assert.equal(rows[1]?.setBusy, true);
    assert.equal(rows[1]?.pressSeq, 3);
  });
});

describe('pickBaseline chooses the version whose result each name shows', () => {
  test('one entry per name in first-inserted order, newest by default', () => {
    const entries = [
      entry('a', '보고서.pdf', 100, { serverId: 'v1', status: 'done' }),
      entry('m', '메모.docx', 150, { serverId: 'm1', status: 'done' }),
      entry('b', '보고서.pdf', 300, { serverId: 'v2', status: 'stored' }),
    ];
    assert.deepEqual(
      pickBaseline(entries, state()).map((item) => item.id),
      ['b', 'm'],
    );
    assert.deepEqual(
      pickBaseline(entries, state({}, 'oldest')).map((item) => item.id),
      ['a', 'm'],
    );
    assert.deepEqual(
      pickBaseline(entries, state({ '보고서.pdf': 'v1' })).map((item) => item.id),
      ['a', 'm'],
    );
  });

  test('a pin to a version not on screen falls back to the tab default', () => {
    const entries = [
      entry('a', '보고서.pdf', 100, { serverId: 'v1' }),
      entry('b', '보고서.pdf', 300, { serverId: 'v2' }),
    ];
    assert.deepEqual(
      pickBaseline(entries, state({ '보고서.pdf': 'gone' })).map((item) => item.id),
      ['b'],
    );
  });

  test('the total size counts only the baseline version of each name', () => {
    const entries = [
      entry('a', '보고서.pdf', 100, { size: 10 }),
      entry('b', '보고서.pdf', 300, { size: 25 }),
      entry('m', '메모.docx', 200, { size: 5 }),
    ];
    assert.equal(baselineTotalBytes(entries, state()), 30);
    assert.equal(baselineTotalBytes(entries, state({}, 'oldest')), 15);
  });
});
