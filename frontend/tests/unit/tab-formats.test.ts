import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { tabLabels } from '../../src/copy/common.ts';
import { buildRejectedFilesError, checkDatabaseFile } from '../../src/features/database/formats.ts';
import { checkExtractFile } from '../../src/features/extract/formats.ts';
import { checkSearchFile } from '../../src/features/search/formats.ts';
import { AppError, fileTooLargeError, unsupportedFileError } from '../../src/lib/errors.ts';
import {
  buildCombinedSizeRejection,
  checkCombinedSizeWithReservedHandoff,
  checkHandoffCapacity,
  combineHandoffFiles,
  consumeHandoffTarget,
  consumePendingHandoff,
  createHandoffState,
  enqueueHandoff,
  hasPendingTabHandoffs,
  mergeIncomingFileItems,
  partitionFilesForTab,
  planHandoffFollowup,
  prepareTabUploadBatch,
  rebindSkippedHandoffState,
  resolveActiveHandoff,
  suggestTabForExtension,
  TAB_EXTENSIONS,
  readableExtensions,
  type RejectedFileWithSource,
  type TabHandoff,
} from '../../src/lib/tabFormats.ts';

function fakeBlobFile(name: string, content = 'x'): File {
  return new File([content], name, { type: 'application/octet-stream' });
}

test('central extension table matches each tab and suggests cross-tab destinations', () => {
  assert.ok(TAB_EXTENSIONS.extract.includes('.hwpx'));
  assert.ok(TAB_EXTENSIONS.database.includes('.csv'));
  assert.ok(TAB_EXTENSIONS.search.includes('.pdf'));

  assert.equal(suggestTabForExtension('.hwpx', 'database'), 'extract');
  assert.equal(suggestTabForExtension('.pdf', 'database'), 'extract');
  assert.equal(suggestTabForExtension('.csv', 'extract'), 'database');
  assert.equal(suggestTabForExtension('.tsv', 'search'), 'database');
  assert.equal(suggestTabForExtension('.xlsx', 'database'), null);
  assert.equal(suggestTabForExtension('.xls', 'database'), null);
  assert.equal(suggestTabForExtension('.xyz', 'extract'), null);
});

test('the formats the settings tab lists include the DB tab\'s own table files, once each', () => {
  const shown = readableExtensions(['.pdf', '.xlsx', '.docx']);
  assert.deepEqual(shown, ['.csv', '.docx', '.pdf', '.tsv', '.xlsx']);
});

test('unsupportedFileError explains cross-tab guidance when suggestedTab is provided', () => {
  const err = unsupportedFileError('.hwpx', {
    supported: 'CSV(.csv)·TSV(.tsv)·엑셀(.xlsx)',
    suggestedTab: 'extract',
  });
  assert.equal(err.kind, 'unsupportedFile');
  assert.equal(err.what, `이 파일은 '${tabLabels.extract}'에서 읽을 수 있어요`);
  assert.match(err.why, /\.hwpx 파일을 읽지 않아요/);
  assert.match(err.why, /CSV\(\.csv\)/);
  assert.match(err.how, /문서 글·표 추출로 가기/);

  const csvInExtract = checkExtractFile({ name: 'sales.csv', size: 64 });
  assert.equal(csvInExtract?.what, `이 파일은 '${tabLabels.database}'에서 읽을 수 있어요`);

  const hwpxInDb = checkDatabaseFile({ name: 'plan.hwpx', size: 64 });
  assert.equal(hwpxInDb?.what, `이 파일은 '${tabLabels.extract}'에서 읽을 수 있어요`);

  const tsvInSearch = checkSearchFile({ name: 'logs.tsv', size: 64 });
  assert.equal(tsvInSearch?.what, `이 파일은 '${tabLabels.database}'에서 읽을 수 있어요`);
});

test('partitionFilesForTab and handoff state split mixed batches cleanly', () => {
  const csv = fakeBlobFile('customers.csv');
  const hwpx = fakeBlobFile('plan.hwpx');
  const txt = fakeBlobFile('notes.txt');

  const splitDb = partitionFilesForTab([csv, hwpx, txt], 'database');
  assert.deepEqual(
    splitDb.accepted.map((f) => f.name),
    ['customers.csv'],
  );
  assert.equal(splitDb.handoffGroups.length, 1);
  assert.equal(splitDb.handoffGroups[0]?.targetTab, 'extract');
  assert.deepEqual(
    splitDb.handoffGroups[0]?.files.map((f) => f.name),
    ['plan.hwpx'],
  );
  assert.deepEqual(
    splitDb.unsupported.map((f) => f.name),
    ['notes.txt'],
  );

  const rejected: RejectedFileWithSource[] = [
    { file: hwpx, name: hwpx.name, error: checkDatabaseFile(hwpx)! },
    { file: txt, name: txt.name, error: checkDatabaseFile(txt)! },
  ];
  const targetError = checkDatabaseFile(hwpx)!;
  const state = createHandoffState('skipped', rejected, 1, 'database', targetError);
  assert.ok(state);
  assert.equal(state.offers.length, 1);
  assert.equal(
    resolveActiveHandoff(state, { error: null, noticeError: null, skippedFilesNotice: targetError }).offers.length,
    1,
  );
  assert.equal(
    resolveActiveHandoff(state, {
      error: null,
      noticeError: checkDatabaseFile(txt)!,
      skippedFilesNotice: checkDatabaseFile(txt)!,
    }).offers.length,
    0,
  );

  const consumed = consumeHandoffTarget(state, 'extract');
  assert.equal(consumed.nextState, null);
  assert.equal(consumed.acceptedCount, 1);
  assert.deepEqual(
    consumed.remaining.map((r) => r.name),
    ['notes.txt'],
  );
});

test('enqueueHandoff preserves earlier unconsumed files and deduplicates same File instances', () => {
  const first = fakeBlobFile('a.csv', '1');
  const second = fakeBlobFile('b.csv', '2');
  const sameNameDifferentBlob = fakeBlobFile('a.csv', 'updated');

  let pending: Partial<Record<'extract' | 'database' | 'search', TabHandoff>> = {};
  pending = enqueueHandoff(pending, 'database', [first], 1);
  pending = enqueueHandoff(pending, 'database', [first, second, sameNameDifferentBlob], 2);

  assert.equal(pending.database?.id, 2);
  assert.deepEqual(pending.database?.files, [first, second, sameNameDifferentBlob]);
  assert.equal(enqueueHandoff(pending, 'database', [], 3), pending);
});

test('mergeIncomingFileItems replaces same-named items and appends new ones', () => {
  const oldA = { name: 'a.csv', tag: 'old' };
  const oldB = { name: 'b.csv', tag: 'keep' };
  const fileA = fakeBlobFile('a.csv', 'new');
  const fileC = fakeBlobFile('c.csv', 'added');

  const { newItems, combined } = mergeIncomingFileItems([oldA, oldB], [fileA, fileC], (file) => ({
    name: file.name,
    tag: file.name === 'a.csv' ? 'replaced' : 'new',
  }));

  assert.equal(newItems.length, 2);
  assert.deepEqual(combined, [
    { name: 'a.csv', tag: 'replaced' },
    { name: 'b.csv', tag: 'keep' },
    { name: 'c.csv', tag: 'new' },
  ]);
});

test('planHandoffFollowup dismisses validation error without re-running remaining files', () => {
  const hwpx = fakeBlobFile('plan.hwpx');
  const err = checkDatabaseFile(hwpx)!;
  const state = createHandoffState('error', [{ file: hwpx, name: hwpx.name, error: err }], 0, 'database', err);
  assert.ok(state);

  const followup = planHandoffFollowup(state, 'extract', () => err, true);
  assert.equal(followup.nextState, null);
  assert.deepEqual(followup.action, { type: 'dismissValidationError' });
});

test('rebindSkippedHandoffState preserves extract handoff when empty-CSV retry rebuilds skipped notice', () => {
  const headerOnlyCsv = fakeBlobFile('header_only.csv', 'id,name');
  const hwpx = fakeBlobFile('plan.hwpx');
  const hwpxErr = checkDatabaseFile(hwpx)!;
  const initialRejected: RejectedFileWithSource[] = [
    { file: hwpx, name: hwpx.name, error: hwpxErr },
  ];
  const initialNotice = buildRejectedFilesError(initialRejected, 2);
  const initialState = createHandoffState('skipped', initialRejected, 2, 'database', initialNotice);
  assert.ok(initialState);

  const emptyErr = new AppError({
    kind: 'unreadable',
    what: '데이터 행이 없는 파일이에요',
    why: 'header_only.csv: 머리글만 있고 데이터 행이 없어요.',
    how: '다른 파일을 넣어 주세요.',
  });
  const rebuiltNotice = buildRejectedFilesError(
    [
      { name: hwpx.name, error: hwpxErr },
      { name: headerOnlyCsv.name, error: emptyErr },
    ],
    1,
  );
  const rebound = rebindSkippedHandoffState(
    initialState,
    rebuiltNotice,
    { file: headerOnlyCsv, name: headerOnlyCsv.name, error: emptyErr },
    1,
  );
  assert.ok(rebound);
  assert.equal(
    resolveActiveHandoff(rebound, { error: null, noticeError: null, skippedFilesNotice: rebuiltNotice })
      .offers.length,
    1,
  );

  const afterHandoff = planHandoffFollowup(rebound, 'extract', buildRejectedFilesError, true);
  assert.equal(afterHandoff.nextState, null);
  assert.equal(afterHandoff.action.type, 'updateSkipped');
  if (afterHandoff.action.type === 'updateSkipped') {
    assert.ok(afterHandoff.action.notice.why.includes('header_only.csv'));
    assert.ok(!afterHandoff.action.notice.why.includes('plan.hwpx'));
  }

  assert.equal(
    rebindSkippedHandoffState(null, rebuiltNotice, { file: headerOnlyCsv, name: headerOnlyCsv.name, error: emptyErr }, 1),
    null,
  );
  const errorSourceState = createHandoffState('error', initialRejected, 0, 'database', hwpxErr);
  assert.equal(
    rebindSkippedHandoffState(
      errorSourceState,
      rebuiltNotice,
      { file: headerOnlyCsv, name: headerOnlyCsv.name, error: emptyErr },
      1,
    ),
    errorSourceState,
  );
});

test('buildCombinedSizeRejection keeps handed-off filenames and sibling handoff offers', () => {
  const bigCsv = fakeBlobFile('big.csv', 'a,b');
  const big2 = fakeBlobFile('big2.csv', 'a,b');
  const big3 = fakeBlobFile('big3.csv', 'a,b');
  const hwpx = fakeBlobFile('plan.hwpx', 'x');
  const hwpxErr = checkDatabaseFile(hwpx)!;
  const baseErr = fileTooLargeError('60 MB', '50 MB');

  const handoffRejected = buildCombinedSizeRejection(
    baseErr,
    [bigCsv, big2, big3],
    [{ file: hwpx, name: hwpx.name, error: hwpxErr }],
    { currentTab: 'database', source: 'error', fromHandoff: true },
  );
  assert.ok(handoffRejected.error.why.includes('big.csv, big2.csv 외 1개'));
  assert.ok(handoffRejected.error.how.includes('이 탭의 파일을 줄인 뒤 다시 넣어 주세요'));
  assert.ok(handoffRejected.handoffState);
  assert.equal(
    resolveActiveHandoff(handoffRejected.handoffState, {
      error: handoffRejected.error,
      noticeError: null,
      skippedFilesNotice: null,
    }).offers[0]?.targetTab,
    'extract',
  );

  const directPlain = buildCombinedSizeRejection(baseErr, [bigCsv], [], {
    currentTab: 'search',
    source: 'notice',
    fromHandoff: false,
  });
  assert.equal(directPlain.error, baseErr);
  assert.equal(directPlain.handoffState, null);
});

test('hasPendingTabHandoffs reports whether any destination still holds files', () => {
  const file = fakeBlobFile('queued.csv');
  assert.equal(hasPendingTabHandoffs({}), false);
  assert.equal(hasPendingTabHandoffs({ database: undefined }), false);
  assert.equal(
    hasPendingTabHandoffs({ database: { id: 1, targetTab: 'database', files: [] } }),
    false,
  );
  assert.equal(
    hasPendingTabHandoffs({ database: { id: 2, targetTab: 'database', files: [file] } }),
    true,
  );
});

test('prepareTabUploadBatch covers zero-valid rejection, combined size block, and mixed accepted batch', () => {
  const hwpx = fakeBlobFile('plan.hwpx', 'x');
  const txt = fakeBlobFile('bad.txt', 'x');
  const csv = fakeBlobFile('customers.csv', 'a,b');
  const huge = fakeBlobFile('huge.csv', '1234567890');
  let seq = 0;
  const makeItem = (file: File) => {
    seq += 1;
    return { id: `item-${seq}`, file, name: file.name, size: file.size };
  };

  // 1. All rejected without active result -> blocking error + handoff offer.
  const onlyBad = prepareTabUploadBatch([hwpx, txt], [], {
    currentTab: 'database',
    hasActiveResult: false,
    fromHandoff: false,
    validateFile: checkDatabaseFile,
    createItem: makeItem,
    buildRejectedError: buildRejectedFilesError,
    checkCombinedSize: () => null,
  });
  assert.equal(onlyBad.kind, 'rejected');
  if (onlyBad.kind === 'rejected') {
    assert.equal(onlyBad.focusResult, true);
    assert.equal(onlyBad.handoffState?.source, 'error');
    assert.equal(onlyBad.handoffState?.offers[0]?.targetTab, 'extract');
  }

  // 2. Combined size exceeded during handoff with sibling unsupported file.
  const sizeBlocked = prepareTabUploadBatch([huge, hwpx], [], {
    currentTab: 'database',
    hasActiveResult: true,
    fromHandoff: true,
    validateFile: checkDatabaseFile,
    createItem: makeItem,
    buildRejectedError: buildRejectedFilesError,
    checkCombinedSize: () => fileTooLargeError('60 MB', '50 MB'),
  });
  assert.equal(sizeBlocked.kind, 'rejected');
  if (sizeBlocked.kind === 'rejected') {
    assert.equal(sizeBlocked.focusResult, false);
    assert.ok(sizeBlocked.error.why.includes('huge.csv'));
    assert.equal(sizeBlocked.handoffState?.source, 'notice');
    assert.equal(sizeBlocked.handoffState?.offers[0]?.targetTab, 'extract');
  }

  // 3. Accepted mixed batch keeps valid files and attaches skipped handoff.
  const accepted = prepareTabUploadBatch([csv, hwpx], [], {
    currentTab: 'database',
    hasActiveResult: false,
    fromHandoff: false,
    validateFile: checkDatabaseFile,
    createItem: makeItem,
    buildRejectedError: buildRejectedFilesError,
    checkCombinedSize: () => null,
  });
  assert.equal(accepted.kind, 'accepted');
  if (accepted.kind === 'accepted') {
    assert.equal(accepted.focusWhenEmpty, true);
    assert.deepEqual(
      accepted.combined.map((item) => item.name),
      ['customers.csv'],
    );
    assert.ok(accepted.skippedNotice);
    assert.equal(accepted.handoffState?.source, 'skipped');
  }
});

test('checkHandoffCapacity pre-checks target combined size and skips extract per-file tabs', () => {
  const incomingSmall = fakeBlobFile('next.csv', '12345'); // 5 bytes
  const incomingReplacedXlsx = fakeBlobFile('existing.xlsx', '123456'); // 6 bytes
  const incomingExtraXlsx = fakeBlobFile('other.xlsx', '123456'); // 6 bytes

  // Extract tab has no combined upload cap.
  assert.equal(
    checkHandoffCapacity('extract', [{ name: 'old.pdf', size: 100 }], [incomingSmall], 10),
    null,
  );
  // Empty incoming list never blocks.
  assert.equal(checkHandoffCapacity('database', [{ name: 'existing.csv', size: 10 }], [], 10), null);

  // Within combined limit -> allowed.
  assert.equal(
    checkHandoffCapacity('database', [{ name: 'existing.csv', size: 5 }], [incomingSmall], 10),
    null,
  );

  // Exceeds combined limit -> returns target-aware AppError.
  const blocked = checkHandoffCapacity(
    'database',
    [{ name: 'existing.csv', size: 8 }],
    [incomingSmall],
    10,
  );
  assert.ok(blocked);
  assert.equal(blocked.kind, 'tooLarge');
  assert.ok(blocked.why.includes('next.csv'));
  assert.ok(blocked.why.includes(tabLabels.database));

  // Replacing a same-named file valid for search (.xlsx) uses its new size (6 <= 10) instead of double-counting (9 + 6 > 10).
  assert.equal(
    checkHandoffCapacity('search', [{ name: 'existing.xlsx', size: 9 }], [incomingReplacedXlsx], 10),
    null,
  );
  assert.ok(
    checkHandoffCapacity('search', [{ name: 'existing.xlsx', size: 9 }], [incomingExtraXlsx], 10),
  );

  // Per-file failures (> maxBytes, empty, unsupported extension) do not inflate combined pre-check size.
  const oversized = fakeBlobFile('huge.csv', '12345678901'); // 11 bytes (> 10)
  const empty = fakeBlobFile('empty.csv', '');
  const unsupported = fakeBlobFile('note.pdf', '1234567890');
  assert.equal(
    checkHandoffCapacity(
      'database',
      [{ name: 'existing.csv', size: 5 }],
      [oversized, empty, unsupported, incomingSmall],
      10,
    ),
    null,
  );
  assert.equal(
    checkHandoffCapacity('database', [{ name: 'existing.csv', size: 5 }], [oversized], 10),
    null,
  );
});

test('consumePendingHandoff clears only matching handoffId and preserves newer queued entries', () => {
  const first = fakeBlobFile('first.csv');
  const second = fakeBlobFile('second.csv');
  let queue = enqueueHandoff({}, 'database', [first], 1);
  // Mismatched handoffId leaves queue untouched by reference.
  assert.equal(consumePendingHandoff(queue, 'database', 2), queue);
  assert.equal(consumePendingHandoff(queue, 'search', 1), queue);

  // Matching handoffId clears the slot synchronously.
  const cleared = consumePendingHandoff(queue, 'database', 1);
  assert.equal(cleared.database, undefined);

  // Newer handoff on the same tab replaces id=1 -> consuming old id=1 must not drop id=2.
  queue = enqueueHandoff(queue, 'database', [second], 2);
  const afterStaleConsume = consumePendingHandoff(queue, 'database', 1);
  assert.equal(afterStaleConsume, queue);
  assert.equal(afterStaleConsume.database?.files.length, 2);
});

test('checkCombinedSizeWithReservedHandoff reserves capacity for valid pending handoff files', () => {
  const existing40 = { name: 'existing.csv', size: 40 };
  const local5 = { name: 'local.csv', size: 5 };
  const handoff10 = fakeBlobFile('handoff.csv', '1234567890');
  const invalidPdf = fakeBlobFile('doc.pdf', '123456789012345'); // invalid extension for database
  const oversizedCsv = fakeBlobFile('huge.csv', 'x'.repeat(51)); // > maxBytes (50)

  // Fits even with pending handoff (40 + 5 + 5 <= 50): allowed.
  assert.equal(
    checkCombinedSizeWithReservedHandoff(
      [existing40, local5],
      [fakeBlobFile('small.csv', '12345')],
      'database',
      50,
    ),
    null,
  );

  // Replacing same-named existing.csv (40 -> 10 pending handoff) + 5MB direct upload = 15 <= 50: allowed.
  assert.equal(
    checkCombinedSizeWithReservedHandoff(
      [existing40, local5],
      [fakeBlobFile('existing.csv', '1234567890')],
      'database',
      50,
    ),
    null,
  );

  // Direct upload alone exceeds 50MB (40 + 15 > 50): direct size error without reservation hint.
  const directErr = checkCombinedSizeWithReservedHandoff(
    [existing40, { name: 'extra.csv', size: 15 }],
    [handoff10],
    'database',
    50,
  );
  assert.ok(directErr);
  assert.equal(directErr.why.includes('대기 중인 파일'), false);

  // Direct upload fits (40 + 5 <= 50), but combined with distinct-named 10MB pending handoff exceeds 50MB: blocked with handoff hint.
  const reservedErr = checkCombinedSizeWithReservedHandoff(
    [existing40, local5],
    [handoff10],
    'database',
    50,
  );
  assert.ok(reservedErr);
  assert.equal(reservedErr.kind, 'tooLarge');
  assert.ok(reservedErr.why.includes('handoff.csv'));
  assert.ok(reservedErr.why.includes('자리를 남겨'));
  assert.ok(reservedErr.how.includes('기존 파일을 일부 지운 뒤'));
  assert.equal(reservedErr.how.includes('받기가 끝난 뒤'), false);

  // Per-file-rejected pending handoff files (non-DB or oversized) do not reserve space.
  assert.equal(
    checkCombinedSizeWithReservedHandoff(
      [existing40, local5],
      [invalidPdf, oversizedCsv],
      'database',
      50,
    ),
    null,
  );
});

test('a DB handoff counts every file its history stores, as the DB tab does', () => {
  const incoming = fakeBlobFile('report.csv', '123456'); // 6 bytes
  // Under latest, a new file of the same name takes the old baseline's place.
  assert.equal(
    checkHandoffCapacity('database', [{ name: 'report.csv', size: 6, keptOnSameName: false }], [incoming], 10),
    null,
  );
  // Under oldest or a pin, the old baseline stays in the request, so both count.
  const kept = checkHandoffCapacity(
    'database',
    [{ name: 'report.csv', size: 6, keptOnSameName: true }],
    [incoming],
    10,
  );
  assert.ok(kept);
  assert.equal(kept.kind, 'tooLarge');
  // Two incoming files of one name are both stored, so both count.
  assert.ok(
    checkHandoffCapacity('database', [], [incoming, fakeBlobFile('report.csv', '654321')], 10),
  );
  // Names match as the DB history matches them (NFC, trimmed).
  const decomposed = '보고서.csv'.normalize('NFD');
  assert.deepEqual(
    combineHandoffFiles('database', [{ name: '보고서.csv', size: 4 }], [fakeBlobFile(decomposed, '12')]).map(
      (file) => file.size,
    ),
    [2],
  );
  // Files queued earlier stay counted when another file of the name follows.
  const queued = combineHandoffFiles('database', [], [incoming]);
  assert.equal(
    combineHandoffFiles('database', queued, [fakeBlobFile('report.csv', '12')]).reduce(
      (sum, file) => sum + file.size,
      0,
    ),
    8,
  );
  // Other tabs still replace a file of the same name.
  assert.deepEqual(
    combineHandoffFiles('search', [{ name: 'a.xlsx', size: 9 }], [fakeBlobFile('a.xlsx', '12')]).map(
      (file) => file.size,
    ),
    [2],
  );
});

test('the app counts files queued for a tab the way that tab adds them', () => {
  const app = readFileSync(new URL('../../src/app/App.tsx', import.meta.url), 'utf8');
  assert.match(app, /const existingAndPending = combineHandoffFiles\(targetTab, existing, queued\);/);
});
