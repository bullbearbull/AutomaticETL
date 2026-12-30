import { useEffect, useLayoutEffect, useMemo, useReducer, useRef, useState } from 'react';
import type { TabProps } from '../../app/TabContent.tsx';
import {
  ConfirmDialog,
  FileHistoryList,
  StartScreen,
  StatusBar,
  StepIndicator,
  tabStatusHeight,
  Workspace,
  type AppTabStatus,
} from '../../components/index.ts';
import { downloadFailedText } from '../../copy/common.ts';
import { AppError, isAppError, toAppError } from '../../lib/errors.ts';
import { formatBytes, MAX_UPLOAD_BYTES, readFileAsBase64 } from '../../lib/files.ts';
import {
  addHistoryFile,
  brokenListNotice,
  fetchHistoryFile,
  fetchHistoryListing,
  filesGoneFromListing,
  listingForTab,
  pinHistoryVersion,
  storedVersionIds,
  type HistoryListing,
} from '../../lib/historyApi.ts';
import {
  analysisOptions,
  analyzeTables,
  buildDbDownloadFilename,
  exportMaskingKeyFile,
  extractEmptyDataFileName,
  fetchDownloadFile,
  fetchMaskingKeyStatus,
  loadDatabase,
  saveBlobAsFile,
  type AnalyzeResult,
  type LoadDbResult,
  type MaskingKeyStatus,
  type MaskingPolicy,
} from './api.ts';
import { databaseHolds } from '../../lib/leaveGuard.ts';
import {
  PICKED_POLICY_EVENT,
  claimPickedPolicy,
  historyPolicyIdle,
  pickedPolicyFrom,
} from '../../lib/historyPolicy.ts';
import { samplesByTab } from '../../lib/samples.ts';
import {
  checkCombinedSizeWithReservedHandoff,
  planHandoffFollowup,
  prepareTabUploadBatch,
  rebindSkippedHandoffState,
  resolveActiveHandoff,
  type HandoffOffer,
  type HandoffState,
} from '../../lib/tabFormats.ts';
import { useHistorySync } from '../../lib/useHistorySync.ts';
import { useTabFocusRestore, type TabFocusTarget } from '../../lib/useTabFocusRestore.ts';
import {
  loadRememberedDatabaseSettings,
  saveRememberedDatabaseSettings,
} from '../../lib/tabMemory.ts';
import {
  databaseErrorCopy,
  exportCopy,
  listCopy,
  maskingKeyCopy,
  piiDialogCopy,
  startCopy,
  validationCopy,
} from './copy.ts';
import { fileHistoryListCopy } from '../../copy/fileHistory.ts';
import { EvidencePanel } from './EvidencePanel.tsx';
import { ExportBar } from './ExportBar.tsx';
import { buildRejectedFilesError, checkDatabaseFile } from './formats.ts';
import {
  applyMaskToUnmaskedColumns,
  buildSchemaOverrideSpec,
  findInvalidTargetColumns,
  hasInvalidTargetColumnNames,
  pruneOverridesForTables,
  tablesOwnedByFile,
  setOverrideDraft,
  type ColumnOverrideDraft,
} from './overrides.ts';
import {
  extractPiiColumns,
  formatPiiPreviewList,
  groupPiiByTable,
  type KeyColumnKind,
  unmaskedAfterSave,
  unmaskedPiiColumns,
} from './pii.ts';
import { PurposeSelector } from './PurposeSelector.tsx';
import {
  baselineIdsChanged,
  baselinesDiffer,
  collectRequestFiles,
  collectedFailedIds,
  collectedRejectedEntries,
  filesToStoreAgain,
  historyPinChangedNotice,
  historyPinFailedNotice,
  historyRetryFailure,
  historyUnavailableNotice,
  keepPendingHistoryBefore,
  mergeRestoredFiles,
  missingPinnedVersions,
  modelId,
  historySaveFailedNotice,
  pickHistoryVersion,
  pinsFromListing,
  planHistoryRestore,
  restoreReady,
  restoredFiles,
  savedBaselineChanged,
  saveHistoryFiles,
  sentFilesAfterAdd,
  sentFilesAfterAddWithReserved,
  type TooLargeVersion,
  type UnreadableVersion,
} from './history.ts';
import {
  ResultPanel,
  type DbDownloadState,
  type FocusColumnRequest,
  type ResultTabId,
} from './ResultPanel.tsx';
import { SettingsPanel } from './SettingsPanel.tsx';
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
  type DatabaseAction,
  type DatabaseFileItemWithHistory,
  type DatabaseSettings,
  type DatabaseState,
} from './state.ts';
import { TableList } from './TableList.tsx';
import { baselineTotalBytes, fileHistoryRows } from './historyList.ts';
import {
  announceFor,
  applyServerPin,
  decidePin,
  initialHistoryState,
  listingHistoryVersions,
  pinnedIdOf,
  pinnedStateFor,
  pinsAfterListing,
  sendPinPress,
  type HistoryState,
  type ListingHistoryVersion,
} from '../../lib/historyList.ts';
import styles from './DatabaseTab.module.css';

type FocusTarget = TabFocusTarget;

/** The stored list with only the names this tab opens (CSV, TSV, XLSX). */
async function fetchDatabaseHistoryListing(): Promise<HistoryListing> {
  return listingForTab(await fetchHistoryListing(), 'database');
}

export type DatabaseTabProps = Pick<
  TabProps,
  | 'onHoldsChange'
  | 'onActivityChange'
  | 'onHandoffFiles'
  | 'incomingHandoff'
  | 'onConsumeHandoff'
  | 'memoryResetVersion'
  | 'isActive'
  | 'onUploadFilesChange'
>;

const REVALIDATE_DEBOUNCE_MS = 400;

/**
 * The settings to remember: the same patch without `nameStyle`, which is a
 * view of the files on screen rather than a stored default. Null when nothing
 * else changed, so a name style press writes nothing to this PC's memory.
 */
function persistedSettingsPatch(patch: Partial<DatabaseSettings>): Partial<DatabaseSettings> | null {
  const remembered: Partial<DatabaseSettings> = { ...patch };
  delete remembered.nameStyle;
  return Object.keys(remembered).length > 0 ? remembered : null;
}

/** The files one request sends, with the versions it could not read. */
type RequestFiles = {
  files: readonly DatabaseFileItemWithHistory[];
  unreadable: readonly string[];
  failed: readonly UnreadableVersion[];
  tooLarge: readonly TooLargeVersion[];
  unavailableStatus: number | null;
};

/**
 * Entry of the "엑셀·CSV로 DB 만들기" tab (loaded lazily by App.tsx into
 * `assets/DatabaseTab.js` and `assets/DatabaseTab.css`).
 *
 * - Files are analyzed as soon as dropped/picked (`POST /api/analyze-tables`).
 * - Inline edits to DB column name, unique constraint, or masking policy
 *   automatically re-validate via `session_id` without a separate Apply button.
 * - Save buttons stay disabled until `analysis` matches the current file list,
 *   and late save/download responses for superseded revisions are ignored.
 * - `[DB 파일로 저장하기]` opens a `ConfirmDialog` before saving if any PII
 *   column is still `"none"` (unless purpose is `"archive"`), then builds and
 *   downloads the DB file in one step.
 */
export default function DatabaseTab({
  onHoldsChange,
  onActivityChange,
  onHandoffFiles,
  incomingHandoff = null,
  onConsumeHandoff,
  memoryResetVersion = 0,
  isActive = true,
  onUploadFilesChange,
}: Readonly<DatabaseTabProps> = {}) {
  const [state, dispatch] = useReducer(databaseReducer, undefined, () => ({
    ...initialDatabaseState,
    settings: loadRememberedDatabaseSettings(DEFAULT_DATABASE_SETTINGS),
  }));
  const appliedMemoryReset = useRef(memoryResetVersion);
  const [appliedMemoryResetVersion, setAppliedMemoryResetVersion] = useState(memoryResetVersion);
  const memoryResetVersionRef = useRef(memoryResetVersion);
  memoryResetVersionRef.current = memoryResetVersion;
  const syncAppliedMemoryReset = (version: number) => {
    appliedMemoryReset.current = version;
    setAppliedMemoryResetVersion(version);
  };
  const hasPendingMemoryReset = () => appliedMemoryReset.current !== memoryResetVersionRef.current;
  const pendingMemoryReset = appliedMemoryResetVersion !== memoryResetVersion;
  const [handoffState, setHandoffState] = useState<HandoffState | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [activeTab, setActiveTab] = useState<ResultTabId>('schema');
  const [piiDialogOpen, setPiiDialogOpen] = useState(false);
  const [autoDownloadingDb, setAutoDownloadingDb] = useState(false);
  // Read by callbacks created earlier (e.g. an analysis success), which would
  // otherwise see the value from the render that created them.
  const autoDownloadingRef = useRef(autoDownloadingDb);
  autoDownloadingRef.current = autoDownloadingDb;
  /**
   * Records the auto-download state in the ref at once, so a callback that runs
   * before the next render (and the restore readiness check it makes) already
   * sees the new value.
   */
  const setAutoDownloading = (value: boolean) => {
    autoDownloadingRef.current = value;
    setAutoDownloadingDb(value);
  };
  const [redownloadingDb, setRedownloadingDb] = useState(false);
  const [zipDownloading, setZipDownloading] = useState(false);
  const zipDownloadingRef = useRef(false);
  const [downloadState, setDownloadState] = useState<{
    status: DbDownloadState;
    filename: string | null;
    editRevision: number | null;
  }>({ status: 'idle', filename: null, editRevision: null });
  const [maskingKeyStatus, setMaskingKeyStatus] = useState<MaskingKeyStatus | null>(null);
  const [backingUpKey, setBackingUpKey] = useState(false);
  const [keyBackupFeedback, setKeyBackupFeedback] = useState<{ text: string; ok: boolean } | null>(
    null,
  );
  const [focusColumnRequest, setFocusColumnRequest] = useState<FocusColumnRequest | null>(null);
  const [dbFeedback, setDbFeedback] = useState<{ text: string; ok: boolean; seq: number } | null>(
    null,
  );

  /** The name whose Set waits for the server, or null. */
  const [setBusyName, setSetBusyName] = useState<string | null>(null);
  const setBusyNameRef = useRef<string | null>(null);
  /** Bumped when `historyRef` pins change, so the list re-reads them. */
  const [pinsRevision, setPinsRevision] = useState(0);
  /** Bumped when a Set press settles, so its box drops the pending state. */
  const [pressSeq, setPressSeq] = useState(0);
  /** The listing's versions, for the applied period the rows show. */
  const [historyListing, setHistoryListing] = useState<readonly ListingHistoryVersion[]>([]);
  /** Said on the start screen when the stored list itself could not be read. */
  const [brokenList, setBrokenList] = useState<AppError | null>(null);
  /** Names whose versions are open in the list. */
  const [expandedNames, setExpandedNames] = useState<ReadonlySet<string>>(() => new Set());
  /** The last list change, read out by screen readers. */
  const [liveMessage, setLiveMessage] = useState<string | null>(null);

  const nextId = useRef(0);
  const focusColSeq = useRef(0);
  const feedbackSeq = useRef(0);
  const analyzeController = useRef<AbortController | null>(null);
  const saveController = useRef<AbortController | null>(null);
  const autoDownloadController = useRef<AbortController | null>(null);
  const redownloadController = useRef<AbortController | null>(null);
  const keyBackupController = useRef<AbortController | null>(null);
  const debounceTimer = useRef<number | undefined>(undefined);
  const analyzeSeq = useRef(0);
  const saveSeq = useRef(0);
  const downloadSeq = useRef(0);
  const downloadBusyRef = useRef(false);
  const pendingNameEditRef = useRef(false);
  const historyRef = useRef<HistoryState>(initialHistoryState);
  const historyUnavailableRef = useRef<number | null>(null);
  const pendingRestoreRef = useRef<HistoryListing | null>(null);
  /** The history state from before the pending listing was recorded. */
  const pendingHistoryBeforeRef = useRef<HistoryState | null>(null);
  const closedRef = useRef(false);
  /** The latest periods read; an older answer is dropped. */
  const historyPeriodsSeq = useRef(0);
  /** The same-name policy another tab saved and this tab has not listed yet. */
  const pickedPolicyRef = useRef<'latest' | 'oldest' | null>(null);
  /**
   * Runs the listing work once. The tab lists while it waits for one to run
   * (opening, a policy another tab saved) whenever an analysis, a save or the
   * DB download is in flight; when that ends, the listing starts.
   */
  const listingWorkRef = useRef<(() => void) | null>(null);
  /**
   * Counts the Set answers applied so far; `pinAnswers` keeps, per pressed
   * name, the count its last answer got. A stored list asked for before an
   * answer arrived is older than that answer for its name.
   */
  const pinAnswerSeq = useRef(0);
  const pinAnswers = useRef(new Map<string, number>());
  /** A stored file moved the baseline while the DB saved or downloaded. */
  const savedReorderPendingRef = useRef(false);
  /** Files a history save could not store (500, network); the next DB save tries them again. */
  const historyFailedIdsRef = useRef(new Set<string>());
  const [pendingListing, setPendingListing] = useState(false);

  const rootRef = useRef<HTMLDivElement>(null);
  const statusRef = useRef<HTMLDivElement | null>(null);
  const resultHeading = useRef<HTMLHeadingElement>(null);
  const startHeading = useRef<HTMLHeadingElement>(null);
  const pendingFocus = useRef<FocusTarget | null>(null);
  const lastFocused = useRef<Element | null>(null);

  const stateRef = useRef(state);
  stateRef.current = state;
  const dispatchSynced = (action: DatabaseAction) => {
    stateRef.current = databaseReducer(stateRef.current, action);
    dispatch(action);
  };

  // App asks for the leave confirmation while this tab holds a file or a result.
  useEffect(() => {
    onHoldsChange?.(databaseHolds(state));
  }, [onHoldsChange, state.files.length, state.analysis]);

  const onUploadFilesChangeRef = useRef(onUploadFilesChange);
  onUploadFilesChangeRef.current = onUploadFilesChange;
  // A handoff from another tab is checked against what a request sends: the
  // baseline of each name, and whether a new file of that name would join it
  // rather than take its place (`combineHandoffFiles`).
  useEffect(() => {
    const history = historyRef.current;
    onUploadFilesChangeRef.current?.(
      pickHistoryVersion(state.files, history).map((f) => ({
        name: f.name,
        size: f.size,
        keptOnSameName: history.policy === 'oldest' || pinnedIdOf(history, f.name) !== null,
      })),
    );
  }, [state.files, pinsRevision]);

  useEffect(() => {
    setDownloadState((prev) =>
      prev.status !== 'idle' && prev.editRevision !== state.editRevision
        ? { status: 'idle', filename: null, editRevision: null }
        : prev,
    );
  }, [state.editRevision]);

  useEffect(() => {
    const activity: AppTabStatus = activityFor(state, downloadState.status, downloadState.editRevision);
    onActivityChange?.(activity);
  }, [
    onActivityChange,
    state.phase,
    state.savingDb,
    state.error,
    state.revalidationFailed,
    state.noticeError,
    state.analysis,
    state.loadOutcome,
    state.editRevision,
    downloadState.status,
    downloadState.editRevision,
  ]);

  const status = statusFor(state);
  const stale = isAnalysisStale(state);
  const canSave = canSaveDatabase(state, pendingMemoryReset);

  const unmaskedPii = useMemo(
    () => unmaskedPiiColumns(state.analysis, state.overrides),
    [state.analysis, state.overrides],
  );
  const unmaskedForPrompt =
    state.settings.purpose === 'archive' ? [] : unmaskedPii;
  const invalidColumns = useMemo(
    () => findInvalidTargetColumns(state.overrides, state.analysis),
    [state.overrides, state.analysis],
  );

  const historyRows = useMemo(
    () =>
      fileHistoryRows(
        state.files,
        historyRef.current,
        historyListing,
        setBusyName,
        pressSeq,
      ),
    // `pinsRevision` stands for `historyRef.current.pins`, which a Set press
    // changes without replacing the file list.
    [state.files, historyListing, setBusyName, pinsRevision, pressSeq],
  );
  const baselineBytes = useMemo(
    () => baselineTotalBytes(state.files, historyRef.current),
    [state.files, pinsRevision],
  );
  const toggleExpanded = (key: string) => {
    const opening = !expandedNames.has(key);
    setExpandedNames((previous) => {
      const next = new Set(previous);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
    const row = historyRows.find((entry) => entry.key === key);
    if (opening && row?.baselineIsLatest) {
      setLiveMessage(announceFor({ kind: 'latest', name: row.name }));
    } else {
      setLiveMessage(null);
    }
  };

  useEffect(() => {
    const controller = new AbortController();
    void fetchMaskingKeyStatus({ signal: controller.signal })
      .then((keyStatus) => setMaskingKeyStatus(keyStatus))
      .catch(() => {
        // Non-blocking: older/unavailable server responses leave key backup status unset.
      });
    return () => {
      closedRef.current = true;
      controller.abort();
      window.clearTimeout(debounceTimer.current);
      analyzeController.current?.abort();
      saveController.current?.abort();
      autoDownloadController.current?.abort();
      redownloadController.current?.abort();
      keyBackupController.current?.abort();
    };
  }, []);

  // Keeps focused controls clear of the status line, and lifts the
  // workspace's sticky export bar above it (Workspace.module.css reads
  // --tab-status-height). The line wraps, so it is measured.
  useLayoutEffect(() => {
    const root = rootRef.current;
    const statusEl = statusRef.current;
    if (!root || !statusEl) return undefined;
    const measure = () => {
      const height = `${statusEl.offsetHeight}px`;
      root.style.setProperty('--database-status-height', height);
      root.style.setProperty(tabStatusHeight, height);
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(statusEl);
    return () => observer.disconnect();
  }, [status]);

  useTabFocusRestore(pendingFocus, lastFocused, resultHeading, startHeading);

  // Another tab stored a file or changed a pin, or the settings tab deleted
  // versions: the list is read again and shown here too. An analysis, a save
  // or the DB download that runs ends first, so its result is not thrown away.
  const historySync = useHistorySync('database', state.files, {
    ask: async () => {
      const askedAt = pinAnswerSeq.current;
      const known = storedVersionIds(stateRef.current.files);
      return { listing: await fetchDatabaseHistoryListing(), askedAt, known };
    },
    apply: ({ listing, askedAt, known }) => {
      if (!closedRef.current) showHistoryChange(listing, askedAt, known);
    },
    isBusy: () =>
      pendingRestoreRef.current !== null ||
      !historyPolicyIdle({
        savingDb: stateRef.current.savingDb,
        phase: stateRef.current.phase,
        autoDownloading: autoDownloadingRef.current,
      }),
  });

  /** Puts the stored list's versions, or the news that it could not be read, on screen. */
  const showListing = (listing: HistoryListing) => {
    setHistoryListing(listingHistoryVersions(listing));
    setBrokenList(brokenListNotice(listing));
  };

  /**
   * Records that the server cannot keep history here (403/409) and shows the
   * short notice once; analysis continues with the files on screen.
   */
  const setHistoryUnavailableNotice = (status: number | null) => {
    if (historyUnavailableRef.current !== null) return;
    historyUnavailableRef.current = status;

    const notice = historyUnavailableNotice(status);
    dispatchSynced({ type: 'updateNoticeError', error: notice });
  };

  /**
   * Re-reads the stored list for the applied periods the rows show. The pins
   * are left alone (a Set press may be in flight); the list only needs the
   * server's dates for the versions already on screen.
   */
  const refreshHistoryPeriods = () => {
    // An older answer read before a newer request must not overwrite it.
    const seq = historyPeriodsSeq.current + 1;
    historyPeriodsSeq.current = seq;
    void fetchDatabaseHistoryListing()
      .then((listing) => {
        if (closedRef.current || seq !== historyPeriodsSeq.current) return;
        showListing(listing);
      })
      .catch(() => {
        // The rows keep the periods they had; a later save or reopen retries.
      });
  };

  /**
   * Re-reads the tab default for same-name files after the settings tab saved
   * another value: the rows show the baseline the new value names, and when
   * that is another file the analysis runs again with it. A failed read keeps
   * the value this tab has.
   */
  const refreshHistoryBaseline = () => {
    const wanted = pickedPolicyRef.current;
    pickedPolicyRef.current = null;
    if (wanted === null) return;
    if (historyRef.current.policy === wanted) return;
    // Only the policy is taken from the answer: a pin set while the read was
    // in flight lives in `historyRef.current` and must stay. The baseline is
    // compared against the files on screen when the answer arrives.
    const applyPolicy = (policy: HistoryState['policy']) => {
      const before = historyRef.current;
      const settled = { ...before, policy };
      const changed = baselineIdsChanged(stateRef.current.files, before, settled);
      historyRef.current = settled;
      setPinsRevision((value) => value + 1);
      if (changed) analyzeForNewBaseline();
    };
    void fetchDatabaseHistoryListing()
      .then((listing) => {
        if (closedRef.current) return;
        // The server's own value wins over the one the event carried.
        applyPolicy(listing.policy);
      })
      .catch(() => {
        if (closedRef.current) return;
        applyPolicy(wanted);
      });
  };

  /**
   * Stores each added file as a new version on this PC. Same-name files add a
   * version instead of replacing one. Every accepted file is saved to
   * completion, even when more files arrive meanwhile; the save indicator is
   * recorded per file as each one finishes. A 403/409 switches the tab to
   * screen-only files with one short notice; any other failure keeps the file
   * on screen, retries nothing, and names every failed file in one notice when
   * the run ends.
   */
  const pushHistoryFiles = (items: readonly DatabaseFileItemWithHistory[]) => {
    const save = (stored: (versionId: string) => void) =>
      saveHistoryFiles(items, {
        isClosed: () => closedRef.current,
        read: (file) => readFileAsBase64(file),
        add: (request) => addHistoryFile(request),
        saved: (mapping) => {
          stored(mapping.versionId);
          const before = stateRef.current.files;
          dispatchSynced({
            type: 'markFilesSaved',
            // The server's own insert time replaces the one this screen picked,
            // so a later read finds exactly this version. Pair by the file's id:
            // two files of one name keep separate versions.
            mappings: [mapping],
          });
          if (savedBaselineChanged(before, stateRef.current.files, historyRef.current)) {
            analyzeAfterSavedReorder();
          }
        },
        unavailable: (status) => {
          // This PC cannot keep history (403/409), so nothing is tried again.
          historyFailedIdsRef.current.clear();
          setHistoryUnavailableNotice(status);
        },
        failed: (names, retryIds) => {
          for (const id of retryIds) historyFailedIdsRef.current.add(id);
          dispatchSynced({ type: 'showTransientNoticeError', error: historySaveFailedNotice(names) });
        },
      });
    void historySync.whileSaving(save).finally(() => {
      // The new versions now have the server's applied period.
      if (!closedRef.current) refreshHistoryPeriods();
    });
  };

  /**
   * Stores once more the files an earlier history save could not store (500,
   * network). It runs when the DB is saved; a 403/409 is never tried again.
   */
  const storeFailedHistoryAgain = () => {
    if (historyUnavailableRef.current !== null) return;
    const again = filesToStoreAgain(stateRef.current.files, historyFailedIdsRef.current);
    historyFailedIdsRef.current.clear();
    if (again.length > 0) pushHistoryFiles(again);
  };

  /**
   * Analyzes again after the server's insert time made another version the
   * baseline. A DB save or its download still uses the analysis it started
   * with, so the new analysis waits until both end (see the idle effect).
   */
  const analyzeAfterSavedReorder = () => {
    if (stateRef.current.files.length === 0) return;
    if (stateRef.current.savingDb || autoDownloadingRef.current) {
      savedReorderPendingRef.current = true;
      return;
    }
    savedReorderPendingRef.current = false;
    analyzeForNewBaseline();
  };

  /** Shows the stored versions that are not on screen yet, then analyzes them. */
  const restoreThenAnalyze = (items: readonly DatabaseFileItemWithHistory[]) => {
    if (items.length === 0) return;
    dispatchSynced({ type: 'restoreHistory', items: [...items] });
    // The restored files are stored already, so their content is read back
    // only for the analyze request that follows.
    const restoredState = stateRef.current;
    void runUploadAnalyze(
      restoredState.files,
      restoredState.settings,
      restoredState.overrides,
      'initial',
      restoredState.fileRevision,
      null,
      [],
      restoredState.analysisRevision,
    ).catch(() => undefined);
  };

  /**
   * Puts a pending stored list on screen: right away when nothing runs, or
   * after the running analysis / save / auto-download settles so its result is
   * not thrown away. The merged list is analyzed again, replacing the analysis
   * of the files that were picked before the list arrived. Returns true when a
   * new analysis was started, so the caller must not start another one.
   *
   * `historyBefore` is the history state from before the pending list was
   * recorded; it is what a baseline change is measured against. Omitted, the
   * recorded one is used, then the current history.
   */
  const takePendingRestore = (historyBefore?: HistoryState): boolean => {
    const pending = pendingRestoreRef.current;
    if (pending === null) return false;
    const cur = stateRef.current;
    const ready = restoreReady({
      savingDb: cur.savingDb,
      phase: cur.phase,
      autoDownloading: autoDownloadingRef.current,
    });
    if (!ready) return false;
    // Called with no argument (after the analysis that was running ends), the
    // history from before the listing is the recorded one, not the current
    // history the listing already replaced.
    const before = historyBefore ?? pendingHistoryBeforeRef.current ?? historyRef.current;
    pendingRestoreRef.current = null;
    pendingHistoryBeforeRef.current = null;
    const added = mergeRestoredFiles(cur.files, pending).filter((file) => !cur.files.includes(file));
    // A listing whose pins or policy change the baseline must be analyzed
    // again even when it adds no file to the screen.
    if (added.length === 0 && !baselineIdsChanged(cur.files, before, historyRef.current)) {
      return false;
    }
    if (added.length > 0) dispatchSynced({ type: 'restoreHistory', items: added });
    const merged = stateRef.current;
    if (merged.files.length === 0) return false;
    void runUploadAnalyze(
      merged.files,
      merged.settings,
      merged.overrides,
      'initial',
      merged.fileRevision,
      analysisForDrafts(merged),
      [],
      merged.analysisRevision,
    ).catch(() => undefined);
    return true;
  };

  /**
   * Applies the stored list: the pins, the same-name policy, the versions the
   * rows show, and (on the first open) the stored files again. A list read
   * after the settings tab saved a policy only changes the baseline, because
   * the files and their analysis are already on screen.
   */
  const applyHistoryListing = (listing: HistoryListing, restore: boolean, askedAt: number) => {
    const historyBefore = historyRef.current;
    // A Set answer that arrived after this list was asked for is newer than
    // the list, so its name keeps the pin that answer left.
    const answeredSince = new Set<string>();
    for (const [name, seq] of pinAnswers.current) {
      if (seq > askedAt) answeredSince.add(name);
    }
    historyRef.current = {
      ...historyBefore,
      pins: pinsAfterListing(pinsFromListing(listing), historyBefore, answeredSince),
      policy: listing.policy,
    };
    showListing(listing);
    setPinsRevision((value) => value + 1);
    // A list read after another tab saved a policy only changes the baseline;
    // the files and their analysis are already on screen.
    if (!restore) return;
    const restored = restoredFiles(listing);
    const plan = planHistoryRestore({
      restoredCount: restored.length,
      fileCount: stateRef.current.files.length,
      savingDb: stateRef.current.savingDb,
    });
    if (plan === 'none') return;
    if (plan === 'defer') {
      // The running save finishes first; `takePendingRestore` merges after it.
      // The history it compares a baseline change against is kept so a
      // listing that changes the baseline is analyzed again even when it
      // adds no file.
      pendingHistoryBeforeRef.current = historyBefore;
      pendingRestoreRef.current = listing;
      return;
    }
    if (plan === 'restore') {
      pendingHistoryBeforeRef.current = null;
      restoreThenAnalyze(restored);
      return;
    }
    // Files picked while the list was loading keep their analysis as long
    // as it runs; the merged list then replaces it so nothing is dropped.
    pendingRestoreRef.current = listing;
    // The merge is measured against the history from before the listing
    // arrived, whether it starts right away or only when the analysis that
    // is still running ends. A plan that keeps it (`keepPendingHistoryBefore`)
    // is the only one that reaches this point.
    if (keepPendingHistoryBefore(plan)) pendingHistoryBeforeRef.current = historyBefore;
    if (takePendingRestore(historyBefore)) pendingHistoryBeforeRef.current = null;
  };

  /**
   * Runs the listing work waiting for the tab, unless the tab is busy. A
   * listing read while an analysis, a save or the DB download runs would be
   * replaced by that run's result, so the tab takes it only when idle.
   */
  const startListingWork = () => {
    const work = listingWorkRef.current;
    if (work === null) return;
    const cur = stateRef.current;
    const idle = historyPolicyIdle({
      savingDb: cur.savingDb,
      phase: cur.phase,
      autoDownloading: autoDownloadingRef.current,
    });
    if (!idle) return;
    listingWorkRef.current = null;
    setPendingListing(false);
    work();
  };

  /** Reads the stored list and applies it; `restore` also puts its files back on screen. */
  const readHistoryListing = (restore: boolean) => {
    const askedAt = pinAnswerSeq.current;
    void fetchDatabaseHistoryListing()
      .then((listing) => {
        if (closedRef.current) return;
        const onScreen = storedVersionIds(stateRef.current.files);
        applyHistoryListing(historySync.forScreen(listing, onScreen), restore, askedAt);
      })
      .catch(() => {
        // A failed list only means there is nothing to restore; the first add
        // or analyze that hits the same failure shows the short notice.
      });
  };

  /** Lists the stored history on first open and shows its versions again. */
  useEffect(() => {
    const cur = stateRef.current;
    const idle = historyPolicyIdle({
      savingDb: cur.savingDb,
      phase: cur.phase,
      autoDownloading: autoDownloadingRef.current,
    });
    if (idle) {
      readHistoryListing(true);
      return;
    }
    listingWorkRef.current = () => readHistoryListing(true);
    setPendingListing(true);
    // The first render reads the state above; the idle effect below runs it.
    startListingWork();
  }, []);

  // A same-name policy another tab (the settings tab) saved re-reads the
  // list, so the rows show the baseline that value names. Two values that
  // arrive before the tab is idle keep the last one: that read reports it.
  useEffect(() => {
    const onPicked = (event: Event) => {
      const policy = pickedPolicyFrom(event);
      if (closedRef.current || policy === null) return;
      if (claimPickedPolicy(historyRef.current.policy, policy) === null) return;
      pickedPolicyRef.current = policy;
      listingWorkRef.current = refreshHistoryBaseline;
      startListingWork();
      if (listingWorkRef.current !== null) setPendingListing(true);
    };
    window.addEventListener(PICKED_POLICY_EVENT, onPicked);
    return () => window.removeEventListener(PICKED_POLICY_EVENT, onPicked);
  }, []);

  /**
   * Shows the list the server holds after another tab changed it: deleted
   * versions leave the screen (one stored after the list was asked for is not
   * in it yet and stays), new ones join, and a name whose baseline is another
   * version now is analyzed again. A version that only joins a name's history
   * leaves the analysis and the saved DB as they are.
   */
  const showHistoryChange = (listing: HistoryListing, askedAt: number, known: ReadonlySet<string>) => {
    const before = historyRef.current;
    const taken = historySync.forScreen(listing, storedVersionIds(stateRef.current.files));
    applyHistoryListing(taken, false, askedAt);
    // The user is on another tab: removing files must not move focus.
    const focusBefore = pendingFocus.current;
    const gone = filesGoneFromListing(stateRef.current.files, listing, known);
    for (const id of gone) removeFile(id);
    pendingFocus.current = focusBefore;

    const files = stateRef.current.files;
    const added = mergeRestoredFiles(files, taken).filter((file) => !files.includes(file));
    const moved = baselinesDiffer(
      { files, state: before },
      { files: [...files, ...added], state: historyRef.current },
    );
    if (added.length > 0) dispatchSynced({ type: 'restoreHistory', items: added, sameBaseline: !moved });
    // Taking a file off already analyzes the files that stay.
    if (moved && (gone.length === 0 || added.length > 0)) analyzeForNewBaseline();
  };

  // A stored list that arrived during an analysis, a save, or the DB
  // auto-download is merged (and a listing another tab asked for is read) as
  // soon as the tab is idle again, so no file the screen already accepted is
  // lost.
  useEffect(() => {
    const ready = restoreReady({
      savingDb: state.savingDb,
      phase: state.phase,
      autoDownloading: autoDownloadingRef.current,
    });
    if (!ready) return;
    takePendingRestore();
    startListingWork();
    historySync.resume();
  }, [state.savingDb, state.phase, autoDownloadingDb, pendingListing, historySync]);

  // A baseline that storing a file moved while the DB saved or downloaded is
  // analyzed once both end.
  useEffect(() => {
    if (!savedReorderPendingRef.current || state.savingDb || autoDownloadingRef.current) return;
    analyzeAfterSavedReorder();
  }, [state.savingDb, autoDownloadingDb]);

  const pushFeedback = (text: string, ok: boolean) => {
    feedbackSeq.current += 1;
    setDbFeedback({ text, ok, seq: feedbackSeq.current });
  };

  const abortAutoDownload = () => {
    autoDownloadController.current?.abort();
    autoDownloadController.current = null;
  };

  const cancelActiveDownloads = () => {
    downloadSeq.current += 1;
    downloadBusyRef.current = false;
    // Recorded at once so a callback reading the ref sees the end of the download.
    setAutoDownloading(false);
    abortAutoDownload();
    redownloadController.current?.abort();
    redownloadController.current = null;
    setRedownloadingDb(false);
    setDownloadState({ status: 'idle', filename: null, editRevision: null });
  };

  /**
   * The files one analyze/save request should send, built the same way for the
   * first analysis and for the retry after an expired session:
   * - one baseline version per name, the pinned version or the tab default,
   * - placeholders read back from the server only when the request needs them,
   * - a 403/409 falls back to the versions this screen holds, one per name,
   * - a version the server could not read is named and leaves the list.
   *
   * `files` is empty when nothing is left to send; `unreadable` then names the
   * versions, so the caller ends in an error rather than an empty request.
   */
  const collectForRequest = async (
    items: readonly DatabaseFileItemWithHistory[],
    signal: AbortSignal,
  ): Promise<RequestFiles> => {
    const collected = await collectRequestFiles(items, historyRef.current, (version) =>
      fetchHistoryFile(version, { signal }),
    );
    if (collected.type === 'empty') {
      // Only the versions that could not be read leave the list; another
      // version of the same name stays.
      const rejected = collectedRejectedEntries(collected);
      if (rejected.length > 0) {
        dispatchSynced({
          type: 'dropFailedFiles',
          ids: collectedFailedIds(collected),
          notice: buildRejectedFilesError(rejected, 0),
        });
      }
      return {
        files: [],
        unreadable: collected.unreadable,
        failed: collected.failed,
        tooLarge: collected.tooLarge,
        unavailableStatus: null,
      };
    }
    if (collected.unavailableStatus !== null) {
      // Files already read stay; versions that failed before are still named,
      // so the notice lists them while analysis runs with the files on screen.
      setHistoryUnavailableNotice(collected.unavailableStatus);
      return {
        files: collected.files,
        unreadable: collected.unreadable,
        failed: collected.failed,
        tooLarge: collected.tooLarge,
        unavailableStatus: collected.unavailableStatus,
      };
    }
    const rejected = collectedRejectedEntries(collected);
    if (rejected.length > 0) {
      // A version the server could not read, or one over the size limit, is
      // named in the same skipped notice a rejected upload uses, and only that
      // version leaves the list.
      dispatchSynced({
        type: 'dropFailedFiles',
        ids: collectedFailedIds(collected),
        notice: buildRejectedFilesError(rejected, collected.files.length),
      });
    }
    return {
      files: collected.files,
      unreadable: collected.unreadable,
      failed: collected.failed,
      tooLarge: collected.tooLarge,
      unavailableStatus: null,
    };
  };

  const runUploadAnalyze = async (
    items: readonly DatabaseFileItemWithHistory[],
    settings: DatabaseSettings,
    overrides: Readonly<Record<string, ColumnOverrideDraft>>,
    mode: 'initial' | 'revalidate',
    fileRevision: number,
    previousAnalysis: AnalyzeResult | null = analysisForDrafts(stateRef.current),
    initialSkipped: ReadonlyArray<{ name: string; error: AppError }> = [],
    requestAnalysisRevision: number = stateRef.current.analysisRevision,
    preserveNoticeError = false,
  ): Promise<boolean> => {
    if (items.length === 0) return false;
    window.clearTimeout(debounceTimer.current);
    pendingNameEditRef.current = false;
    analyzeController.current?.abort();
    const controller = new AbortController();
    analyzeController.current = controller;
    const seq = ++analyzeSeq.current;

    dispatchSynced({
      type: 'startAnalyze',
      mode,
      now: Date.now(),
      preserveNoticeError,
    });
    try {
      const collected = await collectForRequest(items, controller.signal);
      let skippedInRun: Array<{ name: string; error: AppError }> = [...initialSkipped];
      const collectedRejected = collectedRejectedEntries(collected);
      if (collectedRejected.length > 0) {
        // The unreadable and too-large versions are already dropped; the
        // remaining ones are named in the same notice a rejected upload uses.
        skippedInRun = [...skippedInRun, ...collectedRejected];
      }
      let activeItems: readonly DatabaseFileItemWithHistory[] = collected.files;
      if (controller.signal.aborted) return false;
      // Nothing left to read: fail here instead of showing "analyzing" forever.
      if (activeItems.length === 0) {
        throw historyRetryFailure(
          collected.unreadable,
          new AppError({ kind: 'unreadable', ...databaseErrorCopy.noTablesFound }),
          collected.unavailableStatus,
          collected.tooLarge,
        );
      }
      const spec = buildSchemaOverrideSpec(overrides, settings, previousAnalysis);

      while (activeItems.length > 0) {
        const encodedFiles = await Promise.all(
          activeItems.map(async (item) => ({
            filename: item.name,
            content_base64: await readFileAsBase64(item.file, { signal: controller.signal }),
          })),
        );
        try {
          const result = await analyzeTables(
            {
              files: encodedFiles,
              options: analysisOptions(settings),
              ...(spec.columns.length > 0 ||
              spec.orphan_policy !== 'quarantine' ||
              !spec.include_audit_columns ||
              !spec.include_management_tables
                ? { overrides: spec }
                : {}),
            },
            { signal: controller.signal },
          );
          if (seq !== analyzeSeq.current || stateRef.current.fileRevision !== fileRevision) {
            return false;
          }
          dispatchSynced({
            type: 'analyzeSucceeded',
            result,
            fileRevision,
            analysisRevision: requestAnalysisRevision,
            preserveNoticeError,
            now: Date.now(),
          });
          // A stored list that arrived during this analysis adds its versions
          // now, with a fresh analysis of the merged list; that replaces the
          // analysis above, so no session revalidation is started here. A list
          // that starts no new analysis falls through to the revalidation.
          if (pendingRestoreRef.current !== null && takePendingRestore()) return false;
          const latest = stateRef.current;
          if (
            latest.fileRevision === fileRevision &&
            latest.analysisRevision !== requestAnalysisRevision &&
            !hasInvalidTargetColumnNames(latest.overrides, result)
          ) {
            void runSessionRevalidate(
              latest.overrides,
              latest.settings,
              latest.analysisRevision,
              result,
              fileRevision,
              preserveNoticeError,
            );
            return false;
          }
          return true;
        } catch (innerError) {
          if (controller.signal.aborted || (isAppError(innerError) && innerError.kind === 'aborted')) {
            return false;
          }
          const appErr = toAppError(innerError);
          const emptyFile = extractEmptyDataFileName(appErr);
          const normalizedEmpty = emptyFile?.normalize('NFC');
          const offending =
            normalizedEmpty && activeItems.length > 1
              ? activeItems.find((f) => f.name.normalize('NFC') === normalizedEmpty)
              : undefined;
          if (!offending) {
            throw appErr;
          }
          skippedInRun.push({ name: offending.name, error: appErr });
          activeItems = activeItems.filter((f) => f.id !== offending.id);
          if (seq !== analyzeSeq.current || stateRef.current.fileRevision !== fileRevision) {
            return false;
          }
          const rebuiltNotice = buildRejectedFilesError(skippedInRun, activeItems.length);
          setHandoffState((prev) =>
            rebindSkippedHandoffState(
              prev,
              rebuiltNotice,
              { file: offending.file, name: offending.name, error: appErr },
              activeItems.length,
            ),
          );
          dispatchSynced({
            type: 'dropFailedFiles',
            ids: [offending.id],
            notice: rebuiltNotice,
          });
        }
      }
      return false;
    } catch (error) {
      if (controller.signal.aborted || (isAppError(error) && error.kind === 'aborted')) return false;
      if (seq !== analyzeSeq.current || stateRef.current.fileRevision !== fileRevision) return false;
      dispatchSynced({ type: 'analyzeFailed', error: toAppError(error), now: Date.now() });
      // The files on screen stay, so a list that arrived meanwhile still joins.
      takePendingRestore();
      return false;
    }
  };

  const recoverStaleRevalidate = (seq: number, startFileRev: number) => {
    const latest = stateRef.current;
    if (
      seq === analyzeSeq.current &&
      latest.fileRevision !== startFileRev &&
      latest.files.length > 0 &&
      isAnalysisStale(latest)
    ) {
      void runUploadAnalyze(
        latest.files,
        latest.settings,
        latest.overrides,
        latest.analysis ? 'revalidate' : 'initial',
        latest.fileRevision,
        analysisForDrafts(latest),
        [],
        latest.analysisRevision,
      );
    }
  };

  const runSessionRevalidate = async (
    overrides: Readonly<Record<string, ColumnOverrideDraft>>,
    settings: DatabaseSettings,
    requestAnalysisRevision: number = stateRef.current.analysisRevision,
    analysisSnapshot: AnalyzeResult | null = stateRef.current.analysis,
    snapshotFileRevision: number | null = stateRef.current.analyzedFileRevision,
    preserveNoticeError = false,
  ): Promise<boolean> => {
    const cur = stateRef.current;
    if (!analysisSnapshot || snapshotFileRevision !== cur.fileRevision) return false;
    if (hasInvalidTargetColumnNames(overrides, analysisSnapshot)) return false;

    const startFileRev = cur.fileRevision;
    window.clearTimeout(debounceTimer.current);
    pendingNameEditRef.current = false;
    analyzeController.current?.abort();
    const controller = new AbortController();
    analyzeController.current = controller;
    const seq = ++analyzeSeq.current;

    dispatchSynced({
      type: 'startAnalyze',
      mode: 'revalidate',
      now: Date.now(),
      preserveNoticeError,
    });
    const spec = buildSchemaOverrideSpec(overrides, settings, analysisSnapshot);

    try {
      const result = await analyzeTables(
        {
          session_id: analysisSnapshot.sessionId,
          options: analysisOptions(settings),
          overrides: spec,
        },
        { signal: controller.signal },
      );
      if (seq !== analyzeSeq.current || stateRef.current.fileRevision !== startFileRev) {
        recoverStaleRevalidate(seq, startFileRev);
        return false;
      }
      dispatchSynced({
        type: 'analyzeSucceeded',
        result,
        fileRevision: startFileRev,
        analysisRevision: requestAnalysisRevision,
        preserveNoticeError,
        now: Date.now(),
      });
      const latest = stateRef.current;
      if (
        latest.fileRevision === startFileRev &&
        latest.analysisRevision !== requestAnalysisRevision &&
        !hasInvalidTargetColumnNames(latest.overrides, result)
      ) {
        void runSessionRevalidate(
          latest.overrides,
          latest.settings,
          latest.analysisRevision,
          result,
          startFileRev,
          preserveNoticeError,
        );
        return false;
      }
      return true;
    } catch (error) {
      if (controller.signal.aborted || (isAppError(error) && error.kind === 'aborted')) return false;
      const latest = stateRef.current;
      if (
        isAppError(error) &&
        error.kind === 'expired' &&
        latest.files.length > 0 &&
        latest.fileRevision === startFileRev
      ) {
        return await runUploadAnalyze(
          latest.files,
          latest.settings,
          latest.overrides,
          'revalidate',
          startFileRev,
          analysisForDrafts(latest),
          [],
          latest.analysisRevision,
          preserveNoticeError,
        );
      }
      if (seq !== analyzeSeq.current || latest.fileRevision !== startFileRev) {
        recoverStaleRevalidate(seq, startFileRev);
        return false;
      }
      dispatchSynced({ type: 'analyzeFailed', error: toAppError(error), now: Date.now() });
      return false;
    }
  };

  const scheduleRevalidate = (
    overrides: Readonly<Record<string, ColumnOverrideDraft>>,
    settings: DatabaseSettings,
    requestAnalysisRevision: number,
  ) => {
    window.clearTimeout(debounceTimer.current);
    debounceTimer.current = window.setTimeout(() => {
      void runSessionRevalidate(overrides, settings, requestAnalysisRevision);
    }, REVALIDATE_DEBOUNCE_MS);
  };

  /**
   * Analyzes the files again after another tab's same-name policy made another
   * version the baseline: the call matches the Set press, which drops the
   * analysis of the previous baseline first.
   */
  const analyzeForNewBaseline = (preserveNoticeError = false) => {
    // Changing the active baseline replaces the saved DB context, so stop any
    // active auto-download or manual redownload without aborting DB saves.
    cancelActiveDownloads();
    setActiveTab((tab) => (tab === 'saved' ? 'schema' : tab));
    dispatchSynced({ type: 'invalidateForBaseline', now: Date.now() });
    const cur = stateRef.current;
    void runUploadAnalyze(
      cur.files,
      cur.settings,
      cur.overrides,
      cur.analysis ? 'revalidate' : 'initial',
      cur.fileRevision,
      null,
      [],
      cur.analysisRevision,
      preserveNoticeError,
    ).catch(() => undefined);
  };

  /**
   * Puts the server's pins on screen after a Set press was not applied as
   * sent (another window changed the pin, or the answer was lost), and
   * analyzes again when that changes the baseline. A notice the caller shows
   * right after stays through that analysis.
   */
  const syncPinsFromServer = (name: string, listing: HistoryListing) => {
    const before = historyRef.current;
    const next: HistoryState = { ...before, pins: pinsFromListing(listing), policy: listing.policy };
    // A version another window pinned joins the list, so the pin shows and
    // the request sends that version.
    const missing = missingPinnedVersions(stateRef.current.files, listing);
    if (missing.length > 0) dispatchSynced({ type: 'restoreHistory', items: missing });
    historyRef.current = next;
    pinAnswerSeq.current += 1;
    pinAnswers.current.set(name, pinAnswerSeq.current);
    showListing(listing);
    setPinsRevision((value) => value + 1);
    if (missing.length > 0 || baselineIdsChanged(stateRef.current.files, before, next)) {
      analyzeForNewBaseline(true);
    }
    historySync.pinsRead(listing);
  };

  const consumedHandoffId = useRef<number | null>(null);
  const addFiles = (
    incoming: File[],
    focus?: FocusTarget,
    options?: { fromHandoff?: boolean },
  ): boolean => {
    if (incoming.length === 0 || stateRef.current.savingDb) return false;

    const pendingHandoffFiles =
      !options?.fromHandoff &&
      incomingHandoff !== null &&
      incomingHandoff.id !== consumedHandoffId.current
        ? incomingHandoff.files
        : [];

    // The size check measures every file the server would receive for this add:
    // all new files are stored in the history and the baseline picked per name
    // after they join is analyzed (`sentFilesAfterAdd`). Only the files that
    // passed validation (`newItems`) are counted, so one rejected file does not
    // make the whole batch too large.
    const createItem = (file: File): DatabaseFileItemWithHistory => {
      nextId.current += 1;
      return {
        id: `dbfile-${nextId.current}`,
        file,
        name: file.name,
        size: file.size,
        insertedAt: Date.now(),
        source: 'memory',
      };
    };
    const batch = prepareTabUploadBatch(incoming, [], {
      currentTab: 'database',
      hasActiveResult: Boolean(stateRef.current.analysis),
      fromHandoff: Boolean(options?.fromHandoff),
      validateFile: checkDatabaseFile,
      createItem,
      buildRejectedError: buildRejectedFilesError,
      checkCombinedSizeForItems: (_combined, newItems) =>
        checkCombinedSizeWithReservedHandoff(
          sentFilesAfterAdd(
            stateRef.current.files,
            newItems as readonly DatabaseFileItemWithHistory[],
            historyRef.current,
          ),
          pendingHandoffFiles,
          'database',
          MAX_UPLOAD_BYTES,
          (reserved) =>
            sentFilesAfterAddWithReserved(
              stateRef.current.files,
              newItems as readonly DatabaseFileItemWithHistory[],
              reserved,
              historyRef.current,
            ),
        ),
    });

    if (batch.kind === 'rejected') {
      if (batch.focusResult) pendingFocus.current = 'result';
      setHandoffState(batch.handoffState);
      dispatchSynced({ type: 'setValidationError', error: batch.error });
      return false;
    }

    if (focus && batch.focusWhenEmpty) pendingFocus.current = focus;
    const nextFileRevision = stateRef.current.fileRevision + 1;
    const nextAnalysisRevision = stateRef.current.analysisRevision + 1;
    setHandoffState(batch.handoffState);
    cancelActiveDownloads();
    dispatchSynced({ type: 'mergeFiles', items: batch.newItems, skippedNotice: batch.skippedNotice });
    // Keep each new file on this PC as its own version; a failure leaves this
    // browser copy in place and shows the notice once.
    pushHistoryFiles(batch.newItems);
    if (activeTab === 'saved') setActiveTab('schema');
    runUploadAnalyze(
      stateRef.current.files,
      stateRef.current.settings,
      stateRef.current.overrides,
      'initial',
      nextFileRevision,
      analysisForDrafts(stateRef.current),
      batch.rejected,
      nextAnalysisRevision,
    ).catch(() => undefined);
    return true;
  };

  const handleHandoffOffer = (offer: HandoffOffer) => {
    if (!onHandoffFiles || offer.files.length === 0) return;
    if (onHandoffFiles(offer.targetTab, offer.files) === false) return;
    const { nextState, action } = planHandoffFollowup(
      handoffState,
      offer.targetTab,
      buildRejectedFilesError,
      stateRef.current.files.length > 0,
    );
    setHandoffState(nextState);
    switch (action.type) {
      case 'updateSkipped':
        dispatchSynced({ type: 'dropFailedFiles', ids: [], notice: action.notice });
        break;
      case 'updateError':
        dispatchSynced({ type: 'setValidationError', error: action.notice });
        break;
      case 'dismissSkipped':
        dispatchSynced({ type: 'dismissSkippedNotice' });
        break;
      case 'dismissNotice':
        dispatchSynced({ type: 'dismissNoticeError' });
        break;
      case 'dismissValidationError':
        dispatchSynced({ type: 'dismissValidationError' });
        break;
      case 'clearAll':
        dispatchSynced({ type: 'clearAll' });
        break;
    }
  };

  const removeFile = (id: string) => {
    if (stateRef.current.savingDb) return;
    setHandoffState(null);
    const removed = stateRef.current.files.find((f) => f.id === id);
    const remaining = stateRef.current.files.filter((f) => f.id !== id);
    // Taking the pinned version out of the screen unpins its name, so the name
    // falls back to the tab default instead of vanishing from the request.
    if (removed !== undefined && pinnedIdOf(historyRef.current, removed.name) === modelId(removed)) {
      historyRef.current = pinnedStateFor(historyRef.current, removed.name, null);
      setPinsRevision((value) => value + 1);
    }
    const nextFileRevision = stateRef.current.fileRevision + 1;
    const nextAnalysisRevision = stateRef.current.analysisRevision + 1;
    cancelActiveDownloads();
    if (remaining.length === 0) {
      window.clearTimeout(debounceTimer.current);
      pendingNameEditRef.current = false;
      analyzeController.current?.abort();
      saveController.current?.abort();
      pendingFocus.current = 'start';
      setActiveTab('schema');
      dispatchSynced({ type: 'removeFile', id });
      return;
    }

    // Prune drafts tied to tables owned by the removed file so they never leak to
    // remaining tables. A same-name version that stays keeps its drafts, as the
    // reducer does.
    let nextOverrides = stateRef.current.overrides;
    const sameNameRemains = remaining.some((f) => f.name === removed?.name);
    if (removed && !sameNameRemains && stateRef.current.analysis) {
      const removedTables = tablesOwnedByFile(stateRef.current.analysis, removed.name);
      if (removedTables.size > 0) {
        nextOverrides = pruneOverridesForTables(nextOverrides, removedTables);
      }
    }

    dispatchSynced({ type: 'removeFile', id });
    if (activeTab === 'saved') setActiveTab('schema');
    void runUploadAnalyze(
      remaining,
      stateRef.current.settings,
      nextOverrides,
      'revalidate',
      nextFileRevision,
      analysisForDrafts(stateRef.current),
      [],
      nextAnalysisRevision,
    );
  };

  /** [빼기] in the list. A stored version stays in this PC's history, and the list says so. */
  const handleRemoveVersion = (id: string) => {
    const file = stateRef.current.files.find((item) => item.id === id);
    if (file?.serverVersionId !== undefined) {
      setLiveMessage(announceFor({ kind: 'removed', name: file.name }));
    }
    removeFile(id);
  };

  /**
   * One press of a version's Set box: pin it (or unpin the name) on the
   * server, then re-run the current analysis with the new baseline.
   *
   * The list shows the pressed state right away. The pins only change after
   * the server answers, so a refused request (403/409/500/network) puts the
   * box back by leaving `historyRef` as it was and shows one short notice.
   * A name may have only one Set: pressing another version replaces it.
   *
   * Set and a DB save never overlap: a press is refused while the DB saves,
   * and a save does not start while a press waits (see `executeSaveDb`).
   * The answer is applied to the history as it is at answer time, so a pin
   * another action changed meanwhile (its version left the list) stands.
   */
  const handleToggleSet = (press: { name: string; versionId: string; next: boolean }) => {
    // The DB is saving, or another name is waiting; the box goes back to what
    // it showed.
    if (setBusyNameRef.current !== null || stateRef.current.savingDb) {
      setPressSeq((value) => value + 1);
      return;
    }
    const decision = decidePin(historyRef.current, {
      name: press.name,
      serverId: press.versionId,
      next: press.next,
    });
    if (decision.type === 'inert') {
      setPressSeq((value) => value + 1);
      return;
    }
    setBusyNameRef.current = press.name;
    setSetBusyName(press.name);
    void sendPinPress(
      { name: press.name, versionId: decision.versionId, shown: pinnedIdOf(historyRef.current, press.name) },
      { list: () => fetchDatabaseHistoryListing(), pin: (request) => pinHistoryVersion(request) },
    )
      .then((outcome) => {
        if (closedRef.current) return;
        if (outcome.kind === 'changed') {
          // Another window pinned another version meanwhile: its pin stays,
          // and the list shows the pin the server holds.
          setSetBusyName(null);
          setPressSeq((value) => value + 1);
          setLiveMessage(null);
          syncPinsFromServer(press.name, outcome.listing);
          dispatchSynced({ type: 'updateNoticeError', error: historyPinChangedNotice() });
          return;
        }
        // Applied to the history as it is now, not to the snapshot: a pin for
        // another name removed while the press waited is not put back.
        const current = historyRef.current;
        const next = applyServerPin(current, press.name, outcome.pinned);
        historyRef.current = next;
        pinAnswerSeq.current += 1;
        pinAnswers.current.set(press.name, pinAnswerSeq.current);
        setPinsRevision((value) => value + 1);
        setSetBusyName(null);
        setPressSeq((value) => value + 1);
        setLiveMessage(
          announceFor({ kind: 'pin', name: press.name, set: decision.versionId !== null }),
        );
        historySync.pinAnswered(press.name, outcome.pinned);
        if (!baselineIdsChanged(stateRef.current.files, current, next)) return;
        // Changing the active baseline replaces the saved DB context, so stop any
        // active auto-download or manual redownload without aborting DB saves.
        cancelActiveDownloads();
        setActiveTab((tab) => (tab === 'saved' ? 'schema' : tab));
        // The baseline is another file now: move the file revision on and drop
        // the old analysis, save result and export state, so a settings change
        // while the new analysis runs cannot reuse the old session. The new
        // analysis then starts from the result of that action.
        dispatchSynced({ type: 'invalidateForBaseline', now: Date.now() });
        const cur = stateRef.current;
        void runUploadAnalyze(
          cur.files,
          cur.settings,
          cur.overrides,
          cur.analysis ? 'revalidate' : 'initial',
          cur.fileRevision,
          null,
          [],
          cur.analysisRevision,
        ).catch(() => undefined);
      })
      .catch(async (error: unknown) => {
        if (closedRef.current || (isAppError(error) && error.kind === 'aborted')) return;
        // The pins on screen did not change, so the box goes back to the state it had.
        setSetBusyName(null);
        setPressSeq((value) => value + 1);
        setLiveMessage(null);
        // The answer may be lost after the server applied the press, so the
        // server's pins are read back and shown; a failed read keeps the box.
        try {
          const listing = await fetchDatabaseHistoryListing();
          if (!closedRef.current) syncPinsFromServer(press.name, listing);
        } catch {
          // The box stays as it was; the next press or reopen reads the pins.
        }
        if (!closedRef.current) {
          dispatchSynced({ type: 'updateNoticeError', error: historyPinFailedNotice() });
        }
      })
      .finally(() => {
        setBusyNameRef.current = null;
      });
  };

  const revalidateForSettings = (
    latest: DatabaseState,
    options?: { preserveNoticeError?: boolean },
  ) => {
    if (latest.files.length === 0) return;
    const preserveNoticeError = Boolean(options?.preserveNoticeError);
    const nextAnalysisRevision = latest.analysisRevision;
    if (latest.phase === 'analyzing' || isAnalysisStale(latest)) {
      // An initial/replacement upload analysis is still running or failed: re-upload with new settings.
      runUploadAnalyze(
        latest.files,
        latest.settings,
        latest.overrides,
        latest.analysis ? 'revalidate' : 'initial',
        latest.fileRevision,
        analysisForDrafts(latest),
        [],
        nextAnalysisRevision,
        preserveNoticeError,
      ).catch(() => undefined);
    } else if (latest.analysis) {
      runSessionRevalidate(
        latest.overrides,
        latest.settings,
        nextAnalysisRevision,
        latest.analysis,
        latest.analyzedFileRevision,
        preserveNoticeError,
      ).catch(() => undefined);
    }
  };

  const applyDatabaseSettings = (
    patch: Partial<DatabaseSettings>,
    persistPatch: Partial<DatabaseSettings> | null,
    options?: { skipRevalidate?: boolean },
  ): boolean => {
    const cur = stateRef.current;
    if (cur.savingDb) return false;
    if (persistPatch) saveRememberedDatabaseSettings(persistPatch);
    dispatchSynced({ type: 'setSettings', patch });

    if (options?.skipRevalidate) return true;
    const affectsAnalysis = didAnalysisSettingsChange(cur.settings, patch);
    if (!affectsAnalysis || cur.files.length === 0) return true;

    revalidateForSettings(stateRef.current);
    return true;
  };

  const handleSettingsChange = (patch: Partial<DatabaseSettings>) => {
    const hasPendingReset = hasPendingMemoryReset();
    const statePatch = resolveUserSettingsPatchWithPendingReset(patch, hasPendingReset);
    // `name_style` is a view of the same files, not a remembered default: it
    // starts at `original` on every open so the Korean names show first.
    const applied = applyDatabaseSettings(statePatch, persistedSettingsPatch(patch));
    const nextApplied = resolveAppliedMemoryResetAfterUserEdit(
      appliedMemoryReset.current,
      memoryResetVersion,
      applied,
    );
    if (nextApplied !== appliedMemoryReset.current) {
      syncAppliedMemoryReset(nextApplied);
    }
  };

  const isDownloadingDb =
    autoDownloadingDb || redownloadingDb || zipDownloading || downloadState.status === 'downloading';

  useEffect(() => {
    const cur = stateRef.current;
    const hasPendingReset = appliedMemoryReset.current !== memoryResetVersion;
    const hasPendingHandoff =
      incomingHandoff !== null && incomingHandoff.id !== consumedHandoffId.current;
    if (!hasPendingReset && !hasPendingHandoff) return;

    const analysisSettingsChanged =
      hasPendingReset && didAnalysisSettingsChange(cur.settings, DEFAULT_DATABASE_SETTINGS);
    const plan = planPendingDatabaseEffects({
      savingDb: state.savingDb,
      downloadingDb: isDownloadingDb || downloadBusyRef.current || zipDownloadingRef.current,
      isActive,
      hasFiles: cur.files.length > 0,
      hasPendingReset,
      hasPendingHandoff,
      analysisSettingsChanged,
    });

    if (plan.applyMemoryReset) {
      syncAppliedMemoryReset(memoryResetVersion);
      applyDatabaseSettings(DEFAULT_DATABASE_SETTINGS, null, {
        skipRevalidate: !plan.revalidateAfterReset,
      });
    }

    if (plan.consumeHandoff && incomingHandoff) {
      consumedHandoffId.current = incomingHandoff.id;
      onConsumeHandoff?.(incomingHandoff.id);
      const accepted = addFiles(incomingHandoff.files, 'result', { fromHandoff: true });
      if (
        !accepted &&
        shouldRevalidateAfterRejectedHandoff(
          stateRef.current,
          plan.applyMemoryReset,
          analysisSettingsChanged,
        )
      ) {
        revalidateForSettings(stateRef.current, { preserveNoticeError: true });
      }
    }
  }, [incomingHandoff, memoryResetVersion, state.savingDb, isDownloadingDb, isActive, onConsumeHandoff]);

  const handleUpdateColumnName = (table: string, sourceColumn: string, targetColumn: string) => {
    const cur = stateRef.current;
    if (cur.savingDb) return;
    pendingNameEditRef.current = true;
    const nextOverrides = setOverrideDraft(cur.overrides, table, sourceColumn, {
      targetColumn,
    });
    const nextAnalysisRevision = cur.analysisRevision + 1;
    dispatch({ type: 'setOverrides', overrides: nextOverrides });
    if (!hasInvalidTargetColumnNames(nextOverrides, cur.analysis)) {
      scheduleRevalidate(nextOverrides, cur.settings, nextAnalysisRevision);
    } else {
      window.clearTimeout(debounceTimer.current);
    }
  };

  const handleCommitColumnName = () => {
    const cur = stateRef.current;
    if (cur.savingDb || !cur.analysis || !pendingNameEditRef.current) return;
    if (!hasInvalidTargetColumnNames(cur.overrides, cur.analysis)) {
      window.clearTimeout(debounceTimer.current);
      void runSessionRevalidate(cur.overrides, cur.settings, cur.analysisRevision);
    }
  };

  const handleToggleUnique = (table: string, sourceColumn: string, unique: boolean) => {
    const cur = stateRef.current;
    if (cur.savingDb) return;
    const nextOverrides = setOverrideDraft(cur.overrides, table, sourceColumn, {
      unique,
    });
    const nextAnalysisRevision = cur.analysisRevision + 1;
    dispatch({ type: 'setOverrides', overrides: nextOverrides });
    void runSessionRevalidate(nextOverrides, cur.settings, nextAnalysisRevision);
  };

  const handleChangeMasking = (table: string, sourceColumn: string, masking: MaskingPolicy) => {
    const cur = stateRef.current;
    if (cur.savingDb) return;
    const nextOverrides = setOverrideDraft(cur.overrides, table, sourceColumn, {
      masking,
    });
    const nextAnalysisRevision = cur.analysisRevision + 1;
    dispatch({ type: 'setOverrides', overrides: nextOverrides });
    void runSessionRevalidate(nextOverrides, cur.settings, nextAnalysisRevision);
  };

  const handleResetOverrides = () => {
    const cur = stateRef.current;
    if (cur.savingDb) return;
    pendingNameEditRef.current = false;
    const nextAnalysisRevision = cur.analysisRevision + 1;
    const targetTable = cur.selectedTable ?? cur.analysis?.tables[0]?.source.tableName ?? null;
    if (!targetTable) return;
    const nextOverrides = pruneOverridesForTables(cur.overrides, new Set([targetTable]));
    dispatch({ type: 'resetOverrides', tableName: targetTable });
    void runSessionRevalidate(nextOverrides, cur.settings, nextAnalysisRevision);
  };

  const downloadOutcomeFile = async (outcome: LoadDbResult) => {
    if (!outcome.downloadToken) return;
    const startFileRev = stateRef.current.fileRevision;
    const startEditRev = stateRef.current.editRevision;
    const myDlSeq = ++downloadSeq.current;
    downloadBusyRef.current = true;
    abortAutoDownload();
    redownloadController.current?.abort();
    const controller = new AbortController();
    redownloadController.current = controller;
    setRedownloadingDb(true);
    setDownloadState({
      status: 'downloading',
      filename: outcome.downloadFilename,
      editRevision: startEditRev,
    });
    let dl: Awaited<ReturnType<typeof fetchDownloadFile>>;
    try {
      dl = await fetchDownloadFile(
        outcome.downloadToken,
        outcome.downloadFilename,
        controller.signal,
      );
    } finally {
      if (myDlSeq === downloadSeq.current) {
        downloadBusyRef.current = false;
      }
      if (redownloadController.current === controller) {
        redownloadController.current = null;
        setRedownloadingDb(false);
      }
    }
    if (myDlSeq !== downloadSeq.current) return;
    const latest = stateRef.current;
    if (
      dl.type === 'aborted' ||
      latest.fileRevision !== startFileRev ||
      latest.editRevision !== startEditRev
    ) {
      setDownloadState({ status: 'idle', filename: null, editRevision: null });
      return;
    }
    if (dl.type === 'ok') {
      const downloadName = outcome.downloadFilename.trim() || dl.fileName;
      saveBlobAsFile(dl.blob, downloadName);
      setDownloadState({
        status: 'downloaded',
        filename: downloadName,
        editRevision: startEditRev,
      });
      dispatch({ type: 'markExported', fileRevision: startFileRev, editRevision: startEditRev });
      pushFeedback(exportCopy.savedDb(downloadName), true);
    } else if (dl.type === 'missing') {
      setDownloadState({
        status: 'missing',
        filename: outcome.downloadFilename,
        editRevision: startEditRev,
      });
      pushFeedback(exportCopy.dbDownloadMissing, false);
    } else if (dl.type === 'failed') {
      setDownloadState({
        status: 'failed',
        filename: outcome.downloadFilename,
        editRevision: startEditRev,
      });
      pushFeedback(downloadFailedText(dl.status, exportCopy.dbDownloadFailed), false);
    }
  };

  const handleExportMaskingKey = async () => {
    if (stateRef.current.savingDb || backingUpKey) return;
    keyBackupController.current?.abort();
    const controller = new AbortController();
    keyBackupController.current = controller;
    setBackingUpKey(true);
    setKeyBackupFeedback(null);
    const dl = await exportMaskingKeyFile(controller.signal);
    if (keyBackupController.current === controller) {
      keyBackupController.current = null;
    }
    setBackingUpKey(false);
    if (dl.type === 'ok') {
      saveBlobAsFile(dl.blob, dl.fileName);
      setKeyBackupFeedback({ text: maskingKeyCopy.backupSaved(dl.fileName), ok: true });
      void fetchMaskingKeyStatus().then((st) => setMaskingKeyStatus(st)).catch(() => {});
    } else if (dl.type === 'missing') {
      setMaskingKeyStatus({ exists: false, keyId: null, createdAt: null, hasPermissionWarning: false, unavailable: false });
      setKeyBackupFeedback({ text: maskingKeyCopy.backupMissing, ok: false });
    } else if (dl.type === 'failed') {
      setKeyBackupFeedback({
        text: downloadFailedText(dl.status, dl.message || maskingKeyCopy.backupFailed),
        ok: false,
      });
    }
  };

  const handleJumpToInvalidColumn = (table: string, sourceColumn: string) => {
    dispatch({ type: 'selectTable', tableName: table });
    setActiveTab('schema');
    focusColSeq.current += 1;
    setFocusColumnRequest({ table, sourceColumn, seq: focusColSeq.current });
  };

  const executeSaveDb = async (
    overridesToUse: Readonly<Record<string, ColumnOverrideDraft>>,
    shouldReanalyzeAfter: boolean,
    expectedEditRevision: number = stateRef.current.editRevision,
    expectedAnalysisRevision: number = stateRef.current.analysisRevision,
  ) => {
    const cur = stateRef.current;
    if (
      !cur.analysis ||
      hasPendingMemoryReset() ||
      isAnalysisStale(cur) ||
      (!shouldReanalyzeAfter && isAnalysisOutOfSync(cur)) ||
      cur.savingDb ||
      // A Set press waits for the server: the save it would start describes the
      // baseline from before that answer.
      setBusyNameRef.current !== null
    ) {
      return;
    }
    if (hasInvalidTargetColumnNames(overridesToUse, cur.analysis)) return;

    const startFileRev = cur.fileRevision;
    const mySaveSeq = ++saveSeq.current;
    let saveSettled = false;
    window.clearTimeout(debounceTimer.current);
    downloadSeq.current += 1;
    downloadBusyRef.current = false;
    // Recorded at once so a callback reading the ref sees the end of the download.
    setAutoDownloading(false);
    saveController.current?.abort();
    abortAutoDownload();
    redownloadController.current?.abort();
    redownloadController.current = null;
    setRedownloadingDb(false);
    setDownloadState((prev) =>
      prev.status === 'downloading' ? { status: 'idle', filename: null, editRevision: null } : prev,
    );
    const controller = new AbortController();
    saveController.current = controller;
    dispatchSynced({ type: 'startSaveDb', now: Date.now() });
    // A file an earlier history save could not store is tried once more.
    storeFailedHistoryAgain();

    const runSaveWithSession = async (
      sessionId: string,
      analysisSnapshot = cur.analysis!,
      skipPostSaveRevalidate = false,
    ) => {
      const spec = buildSchemaOverrideSpec(overridesToUse, cur.settings, analysisSnapshot);
      const outcome = await loadDatabase(
        {
          session_id: sessionId,
          db_engine: cur.settings.dbEngine,
          options: analysisOptions(cur.settings),
          overrides: spec,
          notes: cur.settings.notes,
        },
        { signal: controller.signal },
      );

      const afterLoad = stateRef.current;
      if (
        afterLoad.fileRevision !== startFileRev ||
        afterLoad.editRevision !== expectedEditRevision
      ) {
        saveSettled = true;
        dispatchSynced({ type: 'cancelSaveDb', now: Date.now() });
        if (
          shouldReanalyzeAfter &&
          !skipPostSaveRevalidate &&
          afterLoad.fileRevision === startFileRev &&
          afterLoad.analysisRevision === expectedAnalysisRevision
        ) {
          void runSessionRevalidate(
            overridesToUse,
            afterLoad.settings,
            expectedAnalysisRevision,
            analysisSnapshot,
            startFileRev,
          );
        }
        return;
      }

      saveSettled = true;
      // What the server really left unchanged, not only what the screen chose.
      const savedUnmaskedItems = unmaskedAfterSave(
        extractPiiColumns(analysisSnapshot, overridesToUse),
        outcome,
      );
      const savedUnmasked = savedUnmaskedItems.length;
      const maskedCount = outcome.loadResult.tables.reduce(
        (sum, table) => sum + table.maskedColumns.length,
        0,
      );
      const resolvedFilename = buildDbDownloadFilename(outcome.downloadFilename, {
        maskedCount,
        unmaskedPiiCount: savedUnmasked,
      });
      const resolvedOutcome: LoadDbResult = {
        ...outcome,
        downloadFilename: resolvedFilename,
      };
      if (resolvedOutcome.maskingKeyAvailable || resolvedOutcome.maskingKeyCreated) {
        setMaskingKeyStatus((prev) => ({
          exists: true,
          keyId: prev?.keyId ?? null,
          createdAt: prev?.createdAt ?? null,
          hasPermissionWarning: prev?.hasPermissionWarning ?? false,
          unavailable: false,
        }));
        void fetchMaskingKeyStatus().then((st) => setMaskingKeyStatus(st)).catch(() => {});
      }
      const willAutoDownload =
        resolvedOutcome.loadResult.status !== 'failed' && Boolean(resolvedOutcome.downloadToken);
      if (willAutoDownload) {
        downloadBusyRef.current = true;
        setAutoDownloading(true);
      }
      dispatchSynced({
        type: 'saveDbSucceeded',
        outcome: resolvedOutcome,
        unmaskedCount: savedUnmasked,
        unmaskedGroups: groupPiiByTable(savedUnmaskedItems),
        fileRevision: startFileRev,
        editRevision: expectedEditRevision,
        now: Date.now(),
      });
      setActiveTab('saved');

      if (
        shouldReanalyzeAfter &&
        !skipPostSaveRevalidate &&
        afterLoad.fileRevision === startFileRev &&
        afterLoad.analysisRevision === expectedAnalysisRevision
      ) {
        void runSessionRevalidate(
          overridesToUse,
          afterLoad.settings,
          expectedAnalysisRevision,
          analysisSnapshot,
          startFileRev,
        );
      }

      if (willAutoDownload && resolvedOutcome.downloadToken) {
        if (controller.signal.aborted) return;
        const myDlSeq = ++downloadSeq.current;
        abortAutoDownload();
        const dlController = new AbortController();
        autoDownloadController.current = dlController;
        setDownloadState({
          status: 'downloading',
          filename: resolvedOutcome.downloadFilename,
          editRevision: expectedEditRevision,
        });
        let dl: Awaited<ReturnType<typeof fetchDownloadFile>>;
        try {
          dl = await fetchDownloadFile(
            resolvedOutcome.downloadToken,
            resolvedOutcome.downloadFilename,
            dlController.signal,
          );
        } finally {
          if (autoDownloadController.current === dlController) {
            autoDownloadController.current = null;
          }
          if (myDlSeq === downloadSeq.current) {
            downloadBusyRef.current = false;
            setAutoDownloading(false);
          }
        }
        if (myDlSeq !== downloadSeq.current) return;
        const afterDl = stateRef.current;
        if (
          dl.type === 'aborted' ||
          afterDl.fileRevision !== startFileRev ||
          afterDl.editRevision !== expectedEditRevision
        ) {
          setDownloadState({ status: 'idle', filename: null, editRevision: null });
          return;
        }
        if (dl.type === 'ok') {
          const downloadName = buildDbDownloadFilename(dl.fileName, {
            maskedCount,
            unmaskedPiiCount: savedUnmasked,
          });
          saveBlobAsFile(dl.blob, downloadName);
          setDownloadState({
            status: 'downloaded',
            filename: downloadName,
            editRevision: expectedEditRevision,
          });
          dispatch({
            type: 'markExported',
            fileRevision: startFileRev,
            editRevision: expectedEditRevision,
          });
          pushFeedback(exportCopy.savedDb(downloadName), true);
        } else if (dl.type === 'missing') {
          setDownloadState({
            status: 'missing',
            filename: resolvedOutcome.downloadFilename,
            editRevision: expectedEditRevision,
          });
          pushFeedback(exportCopy.dbDownloadMissing, false);
        } else if (dl.type === 'failed') {
          setDownloadState({
            status: 'failed',
            filename: resolvedOutcome.downloadFilename,
            editRevision: expectedEditRevision,
          });
          pushFeedback(downloadFailedText(dl.status, exportCopy.dbDownloadFailed), false);
        }
      } else {
        setDownloadState({ status: 'idle', filename: null, editRevision: null });
      }
    };

    const revalidateAfterFailure = () => {
      if (!shouldReanalyzeAfter) return;
      const latestAfterFail = stateRef.current;
      if (
        latestAfterFail.fileRevision === startFileRev &&
        latestAfterFail.analysisRevision === expectedAnalysisRevision &&
        latestAfterFail.analysis
      ) {
        void runSessionRevalidate(
          overridesToUse,
          latestAfterFail.settings,
          expectedAnalysisRevision,
          latestAfterFail.analysis,
          startFileRev,
          true,
        );
      }
    };

    try {
      await runSaveWithSession(cur.analysis.sessionId);
    } catch (error) {
      if (controller.signal.aborted || (isAppError(error) && error.kind === 'aborted')) return;
      const latest = stateRef.current;
      if (
        isAppError(error) &&
        error.kind === 'expired' &&
        latest.files.length > 0 &&
        latest.fileRevision === startFileRev &&
        latest.editRevision === expectedEditRevision
      ) {
        const seq = ++analyzeSeq.current;
        let refreshedForExpectedRevision = false;
        try {
          // Same file set an analysis would send: one baseline version per
          // name, placeholders read back, and the screen-only fallback.
          const request = await collectForRequest(latest.files, controller.signal);
          if (controller.signal.aborted) return;
          if (request.files.length === 0) {
            throw historyRetryFailure(
              request.unreadable,
              toAppError(error),
              request.unavailableStatus,
              request.tooLarge,
            );
          }
          const encodedFiles = await Promise.all(
            request.files.map(async (item) => ({
              filename: item.name,
              content_base64: await readFileAsBase64(item.file, { signal: controller.signal }),
            })),
          );
          const refreshed = await analyzeTables(
            {
              files: encodedFiles,
              options: analysisOptions(latest.settings),
              overrides: buildSchemaOverrideSpec(overridesToUse, latest.settings, latest.analysis),
            },
            { signal: controller.signal },
          );
          const curAfterRefresh = stateRef.current;
          if (
            controller.signal.aborted ||
            seq !== analyzeSeq.current ||
            curAfterRefresh.fileRevision !== startFileRev
          ) {
            if (!controller.signal.aborted && saveSeq.current === mySaveSeq) {
              saveSettled = true;
              dispatchSynced({ type: 'cancelSaveDb', now: Date.now() });
            }
            return;
          }
          dispatchSynced({
            type: 'analyzeSucceeded',
            result: refreshed,
            fileRevision: startFileRev,
            analysisRevision: expectedAnalysisRevision,
            now: Date.now(),
          });
          refreshedForExpectedRevision = true;
          if (curAfterRefresh.editRevision !== expectedEditRevision) {
            saveSettled = true;
            dispatchSynced({ type: 'cancelSaveDb', now: Date.now() });
            return;
          }
          await runSaveWithSession(refreshed.sessionId, refreshed, true);
          return;
        } catch (retryError) {
          if (controller.signal.aborted || (isAppError(retryError) && retryError.kind === 'aborted')) {
            return;
          }
          saveSettled = true;
          dispatchSynced({
            type: 'saveDbFailed',
            error: toAppError(retryError),
            fileRevision: startFileRev,
            editRevision: expectedEditRevision,
            now: Date.now(),
          });
          if (!refreshedForExpectedRevision) revalidateAfterFailure();
          return;
        }
      }
      saveSettled = true;
      dispatchSynced({
        type: 'saveDbFailed',
        error: toAppError(error),
        fileRevision: startFileRev,
        editRevision: expectedEditRevision,
        now: Date.now(),
      });
      revalidateAfterFailure();
    } finally {
      if (saveController.current === controller) {
        saveController.current = null;
      }
      if (!saveSettled && saveSeq.current === mySaveSeq && !controller.signal.aborted) {
        dispatchSynced({ type: 'cancelSaveDb', now: Date.now() });
      }
    }
  };

  const handleRequestSaveDb = async () => {
    let cur = stateRef.current;
    if (!cur.analysis) return;
    if (hasInvalidTargetColumnNames(cur.overrides, cur.analysis)) {
      setActiveTab('schema');
      // Point at the cell that blocks the save, where the reason is shown.
      const first = findInvalidTargetColumns(cur.overrides, cur.analysis)[0];
      if (first) {
        dispatch({ type: 'selectTable', tableName: first.table });
        focusColSeq.current += 1;
        setFocusColumnRequest({
          table: first.table,
          sourceColumn: first.sourceColumn,
          seq: focusColSeq.current,
        });
      }
      pushFeedback(validationCopy.fixIdentifiersFirst, false);
      return;
    }
    if (!canSaveDatabase(cur, hasPendingMemoryReset())) return;
    if (pendingNameEditRef.current) {
      const ok = await runSessionRevalidate(cur.overrides, cur.settings);
      if (!ok) return;
      cur = stateRef.current;
      if (!cur.analysis || !canSaveDatabase(cur, hasPendingMemoryReset())) return;
    }
    const pendingPromptTargets =
      cur.settings.purpose === 'archive'
        ? []
        : unmaskedPiiColumns(cur.analysis, cur.overrides);
    if (pendingPromptTargets.length > 0) {
      setPiiDialogOpen(true);
      return;
    }
    void executeSaveDb(cur.overrides, false, cur.editRevision, cur.analysisRevision);
  };

  const handleConfirmMaskAndSave = () => {
    const cur = stateRef.current;
    if (!cur.analysis) return;
    if (hasInvalidTargetColumnNames(cur.overrides, cur.analysis)) {
      pushFeedback(validationCopy.fixIdentifiersFirst, false);
      setActiveTab('schema');
      return;
    }
    if (!canSaveDatabase(cur, hasPendingMemoryReset())) return;
    const targets = unmaskedPiiColumns(cur.analysis, cur.overrides);
    const maskedDrafts = applyMaskToUnmaskedColumns(cur.overrides, targets);
    const nextEditRevision = cur.editRevision + 1;
    const nextAnalysisRevision = cur.analysisRevision + 1;
    dispatch({ type: 'setOverrides', overrides: maskedDrafts });
    void executeSaveDb(maskedDrafts, true, nextEditRevision, nextAnalysisRevision);
  };

  const handleConfirmSaveAsIs = () => {
    const cur = stateRef.current;
    if (!canSaveDatabase(cur, hasPendingMemoryReset())) return;
    void executeSaveDb(cur.overrides, false, cur.editRevision, cur.analysisRevision);
  };

  const maskingKeyAvailable = Boolean(
    state.loadOutcome?.maskingKeyAvailable || maskingKeyStatus?.exists,
  );

  const settingsPanel = (
    <SettingsPanel
      settings={state.settings}
      onChange={handleSettingsChange}
      isExpanded={settingsOpen}
      onExpandedChange={setSettingsOpen}
      disabled={state.savingDb}
      maskingKeyStatus={maskingKeyStatus}
      maskingKeyAvailable={maskingKeyAvailable}
      backingUpKey={backingUpKey}
      keyBackupFeedback={keyBackupFeedback}
      onBackupKey={() => void handleExportMaskingKey()}
    />
  );

  const effectiveDownloadStatus: DbDownloadState =
    downloadState.editRevision === state.editRevision ? downloadState.status : 'idle';
  const effectiveDownloadedFilename =
    downloadState.editRevision === state.editRevision ? downloadState.filename : null;
  const showWorkspace = state.files.length > 0 || state.analysis !== null || state.error !== null;
  const activeHandoff = resolveActiveHandoff(handoffState, {
    error: state.error,
    noticeError: state.noticeError,
    skippedFilesNotice: state.skippedFilesNotice,
  });
  const piiGroups = groupPiiByTable(unmaskedForPrompt);
  const piiExamples = formatPiiPreviewList(unmaskedForPrompt);
  const piiTextItems = unmaskedForPrompt.filter((item) => item.textSources.length > 0);
  const piiKeyItems = unmaskedForPrompt.filter(
    (item) => item.keyKind !== null && item.textSources.length === 0,
  );
  const piiKeyKinds = new Set<KeyColumnKind>(
    piiKeyItems.flatMap((item) => (item.keyKind === null ? [] : [item.keyKind])),
  );

  const fileHistorySection = (
    <FileHistoryList
      heading={listCopy.filesHeading(historyRows.length)}
      meta={historyRows.length > 0 ? listCopy.totalSize(formatBytes(baselineBytes)) : null}
      rows={historyRows}
      onToggleSet={handleToggleSet}
      expandedKeys={expandedNames}
      onToggleExpanded={toggleExpanded}
      onRemoveVersion={handleRemoveVersion}
      removeButton={listCopy.removeButton}
      liveMessage={liveMessage}
      disabled={state.savingDb}
      copy={fileHistoryListCopy}
    />
  );

  return (
    <div
      ref={rootRef}
      className={styles.root}
      onFocus={(event) => {
        lastFocused.current = event.target;
      }}
    >
      <StepIndicator current={stepFor(state)} />

      {showWorkspace ? (
        <Workspace
          list={
            <TableList
              onFiles={(files) => addFiles(files)}
              fileList={fileHistorySection}
              analysis={state.analysis}
              selectedTable={state.selectedTable}
              onSelectTable={(tableName) => dispatch({ type: 'selectTable', tableName })}
              overrides={state.overrides}
              purpose={state.settings.purpose}
              onPurposeChange={(purpose) => handleSettingsChange({ purpose })}
              settings={settingsPanel}
              disabled={state.savingDb}
            />
          }
          result={
            <ResultPanel
              headingRef={resultHeading}
              phase={state.phase}
              isStale={stale}
              analysis={state.analysis}
              selectedTable={state.selectedTable}
              purpose={state.settings.purpose}
              error={state.error}
              noticeError={state.noticeError}
              onDismissNotice={() => {
                if (handoffState?.source === 'notice') setHandoffState(null);
                dispatch({ type: 'dismissNoticeError' });
              }}
              skippedFilesNotice={state.skippedFilesNotice}
              onDismissSkippedNotice={() => {
                if (handoffState?.source === 'skipped') setHandoffState(null);
                dispatch({ type: 'dismissSkippedNotice' });
              }}
              hasFiles={state.files.length > 0}
              handoffOffers={activeHandoff.offers}
              handoffSource={activeHandoff.source}
              onHandoff={onHandoffFiles ? handleHandoffOffer : undefined}
              onPickOther={(files) => addFiles(files, 'result')}
              onRetryAnalyze={() =>
                void runUploadAnalyze(
                  state.files,
                  state.settings,
                  state.overrides,
                  state.analysis ? 'revalidate' : 'initial',
                  state.fileRevision,
                  analysisForDrafts(state),
                  [],
                  state.analysisRevision,
                )
              }
              overrides={state.overrides}
              onUpdateColumnName={handleUpdateColumnName}
              onCommitColumnName={handleCommitColumnName}
              onToggleUnique={handleToggleUnique}
              onChangeMasking={handleChangeMasking}
              onResetOverrides={handleResetOverrides}
              focusColumnRequest={focusColumnRequest}
              activeTab={activeTab}
              onTabChange={setActiveTab}
              loadOutcome={state.loadOutcome}
              savedUnmaskedCount={state.savedUnmaskedCount}
              savedUnmaskedGroups={state.savedUnmaskedGroups}
              onMaskAndResave={handleConfirmMaskAndSave}
              dbEngine={state.settings.dbEngine}
              canSave={canSave}
              savingDb={state.savingDb}
              downloadState={effectiveDownloadStatus}
              downloadedFilename={effectiveDownloadedFilename}
              onRedownloadDb={(outcome) => void downloadOutcomeFile(outcome)}
              redownloadingDb={redownloadingDb}
              maskingKeyAvailable={maskingKeyAvailable}
              backingUpKey={backingUpKey}
              keyBackupFeedback={keyBackupFeedback}
              onBackupKey={() => void handleExportMaskingKey()}
            />
          }
          evidence={
            state.analysis || state.error ? (
              <EvidencePanel
                analysis={state.analysis}
                selectedTable={state.selectedTable}
                overrides={state.overrides}
                error={state.error}
              />
            ) : null
          }
          exportBar={
            state.analysis ? (
              <ExportBar
                analysis={state.analysis}
                dbEngine={state.settings.dbEngine}
                unmaskedCount={unmaskedPii.length}
                invalidColumns={invalidColumns}
                canSave={canSave}
                isStale={stale}
                revalidationFailed={state.revalidationFailed}
                isAnalyzing={state.phase === 'analyzing' || state.phase === 'revalidating'}
                savingDb={state.savingDb}
                pendingMemoryReset={pendingMemoryReset}
                bundleExpired={state.bundleExpired}
                fileRevision={state.fileRevision}
                editRevision={state.editRevision}
                dbSaveFeedback={dbFeedback}
                onSaveDb={handleRequestSaveDb}
                onZipExported={(fileRev, editRev) =>
                  dispatch({ type: 'markExported', fileRevision: fileRev, editRevision: editRev })
                }
                onBundleMissing={() => dispatch({ type: 'markBundleExpired' })}
                onReanalyze={() =>
                  void runUploadAnalyze(
                    state.files,
                    state.settings,
                    state.overrides,
                    'revalidate',
                    state.fileRevision,
                  )
                }
                onJumpToInvalidColumn={handleJumpToInvalidColumn}
                onZipDownloadingChange={(downloading) => {
                  zipDownloadingRef.current = downloading;
                  setZipDownloading(downloading);
                }}
              />
            ) : undefined
          }
          status={null}
        />
      ) : (
        <StartScreen
          headingRef={startHeading}
          onFiles={(files) => addFiles(files, 'result')}
          samples={samplesByTab.database}
          copy={startCopy}
          problem={brokenList}
          settings={settingsPanel}
        >
          <PurposeSelector value={state.settings.purpose} onChange={(purpose) => handleSettingsChange({ purpose })} />
        </StartScreen>
      )}

      <ConfirmDialog
        isOpen={piiDialogOpen}
        onOpenChange={setPiiDialogOpen}
        title={piiDialogCopy.title(unmaskedForPrompt.length)}
        actions={[
          {
            label: piiDialogCopy.primaryAction,
            primary: true,
            onAction: handleConfirmMaskAndSave,
          },
          {
            label: piiDialogCopy.secondaryAction,
            onAction: handleConfirmSaveAsIs,
          },
        ]}
      >
        <div className={styles.dialogBody}>
          <p>{piiDialogCopy.lead(unmaskedForPrompt.length)}</p>
          <ul className={styles.dialogList}>
            {piiGroups.map((group) => (
              <li key={group.table}>{piiDialogCopy.tableLine(group.displayName, group.columns)}</li>
            ))}
          </ul>
          {piiExamples ? <p>{piiDialogCopy.previewLine(piiExamples)}</p> : null}
          {piiKeyItems.length > 0 ? (
            <p>
              {piiDialogCopy.keyLine(
                piiKeyItems.map((item) => piiDialogCopy.keyColumnName(item.displayName, item.sourceColumn)),
                piiKeyKinds,
              )}
            </p>
          ) : null}
          {piiTextItems.length > 0 ? (
            <p>
              {piiDialogCopy.textLine(
                piiTextItems.map((item) => piiDialogCopy.keyColumnName(item.displayName, item.sourceColumn)),
                [...new Set(piiTextItems.flatMap((item) => item.textSources))],
              )}
            </p>
          ) : null}
          {piiKeyItems.length + piiTextItems.length > 0 ? (
            <p className={styles.dialogNote}>{maskingKeyCopy.hashSelectedTitle}</p>
          ) : null}
          <p className={styles.dialogNote}>{piiDialogCopy.foundOnlyNote}</p>
          <p className={styles.dialogNote}>{piiDialogCopy.noteArchiveTip}</p>
        </div>
      </ConfirmDialog>

      <div ref={(node) => { statusRef.current = node; }} className={styles.status}>
        <StatusBar
          message={status.message}
          tone={status.tone}
          startedAt={status.startedAt}
          endedAt={status.endedAt}
        />
      </div>
    </div>
  );
}
