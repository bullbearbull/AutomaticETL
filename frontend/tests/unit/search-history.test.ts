import assert from 'node:assert/strict';
import { describe, test } from 'node:test';
import { fileHistoryCopy } from '../../src/copy/fileHistory.ts';
import { searchErrorCopy } from '../../src/features/search/copy.ts';
import {
  baselineChanged,
  baselineSearchFiles,
  historyAfterListing,
  historyFromListing,
  historyPinChangedNotice,
  historyPinFailedNotice,
  historyRestoreTooLargeNotice,
  historySaveFailedNotice,
  historyUnavailableNotice,
  historyUnreadableError,
  mergeRestoredFiles,
  missingPinnedFiles,
  needsStoredContent,
  restorableSearchFiles,
  restoredSearchFiles,
  searchListing,
  withStoredContent,
  withStoredVersion,
} from '../../src/features/search/history.ts';
import {
  initialSearchState,
  isIndexStale,
  searchReducer,
  statusFor,
  type SearchFileItem,
  type SearchState,
} from '../../src/features/search/state.ts';
import type { HistoryListing } from '../../src/lib/historyApi.ts';
import { pinsOfListing, screenHistoryRows, type HistoryState } from '../../src/lib/historyList.ts';

function doc(id: string, name: string, insertedAt: number, extra: Partial<SearchFileItem> = {}): SearchFileItem {
  return { id, file: new File(['내용'], name), name, size: 6, insertedAt, ...extra };
}

const LATEST: HistoryState = { policy: 'latest', pins: {} };

/** A stored list: two versions of 규정.docx (newest first), one CSV, and a pin. */
function listing(pinned: string | null = null): HistoryListing {
  return {
    policy: 'latest',
    names: [
      {
        name: '규정.docx',
        pinned,
        versions: [
          { versionId: 'v2', name: '규정.docx', insertDateMs: 2_000, size: 20 },
          {
            versionId: 'v1',
            name: '규정.docx',
            insertDateMs: 1_000,
            size: 10,
            effectiveStartDate: '2026-01-01',
          },
        ],
      },
      {
        name: 'report.csv',
        pinned: null,
        versions: [{ versionId: 'c1', name: 'report.csv', insertDateMs: 1_500, size: 5 }],
      },
    ],
  };
}

describe('the search tab takes its part of the stored history', () => {
  test('only the formats the tab opens are restored', () => {
    const own = searchListing(listing());
    assert.deepEqual(
      own.names.map((group) => group.name),
      ['규정.docx'],
    );
  });

  test('restored versions are placeholders in insert order, read back only when needed', () => {
    const restored = restoredSearchFiles(searchListing(listing()));
    assert.deepEqual(
      restored.map((file) => [file.id, file.insertedAt, file.serverVersionId, file.size]),
      [
        ['history-v1', 1_000, 'v1', 10],
        ['history-v2', 2_000, 'v2', 20],
      ],
    );
    assert.equal(restored.every((file) => needsStoredContent(file)), true);
    const held = withStoredContent(restored, 'history-v1', new File(['원본 내용'], '규정.docx'));
    assert.equal(needsStoredContent(held[0]!), false);
    assert.equal(needsStoredContent(held[1]!), true);
    // A document picked here has its content, stored or not.
    assert.equal(needsStoredContent(doc('a', 'a.docx', 1, { serverVersionId: 's' })), false);
  });

  test('the stored content replaces only a placeholder', () => {
    const own = doc('a', 'a.docx', 1);
    const kept = withStoredContent([own], 'a', new File(['다른 내용'], 'a.docx'));
    assert.equal(kept[0]?.file, own.file);
  });

  test('the history takes the policy and the pins under the shared name key', () => {
    const decomposed = '규정.docx'.normalize('NFD');
    const history = historyFromListing({
      policy: 'oldest',
      names: [{ name: decomposed, pinned: 'v1', versions: [] }],
    });
    assert.equal(history.policy, 'oldest');
    assert.deepEqual(history.pins, { ['규정.docx'.normalize('NFC')]: 'v1' });
  });
});

describe('one baseline version per name goes into the index', () => {
  const files = [doc('a1', '규정.docx', 100), doc('b1', '안내.docx', 150), doc('a2', '규정.docx', 200)];

  test('the newest version by default, the oldest under that policy', () => {
    assert.deepEqual(
      baselineSearchFiles(files, LATEST).map((file) => file.id),
      ['a2', 'b1'],
    );
    assert.deepEqual(
      baselineSearchFiles(files, { policy: 'oldest', pins: {} }).map((file) => file.id),
      ['a1', 'b1'],
    );
  });

  test('a pinned version wins over the policy', () => {
    const stored = files.map((file) => (file.id === 'a1' ? { ...file, serverVersionId: 's1' } : file));
    assert.deepEqual(
      baselineSearchFiles(stored, { policy: 'latest', pins: { '규정.docx': 's1' } }).map((file) => file.id),
      ['a1', 'b1'],
    );
  });

  test('only another set of baseline documents counts as a change', () => {
    const before = { files, history: LATEST };
    // Storing a document only adds its server id.
    const stored = files.map((file) => (file.id === 'a2' ? { ...file, serverVersionId: 's2' } : file));
    assert.equal(baselineChanged(before, { files: stored, history: LATEST }), false);
    // An older version joining a name keeps the newest as the baseline.
    assert.equal(
      baselineChanged(before, { files: [doc('a0', '규정.docx', 50), ...files], history: LATEST }),
      false,
    );
    assert.equal(baselineChanged(before, { files, history: { policy: 'oldest', pins: {} } }), true);
    assert.equal(baselineChanged(before, { files: files.slice(0, 2), history: LATEST }), true);
    assert.equal(baselineChanged(before, { files: [...files, doc('c1', '새.docx', 300)], history: LATEST }), true);
  });

  test('the list shows one row per name with the baseline the index gets', () => {
    const rows = screenHistoryRows(files, LATEST, [], { busyName: null, pressSeq: 0 });
    assert.deepEqual(
      rows.map((row) => [row.name, row.versions.length, row.baselineIsLatest]),
      [
        ['규정.docx', 2, true],
        ['안내.docx', 1, true],
      ],
    );
  });
});

describe('the list and the stored history stay in step', () => {
  test('a restored version this screen already shows is not listed twice', () => {
    const shown = [doc('a', '규정.docx', 2_000, { serverVersionId: 'v2' }), doc('b', '안내.docx', 2_100)];
    const merged = mergeRestoredFiles(shown, restoredSearchFiles(searchListing(listing())));
    assert.deepEqual(
      merged.map((file) => file.id),
      ['a', 'b', 'history-v1'],
    );
  });

  test('a stored document gets its server id and drops a restored copy of the same version', () => {
    const files = [doc('a', '규정.docx', 100), doc('history-v9', '규정.docx', 90, { serverVersionId: 'v9' })];
    const next = withStoredVersion(files, { id: 'a', versionId: 'v9' });
    assert.deepEqual(
      next.map((file) => [file.id, file.serverVersionId, file.insertedAt]),
      [['a', 'v9', 100]],
    );
    // An answer for a document no longer on screen changes nothing.
    assert.deepEqual(withStoredVersion(files, { id: 'gone', versionId: 'v9' }), files);
  });

  test('only a pinned version missing from the screen joins after a press', () => {
    const shown = [doc('a', '규정.docx', 2_000, { serverVersionId: 'v2' })];
    assert.deepEqual(
      missingPinnedFiles(shown, searchListing(listing('v1'))).map((file) => file.id),
      ['history-v1'],
    );
    assert.deepEqual(missingPinnedFiles(shown, searchListing(listing('v2'))), []);
    assert.deepEqual(missingPinnedFiles(shown, searchListing(listing())), []);
    assert.deepEqual(pinsOfListing(listing('v1')), { '규정.docx': 'v1' });
  });
});

describe('the history notices name what happened', () => {
  test('each notice keeps its own text', () => {
    assert.equal(historyUnavailableNotice(403).kind, 'forbidden');
    assert.equal(historyUnavailableNotice(409).kind, 'request');
    assert.equal(historyUnavailableNotice(null).status, undefined);
    assert.equal(historyUnavailableNotice(409).what, searchErrorCopy.historyNotSaved.what);
    assert.equal(historySaveFailedNotice(['a.docx']).what, 'a.docx 문서는 이 PC 이력에 남기지 못했어요');
    assert.equal(historySaveFailedNotice(['a.docx', 'b.docx']).what, '문서 2개는 이 PC 이력에 남기지 못했어요');
    assert.equal(historyUnreadableError(['a.docx']).kind, 'unreadable');
    assert.equal(historyUnreadableError(['a.docx', 'b.docx']).what, '이 PC에 남긴 문서 2개를 불러오지 못했어요');
    assert.equal(historyUnreadableError(['a.docx']).what, 'a.docx 문서를 이 PC에서 불러오지 못했어요');
    assert.equal(historyPinFailedNotice().what, fileHistoryCopy.setFailed.what);
    assert.equal(historyPinChangedNotice().what, fileHistoryCopy.setChanged.what);
    assert.equal(historyRestoreTooLargeNotice(['a.docx']).kind, 'tooLarge');
    assert.equal(historyRestoreTooLargeNotice(['a.docx']).what, 'a.docx 문서는 다시 불러오지 않았어요');
    assert.equal(
      historyRestoreTooLargeNotice(['a.docx', 'b.docx']).what,
      '이 PC에 남긴 문서 2개는 다시 불러오지 않았어요',
    );
  });
});

describe('a stored list does not undo a newer Set answer', () => {
  test('a name answered after the list was asked for keeps its pin, set or cleared', () => {
    const current: HistoryState = { policy: 'latest', pins: { 'b.docx': 'b-new' } };
    const stored: HistoryListing = {
      policy: 'oldest',
      names: [
        { name: 'A.docx', pinned: 'a1', versions: [{ versionId: 'a1', name: 'A.docx', insertDateMs: 1, size: 1 }] },
        { name: 'b.docx', pinned: 'b-old', versions: [{ versionId: 'b-old', name: 'b.docx', insertDateMs: 1, size: 1 }] },
        { name: 'c.docx', pinned: 'c1', versions: [{ versionId: 'c1', name: 'c.docx', insertDateMs: 1, size: 1 }] },
      ],
    };
    // b.docx was pinned again and c.docx unpinned after the list was asked for.
    const after = historyAfterListing(stored, current, new Set(['b.docx', 'c.docx']));
    assert.equal(after.policy, 'oldest');
    assert.deepEqual(after.pins, { 'A.docx': 'a1', 'b.docx': 'b-new' });
    // With no newer answer the list's pins are taken as they are.
    assert.deepEqual(historyAfterListing(stored, current, new Set()).pins, historyFromListing(stored).pins);
  });
});

describe('opening the tab restores what the index can take', () => {
  const stored = (id: string, name: string, insertedAt: number, size: number): SearchFileItem =>
    doc(`history-${id}`, name, insertedAt, { file: new File([], name), size, serverVersionId: id });

  test('the newest names come back while their baselines fit; the rest stay in history', () => {
    const restored = [
      stored('old', 'old.docx', 1, 30),
      stored('mid1', 'mid.docx', 2, 50),
      stored('mid2', 'mid.docx', 3, 20),
      stored('new', 'new.docx', 4, 25),
    ];
    // Baselines (latest): new 25 + mid 20 = 45; old 30 would make 75.
    const { items, skippedNames } = restorableSearchFiles([], restored, LATEST, 50);
    assert.deepEqual(items.map((file) => file.id), ['history-mid1', 'history-mid2', 'history-new']);
    assert.deepEqual(skippedNames, ['old.docx']);
    // Under the oldest policy mid's baseline is 50, so only the newest name fits.
    const oldest = restorableSearchFiles([], restored, { policy: 'oldest', pins: {} }, 50);
    assert.deepEqual(oldest.items.map((file) => file.id), ['history-new']);
    assert.deepEqual(oldest.skippedNames, ['mid.docx', 'old.docx']);
  });

  test('a larger version from another tab stays in history when the index could not take it', () => {
    const onScreen = [
      stored('a1', 'a.xlsx', 1, 10),
      stored('b1', 'b.xlsx', 2, 30),
    ];
    const newer = stored('a2', 'a.xlsx', 5, 30);
    // 30 + 30 is over the limit, so a.xlsx keeps the version it shows.
    const over = restorableSearchFiles(onScreen, [...onScreen, newer], LATEST, 50);
    assert.deepEqual(over.items.map((file) => file.id), ['history-b1']);
    assert.deepEqual(over.skippedNames, ['a.xlsx']);
    // It comes in when it fits, and when it is not the baseline.
    const fits = restorableSearchFiles(onScreen, [...onScreen, newer], LATEST, 60);
    assert.deepEqual(fits.items.map((file) => file.id), ['history-a1', 'history-b1', 'history-a2']);
    const oldest = restorableSearchFiles(onScreen, [newer], { policy: 'oldest', pins: {} }, 50);
    assert.deepEqual(oldest.items.map((file) => file.id), ['history-a2']);
    assert.deepEqual(oldest.skippedNames, []);
    // A screen that is over the limit already may still get smaller.
    const smaller = stored('b2', 'b.xlsx', 6, 25);
    assert.deepEqual(restorableSearchFiles(onScreen, [smaller], LATEST, 30).skippedNames, []);
  });

  test('names on screen keep every stored version and count toward the limit', () => {
    const onScreen = [doc('s1', 'mid.docx', 10, { size: 40 })];
    const restored = [stored('mid1', 'mid.docx', 2, 5), stored('new', 'new.docx', 4, 15)];
    const { items, skippedNames } = restorableSearchFiles(onScreen, restored, LATEST, 50);
    assert.deepEqual(items.map((file) => file.id), ['history-mid1']);
    assert.deepEqual(skippedNames, ['new.docx']);
    assert.deepEqual(restorableSearchFiles([], [], LATEST, 50), { items: [], skippedNames: [] });
  });
});

describe('the search state keeps every version', () => {
  function withTwoVersions(): SearchState {
    let state = searchReducer(initialSearchState, { type: 'mergeFiles', items: [doc('a1', '규정.docx', 100)] });
    state = searchReducer(state, { type: 'mergeFiles', items: [doc('a2', '규정.docx', 200)] });
    return state;
  }

  test('a document with a name already on screen becomes another version', () => {
    const state = withTwoVersions();
    assert.deepEqual(
      state.files.map((file) => file.id),
      ['a1', 'a2'],
    );
    // The status counts the documents the index gets: one per name.
    const building = searchReducer(state, { type: 'startBuild', now: 1 });
    assert.equal(statusFor(building).message.startsWith('1개 문서'), true);
  });

  test('another baseline makes the index stale; a stored id or its content does not', () => {
    const state = withTwoVersions();
    const revision = state.fileRevision;
    const saved = searchReducer(state, { type: 'historySaved', id: 'a1', versionId: 's1' });
    assert.equal(saved.fileRevision, revision);
    assert.equal(saved.files[0]?.serverVersionId, 's1');
    const content = searchReducer(saved, { type: 'historyContent', id: 'a1', file: new File(['x'], '규정.docx') });
    assert.equal(content.fileRevision, revision);

    const pinned = searchReducer(saved, { type: 'setHistory', history: { policy: 'latest', pins: { '규정.docx': 's1' } } });
    assert.equal(pinned.fileRevision, revision + 1);
    assert.equal(isIndexStale(pinned), true);
    const samePins = searchReducer(pinned, { type: 'setHistory', history: pinned.history });
    assert.equal(samePins.fileRevision, pinned.fileRevision);
  });

  test('restoring only moves the revision when the index gets other documents', () => {
    const own = searchListing(listing());
    const restored = searchReducer(initialSearchState, {
      type: 'restoreHistory',
      items: restoredSearchFiles(own),
      history: historyFromListing(own),
    });
    assert.equal(restored.fileRevision, 1);
    assert.equal(restored.files.length, 2);
    const again = searchReducer(restored, {
      type: 'restoreHistory',
      items: restoredSearchFiles(own),
      history: historyFromListing(own),
    });
    assert.equal(again.fileRevision, 1);
    assert.equal(again.files.length, 2);
  });

  test('clearing the list keeps the history and the notice can be shown and closed', () => {
    const history: HistoryState = { policy: 'oldest', pins: { '규정.docx': 's1' } };
    let state = searchReducer(withTwoVersions(), { type: 'setHistory', history });
    state = searchReducer(state, { type: 'setHistoryNotice', notice: historyPinFailedNotice() });
    assert.equal(state.historyNotice?.what, fileHistoryCopy.setFailed.what);
    const cleared = searchReducer(state, { type: 'clearAll' });
    assert.deepEqual(cleared.history, history);
    assert.equal(cleared.files.length, 0);
    let emptied = searchReducer(state, { type: 'removeFile', id: 'a1' });
    emptied = searchReducer(emptied, { type: 'removeFile', id: 'a2' });
    assert.deepEqual(emptied.history, history);
    assert.equal(emptied.historyNotice?.what, fileHistoryCopy.setFailed.what);
    assert.equal(searchReducer(emptied, { type: 'dismissHistoryNotice' }).historyNotice, null);
  });
});
