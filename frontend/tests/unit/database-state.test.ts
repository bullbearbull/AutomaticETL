import assert from 'node:assert/strict';
import { test } from 'node:test';
import { normalizeAnalyzeResponse, normalizeLoadDbResponse } from '../../src/features/database/api.ts';
import { setOverrideDraft } from '../../src/features/database/overrides.ts';
import {
  buildRejectedFilesError,
  checkCombinedUploadSize,
  checkDatabaseFile,
} from '../../src/features/database/formats.ts';
import {
  activityFor,
  canSaveDatabase,
  databaseReducer,
  DEFAULT_DATABASE_SETTINGS,
  didAnalysisSettingsChange,
  initialDatabaseState,
  isAnalysisOutOfSync,
  isAnalysisStale,
  planPendingDatabaseEffects,
  resolveAppliedMemoryResetAfterUserEdit,
  shouldRevalidateAfterRejectedHandoff,
  statusFor,
  stepFor,
} from '../../src/features/database/state.ts';
import { AppError } from '../../src/lib/errors.ts';
import { checkHandoffCapacity, prepareTabUploadBatch } from '../../src/lib/tabFormats.ts';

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
    items: [{ id: 'f1', file: fakeFile('customers.csv'), name: 'customers.csv', size: 100 }],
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
    items: [{ id: 'f1', file: fakeFile('customers.csv'), name: 'customers.csv', size: 100 }],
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
    items: [{ id: 'f2', file: fakeFile('orders.csv'), name: 'orders.csv', size: 80 }],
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
    items: [{ id: 'f1', file: fakeFile('customers.csv'), name: 'customers.csv', size: 100 }],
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
    items: [{ id: 'f1', file: fakeFile('customers.csv'), name: 'customers.csv', size: 100 }],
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

test('replacing a file with the same name updates it in place instead of duplicating', () => {
  let state = databaseReducer(initialDatabaseState, {
    type: 'mergeFiles',
    items: [{ id: 'f1', file: fakeFile('a.csv', 10), name: 'a.csv', size: 10 }],
  });
  state = databaseReducer(state, {
    type: 'mergeFiles',
    items: [
      { id: 'f2', file: fakeFile('a.csv', 20), name: 'a.csv', size: 20 },
      { id: 'f3', file: fakeFile('b.csv', 30), name: 'b.csv', size: 30 },
    ],
  });
  assert.equal(state.files.length, 2);
  assert.equal(state.files[0]?.id, 'f2');
  assert.equal(state.files[1]?.name, 'b.csv');
});

test('analyzeSucceeded ignores responses from superseded fileRevision and failed load sets error status', () => {
  let state = databaseReducer(initialDatabaseState, {
    type: 'mergeFiles',
    items: [{ id: 'f1', file: fakeFile('a.csv'), name: 'a.csv', size: 10 }],
  });
  const oldRev = state.fileRevision;
  state = databaseReducer(state, {
    type: 'mergeFiles',
    items: [{ id: 'f2', file: fakeFile('b.csv'), name: 'b.csv', size: 10 }],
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
    items: [{ id: 'f1', file: fakeFile('customers.csv'), name: 'customers.csv', size: 100 }],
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
    items: [{ id: 'f1', file: fakeFile('customers.csv'), name: 'customers.csv', size: 100 }],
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
    items: [{ id: 'f1', file: fakeFile('customers.csv'), name: 'customers.csv', size: 100 }],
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
    items: [{ id: 'f1', file: fakeFile('customers.csv'), name: 'customers.csv', size: 100 }],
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
    items: [{ id: 'f1', file: fakeFile('customers.csv'), name: 'customers.csv', size: 100 }],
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
  // During active download: keep memory reset deferred, but consume incoming handoff right away.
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
      consumeHandoff: true,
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
    items: [{ id: 'f1', file: fakeFile('broken.csv'), name: 'broken.csv', size: 100 }],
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
    items: [{ id: 'f1b', file: fakeFile('in_flight.csv'), name: 'in_flight.csv', size: 100 }],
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
    items: [{ id: 'f2', file: fakeFile('waiting.csv'), name: 'waiting.csv', size: 100 }],
  });
  idleWithFile = databaseReducer(idleWithFile, { type: 'setValidationError', error: hwpxErr });
  assert.equal(idleWithFile.phase, 'error');
  idleWithFile = databaseReducer(idleWithFile, { type: 'dismissValidationError' });
  assert.equal(idleWithFile.phase, 'idle');
  assert.equal(idleWithFile.error, null);

  // With existing analysis, setValidationError writes to noticeError leaving errorBeforeValidation untouched.
  let withAnalysis = databaseReducer(initialDatabaseState, {
    type: 'mergeFiles',
    items: [{ id: 'f3', file: fakeFile('customers.csv'), name: 'customers.csv', size: 100 }],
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
  const fileItem = { id: 'f1', file: fakeFile('customers.csv'), name: 'customers.csv', size: 100 };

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

test('incoming 10MB handoff applies during download before a 5MB local upload without losing files in 40+10+5MB sequence', () => {
  const existing40 = { id: 'f1', file: fakeFile('existing.csv', 40), name: 'existing.csv', size: 40 };
  const handoff10 = fakeFile('handoff.csv', 10);
  const local5 = fakeFile('local.csv', 5);
  const maxBytes = 50;

  // Step 1: Source tab pre-check allows 10MB handoff on top of 40MB DB files.
  assert.equal(
    checkHandoffCapacity('database', [existing40], [handoff10], maxBytes),
    null,
  );

  // Step 2: Even while DB download is running, incoming handoff is applied immediately (not deferred).
  const plan = planPendingDatabaseEffects({
    savingDb: false,
    downloadingDb: true,
    isActive: true,
    hasFiles: true,
    hasPendingReset: false,
    hasPendingHandoff: true,
    analysisSettingsChanged: false,
  });
  assert.equal(plan.consumeHandoff, true);

  const handoffBatch = prepareTabUploadBatch([handoff10], [existing40], {
    currentTab: 'database',
    hasActiveResult: true,
    fromHandoff: true,
    validateFile: checkDatabaseFile,
    createItem: (file) => ({ id: 'f2', file, name: file.name, size: file.size }),
    buildRejectedError: buildRejectedFilesError,
    checkCombinedSize: (files) => checkCombinedUploadSize(files, maxBytes),
  });
  assert.equal(handoffBatch.kind, 'accepted');
  if (handoffBatch.kind !== 'accepted') return;
  assert.deepEqual(
    handoffBatch.combined.map((f) => f.name),
    ['existing.csv', 'handoff.csv'],
  );

  // Step 3: Subsequent 5MB local upload sees the already-merged 50MB batch, rejects cleanly, and keeps both 40MB + 10MB files.
  const localBatch = prepareTabUploadBatch([local5], handoffBatch.combined, {
    currentTab: 'database',
    hasActiveResult: true,
    fromHandoff: false,
    validateFile: checkDatabaseFile,
    createItem: (file) => ({ id: 'f3', file, name: file.name, size: file.size }),
    buildRejectedError: buildRejectedFilesError,
    checkCombinedSize: (files) => checkCombinedUploadSize(files, maxBytes),
  });
  assert.equal(localBatch.kind, 'rejected');
  assert.equal(handoffBatch.combined.reduce((sum, f) => sum + f.size, 0), 50);
});

test('resolveAppliedMemoryResetAfterUserEdit cancels pending deferred reset after user changes settings during download', () => {
  // While savingDb blocks edits (editApplied = false), deferred reset stays pending.
  assert.equal(resolveAppliedMemoryResetAfterUserEdit(1, 2, false), 1);

  // During download (editApplied = true), user editing DB settings marks reset v2 applied so later download finish keeps user choice.
  const appliedVersion = resolveAppliedMemoryResetAfterUserEdit(1, 2, true);
  assert.equal(appliedVersion, 2);

  const planAfterDownload = planPendingDatabaseEffects({
    savingDb: false,
    downloadingDb: false,
    isActive: true,
    hasFiles: true,
    hasPendingReset: appliedVersion !== 2,
    hasPendingHandoff: false,
    analysisSettingsChanged: true,
  });
  assert.equal(planAfterDownload.applyMemoryReset, false);
});
