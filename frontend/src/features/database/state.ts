import type { AppError } from '../../lib/errors.ts';
import type { AnalyzeResult, DbEngine, LoadDbResult, NameStyle, OrphanPolicy, Purpose } from './api.ts';
import { statusText } from './copy.ts';
import {
  findInvalidTargetColumns,
  hasInvalidTargetColumnNames,
  pruneOverridesForTables,
  rekeyOverridesForAnalysis,
  tablesOwnedByFile,
  type ColumnOverrideDraft,
} from './overrides.ts';
import { unmaskedPiiColumns } from './pii.ts';
import { isSameStoredVersion } from './history.ts';

/** Matches StatusBar `tone` and StepIndicator `current` without pulling JSX into unit tests. */
export type StatusTone = 'idle' | 'busy' | 'done' | 'warning' | 'error';
export type TabActivity = 'idle' | 'busy' | 'done' | 'error';
export type DownloadActivityStatus = 'idle' | 'downloading' | 'downloaded' | 'missing' | 'failed';
export type StepNumber = 1 | 2 | 3;

export interface DatabaseFileItemBase {
  id: string;
  file: File;
  name: string;
  size: number;
}

/**
 * A file the tab holds. It is also a version in the file history: `insertedAt`
 * (milliseconds) identifies the version, and `serverVersionId` is set once the
 * server kept a copy, so a reload can show it again.
 */
export interface DatabaseFileItem extends DatabaseFileItemBase {
  insertedAt: number;
  source: DatabaseFileSource;
  serverVersionId?: string;
}

/** Where a file on screen comes from. */
export type DatabaseFileSource = 'memory' | 'server';

export type DatabaseFileItemWithHistory = DatabaseFileItem;
export type DatabaseFileViewItem = DatabaseFileItem;

export interface DatabaseSettings {
  purpose: Purpose;
  decomposeStrings: boolean;
  /** `original` shows the file's own table·column names; `english` the engine's English names. */
  nameStyle: NameStyle;
  dbEngine: DbEngine;
  orphanPolicy: OrphanPolicy;
  includeAuditColumns: boolean;
  includeManagementTables: boolean;
  notes: string;
}

export const DEFAULT_DATABASE_SETTINGS: DatabaseSettings = {
  purpose: 'oltp',
  decomposeStrings: true,
  nameStyle: 'original',
  dbEngine: 'sqlite',
  orphanPolicy: 'quarantine',
  includeAuditColumns: true,
  includeManagementTables: true,
  notes: '',
};

export type AnalyzePhase = 'idle' | 'analyzing' | 'revalidating' | 'ready' | 'error';

export interface DatabaseState {
  files: DatabaseFileItemWithHistory[];
  settings: DatabaseSettings;
  overrides: Record<string, ColumnOverrideDraft>;
  analysis: AnalyzeResult | null;
  selectedTable: string | null;
  phase: AnalyzePhase;
  /** Monotonic revision of the current `files` list; bumped whenever files change. */
  fileRevision: number;
  /** The `fileRevision` that produced `analysis`, or null if no analysis matches. */
  analyzedFileRevision: number | null;
  /** Monotonic revision bumped whenever files, column overrides, or analysis-affecting settings change. */
  analysisRevision: number;
  /** The `analysisRevision` that produced `analysis`, or null if analysis is missing/superseded. */
  analyzedRevision: number | null;
  /** Monotonic revision bumped on file changes, override changes, or any save-affecting settings. */
  editRevision: number;
  /** Blocking error shown when no analysis result is available. */
  error: AppError | null;
  /** Blocking error/phase/timestamps captured before a validation error temporarily overlaid `error`. */
  errorBeforeValidation: {
    error: AppError | null;
    phase: AnalyzePhase;
    startedAt: number | null;
    endedAt: number | null;
  } | null;
  /** Non-blocking alert banner shown while keeping an existing analysis on screen. */
  noticeError: AppError | null;
  /**
   * True when `noticeError` is the notice that this PC cannot keep history.
   * It is about the files, not the analysis, so a successful analysis keeps it
   * on screen until the user dismisses it.
   */
  noticeSticky: boolean;
  /**
   * A short notice (`showTransientNoticeError`) that arrived while an analysis
   * may still be running. That analysis was not the user's next action, so
   * its success keeps the notice while `noticeError` is still this one; the
   * user's next change then clears it as usual.
   */
  noticeHeldThroughAnalysis: AppError | null;
  /** Non-blocking alert for skipped files out of a mixed upload; persists across analyze. */
  skippedFilesNotice: AppError | null;
  /** True when live revalidation on the current file set failed. */
  revalidationFailed: boolean;
  /**
   * True from a baseline change (`invalidateForBaseline`) until an analysis of
   * the new baseline succeeds. Meanwhile `analysis` describes the previous
   * baseline, whose columns must not decide which column drafts a request
   * sends (see `analysisForDrafts`).
   */
  baselinePending: boolean;
  savingDb: boolean;
  loadOutcome: LoadDbResult | null;
  /** Number of PII columns left unmasked when `loadOutcome` was saved. */
  savedUnmaskedCount: number;
  /** Those columns by table, as `groupPiiByTable` lists them. */
  savedUnmaskedGroups: ReadonlyArray<{ table: string; displayName: string; columns: string[] }>;
  /** True only after a DB download or ZIP download succeeded for the current revision. */
  exported: boolean;
  bundleExpired: boolean;
  startedAt: number | null;
  endedAt: number | null;
}

export const initialDatabaseState: DatabaseState = {
  files: [],
  settings: DEFAULT_DATABASE_SETTINGS,
  overrides: {},
  analysis: null,
  selectedTable: null,
  phase: 'idle',
  fileRevision: 0,
  analyzedFileRevision: null,
  analysisRevision: 0,
  analyzedRevision: null,
  editRevision: 0,
  error: null,
  errorBeforeValidation: null,
  noticeError: null,
  noticeSticky: false,
  noticeHeldThroughAnalysis: null,
  skippedFilesNotice: null,
  revalidationFailed: false,
  baselinePending: false,
  savingDb: false,
  loadOutcome: null,
  savedUnmaskedCount: 0,
  savedUnmaskedGroups: [],
  exported: false,
  bundleExpired: false,
  startedAt: null,
  endedAt: null,
};

export type DatabaseAction =
  | { type: 'mergeFiles'; items: DatabaseFileItemWithHistory[]; skippedNotice?: AppError | null }
  /**
   * Stored versions join the list. `sameBaseline` says that each name still
   * sends the same file, so the results on screen stay valid.
   */
  | { type: 'restoreHistory'; items: DatabaseFileItemWithHistory[]; sameBaseline?: boolean }
  /**
   * The pinned baseline of one or more names changed, so the input of the next
   * request is a different file set: the file revision moves on (the old
   * analysis is stale), and the old save result and export state no longer
   * describe the current baseline. The next analysis is started by the caller
   * with the state this action returns.
   */
  | { type: 'invalidateForBaseline'; now: number }
  | {
      type: 'markFilesSaved';
      mappings: ReadonlyArray<{ id: string; insertDateMs: number; versionId: string }>;
    }
  /**
   * Drops the versions the server could not return. `ids` names exactly the
   * versions that failed, so another version of the same name stays.
   */
  | { type: 'dropFailedFiles'; ids: readonly string[]; notice: AppError }
  | { type: 'removeFile'; id: string }
  | { type: 'clearAll' }
  | { type: 'setValidationError'; error: AppError }
  | { type: 'dismissValidationError' }
  | { type: 'dismissNoticeError' }
  | { type: 'updateNoticeError'; error: AppError }
  /** A short notice cleared by the next action; never replaces a sticky notice. */
  | { type: 'showTransientNoticeError'; error: AppError }
  | { type: 'dismissSkippedNotice' }
  | { type: 'setSettings'; patch: Partial<DatabaseSettings> }
  | { type: 'setOverrides'; overrides: Record<string, ColumnOverrideDraft> }
  | { type: 'resetOverrides'; tableName?: string }
  | { type: 'selectTable'; tableName: string }
  | { type: 'startAnalyze'; mode: 'initial' | 'revalidate'; now: number; preserveNoticeError?: boolean }
  | {
      type: 'analyzeSucceeded';
      result: AnalyzeResult;
      fileRevision: number;
      analysisRevision?: number;
      preserveNoticeError?: boolean;
      now: number;
    }
  | { type: 'analyzeFailed'; error: AppError; now: number }
  | { type: 'startSaveDb'; now: number }
  | {
      type: 'saveDbSucceeded';
      outcome: LoadDbResult;
      unmaskedCount?: number;
      unmaskedGroups?: ReadonlyArray<{ table: string; displayName: string; columns: string[] }>;
      fileRevision: number;
      editRevision: number;
      now: number;
    }
  | {
      type: 'saveDbFailed';
      error: AppError;
      fileRevision?: number;
      editRevision?: number;
      now: number;
    }
  | { type: 'cancelSaveDb'; now: number }
  | { type: 'markExported'; fileRevision: number; editRevision: number }
  | { type: 'markBundleExpired' };

function mergeFileLists(
  existing: readonly DatabaseFileItemWithHistory[],
  added: readonly DatabaseFileItemWithHistory[],
): DatabaseFileItemWithHistory[] {
  // Same-name files are separate versions: keep the earlier one and append
  // the new one, so the list shows every insertion.
  return [...existing, ...added];
}

function resolveSelectedTable(previous: string | null, analysis: AnalyzeResult): string | null {
  if (previous && analysis.tables.some((t) => t.source.tableName === previous)) {
    return previous;
  }
  return analysis.tables[0]?.source.tableName ?? null;
}

/** True when `analysis` is absent or came from an older `fileRevision` than `files`. */
export function isAnalysisStale(state: DatabaseState): boolean {
  return state.analysis === null || state.analyzedFileRevision !== state.fileRevision;
}

/**
 * The analysis whose columns decide which column drafts a new upload analysis
 * sends. While a baseline change waits for its analysis, the analysis on
 * screen describes the previous baseline: a draft for a column only the new
 * baseline has would be dropped, so no analysis is used and every draft is
 * sent, as the Set press itself does.
 */
export function analysisForDrafts(state: DatabaseState): AnalyzeResult | null {
  return state.baselinePending ? null : state.analysis;
}

/** True when `analysis` is absent or does not match current `files`, `overrides`, or analysis settings. */
export function isAnalysisOutOfSync(state: DatabaseState): boolean {
  return isAnalysisStale(state) || state.analyzedRevision !== state.analysisRevision;
}

/** Whether any analysis-affecting option in `patch` differs from `current`. */
export function didAnalysisSettingsChange(
  current: DatabaseSettings,
  patch: Partial<DatabaseSettings>,
): boolean {
  return (
    (patch.purpose !== undefined && patch.purpose !== current.purpose) ||
    (patch.decomposeStrings !== undefined && patch.decomposeStrings !== current.decomposeStrings) ||
    (patch.nameStyle !== undefined && patch.nameStyle !== current.nameStyle) ||
    (patch.orphanPolicy !== undefined && patch.orphanPolicy !== current.orphanPolicy) ||
    (patch.includeAuditColumns !== undefined &&
      patch.includeAuditColumns !== current.includeAuditColumns) ||
    (patch.includeManagementTables !== undefined &&
      patch.includeManagementTables !== current.includeManagementTables)
  );
}

/** Whether any DB setting in `patch` differs from `current`. */
export function didAnySettingsChange(
  current: DatabaseSettings,
  patch: Partial<DatabaseSettings>,
): boolean {
  return (
    didAnalysisSettingsChange(current, patch) ||
    (patch.dbEngine !== undefined && patch.dbEngine !== current.dbEngine) ||
    (patch.notes !== undefined && patch.notes !== current.notes)
  );
}

/**
 * True only when `analysis` matches current `files`, `overrides`, and analysis
 * settings, no deferred memory reset is waiting to apply, analysis/revalidation
 * is settled (`phase === 'ready'`), no save is in flight, and no active DB
 * column name has a syntax error.
 */
export function canSaveDatabase(state: DatabaseState, hasPendingMemoryReset = false): boolean {
  return (
    !hasPendingMemoryReset &&
    state.analysis !== null &&
    !isAnalysisOutOfSync(state) &&
    state.phase === 'ready' &&
    !state.savingDb &&
    !hasInvalidTargetColumnNames(state.overrides, state.analysis)
  );
}

export interface PendingDatabaseEffectsInput {
  savingDb: boolean;
  downloadingDb: boolean;
  isActive: boolean;
  hasFiles: boolean;
  hasPendingReset: boolean;
  hasPendingHandoff: boolean;
  analysisSettingsChanged: boolean;
}

export interface PendingDatabaseEffectsPlan {
  deferResetUntilActive: boolean;
  applyMemoryReset: boolean;
  revalidateAfterReset: boolean;
  consumeHandoff: boolean;
}

/**
 * Coordinates deferred DB tab memory resets and incoming handoffs so settings
 * resets wait for saves/downloads and hidden tabs do not trigger background analysis.
 */
export function planPendingDatabaseEffects(
  input: PendingDatabaseEffectsInput,
): PendingDatabaseEffectsPlan {
  if (input.savingDb || input.downloadingDb) {
    return {
      deferResetUntilActive: false,
      applyMemoryReset: false,
      revalidateAfterReset: false,
      consumeHandoff: false,
    };
  }
  if (input.hasPendingReset && !input.hasPendingHandoff && input.hasFiles && !input.isActive) {
    return {
      deferResetUntilActive: true,
      applyMemoryReset: false,
      revalidateAfterReset: false,
      consumeHandoff: false,
    };
  }
  const applyMemoryReset = input.hasPendingReset;
  const consumeHandoff = input.hasPendingHandoff;
  const revalidateAfterReset =
    applyMemoryReset && !consumeHandoff && input.hasFiles && input.analysisSettingsChanged;
  return {
    deferResetUntilActive: false,
    applyMemoryReset,
    revalidateAfterReset,
    consumeHandoff,
  };
}

/**
 * Overlays a user settings edit onto `DEFAULT_DATABASE_SETTINGS` when a memory reset is
 * still pending so untouched fields match cleared storage instead of keeping stale values.
 */
export function resolveUserSettingsPatchWithPendingReset(
  patch: Partial<DatabaseSettings>,
  hasPendingReset: boolean,
): Partial<DatabaseSettings> {
  return hasPendingReset ? { ...DEFAULT_DATABASE_SETTINGS, ...patch } : patch;
}

/**
 * Marks any deferred memory reset as applied when a user settings change succeeds
 * so finishing downloads do not overwrite newer user selections with defaults.
 */
export function resolveAppliedMemoryResetAfterUserEdit(
  appliedMemoryReset: number,
  memoryResetVersion: number,
  editApplied: boolean,
): number {
  return editApplied ? memoryResetVersion : appliedMemoryReset;
}

export function shouldRevalidateAfterRejectedHandoff(
  state: Pick<DatabaseState, 'analysis' | 'files'>,
  appliedMemoryReset: boolean,
  analysisSettingsChanged: boolean,
): boolean {
  return (
    appliedMemoryReset &&
    analysisSettingsChanged &&
    state.analysis !== null &&
    state.files.length > 0
  );
}

function applyDbValidationError(state: DatabaseState, error: AppError): DatabaseState {
  if (state.analysis) {
    return { ...state, noticeError: error, noticeSticky: false, endedAt: Date.now() };
  }
  return {
    ...state,
    phase: 'error',
    error,
    errorBeforeValidation: state.errorBeforeValidation ?? {
      error: state.error,
      phase: state.phase,
      startedAt: state.startedAt,
      endedAt: state.endedAt,
    },
    startedAt: null,
    endedAt: null,
  };
}

function dismissDbValidationError(state: DatabaseState): DatabaseState {
  const prev = state.errorBeforeValidation;
  const restoredError = prev?.error ?? null;
  let restoredPhase: AnalyzePhase = 'idle';
  if (state.analysis) restoredPhase = 'ready';
  else if (restoredError) restoredPhase = 'error';
  else if (prev?.phase === 'analyzing') restoredPhase = 'analyzing';
  return {
    ...state,
    error: restoredError,
    errorBeforeValidation: null,
    phase: restoredPhase,
    startedAt: prev ? prev.startedAt : state.startedAt,
    endedAt: prev ? prev.endedAt : state.endedAt,
  };
}

/** The reducer drops a second copy of one stored server version, whatever its name or time. */
function sameStoredVersion(
  kept: readonly DatabaseFileItem[],
  item: DatabaseFileItem,
): boolean {
  return kept.some((file) => isSameStoredVersion(file, item));
}

/**
 * The notice a successful analysis leaves. A notice the user has not
 * dismissed stays: a successful analysis must not hide that this screen could
 * not keep the files on this PC (`noticeSticky`), nor a short notice that
 * arrived while this analysis ran (`noticeHeldThroughAnalysis`).
 */
function noticeAfterAnalysis(
  state: DatabaseState,
  preserveNoticeError: boolean | undefined,
): Pick<DatabaseState, 'noticeError' | 'noticeSticky' | 'noticeHeldThroughAnalysis'> {
  const held =
    state.noticeHeldThroughAnalysis !== null && state.noticeError === state.noticeHeldThroughAnalysis;
  const keep = preserveNoticeError === true || state.noticeSticky || held;
  return {
    noticeError: keep ? state.noticeError : null,
    noticeSticky: keep ? state.noticeSticky : false,
    noticeHeldThroughAnalysis: null,
  };
}

export function databaseReducer(state: DatabaseState, action: DatabaseAction): DatabaseState {
  switch (action.type) {
    case 'mergeFiles':
      return {
        ...state,
        files: mergeFileLists(state.files, action.items),
        fileRevision: state.fileRevision + 1,
        analysisRevision: state.analysisRevision + 1,
        editRevision: state.editRevision + 1,
        error: null,
        errorBeforeValidation: null,
        noticeError: null,
        noticeSticky: false,
        skippedFilesNotice: action.skippedNotice ?? null,
        revalidationFailed: false,
        loadOutcome: null,
        savedUnmaskedCount: 0,
        savedUnmaskedGroups: [],
        exported: false,
        bundleExpired: false,
      };
    case 'restoreHistory': {
      // Files picked while the list was loading stay; stored versions join
      // them. Two items of one name are the same version when both carry a
      // server version id and it matches; only an item without one is matched
      // by name and insert time.
      const added: DatabaseFileItem[] = [];
      for (const item of action.items) {
        if (state.files.some((file) => sameStoredVersion([file], item))) continue;
        if (added.some((file) => sameStoredVersion([file], item))) continue;
        added.push(item);
      }
      if (added.length === 0) return state;
      const files = [...state.files, ...added].sort((a, b) => a.insertedAt - b.insertedAt);
      // Versions that only join a name's history send the same files as
      // before, so the analysis on screen still describes them.
      if (action.sameBaseline === true) return { ...state, files };
      return { ...state, files, fileRevision: state.fileRevision + 1 };
    }
    case 'invalidateForBaseline':
      // `analysis` and `analyzedFileRevision` are kept for reference, but the
      // new file revision makes `isAnalysisStale` true at once, so a settings
      // change before the new analysis ends cannot reuse the old session.
      // The edited column overrides still describe the same source columns.
      return {
        ...state,
        fileRevision: state.fileRevision + 1,
        analysisRevision: state.analysisRevision + 1,
        editRevision: state.editRevision + 1,
        phase: 'revalidating',
        error: null,
        errorBeforeValidation: null,
        revalidationFailed: false,
        baselinePending: true,
        noticeError: state.noticeSticky ? state.noticeError : null,
        noticeSticky: state.noticeSticky,
        loadOutcome: null,
        savedUnmaskedCount: 0,
        savedUnmaskedGroups: [],
        exported: false,
        bundleExpired: false,
        startedAt: action.now,
        endedAt: null,
      };
    case 'markFilesSaved': {
      // Pair by the file's own id: two files of one name added together share a
      // name and often a millisecond, and each must keep its own version.
      const byId = new Map(action.mappings.map((entry) => [entry.id, entry]));
      let changed = false;
      const files = state.files.map((file): DatabaseFileViewItem => {
        const mapping = byId.get(file.id);
        if (mapping === undefined) return file;
        changed = true;
        // The server keeps the insert time it reports, and `/api/history/get`
        // finds a version only by that exact time.
        return {
          ...file,
          insertedAt: mapping.insertDateMs,
          source: 'server',
          serverVersionId: mapping.versionId,
        };
      });
      if (!changed) return state;
      // A placeholder of the same stored version is now the same row as the
      // saved file: keep the saved one and drop the empty placeholder.
      const savedVersionIds = new Set(action.mappings.map((entry) => entry.versionId));
      const kept = files.filter(
        (file) =>
          byId.has(file.id) ||
          file.serverVersionId === undefined ||
          !savedVersionIds.has(file.serverVersionId),
      );
      return { ...state, files: kept };
    }
    case 'dropFailedFiles': {
      const dropSet = new Set(action.ids);
      const remaining = state.files.filter((f) => !dropSet.has(f.id));
      return {
        ...state,
        files: remaining,
        skippedFilesNotice: action.notice,
        noticeError: null,
        noticeSticky: false,
      };
    }
    case 'removeFile': {
      const removed = state.files.find((f) => f.id === action.id);
      const remaining = state.files.filter((f) => f.id !== action.id);
      if (remaining.length === 0) {
        return {
          ...initialDatabaseState,
          settings: state.settings,
          fileRevision: state.fileRevision + 1,
          analysisRevision: state.analysisRevision + 1,
          editRevision: state.editRevision + 1,
        };
      }
      // Another version of the same name stays: its column drafts still apply,
      // so they are kept until the last version of the name is removed.
      const sameNameRemains = remaining.some((f) => f.name === removed?.name);
      const removedTables = removed && !sameNameRemains
        ? tablesOwnedByFile(state.analysis, removed.name)
        : new Set<string>();
      return {
        ...state,
        files: remaining,
        overrides: pruneOverridesForTables(state.overrides, removedTables),
        fileRevision: state.fileRevision + 1,
        analysisRevision: state.analysisRevision + 1,
        editRevision: state.editRevision + 1,
        error: null,
        errorBeforeValidation: null,
        noticeError: null,
        noticeSticky: false,
        skippedFilesNotice: null,
        revalidationFailed: false,
        loadOutcome: null,
        savedUnmaskedCount: 0,
        savedUnmaskedGroups: [],
        exported: false,
        bundleExpired: false,
      };
    }
    case 'clearAll':
      return {
        ...initialDatabaseState,
        settings: state.settings,
        fileRevision: state.fileRevision + 1,
        analysisRevision: state.analysisRevision + 1,
        editRevision: state.editRevision + 1,
      };
    case 'setValidationError':
      return applyDbValidationError(state, action.error);
    case 'dismissValidationError':
      return dismissDbValidationError(state);
    case 'dismissNoticeError':
      return { ...state, noticeError: null, noticeSticky: false };
    case 'updateNoticeError':
      return { ...state, noticeError: action.error, noticeSticky: true };
    case 'showTransientNoticeError':
      // The notice that this PC cannot keep history stays until dismissed.
      if (state.noticeSticky) return state;
      return {
        ...state,
        noticeError: action.error,
        noticeSticky: false,
        noticeHeldThroughAnalysis: action.error,
      };
    case 'dismissSkippedNotice':
      return { ...state, skippedFilesNotice: null };
    case 'setSettings': {
      if (!didAnySettingsChange(state.settings, action.patch)) return state;
      const affectsAnalysis = didAnalysisSettingsChange(state.settings, action.patch);
      return {
        ...state,
        settings: { ...state.settings, ...action.patch },
        ...(affectsAnalysis ? { analysisRevision: state.analysisRevision + 1 } : {}),
        editRevision: state.editRevision + 1,
        loadOutcome: null,
        savedUnmaskedCount: 0,
        savedUnmaskedGroups: [],
        exported: false,
      };
    }
    case 'setOverrides':
      // An edit clears a plain notice; the notice that this PC cannot keep
      // the tab's history stays until the user dismisses it.
      return {
        ...state,
        overrides: action.overrides,
        analysisRevision: state.analysisRevision + 1,
        editRevision: state.editRevision + 1,
        revalidationFailed: false,
        loadOutcome: null,
        savedUnmaskedCount: 0,
        savedUnmaskedGroups: [],
        exported: false,
        noticeError: state.noticeSticky ? state.noticeError : null,
        noticeSticky: state.noticeSticky,
      };
    case 'resetOverrides': {
      const nextOverrides = action.tableName
        ? pruneOverridesForTables(state.overrides, new Set([action.tableName]))
        : {};
      return {
        ...state,
        overrides: nextOverrides,
        analysisRevision: state.analysisRevision + 1,
        editRevision: state.editRevision + 1,
        revalidationFailed: false,
        loadOutcome: null,
        savedUnmaskedCount: 0,
        savedUnmaskedGroups: [],
        exported: false,
        noticeError: state.noticeSticky ? state.noticeError : null,
        noticeSticky: state.noticeSticky,
      };
    }
    case 'selectTable':
      return { ...state, selectedTable: action.tableName };
    case 'startAnalyze':
      return {
        ...state,
        phase: action.mode === 'revalidate' && state.analysis ? 'revalidating' : 'analyzing',
        error: null,
        errorBeforeValidation: null,
        noticeError: action.preserveNoticeError || state.noticeSticky ? state.noticeError : null,
        noticeSticky: action.preserveNoticeError || state.noticeSticky ? state.noticeSticky : false,
        revalidationFailed: false,
        bundleExpired: false,
        startedAt: action.now,
        endedAt: null,
      };
    case 'analyzeSucceeded':
      // Discard results belonging to a superseded file set.
      if (action.fileRevision !== state.fileRevision) {
        return state;
      }
      return {
        ...state,
        ...noticeAfterAnalysis(state, action.preserveNoticeError),
        analysis: action.result,
        // A name style switch renames the tables (`고객명단` → `customer_name_dan`);
        // the user's edits follow their table through the stable table id.
        overrides: rekeyOverridesForAnalysis(state.overrides, state.analysis, action.result),
        analyzedFileRevision: action.fileRevision,
        analyzedRevision: action.analysisRevision ?? state.analysisRevision,
        selectedTable: resolveSelectedTable(state.selectedTable, action.result),
        phase: 'ready',
        error: null,
        errorBeforeValidation: null,
        baselinePending: false,
        revalidationFailed: false,
        bundleExpired: false,
        endedAt: action.now,
      };
    case 'analyzeFailed':
      if (state.analysis) {
        // Keep the previous analysis for reference, but block saving if either file set is stale or live revalidation failed.
        return {
          ...state,
          phase: 'error',
          errorBeforeValidation: null,
          revalidationFailed: !isAnalysisStale(state),
          noticeError: action.error,
          noticeSticky: false,
          endedAt: action.now,
        };
      }
      return {
        ...state,
        phase: 'error',
        error: action.error,
        errorBeforeValidation: null,
        endedAt: action.now,
      };
    case 'startSaveDb':
      return {
        ...state,
        savingDb: true,
        startedAt: action.now,
        endedAt: null,
        noticeError: state.noticeSticky ? state.noticeError : null,
        noticeSticky: state.noticeSticky,
      };
    case 'saveDbSucceeded':
      if (action.fileRevision !== state.fileRevision || action.editRevision !== state.editRevision) {
        return { ...state, savingDb: false, endedAt: action.now };
      }
      return {
        ...state,
        savingDb: false,
        loadOutcome: action.outcome,
        savedUnmaskedCount: action.unmaskedCount ?? 0,
        savedUnmaskedGroups: action.unmaskedGroups ?? [],
        endedAt: action.now,
      };
    case 'saveDbFailed':
      if (
        (action.fileRevision !== undefined && action.fileRevision !== state.fileRevision) ||
        (action.editRevision !== undefined && action.editRevision !== state.editRevision)
      ) {
        return { ...state, savingDb: false, endedAt: action.now };
      }
      return {
        ...state,
        savingDb: false,
        noticeError: action.error,
        noticeSticky: false,
        endedAt: action.now,
      };
    case 'cancelSaveDb':
      if (!state.savingDb) return state;
      return {
        ...state,
        savingDb: false,
        endedAt: action.now,
      };
    case 'markExported':
      if (action.fileRevision !== state.fileRevision || action.editRevision !== state.editRevision) {
        return state;
      }
      return { ...state, exported: true };
    case 'markBundleExpired':
      return { ...state, bundleExpired: true };
    default:
      return state;
  }
}

export function stepFor(state: DatabaseState): StepNumber {
  if (!state.analysis) return 1;
  if (state.exported && !isAnalysisStale(state)) return 3;
  return 2;
}

export interface DatabaseStatusSummary {
  message: string;
  tone: StatusTone;
  startedAt: number | null;
  endedAt: number | null;
}

export function statusFor(state: DatabaseState): DatabaseStatusSummary {
  if (state.savingDb) {
    return {
      message: statusText.savingDb(state.settings.dbEngine),
      tone: 'busy',
      startedAt: state.startedAt,
      endedAt: null,
    };
  }
  if (state.phase === 'analyzing') {
    return {
      message: statusText.analyzing(state.files.length),
      tone: 'busy',
      startedAt: state.startedAt,
      endedAt: null,
    };
  }
  if (state.phase === 'revalidating') {
    return {
      message: statusText.revalidating,
      tone: 'busy',
      startedAt: state.startedAt,
      endedAt: null,
    };
  }
  if (state.error && !state.analysis) {
    return {
      message: statusText.error,
      tone: 'error',
      startedAt: state.startedAt,
      endedAt: state.endedAt,
    };
  }
  if (state.analysis && isAnalysisStale(state)) {
    return {
      message: statusText.stale,
      tone: state.noticeError ? 'error' : 'warning',
      startedAt: state.startedAt,
      endedAt: state.endedAt,
    };
  }
  if (state.analysis && state.revalidationFailed) {
    return {
      message: statusText.revalidationFailed,
      tone: 'error',
      startedAt: state.startedAt,
      endedAt: state.endedAt,
    };
  }
  if (state.noticeError) {
    return {
      message: statusText.error,
      tone: 'warning',
      startedAt: state.startedAt,
      endedAt: state.endedAt,
    };
  }
  if (state.loadOutcome?.loadResult.status === 'failed') {
    return {
      message: statusText.error,
      tone: 'error',
      startedAt: state.startedAt,
      endedAt: state.endedAt,
    };
  }
  if (state.loadOutcome) {
    const hasUnmasked = state.savedUnmaskedCount > 0;
    return {
      message: hasUnmasked
        ? statusText.savedWithUnmasked(
            state.loadOutcome.downloadFilename,
            state.loadOutcome.loadResult.totalRowsLoaded,
            state.savedUnmaskedCount,
          )
        : statusText.saved(
            state.loadOutcome.downloadFilename,
            state.loadOutcome.loadResult.totalRowsLoaded,
          ),
      tone: state.loadOutcome.loadResult.status === 'partial' || hasUnmasked ? 'warning' : 'done',
      startedAt: state.startedAt,
      endedAt: state.endedAt,
    };
  }
  if (state.analysis) {
    const invalidCols = findInvalidTargetColumns(state.overrides, state.analysis);
    if (invalidCols.length > 0) {
      return {
        message: statusText.invalidColumnNames(invalidCols[0]!.displayName, invalidCols.length),
        tone: 'warning',
        startedAt: state.startedAt,
        endedAt: state.endedAt,
      };
    }
    const unmasked = unmaskedPiiColumns(state.analysis, state.overrides);
    if (unmasked.length > 0) {
      return {
        message:
          state.settings.purpose === 'archive'
            ? statusText.readyArchiveUnmaskedWarning(state.analysis.tables.length, unmasked.length)
            : statusText.readyUnmaskedWarning(state.analysis.tables.length, unmasked.length),
        tone: 'warning',
        startedAt: state.startedAt,
        endedAt: state.endedAt,
      };
    }
    return {
      message: statusText.ready(
        state.analysis.tables.length,
        state.analysis.relations.foreignKeys.length,
        state.analysis.elapsedSeconds,
      ),
      tone: 'done',
      startedAt: state.startedAt,
      endedAt: state.endedAt,
    };
  }
  return {
    message: statusText.idle,
    tone: 'idle',
    startedAt: null,
    endedAt: null,
  };
}

/** Background activity badge for the database tab, including post-build DB download failures. */
export function activityFor(
  state: DatabaseState,
  downloadStatus: DownloadActivityStatus = 'idle',
  downloadEditRevision?: number | null,
): TabActivity {
  const busy = state.phase === 'analyzing' || state.phase === 'revalidating' || state.savingDb;
  if (busy) return 'busy';
  const effectiveDownload =
    downloadEditRevision !== undefined && downloadEditRevision !== state.editRevision
      ? 'idle'
      : downloadStatus;
  const hasErr =
    state.error !== null ||
    state.revalidationFailed ||
    state.noticeError !== null ||
    state.loadOutcome?.loadResult.status === 'failed' ||
    effectiveDownload === 'failed' ||
    effectiveDownload === 'missing';
  if (hasErr) return 'error';
  const done = state.analysis !== null || state.loadOutcome !== null;
  return done ? 'done' : 'idle';
}
