import assert from 'node:assert/strict';
import { test } from 'node:test';
import { normalizeAnalyzeResponse, normalizeLoadDbResponse } from '../../src/features/database/api.ts';
import { exportCopy } from '../../src/features/database/copy.ts';
import {
  requestFilesAfterAddWithReserved,
  sentFilesAfterAdd,
  sentFilesAfterAddWithReserved,
} from '../../src/features/database/history.ts';
import type { HistoryState } from '../../src/lib/historyList.ts';
import { setOverrideDraft } from '../../src/features/database/overrides.ts';
import {
  buildRejectedFilesError,
  checkCombinedUploadSize,
  checkDatabaseFile,
} from '../../src/features/database/formats.ts';
import {
  activityFor,
  analysisForDrafts,
  canSaveDatabase,
  databaseReducer,
  DEFAULT_DATABASE_SETTINGS,
  didAnalysisSettingsChange,
  initialDatabaseState,
  isAnalysisOutOfSync,
  isAnalysisStale,
  planPendingDatabaseEffects,
  resolveAppliedMemoryResetAfterUserEdit,
  resolveUserSettingsPatchWithPendingReset,
  shouldRevalidateAfterRejectedHandoff,
  statusFor,
  stepFor,
} from '../../src/features/database/state.ts';
import { AppError } from '../../src/lib/errors.ts';
import {
  checkCombinedSizeWithReservedHandoff,
  checkHandoffCapacity,
  prepareTabUploadBatch,
} from '../../src/lib/tabFormats.ts';
import {
  clearTabMemory,
  loadRememberedDatabaseSettings,
  saveRememberedDatabaseSettings,
  type StorageLike,
} from '../../src/lib/tabMemory.ts';

function fakeFile(name: string, size = 100): File {
  return new File([new Uint8Array(size)], name, { type: 'text/csv' });
}

function sampleAnalyze() {
  return normalizeAnalyzeResponse({
    session_id: 's1',
    bundle_id: 'b1',
    elapsed_seconds: 0.4,
    purpose: 'oltp',
    tables: [
      {
        source: {
          table_id: 't0',
          table_name: 'customers',
          display_name: 'customers.csv',
          source_path: 'customers.csv',
          row_count: 2,
          column_count: 2,
        },
        profiles: [],
        classifications: [],
      },
    ],
    relations: { primary_keys: {}, foreign_keys: [] },
    load_plan: {
      table_plans: [
        {
          source_table: 'customers',
          target_table: 'customers',
          load_order_index: 0,
          column_mappings: [
            { source_column: 'customer_name', target_table: 'customers', target_column: 'customer_name', type_cast: 'varchar', null_handling: 'null' },
          ],
          sensitive_columns: ['customer_name'],
          column_masking: { customer_name: 'none' },
          expected_row_count: 2,
        },
      ],
    },
  });
}

test('default settings enable decomposeStrings matching backend engine defaults', () => {
  assert.equal(DEFAULT_DATABASE_SETTINGS.decomposeStrings, true);
});

test('step transitions require matching fileRevision and markExported after download', () => {
  let state = initialDatabaseState;
  assert.equal(stepFor(state), 1);
  assert.equal(canSaveDatabase(state), false);
  assert.equal(statusFor(state).tone, 'idle');
  assert.equal(statusFor(state).message.includes('단계'), false);

  state = databaseReducer(state, {
    type: 'mergeFiles',
    items: [{ id: 'f1', file: fakeFile('customers.csv'), name: 'customers.csv', size: 100, insertedAt: 1000, source: 'memory' }],
  });
  state = databaseReducer(state, { type: 'startAnalyze', mode: 'initial', now: 1000 });
  assert.equal(statusFor(state).tone, 'busy');
  assert.equal(canSaveDatabase(state), false);

  state = databaseReducer(state, {
    type: 'analyzeSucceeded',
    result: sampleAnalyze(),
    fileRevision: state.fileRevision,
    now: 1500,
  });
  assert.equal(stepFor(state), 2);
  assert.equal(isAnalysisStale(state), false);
  assert.equal(canSaveDatabase(state), true);
  assert.equal(state.selectedTable, 'customers');
  assert.equal(statusFor(state).tone, 'warning');

  state = databaseReducer(state, { type: 'setSettings', patch: { purpose: 'archive' } });
  assert.equal(statusFor(state).tone, 'warning');
  assert.match(statusFor(state).message, /원본 보관용/);

  const loadOutcome = normalizeLoadDbResponse({
    download_token: 'tok-1',
    download_filename: 'autoetl_data.sqlite',
    load_result: {
      batch_id: 'b1',
      loaded_at: '2026-11-28T01:00:00Z',
      db_engine: 'sqlite',
      status: 'succeeded',
      tables: [],
      total_rows_read: 2,
      total_rows_loaded: 2,
      total_rows_quarantined: 0,
    },
  });
  // saveDbSucceeded alone does not mark exported until download completes via markExported.
  state = databaseReducer(state, {
    type: 'saveDbSucceeded',
    outcome: loadOutcome,
    fileRevision: state.fileRevision,
    editRevision: state.editRevision,
    now: 2000,
  });
  assert.equal(stepFor(state), 2);

  // Stale markExported from an older editRevision is ignored.
  state = databaseReducer(state, {
    type: 'markExported',
    fileRevision: state.fileRevision,
    editRevision: state.editRevision - 1,
  });
  assert.equal(stepFor(state), 2);

  state = databaseReducer(state, {
    type: 'markExported',
    fileRevision: state.fileRevision,
    editRevision: state.editRevision,
  });
  assert.equal(stepFor(state), 3);

  state = databaseReducer(state, { type: 'removeFile', id: 'f1' });
  assert.equal(stepFor(state), 1);
  assert.equal(state.analysis, null);
  assert.equal(state.settings.purpose, 'archive');
});

test('adding or removing a file marks previous analysis stale and blocks saving even on refresh failure', () => {
  let state = databaseReducer(initialDatabaseState, {
    type: 'mergeFiles',
    items: [{ id: 'f1', file: fakeFile('customers.csv'), name: 'customers.csv', size: 100, insertedAt: 1000, source: 'memory' }],
  });
  state = databaseReducer(state, {
    type: 'analyzeSucceeded',
    result: sampleAnalyze(),
    fileRevision: state.fileRevision,
    analysisRevision: state.analysisRevision,
    now: 100,
  });
  state = databaseReducer(state, {
    type: 'setOverrides',
    overrides: setOverrideDraft({}, 'customers', 'customer_name', { masking: 'mask' }),
  });
  assert.equal(isAnalysisOutOfSync(state), true);
  assert.equal(canSaveDatabase(state), false);
  state = databaseReducer(state, {
    type: 'analyzeSucceeded',
    result: sampleAnalyze(),
    fileRevision: state.fileRevision,
    analysisRevision: state.analysisRevision,
    now: 110,
  });
  assert.equal(isAnalysisOutOfSync(state), false);
  assert.equal(canSaveDatabase(state), true);

  // Add second file -> previous analysis is marked stale, save is blocked immediately.
  state = databaseReducer(state, {
    type: 'mergeFiles',
    items: [{ id: 'f2', file: fakeFile('orders.csv'), name: 'orders.csv', size: 80, insertedAt: 1000, source: 'memory' }],
  });
  assert.equal(isAnalysisStale(state), true);
  assert.equal(canSaveDatabase(state), false);

  // If refresh fails, old analysis stays visible for reference, but save stays disabled.
  const err = new AppError({ kind: 'server', what: 'fail', why: 'why', how: 'how' });
  state = databaseReducer(state, { type: 'analyzeFailed', error: err, now: 200 });
  assert.equal(isAnalysisStale(state), true);
  assert.equal(canSaveDatabase(state), false);
  assert.equal(statusFor(state).tone, 'error');

  // Remove the first file -> prunes drafts tied to customers.csv and keeps remaining file stale until re-analyzed.
  state = databaseReducer(state, { type: 'removeFile', id: 'f1' });
  assert.deepEqual(state.overrides, {});
  assert.equal(canSaveDatabase(state), false);
});

test('canSaveDatabase stays blocked when override or purpose changes during in-flight analysis', () => {
  let state = databaseReducer(initialDatabaseState, {
    type: 'mergeFiles',
    items: [{ id: 'f1', file: fakeFile('customers.csv'), name: 'customers.csv', size: 100, insertedAt: 1000, source: 'memory' }],
  });
  state = databaseReducer(state, { type: 'startAnalyze', mode: 'initial', now: 90 });
  const staleRevision = state.analysisRevision;
  state = databaseReducer(state, {
    type: 'setOverrides',
    overrides: setOverrideDraft({}, 'customers', 'customer_name', { masking: 'mask' }),
  });
  state = databaseReducer(state, {
    type: 'analyzeSucceeded',
    result: sampleAnalyze(),
    fileRevision: state.fileRevision,
    analysisRevision: staleRevision,
    now: 100,
  });
  assert.equal(isAnalysisOutOfSync(state), true);
  assert.equal(canSaveDatabase(state), false);
  state = databaseReducer(state, {
    type: 'setSettings',
    patch: { purpose: 'archive' },
  });
  assert.equal(isAnalysisOutOfSync(state), true);
  assert.equal(canSaveDatabase(state), false);
  state = databaseReducer(state, {
    type: 'analyzeSucceeded',
    result: sampleAnalyze(),
    fileRevision: state.fileRevision,
    analysisRevision: state.analysisRevision,
    now: 120,
  });
  assert.equal(isAnalysisOutOfSync(state), false);
  assert.equal(canSaveDatabase(state), true);
});

test('changing purpose after a synced analysis blocks saving until re-analysis', () => {
  let state = databaseReducer(initialDatabaseState, {
    type: 'mergeFiles',
    items: [{ id: 'f1', file: fakeFile('customers.csv'), name: 'customers.csv', size: 100, insertedAt: 1000, source: 'memory' }],
  });
  state = databaseReducer(state, { type: 'startAnalyze', mode: 'initial', now: 90 });
  state = databaseReducer(state, {
    type: 'analyzeSucceeded',
    result: sampleAnalyze(),
    fileRevision: state.fileRevision,
    analysisRevision: state.analysisRevision,
    now: 100,
  });
  // Precondition: synced and savable, so the purpose change below is what blocks saving.
  assert.equal(isAnalysisOutOfSync(state), false);
  assert.equal(canSaveDatabase(state), true);
  state = databaseReducer(state, {
    type: 'setSettings',
    patch: { purpose: 'archive' },
  });
  assert.equal(isAnalysisOutOfSync(state), true);
  assert.equal(canSaveDatabase(state), false);
});

test('adding a file whose name is already listed appends a new version instead of replacing', () => {
  let state = databaseReducer(initialDatabaseState, {
    type: 'mergeFiles',
    items: [{ id: 'f1', file: fakeFile('a.csv', 10), name: 'a.csv', size: 10, insertedAt: 1000, source: 'memory' }],
  });
  state = databaseReducer(state, {
    type: 'mergeFiles',
    items: [
      { id: 'f2', file: fakeFile('a.csv', 20), name: 'a.csv', size: 20, insertedAt: 2000, source: 'memory' },
      { id: 'f3', file: fakeFile('b.csv', 30), name: 'b.csv', size: 30, insertedAt: 2000, source: 'memory' },
    ],
  });
  assert.deepEqual(
    state.files.map((file) => file.id),
    ['f1', 'f2', 'f3'],
  );
});

test('analyzeSucceeded ignores responses from superseded fileRevision and failed load sets error status', () => {
  let state = databaseReducer(initialDatabaseState, {
    type: 'mergeFiles',
    items: [{ id: 'f1', file: fakeFile('a.csv'), name: 'a.csv', size: 10, insertedAt: 1000, source: 'memory' }],
  });
  const oldRev = state.fileRevision;
  state = databaseReducer(state, {
    type: 'mergeFiles',
    items: [{ id: 'f2', file: fakeFile('b.csv'), name: 'b.csv', size: 10, insertedAt: 1000, source: 'memory' }],
  });
  state = databaseReducer(state, {
    type: 'analyzeSucceeded',
    result: sampleAnalyze(),
    fileRevision: oldRev,
    now: 50,
  });
  assert.equal(state.analysis, null);

  state = databaseReducer(state, {
    type: 'analyzeSucceeded',
    result: sampleAnalyze(),
    fileRevision: state.fileRevision,
    now: 60,
  });
  const failedOutcome = normalizeLoadDbResponse({
    download_filename: 'autoetl_data.sqlite',
    load_result: {
      batch_id: 'b2',
      loaded_at: '2026-11-28T01:00:00Z',
      db_engine: 'sqlite',
      status: 'failed',
      tables: [],
      total_rows_read: 2,
      total_rows_loaded: 0,
      total_rows_quarantined: 1,
      warnings: ['오류 행 발생으로 전체 중단됨'],
    },
  });
  state = databaseReducer(state, {
    type: 'saveDbSucceeded',
    outcome: failedOutcome,
    fileRevision: state.fileRevision,
    editRevision: state.editRevision,
    now: 70,
  });
  assert.equal(stepFor(state), 2);
  assert.equal(statusFor(state).tone, 'error');
});

test('savingDb always clears when revisions drift during save or save fails/cancels', () => {
  let base = databaseReducer(initialDatabaseState, {
    type: 'mergeFiles',
    items: [{ id: 'f1', file: fakeFile('customers.csv'), name: 'customers.csv', size: 100, insertedAt: 1000, source: 'memory' }],
  });
  base = databaseReducer(base, {
    type: 'analyzeSucceeded',
    result: sampleAnalyze(),
    fileRevision: base.fileRevision,
    now: 50,
  });

  const outcome = normalizeLoadDbResponse({
    download_token: 'tok-drift',
    download_filename: 'autoetl_data.sqlite',
    load_result: {
      batch_id: 'b3',
      loaded_at: '2026-11-28T01:00:00Z',
      db_engine: 'sqlite',
      status: 'succeeded',
      tables: [],
      total_rows_read: 2,
      total_rows_loaded: 2,
      total_rows_quarantined: 0,
    },
  });

  // Drift before saveDbSucceeded: savingDb must clear to false without publishing stale outcome.
  let state = databaseReducer(base, { type: 'startSaveDb', now: 100 });
  const startEditRev = state.editRevision;
  assert.equal(state.savingDb, true);
  state = databaseReducer(state, { type: 'setSettings', patch: { notes: 'changed' } });
  state = databaseReducer(state, {
    type: 'saveDbSucceeded',
    outcome,
    fileRevision: state.fileRevision,
    editRevision: startEditRev,
    now: 200,
  });
  assert.equal(state.savingDb, false);
  assert.equal(state.loadOutcome, null);
  assert.equal(stepFor(state), 2);

  // Drift before saveDbFailed: savingDb must clear without surfacing a stale noticeError.
  const err = new AppError({ kind: 'server', what: 'fail', why: 'why', how: 'how' });
  state = databaseReducer(base, { type: 'startSaveDb', now: 300 });
  const failEditRev = state.editRevision;
  state = databaseReducer(state, { type: 'setSettings', patch: { notes: 'again' } });
  state = databaseReducer(state, {
    type: 'saveDbFailed',
    error: err,
    fileRevision: state.fileRevision,
    editRevision: failEditRev,
    now: 400,
  });
  assert.equal(state.savingDb, false);
  assert.equal(state.noticeError, null);

  // cancelSaveDb clears savingDb cleanly.
  state = databaseReducer(base, { type: 'startSaveDb', now: 500 });
  assert.equal(state.savingDb, true);
  state = databaseReducer(state, { type: 'cancelSaveDb', now: 600 });
  assert.equal(state.savingDb, false);

  // Matching revision failure clears savingDb and sets noticeError.
  state = databaseReducer(base, { type: 'startSaveDb', now: 700 });
  state = databaseReducer(state, {
    type: 'saveDbFailed',
    error: err,
    fileRevision: state.fileRevision,
    editRevision: state.editRevision,
    now: 800,
  });
  assert.equal(state.savingDb, false);
  assert.equal(state.noticeError, err);
});

test('revalidation failure blocks saving on same fileRevision and savedUnmaskedCount keeps warning tone', () => {
  let state = databaseReducer(initialDatabaseState, {
    type: 'mergeFiles',
    items: [{ id: 'f1', file: fakeFile('customers.csv'), name: 'customers.csv', size: 100, insertedAt: 1000, source: 'memory' }],
    skippedNotice: new AppError({
      kind: 'unsupportedFile',
      what: 'skip',
      why: 'xls',
      how: 'xlsx',
    }),
  });
  state = databaseReducer(state, {
    type: 'analyzeSucceeded',
    result: sampleAnalyze(),
    fileRevision: state.fileRevision,
    now: 100,
  });
  assert.ok(state.skippedFilesNotice);
  assert.equal(canSaveDatabase(state), true);

  // Live revalidation fails on same fileRevision -> blocks save + error tone.
  const revalErr = new AppError({ kind: 'network', what: 'net', why: 'why', how: 'how' });
  state = databaseReducer(state, { type: 'analyzeFailed', error: revalErr, now: 200 });
  assert.equal(state.revalidationFailed, true);
  assert.equal(canSaveDatabase(state), false);
  assert.equal(statusFor(state).tone, 'error');

  // Recover via analyzeSucceeded -> clears revalidationFailed, keeps skippedFilesNotice until dismissed.
  state = databaseReducer(state, {
    type: 'analyzeSucceeded',
    result: sampleAnalyze(),
    fileRevision: state.fileRevision,
    now: 300,
  });
  assert.equal(state.revalidationFailed, false);
  assert.equal(canSaveDatabase(state), true);
  assert.ok(state.skippedFilesNotice);
  state = databaseReducer(state, { type: 'dismissSkippedNotice' });
  assert.equal(state.skippedFilesNotice, null);

  // Saving with unmasked columns sets warning status tone.
  const loadOutcome = normalizeLoadDbResponse({
    download_token: 'tok-unmasked',
    download_filename: 'autoetl_data.sqlite',
    load_result: {
      batch_id: 'b1',
      loaded_at: '2026-11-28T01:00:00Z',
      db_engine: 'sqlite',
      status: 'succeeded',
      tables: [],
      total_rows_read: 2,
      total_rows_loaded: 2,
      total_rows_quarantined: 0,
    },
  });
  state = databaseReducer(state, {
    type: 'saveDbSucceeded',
    outcome: loadOutcome,
    unmaskedCount: 2,
    fileRevision: state.fileRevision,
    editRevision: state.editRevision,
    now: 400,
  });
  assert.equal(statusFor(state).tone, 'warning');
  assert.match(statusFor(state).message, /2열 미보호/);
});

test('preserveNoticeError keeps saveDbFailed notice while restoring analysisRevision sync', () => {
  let state = databaseReducer(initialDatabaseState, {
    type: 'mergeFiles',
    items: [{ id: 'f1', file: fakeFile('customers.csv'), name: 'customers.csv', size: 100, insertedAt: 1000, source: 'memory' }],
  });
  state = databaseReducer(state, {
    type: 'analyzeSucceeded',
    result: sampleAnalyze(),
    fileRevision: state.fileRevision,
    analysisRevision: state.analysisRevision,
    now: 100,
  });
  state = databaseReducer(state, {
    type: 'setOverrides',
    overrides: setOverrideDraft({}, 'customers', 'customer_name', { masking: 'mask' }),
  });
  const saveAnalysisRev = state.analysisRevision;
  state = databaseReducer(state, { type: 'startSaveDb', now: 120 });
  const saveErr = new AppError({ kind: 'network', what: '저장 실패', why: '원인', how: '방법' });
  state = databaseReducer(state, {
    type: 'saveDbFailed',
    error: saveErr,
    fileRevision: state.fileRevision,
    editRevision: state.editRevision,
    now: 130,
  });
  assert.equal(state.noticeError, saveErr);
  assert.equal(isAnalysisOutOfSync(state), true);
  assert.equal(canSaveDatabase(state), false);

  state = databaseReducer(state, {
    type: 'startAnalyze',
    mode: 'revalidate',
    now: 140,
    preserveNoticeError: true,
  });
  assert.equal(state.noticeError, saveErr);
  state = databaseReducer(state, {
    type: 'analyzeSucceeded',
    result: sampleAnalyze(),
    fileRevision: state.fileRevision,
    analysisRevision: saveAnalysisRev,
    preserveNoticeError: true,
    now: 150,
  });
  assert.equal(state.noticeError, saveErr);
  assert.equal(isAnalysisOutOfSync(state), false);
  assert.equal(canSaveDatabase(state), true);
});

test('resetOverrides scoped to a table keeps overrides on other tables intact', () => {
  let state = databaseReducer(initialDatabaseState, {
    type: 'setOverrides',
    overrides: {
      ...setOverrideDraft({}, 'customers', 'customer_name', { masking: 'mask' }),
      ...setOverrideDraft({}, 'orders', 'amount', { unique: true }),
    },
  });
  state = databaseReducer(state, { type: 'resetOverrides', tableName: 'customers' });
  assert.equal(state.overrides['customers\0customer_name'], undefined);
  assert.deepEqual(state.overrides['orders\0amount'], { unique: true });
});

test('activityFor reflects DB download failure or missing status as error', () => {
  let state = databaseReducer(initialDatabaseState, {
    type: 'mergeFiles',
    items: [{ id: 'f1', file: fakeFile('customers.csv'), name: 'customers.csv', size: 100, insertedAt: 1000, source: 'memory' }],
  });
  state = databaseReducer(state, {
    type: 'analyzeSucceeded',
    result: sampleAnalyze(),
    fileRevision: state.fileRevision,
    analysisRevision: state.analysisRevision,
    now: 30,
  });
  const outcome = normalizeLoadDbResponse({
    session_id: 's1',
    download_token: 'tok',
    download_filename: 'out.db',
    load_result: {
      batch_id: 'b1',
      loaded_at: '2026-11-28T01:00:00Z',
      db_engine: 'sqlite',
      status: 'succeeded',
      tables: [],
      total_rows_read: 2,
      total_rows_loaded: 2,
      total_rows_quarantined: 0,
    },
  });
  state = databaseReducer(state, {
    type: 'saveDbSucceeded',
    outcome,
    fileRevision: state.fileRevision,
    editRevision: state.editRevision,
    now: 40,
  });

  assert.equal(activityFor(state, 'downloaded', state.editRevision), 'done');
  assert.equal(activityFor(state, 'failed', state.editRevision), 'error');
  assert.equal(activityFor(state, 'missing', state.editRevision), 'error');

  // After settings or overrides advance editRevision, stale download errors no longer keep the error badge.
  const staleDownloadRev = state.editRevision;
  const afterEngineChange = databaseReducer(state, {
    type: 'setSettings',
    patch: { dbEngine: 'duckdb' },
  });
  assert.equal(afterEngineChange.loadOutcome, null);
  assert.notEqual(afterEngineChange.editRevision, staleDownloadRev);
  assert.equal(activityFor(afterEngineChange, 'failed', staleDownloadRev), 'done');
});

test('no-op and engine-only setSettings keep analysis in sync consistently', () => {
  let state = databaseReducer(initialDatabaseState, {
    type: 'mergeFiles',
    items: [{ id: 'f1', file: fakeFile('customers.csv'), name: 'customers.csv', size: 100, insertedAt: 1000, source: 'memory' }],
  });
  state = databaseReducer(state, {
    type: 'analyzeSucceeded',
    result: sampleAnalyze(),
    fileRevision: state.fileRevision,
    analysisRevision: state.analysisRevision,
    now: 30,
  });

  assert.equal(isAnalysisOutOfSync(state), false);
  assert.equal(didAnalysisSettingsChange(state.settings, DEFAULT_DATABASE_SETTINGS), false);

  const afterNoop = databaseReducer(state, {
    type: 'setSettings',
    patch: DEFAULT_DATABASE_SETTINGS,
  });
  assert.equal(afterNoop, state);
  assert.equal(isAnalysisOutOfSync(afterNoop), false);
  assert.equal(canSaveDatabase(afterNoop), true);

  const afterEngineOnly = databaseReducer(state, {
    type: 'setSettings',
    patch: { ...DEFAULT_DATABASE_SETTINGS, dbEngine: 'duckdb' },
  });
  assert.equal(afterEngineOnly.analysisRevision, state.analysisRevision);
  assert.notEqual(afterEngineOnly.editRevision, state.editRevision);
  assert.equal(isAnalysisOutOfSync(afterEngineOnly), false);
  assert.equal(canSaveDatabase(afterEngineOnly), true);
  assert.equal(didAnalysisSettingsChange(afterEngineOnly.settings, DEFAULT_DATABASE_SETTINGS), false);
});

test('a baseline change moves the file revision on, so the old analysis is stale at once', () => {
  let state = databaseReducer(initialDatabaseState, {
    type: 'mergeFiles',
    items: [{ id: 'f1', file: fakeFile('customers.csv'), name: 'customers.csv', size: 100, insertedAt: 1000, source: 'memory' }],
  });
  state = databaseReducer(state, {
    type: 'analyzeSucceeded',
    result: sampleAnalyze(),
    fileRevision: state.fileRevision,
    analysisRevision: state.analysisRevision,
    now: 100,
  });
  assert.equal(state.phase, 'ready');
  assert.equal(isAnalysisStale(state), false);
  assert.equal(canSaveDatabase(state), true);

  // The old analysis is kept for reference, but it describes the previous
  // baseline: the next settings change must not reuse its session.
  const before = state;
  state = databaseReducer(state, { type: 'invalidateForBaseline', now: 200 });
  assert.equal(state.analysis, before.analysis);
  assert.equal(isAnalysisStale(state), true);
  assert.equal(isAnalysisOutOfSync(state), true);
  assert.equal(canSaveDatabase(state), false);
  assert.equal(state.phase, 'revalidating');
  assert.equal(state.fileRevision, before.fileRevision + 1);
  assert.equal(state.analysisRevision, before.analysisRevision + 1);
  assert.equal(state.editRevision, before.editRevision + 1);
  assert.equal(state.endedAt, null);
  // The edited column overrides still describe the same source columns.
  assert.deepEqual(state.overrides, before.overrides);
  // A result of the new file revision is the one that settles the screen.
  state = databaseReducer(state, {
    type: 'analyzeSucceeded',
    result: sampleAnalyze(),
    fileRevision: state.fileRevision,
    analysisRevision: state.analysisRevision,
    now: 300,
  });
  assert.equal(isAnalysisStale(state), false);
  assert.equal(canSaveDatabase(state), true);
});

test('column drafts are not measured against the previous baseline until the new one is analyzed', () => {
  let state = databaseReducer(initialDatabaseState, {
    type: 'mergeFiles',
    items: [{ id: 'f1', file: fakeFile('customers.csv'), name: 'customers.csv', size: 100, insertedAt: 1000, source: 'memory' }],
  });
  state = databaseReducer(state, {
    type: 'analyzeSucceeded',
    result: sampleAnalyze(),
    fileRevision: state.fileRevision,
    analysisRevision: state.analysisRevision,
    now: 100,
  });
  const before = state;
  assert.equal(analysisForDrafts(state), before.analysis);

  state = databaseReducer(state, { type: 'invalidateForBaseline', now: 200 });
  // The old analysis stays on screen, but it no longer decides the drafts.
  assert.equal(state.analysis, before.analysis);
  assert.equal(analysisForDrafts(state), null);

  // A late answer for the previous file revision settles nothing.
  state = databaseReducer(state, {
    type: 'analyzeSucceeded',
    result: sampleAnalyze(),
    fileRevision: before.fileRevision,
    analysisRevision: before.analysisRevision,
    now: 250,
  });
  assert.equal(analysisForDrafts(state), null);

  // Files added before the new baseline is analyzed keep it pending.
  state = databaseReducer(state, {
    type: 'mergeFiles',
    items: [{ id: 'f2', file: fakeFile('orders.csv'), name: 'orders.csv', size: 100, insertedAt: 2000, source: 'memory' }],
  });
  assert.equal(analysisForDrafts(state), null);

  const settled = sampleAnalyze();
  state = databaseReducer(state, {
    type: 'analyzeSucceeded',
    result: settled,
    fileRevision: state.fileRevision,
    analysisRevision: state.analysisRevision,
    now: 300,
  });
  assert.equal(analysisForDrafts(state), settled);
});

test('removing every file ends a pending baseline change', () => {
  let state = databaseReducer(initialDatabaseState, {
    type: 'mergeFiles',
    items: [{ id: 'f1', file: fakeFile('customers.csv'), name: 'customers.csv', size: 100, insertedAt: 1000, source: 'memory' }],
  });
  state = databaseReducer(state, { type: 'invalidateForBaseline', now: 200 });
  assert.equal(state.baselinePending, true);
  state = databaseReducer(state, { type: 'removeFile', id: 'f1' });
  assert.equal(state.baselinePending, false);
});

test('a baseline change drops the save result and the export state of the old baseline', () => {
  let state = databaseReducer(initialDatabaseState, {
    type: 'mergeFiles',
    items: [{ id: 'f1', file: fakeFile('customers.csv'), name: 'customers.csv', size: 100, insertedAt: 1000, source: 'memory' }],
  });
  state = databaseReducer(state, {
    type: 'analyzeSucceeded',
    result: sampleAnalyze(),
    fileRevision: state.fileRevision,
    analysisRevision: state.analysisRevision,
    now: 100,
  });
  state = databaseReducer(state, {
    type: 'saveDbSucceeded',
    outcome: normalizeLoadDbResponse({
      download_token: 'tok-1',
      download_filename: 'autoetl_data.sqlite',
      load_result: {
        batch_id: 'b1',
        loaded_at: '2026-11-28T01:00:00Z',
        db_engine: 'sqlite',
        status: 'succeeded',
        tables: [],
        total_rows_read: 2,
        total_rows_loaded: 2,
        total_rows_quarantined: 0,
      },
    }),
    unmaskedCount: 1,
    fileRevision: state.fileRevision,
    editRevision: state.editRevision,
    now: 200,
  });
  state = databaseReducer(state, {
    type: 'markExported',
    fileRevision: state.fileRevision,
    editRevision: state.editRevision,
  });
  assert.notEqual(state.loadOutcome, null);
  assert.equal(state.exported, true);

  state = databaseReducer(state, { type: 'invalidateForBaseline', now: 300 });
  assert.equal(state.loadOutcome, null);
  assert.equal(state.savedUnmaskedCount, 0);
  assert.equal(state.exported, false);
});

test('planPendingDatabaseEffects coordinates saving/downloading, concurrent handoff+reset, and hidden tab deferral', () => {
  // 1. Both save and download block reset & handoff consumption.
  assert.deepEqual(
    planPendingDatabaseEffects({
      savingDb: true,
      downloadingDb: false,
      isActive: true,
      hasFiles: true,
      hasPendingReset: true,
      hasPendingHandoff: true,
      analysisSettingsChanged: true,
    }),
    {
      deferResetUntilActive: false,
      applyMemoryReset: false,
      revalidateAfterReset: false,
      consumeHandoff: false,
    },
  );
  // Both save and download defer memory reset AND incoming handoff so active downloads are never discarded.
  assert.deepEqual(
    planPendingDatabaseEffects({
      savingDb: false,
      downloadingDb: true,
      isActive: true,
      hasFiles: true,
      hasPendingReset: true,
      hasPendingHandoff: true,
      analysisSettingsChanged: true,
    }),
    {
      deferResetUntilActive: false,
      applyMemoryReset: false,
      revalidateAfterReset: false,
      consumeHandoff: false,
    },
  );

  // 2. Concurrent handoff + memory reset after save settles: apply reset without stale revalidate, then consume handoff.
  assert.deepEqual(
    planPendingDatabaseEffects({
      savingDb: false,
      downloadingDb: false,
      isActive: true,
      hasFiles: true,
      hasPendingReset: true,
      hasPendingHandoff: true,
      analysisSettingsChanged: true,
    }),
    {
      deferResetUntilActive: false,
      applyMemoryReset: true,
      revalidateAfterReset: false,
      consumeHandoff: true,
    },
  );

  // 3. Hidden tab with files: defer reset until user returns to Database tab.
  assert.deepEqual(
    planPendingDatabaseEffects({
      savingDb: false,
      downloadingDb: false,
      isActive: false,
      hasFiles: true,
      hasPendingReset: true,
      hasPendingHandoff: false,
      analysisSettingsChanged: true,
    }),
    {
      deferResetUntilActive: true,
      applyMemoryReset: false,
      revalidateAfterReset: false,
      consumeHandoff: false,
    },
  );

  // 4. Hidden tab without files: reset settings locally without revalidating.
  assert.deepEqual(
    planPendingDatabaseEffects({
      savingDb: false,
      downloadingDb: false,
      isActive: false,
      hasFiles: false,
      hasPendingReset: true,
      hasPendingHandoff: false,
      analysisSettingsChanged: true,
    }),
    {
      deferResetUntilActive: false,
      applyMemoryReset: true,
      revalidateAfterReset: false,
      consumeHandoff: false,
    },
  );

  // 5. Active tab with files and analysis-affecting reset: apply reset and trigger single revalidate.
  assert.deepEqual(
    planPendingDatabaseEffects({
      savingDb: false,
      downloadingDb: false,
      isActive: true,
      hasFiles: true,
      hasPendingReset: true,
      hasPendingHandoff: false,
      analysisSettingsChanged: true,
    }),
    {
      deferResetUntilActive: false,
      applyMemoryReset: true,
      revalidateAfterReset: true,
      consumeHandoff: false,
    },
  );
});

test('dismissValidationError restores prior blocking analyze error, timestamps, or returns cleanly to idle/ready', () => {
  const analyzeErr = new AppError({ kind: 'unreadable', what: 'broken csv', why: 'bad', how: 'fix' });
  const hwpxErr = new AppError({ kind: 'unsupportedFile', what: 'hwpx', why: 'unsupported', how: 'move' });
  const pdfErr = new AppError({ kind: 'unsupportedFile', what: 'pdf', why: 'unsupported', how: 'move' });

  // Prior analyze error on existing file is preserved with startedAt/endedAt across consecutive validation errors.
  let state = databaseReducer(initialDatabaseState, {
    type: 'mergeFiles',
    items: [{ id: 'f1', file: fakeFile('broken.csv'), name: 'broken.csv', size: 100, insertedAt: 1000, source: 'memory' }],
  });
  state = databaseReducer(state, { type: 'startAnalyze', mode: 'initial', now: 1000 });
  state = databaseReducer(state, { type: 'analyzeFailed', error: analyzeErr, now: 1250 });
  state = databaseReducer(state, { type: 'setValidationError', error: hwpxErr });
  state = databaseReducer(state, { type: 'setValidationError', error: pdfErr });
  assert.equal(state.error, pdfErr);
  assert.equal(state.startedAt, null);
  assert.equal(state.endedAt, null);
  state = databaseReducer(state, { type: 'dismissValidationError' });
  assert.equal(state.phase, 'error');
  assert.equal(state.error, analyzeErr);
  assert.equal(state.startedAt, 1000);
  assert.equal(state.endedAt, 1250);
  assert.equal(state.errorBeforeValidation, null);

  // In-flight analyzing state restores phase: 'analyzing' with startedAt intact and endedAt null.
  let analyzingState = databaseReducer(initialDatabaseState, {
    type: 'mergeFiles',
    items: [{ id: 'f1b', file: fakeFile('in_flight.csv'), name: 'in_flight.csv', size: 100, insertedAt: 1000, source: 'memory' }],
  });
  analyzingState = databaseReducer(analyzingState, { type: 'startAnalyze', mode: 'initial', now: 2000 });
  analyzingState = databaseReducer(analyzingState, { type: 'setValidationError', error: hwpxErr });
  analyzingState = databaseReducer(analyzingState, { type: 'dismissValidationError' });
  assert.equal(analyzingState.phase, 'analyzing');
  assert.equal(analyzingState.startedAt, 2000);
  assert.equal(analyzingState.endedAt, null);

  // When existing files were idle (e.g. restored before analysis), dismissing clears validation error without analyze.
  let idleWithFile = databaseReducer(initialDatabaseState, {
    type: 'mergeFiles',
    items: [{ id: 'f2', file: fakeFile('waiting.csv'), name: 'waiting.csv', size: 100, insertedAt: 1000, source: 'memory' }],
  });
  idleWithFile = databaseReducer(idleWithFile, { type: 'setValidationError', error: hwpxErr });
  assert.equal(idleWithFile.phase, 'error');
  idleWithFile = databaseReducer(idleWithFile, { type: 'dismissValidationError' });
  assert.equal(idleWithFile.phase, 'idle');
  assert.equal(idleWithFile.error, null);

  // With existing analysis, setValidationError writes to noticeError leaving errorBeforeValidation untouched.
  let withAnalysis = databaseReducer(initialDatabaseState, {
    type: 'mergeFiles',
    items: [{ id: 'f3', file: fakeFile('customers.csv'), name: 'customers.csv', size: 100, insertedAt: 1000, source: 'memory' }],
  });
  withAnalysis = databaseReducer(withAnalysis, {
    type: 'analyzeSucceeded',
    result: sampleAnalyze(),
    fileRevision: withAnalysis.fileRevision,
    now: 20,
  });
  withAnalysis = databaseReducer(withAnalysis, { type: 'setValidationError', error: hwpxErr });
  assert.equal(withAnalysis.noticeError, hwpxErr);
  assert.equal(withAnalysis.errorBeforeValidation, null);
});

test('shouldRevalidateAfterRejectedHandoff skips when analysis is null and preserves rejection notice when revalidating', () => {
  const emptyCsvErr = new AppError({
    kind: 'unreadable',
    what: 'empty csv',
    why: 'empty.csv: header only',
    how: 'pick another file',
  });
  const fileItem = { id: 'f1', file: fakeFile('customers.csv'), name: 'customers.csv', size: 100, insertedAt: 1000, source: 'memory' as const };

  // Without existing analysis: skip fallback revalidate so blocking handoff rejection error & offer stay visible.
  assert.equal(
    shouldRevalidateAfterRejectedHandoff({ analysis: null, files: [fileItem] }, true, true),
    false,
  );
  // With existing analysis & files: revalidate with preserveNoticeError: true so noticeError remains visible.
  let state = databaseReducer(initialDatabaseState, { type: 'mergeFiles', items: [fileItem] });
  state = databaseReducer(state, {
    type: 'setSettings',
    patch: { purpose: 'analytics' },
  });
  state = databaseReducer(state, {
    type: 'analyzeSucceeded',
    result: sampleAnalyze(),
    fileRevision: state.fileRevision,
    analysisRevision: state.analysisRevision,
    now: 10,
  });
  assert.equal(shouldRevalidateAfterRejectedHandoff(state, false, true), false);
  assert.equal(shouldRevalidateAfterRejectedHandoff(state, true, false), false);
  assert.equal(shouldRevalidateAfterRejectedHandoff(state, true, true), true);

  // Simulate memory reset + rejected handoff + preserveNoticeError revalidate in one pass.
  state = databaseReducer(state, { type: 'setSettings', patch: DEFAULT_DATABASE_SETTINGS });
  state = databaseReducer(state, { type: 'setValidationError', error: emptyCsvErr });
  assert.equal(state.noticeError, emptyCsvErr);

  state = databaseReducer(state, {
    type: 'startAnalyze',
    mode: 'revalidate',
    now: 20,
    preserveNoticeError: true,
  });
  assert.equal(state.noticeError, emptyCsvErr);

  state = databaseReducer(state, {
    type: 'analyzeSucceeded',
    result: sampleAnalyze(),
    fileRevision: state.fileRevision,
    analysisRevision: state.analysisRevision,
    preserveNoticeError: true,
    now: 30,
  });
  assert.equal(state.noticeError, emptyCsvErr);
  assert.equal(canSaveDatabase(state), true);
  assert.equal(state.settings.purpose, DEFAULT_DATABASE_SETTINGS.purpose);
});

test('direct 5MB upload reserves space for a download-deferred 10MB handoff and 10MB merges once download finishes', () => {
  const existing40 = { id: 'f1', file: fakeFile('existing.csv', 40), name: 'existing.csv', size: 40 };
  const handoff10 = fakeFile('handoff.csv', 10);
  const local5 = fakeFile('local.csv', 5);
  const maxBytes = 50;

  // Step 1: Source tab pre-check accepts 10MB handoff alongside 40MB DB files.
  assert.equal(
    checkHandoffCapacity('database', [existing40], [handoff10], maxBytes),
    null,
  );

  // Step 2: While DB download runs, handoff stays queued so download state and Saved tab stay intact.
  const whileDownloading = planPendingDatabaseEffects({
    savingDb: false,
    downloadingDb: true,
    isActive: true,
    hasFiles: true,
    hasPendingReset: false,
    hasPendingHandoff: true,
    analysisSettingsChanged: false,
  });
  assert.equal(whileDownloading.consumeHandoff, false);

  // Step 3: Direct 5MB upload during download reserves capacity for distinct-named handoff10 -> rejects cleanly!
  const directBatch = prepareTabUploadBatch([local5], [existing40], {
    currentTab: 'database',
    hasActiveResult: true,
    fromHandoff: false,
    validateFile: checkDatabaseFile,
    createItem: (file) => ({ id: 'f2', file, name: file.name, size: file.size }),
    buildRejectedError: buildRejectedFilesError,
    checkCombinedSize: (files) =>
      checkCombinedSizeWithReservedHandoff(files, [handoff10], 'database', maxBytes),
  });
  assert.equal(directBatch.kind, 'rejected');
  if (directBatch.kind === 'rejected') {
    assert.ok(directBatch.error.why.includes('handoff.csv'));
    assert.ok(directBatch.error.why.includes('자리를 남겨'));
    assert.ok(directBatch.error.how.includes('기존 파일을 일부 지운 뒤'));
    assert.equal(directBatch.error.how.includes('받기가 끝난 뒤'), false);
  }

  // Replacing same-named existing.csv (40 -> 10 pending handoff) leaves room for direct 5MB upload (10 + 5 = 15 <= 50).
  const replaceBatch = prepareTabUploadBatch([local5], [existing40], {
    currentTab: 'database',
    hasActiveResult: true,
    fromHandoff: false,
    validateFile: checkDatabaseFile,
    createItem: (file) => ({ id: 'f2b', file, name: file.name, size: file.size }),
    buildRejectedError: buildRejectedFilesError,
    checkCombinedSize: (files) =>
      checkCombinedSizeWithReservedHandoff(
        files,
        [fakeFile('existing.csv', 10)],
        'database',
        maxBytes,
      ),
  });
  assert.equal(replaceBatch.kind, 'accepted');

  // Step 4: Download ends -> deferred handoff applies immediately (40 + 10 = 50MB) with zero lost files!
  const afterDownload = planPendingDatabaseEffects({
    savingDb: false,
    downloadingDb: false,
    isActive: true,
    hasFiles: true,
    hasPendingReset: false,
    hasPendingHandoff: true,
    analysisSettingsChanged: false,
  });
  assert.equal(afterDownload.consumeHandoff, true);

  const handoffBatch = prepareTabUploadBatch([handoff10], [existing40], {
    currentTab: 'database',
    hasActiveResult: true,
    fromHandoff: true,
    validateFile: checkDatabaseFile,
    createItem: (file) => ({ id: 'f3', file, name: file.name, size: file.size }),
    buildRejectedError: buildRejectedFilesError,
    checkCombinedSize: (files) => checkCombinedUploadSize(files, maxBytes),
  });
  assert.equal(handoffBatch.kind, 'accepted');
  if (handoffBatch.kind === 'accepted') {
    assert.deepEqual(
      handoffBatch.combined.map((f) => f.name),
      ['existing.csv', 'handoff.csv'],
    );
    assert.equal(handoffBatch.combined.reduce((sum, f) => sum + f.size, 0), 50);
  }
});

test('editing DB settings during deferred memory reset resets untouched fields to defaults and persists only changed key', () => {
  const store = new Map<string, string>();
  const storage: StorageLike = {
    getItem: (key) => store.get(key) ?? null,
    setItem: (key, value) => {
      store.set(key, value);
    },
    removeItem: (key) => {
      store.delete(key);
    },
  };

  // Initial remembered state had includeAuditColumns: false.
  saveRememberedDatabaseSettings({ includeAuditColumns: false }, storage);
  let state = databaseReducer(initialDatabaseState, {
    type: 'setSettings',
    patch: loadRememberedDatabaseSettings(DEFAULT_DATABASE_SETTINGS, storage),
  });
  assert.equal(state.settings.includeAuditColumns, false);

  // Settings tab clears storage while DB download defers memoryResetVersion=2.
  clearTabMemory(storage);
  assert.equal(resolveAppliedMemoryResetAfterUserEdit(1, 2, false), 1);

  // During download, user changes only dbEngine -> overlay onto defaults so untouched includeAuditColumns resets to true.
  const userPatch = { dbEngine: 'duckdb' as const };
  const statePatch = resolveUserSettingsPatchWithPendingReset(userPatch, true);
  assert.deepEqual(statePatch, { ...DEFAULT_DATABASE_SETTINGS, dbEngine: 'duckdb' });
  assert.equal(didAnalysisSettingsChange(state.settings, statePatch), true);

  saveRememberedDatabaseSettings(userPatch, storage);
  state = databaseReducer(state, { type: 'setSettings', patch: statePatch });
  const appliedVersion = resolveAppliedMemoryResetAfterUserEdit(1, 2, true);
  assert.equal(appliedVersion, 2);

  // Live screen matches reloaded storage (both have dbEngine: 'duckdb' and includeAuditColumns: true).
  assert.deepEqual(
    state.settings,
    loadRememberedDatabaseSettings(DEFAULT_DATABASE_SETTINGS, storage),
  );

  // After download ends, pending reset is marked applied so dbEngine: 'duckdb' is preserved.
  const planAfterDownload = planPendingDatabaseEffects({
    savingDb: false,
    downloadingDb: false,
    isActive: true,
    hasFiles: true,
    hasPendingReset: appliedVersion !== 2,
    hasPendingHandoff: false,
    analysisSettingsChanged: false,
  });
  assert.equal(planAfterDownload.applyMemoryReset, false);

  // When no reset is pending, resolveUserSettingsPatchWithPendingReset keeps plain partial patch.
  assert.deepEqual(resolveUserSettingsPatchWithPendingReset(userPatch, false), userPatch);
});

test('canSaveDatabase blocks saving while deferred memory reset is pending and export notice copy is populated', () => {
  let state = databaseReducer(initialDatabaseState, {
    type: 'mergeFiles',
    items: [
      {
        id: 'f1',
        file: fakeFile('customers.csv'),
        name: 'customers.csv',
        size: 100,
        insertedAt: 1000,
        source: 'memory',
      },
    ],
  });
  state = databaseReducer(state, {
    type: 'analyzeSucceeded',
    result: sampleAnalyze(),
    fileRevision: state.fileRevision,
    analysisRevision: state.analysisRevision,
    now: 100,
  });

  assert.equal(canSaveDatabase(state), true);
  assert.equal(canSaveDatabase(state, false), true);
  assert.equal(canSaveDatabase(state, true), false);
  assert.ok(exportCopy.pendingMemoryResetNotice.length > 0);
});

test('requestFilesAfterAddWithReserved aligns capacity reservation with latest, oldest, and Set pin baselines', () => {
  const existing40 = {
    id: 'f1',
    file: fakeFile('existing.csv', 40),
    name: 'existing.csv',
    size: 40,
    insertedAt: 1000,
    source: 'memory' as const,
    serverVersionId: 'v1',
  };
  const local5 = fakeFile('local.csv', 5);
  const handoffSameName10 = fakeFile('existing.csv', 10);
  const handoffSameName48 = fakeFile('existing.csv', 48);
  const handoffOther10 = fakeFile('handoff.csv', 10);
  const maxBytes = 50;

  const makeItem = (file: File) => ({
    id: `new-${file.name}`,
    file,
    name: file.name,
    size: file.size,
    insertedAt: 2000,
    source: 'memory' as const,
  });

  const runDirectWithHistory = (pendingHandoff: readonly File[], historyState: HistoryState) =>
    prepareTabUploadBatch([local5], [], {
      currentTab: 'database',
      hasActiveResult: true,
      fromHandoff: false,
      validateFile: checkDatabaseFile,
      createItem: makeItem,
      buildRejectedError: buildRejectedFilesError,
      checkCombinedSizeForItems: (_combined, newItems) =>
        checkCombinedSizeWithReservedHandoff(
          sentFilesAfterAdd([existing40], newItems, historyState),
          pendingHandoff,
          'database',
          maxBytes,
          (reserved) =>
            sentFilesAfterAddWithReserved([existing40], newItems, reserved, historyState),
        ),
    });

  // 1. Latest (no pin): the pending same-name file (10) is the new baseline and
  // is stored in the history, with the direct 5MB file: 10 + 5 = 15 <= 50 -> passes.
  const latestState: HistoryState = { policy: 'latest', pins: {} };
  assert.equal(runDirectWithHistory([handoffSameName10], latestState).kind, 'accepted');
  // Unpinned Latest with larger 48MB same-name pending handoff -> 48 + 5 = 53 > 50 -> blocks.
  assert.equal(runDirectWithHistory([handoffSameName48], latestState).kind, 'rejected');

  // 2. Distinct name (40 + 10 + 5 = 55 > 50) -> still rejected.
  assert.equal(runDirectWithHistory([handoffOther10], latestState).kind, 'rejected');

  // 3. Oldest & Set-pinned existing.csv (v1=40): the pending same-name handoff
  // is not the analyze baseline, but it will be stored in the history, so the
  // reserved check counts it too: 40 + 5 + 48 = 93 > 50 -> blocks.
  const oldestState: HistoryState = { policy: 'oldest', pins: {} };
  const pinnedState: HistoryState = { policy: 'latest', pins: { 'existing.csv': 'v1' } };
  assert.equal(runDirectWithHistory([handoffSameName48], oldestState).kind, 'rejected');
  assert.equal(runDirectWithHistory([handoffSameName48], pinnedState).kind, 'rejected');

  // A small same-name handoff (5) still fits under Oldest: 40 + 5 + 5 = 50 <= 50.
  const handoffSameName5 = fakeFile('existing.csv', 5);
  assert.equal(runDirectWithHistory([handoffSameName5], oldestState).kind, 'accepted');

  // Empty reserved handoff list delegates to requestFilesAfterAdd cleanly.
  assert.deepEqual(
    requestFilesAfterAddWithReserved([existing40], [makeItem(local5)], [], latestState).map((f) => f.id),
    ['f1', 'new-local.csv'],
  );
  assert.deepEqual(
    sentFilesAfterAddWithReserved([existing40], [makeItem(local5)], [], latestState).map((f) => f.id),
    ['f1', 'new-local.csv'],
  );
});

test('removing one version keeps column overrides while another version of the name stays', () => {
  let state = databaseReducer(initialDatabaseState, {
    type: 'mergeFiles',
    items: [
      { id: 'f1', file: fakeFile('customers.csv'), name: 'customers.csv', size: 100, insertedAt: 1000, source: 'memory' },
      { id: 'f2', file: fakeFile('customers.csv'), name: 'customers.csv', size: 120, insertedAt: 2000, source: 'memory' },
    ],
  });
  state = databaseReducer(state, {
    type: 'analyzeSucceeded',
    result: sampleAnalyze(),
    fileRevision: state.fileRevision,
    analysisRevision: state.analysisRevision,
    now: 100,
  });
  state = databaseReducer(state, {
    type: 'setOverrides',
    overrides: setOverrideDraft({}, 'customers', 'customer_name', { masking: 'mask' }),
  });

  // The newer version goes; the older one still owns the same tables.
  const kept = databaseReducer(state, { type: 'removeFile', id: 'f2' });
  assert.deepEqual(kept.files.map((file) => file.id), ['f1']);
  assert.deepEqual(kept.overrides['customers\0customer_name'], { masking: 'mask' });

  // The last version of the name goes: its drafts are cleaned up.
  const cleaned = databaseReducer(kept, { type: 'removeFile', id: 'f1' });
  assert.deepEqual(cleaned.overrides, {});
});

test('a transient notice is cleared by the next action and never replaces the sticky history notice', () => {
  const transient = new AppError({ kind: 'request', what: '이 PC 이력에 남기지 못했어요', why: 'why', how: 'how' });
  const historyNotice = new AppError({
    kind: 'forbidden',
    what: '이 PC에 기록을 남기지 못했어요',
    why: 'why',
    how: 'how',
    status: 403,
  });
  let state = databaseReducer(initialDatabaseState, {
    type: 'mergeFiles',
    items: [{ id: 'f1', file: fakeFile('customers.csv'), name: 'customers.csv', size: 100, insertedAt: 1000, source: 'memory' }],
  });
  state = databaseReducer(state, { type: 'showTransientNoticeError', error: transient });
  assert.equal(state.noticeError, transient);
  assert.equal(state.noticeSticky, false);

  const edited = databaseReducer(state, {
    type: 'setOverrides',
    overrides: setOverrideDraft({}, 'customers', 'customer_name', { masking: 'mask' }),
  });
  assert.equal(edited.noticeError, null);

  // The 403/409 notice already on screen stays, whichever comes first.
  const sticky = databaseReducer(state, { type: 'updateNoticeError', error: historyNotice });
  const afterTransient = databaseReducer(sticky, { type: 'showTransientNoticeError', error: transient });
  assert.equal(afterTransient.noticeError, historyNotice);
  assert.equal(afterTransient.noticeSticky, true);
  const afterUpdated = databaseReducer(state, { type: 'updateNoticeError', error: historyNotice });
  assert.equal(afterUpdated.noticeError, historyNotice);
  assert.equal(afterUpdated.noticeSticky, true);
});

test('sticky history notice survives override, settings, and save changes', () => {
  const notice = new AppError({ kind: 'forbidden', what: '기록 없음', why: 'why', how: 'how', status: 403 });
  let state = databaseReducer(initialDatabaseState, {
    type: 'mergeFiles',
    items: [{ id: 'f1', file: fakeFile('customers.csv'), name: 'customers.csv', size: 100, insertedAt: 1000, source: 'memory' }],
  });
  state = databaseReducer(state, { type: 'updateNoticeError', error: notice });

  for (const action of [
    { type: 'setOverrides', overrides: setOverrideDraft({}, 'customers', 'customer_name', { masking: 'mask' }) },
    { type: 'resetOverrides' },
    { type: 'setSettings', patch: { dbEngine: 'duckdb' } },
    { type: 'startSaveDb', now: 10 },
  ] satisfies Array<Parameters<typeof databaseReducer>[1]>) {
    const next = databaseReducer(state, action);
    assert.notEqual(next, state, `${action.type} is applied`);
    assert.equal(next.noticeError, notice, `${action.type} keeps the notice`);
    assert.equal(next.noticeSticky, true, `${action.type} keeps the notice sticky`);
  }

  // A file-list change may still clear it, as before.
  const removed = databaseReducer(state, { type: 'removeFile', id: 'f1' });
  assert.equal(removed.noticeError, null);
});

test('a plain notice is cleared by override edits, a reset, and the start of a save', () => {
  const notice = new AppError({ kind: 'server', what: '잠깐 문제가 있었어요', why: 'why', how: 'how', status: 500 });
  let state = databaseReducer(initialDatabaseState, {
    type: 'mergeFiles',
    items: [{ id: 'f1', file: fakeFile('customers.csv'), name: 'customers.csv', size: 100, insertedAt: 1000, source: 'memory' }],
  });
  state = { ...state, noticeError: notice, noticeSticky: false };

  for (const action of [
    { type: 'setOverrides', overrides: setOverrideDraft({}, 'customers', 'customer_name', { masking: 'mask' }) },
    { type: 'resetOverrides' },
    { type: 'startSaveDb', now: 10 },
  ] satisfies Array<Parameters<typeof databaseReducer>[1]>) {
    const next = databaseReducer(state, action);
    assert.notEqual(next, state, `${action.type} is applied`);
    assert.equal(next.noticeError, null, `${action.type} clears the plain notice`);
    assert.equal(next.noticeSticky, false, `${action.type} leaves the notice not sticky`);
  }
});

test('the history notice stays through override edits, a reset, and the start of a save, and a successful save clears it', () => {
  const notice = new AppError({ kind: 'forbidden', what: '기록 없음', why: 'why', how: 'how', status: 403 });
  let state = databaseReducer(initialDatabaseState, {
    type: 'mergeFiles',
    items: [{ id: 'f1', file: fakeFile('customers.csv'), name: 'customers.csv', size: 100, insertedAt: 1000, source: 'memory' }],
  });
  state = databaseReducer(state, { type: 'updateNoticeError', error: notice });
  state = databaseReducer(state, {
    type: 'analyzeSucceeded',
    result: sampleAnalyze(),
    fileRevision: state.fileRevision,
    now: 10,
  });

  for (const action of [
    { type: 'setOverrides', overrides: setOverrideDraft({}, 'customers', 'customer_name', { masking: 'mask' }) },
    { type: 'resetOverrides' },
    { type: 'startSaveDb', now: 20 },
  ] satisfies Array<Parameters<typeof databaseReducer>[1]>) {
    const next = databaseReducer(state, action);
    assert.equal(next.noticeError, notice, `${action.type} keeps the sticky notice`);
    assert.equal(next.noticeSticky, true, `${action.type} keeps the notice sticky`);
  }

  // The save that follows succeeds: its result is not hidden by the notice.
  const started = databaseReducer(state, { type: 'startSaveDb', now: 20 });
  const saved = databaseReducer(started, { type: 'dismissNoticeError' });
  assert.equal(saved.noticeError, null);
  assert.equal(saved.noticeSticky, false);
});

test('a transient notice that arrives during an analysis outlasts that analysis', () => {
  const transient = new AppError({ kind: 'request', what: '이 PC 이력에 남기지 못했어요', why: 'why', how: 'how' });
  let state = databaseReducer(initialDatabaseState, {
    type: 'mergeFiles',
    items: [{ id: 'f1', file: fakeFile('customers.csv'), name: 'customers.csv', size: 100, insertedAt: 1000, source: 'memory' }],
  });
  state = databaseReducer(state, { type: 'startAnalyze', mode: 'initial', now: 1000 });
  // The history save fails while the analysis of the same files still runs.
  state = databaseReducer(state, { type: 'showTransientNoticeError', error: transient });
  state = databaseReducer(state, {
    type: 'analyzeSucceeded',
    result: sampleAnalyze(),
    fileRevision: state.fileRevision,
    now: 1500,
  });
  assert.equal(state.noticeError, transient);
  assert.equal(state.noticeSticky, false);

  // The user's next change clears it, and a later analysis does not bring it back.
  state = databaseReducer(state, { type: 'startAnalyze', mode: 'revalidate', now: 2000 });
  assert.equal(state.noticeError, null);
  state = databaseReducer(state, {
    type: 'analyzeSucceeded',
    result: sampleAnalyze(),
    fileRevision: state.fileRevision,
    now: 2500,
  });
  assert.equal(state.noticeError, null);
  assert.equal(state.noticeHeldThroughAnalysis, null);
});

test('a held transient notice does not keep a different notice through an analysis', () => {
  const transient = new AppError({ kind: 'request', what: '이 PC 이력에 남기지 못했어요', why: 'why', how: 'how' });
  let state = databaseReducer(initialDatabaseState, {
    type: 'mergeFiles',
    items: [{ id: 'f1', file: fakeFile('customers.csv'), name: 'customers.csv', size: 100, insertedAt: 1000, source: 'memory' }],
  });
  state = databaseReducer(state, { type: 'showTransientNoticeError', error: transient });
  state = databaseReducer(state, { type: 'dismissNoticeError' });
  state = databaseReducer(state, { type: 'startAnalyze', mode: 'initial', now: 1000 });
  state = databaseReducer(state, {
    type: 'analyzeSucceeded',
    result: sampleAnalyze(),
    fileRevision: state.fileRevision,
    now: 1500,
  });
  assert.equal(state.noticeError, null);
  assert.equal(state.noticeHeldThroughAnalysis, null);
});
