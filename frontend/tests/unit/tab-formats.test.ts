import assert from 'node:assert/strict';
import { test } from 'node:test';
import { tabLabels } from '../../src/copy/common.ts';
import { checkDatabaseFile } from '../../src/features/database/formats.ts';
import { checkExtractFile } from '../../src/features/extract/formats.ts';
import { checkSearchFile } from '../../src/features/search/formats.ts';
import { unsupportedFileError } from '../../src/lib/errors.ts';
import {
  consumeHandoffTarget,
  createHandoffState,
  enqueueHandoff,
  mergeIncomingFileItems,
  partitionFilesForTab,
  planHandoffFollowup,
  resolveActiveHandoff,
  suggestTabForExtension,
  TAB_EXTENSIONS,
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

test('planHandoffFollowup triggers retryFiles when clearing blocking error with existing files', () => {
  const hwpx = fakeBlobFile('plan.hwpx');
  const err = checkDatabaseFile(hwpx)!;
  const state = createHandoffState('error', [{ file: hwpx, name: hwpx.name, error: err }], 0, 'database', err);
  assert.ok(state);

  const followup = planHandoffFollowup(state, 'extract', () => err, true);
  assert.equal(followup.nextState, null);
  assert.deepEqual(followup.action, { type: 'retryFiles' });
});
