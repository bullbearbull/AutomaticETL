import { useEffect, useLayoutEffect, useMemo, useReducer, useRef, useState } from 'react';
import type { TabProps } from '../../app/TabContent.tsx';
import {
  activityStatus,
  Button,
  ErrorNotice,
  StartScreen,
  StatusBar,
  StepIndicator,
  tabStatusHeight,
  Workspace,
  type AppTabStatus,
} from '../../components/index.ts';
import { buttonCopy } from '../../copy/common.ts';
import { AppError, errorFromResponse, isAppError, networkError, toAppError } from '../../lib/errors.ts';
import { nameKey } from '../../lib/fileHistory.ts';
import {
  addHistoryFile,
  brokenListNotice,
  fetchHistoryFile,
  filesGoneFromListing,
  isHistoryUnavailable,
  pinHistoryVersion,
  storedVersionIds,
  type HistoryListing,
} from '../../lib/historyApi.ts';
import {
  announceFor,
  applyServerPin,
  decidePin,
  initialHistoryState,
  pinnedIdOf,
  pinnedStateFor,
  pinsAfterListing,
  sendPinPress,
  type HistoryState,
  type ListingHistoryVersion,
} from '../../lib/historyList.ts';
import { PICKED_POLICY_EVENT, claimPickedPolicy, pickedPolicyFrom } from '../../lib/historyPolicy.ts';
import { readFileAsBase64 } from '../../lib/files.ts';
import { extractHolds } from '../../lib/leaveGuard.ts';
import { samplesByTab } from '../../lib/samples.ts';
import { suggestTabForFile, type FileTabId } from '../../lib/tabFormats.ts';
import { useHistorySync } from '../../lib/useHistorySync.ts';
import { useTabFocusRestore, type TabFocusTarget } from '../../lib/useTabFocusRestore.ts';
import { fetchZip } from './api.ts';
import { buildBody } from './body.ts';
import { exportCopy, extractErrorCopy, listCopy, rereadCopy, startCopy, statusText } from './copy.ts';
import { shortReason } from './errors.ts';
import { EvidencePanel, hasEvidence } from './EvidencePanel.tsx';
import { ExportBar, saveBlob, type ZipNotice } from './ExportBar.tsx';
import { FileList } from './FileList.tsx';
import { checkExtractFile, formatFromName, unitForFormat } from './formats.ts';
import {
  fetchExtractHistoryListing,
  flattenListing,
  heldNewEntryIds,
  historyFilesUnreadableError,
  historyPinChangedNotice,
  historyPinFailedNotice,
  historySaveFailedNotice,
  historyUnavailableNotice,
  missingPinnedEntries,
  modelId,
  newRestoredEntries,
  originalFile,
  pinsFromListing,
  planBaselineSync,
  saveHistoryFiles,
} from './history.ts';
import { fileHistoryRows } from './historyList.ts';
import { readEntry, type ReadOutcome } from './reader.ts';
import { ResultView, type ResultViewId } from './ResultView.tsx';
import {
  DEFAULT_SETTINGS,
  pagesPastEnd,
  parsePageSpec,
  sameReadSettings,
  type ExtractSettings,
} from './settings.ts';
import { SettingsPanel } from './SettingsPanel.tsx';
import {
  extractReducer,
  failedFiles,
  initialState,
  isZipExpired,
  nextQueued,
  selectedEntry,
  statusFor,
  stepFor,
  type ExtractAction,
  type ExtractEntry,
  type ExtractState,
  type StatusLine,
} from './state.ts';
import styles from './ExtractTab.module.css';

type FocusTarget = TabFocusTarget;

/** How many unread files the status line names; the list marks every one. */
const NAMED_FAILURES = 2;

/** The status line's buttons: one per unread file, opening its reason. */
function FailedFileButtons({ files, onShow }: Readonly<{
  files: readonly Pick<ExtractEntry, 'id' | 'name'>[];
  onShow: (id: string) => void;
}>) {
  const rest = files.length - NAMED_FAILURES;
  return (
    <>
      {files.slice(0, NAMED_FAILURES).map((file) => (
        <Button key={file.id} variant="quiet" className={styles.failedFile} onPress={() => onShow(file.id)}>
          {statusText.showReason(file.name)}
        </Button>
      ))}
      {rest > 0 ? <span>{statusText.moreFailed(rest)}</span> : null}
    </>
  );
}

/** The status line and the unread files it names. A ZIP that was not saved comes first. */
function statusWithFiles(
  state: ExtractState,
  baselineIds: ReadonlySet<string>,
  zipFailed: boolean,
): { status: StatusLine; unreadFiles: ReturnType<typeof failedFiles> } {
  if (zipFailed) {
    return {
      status: { message: exportCopy.zipFailedStatus, tone: 'error', startedAt: null, endedAt: null },
      unreadFiles: [],
    };
  }
  return { status: statusFor(state, baselineIds), unreadFiles: failedFiles(state, baselineIds) };
}

/** The short reason of every file that could not be read, by entry id. */
function unreadReasons(entries: readonly ExtractEntry[]): ReadonlyMap<string, string> {
  const reasons = new Map<string, string>();
  for (const entry of entries) {
    if (entry.status === 'error' && entry.error) {
      reasons.set(entry.id, listCopy.problem(shortReason(entry.error)));
    }
  }
  return reasons;
}

export type ExtractTabProps = Pick<
  TabProps,
  'onHoldsChange' | 'onActivityChange' | 'onHandoffFiles' | 'incomingHandoff' | 'onConsumeHandoff'
>;

/**
 * Entry of the "문서 글·표 추출" tab (App.tsx loads it lazily, so this folder
 * builds into assets/ExtractTab.js and .css).
 *
 * Files are read as soon as they are dropped or picked, one at a time, one
 * POST /api/parse each. [다시 읽기] after a settings change reads only the
 * shown file again; files added later use the settings of the moment they
 * start. Same-name files are kept as versions in the server file history; each
 * name shows the result of its baseline version (Set pin, then the settings
 * tab default) and reads that version when it has no result yet.
 */
export default function ExtractTab({
  onHoldsChange,
  onActivityChange,
  onHandoffFiles,
  incomingHandoff = null,
  onConsumeHandoff,
}: Readonly<ExtractTabProps> = {}) {
  const [state, dispatch] = useReducer(extractReducer, initialState);
  const stateRef = useRef(state);
  stateRef.current = state;
  const dispatchSynced = (action: ExtractAction) => {
    stateRef.current = extractReducer(stateRef.current, action);
    dispatch(action);
  };
  const [settings, setSettings] = useState<ExtractSettings>(DEFAULT_SETTINGS);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [view, setView] = useState<ResultViewId>('body');
  const [zipSavingIds, setZipSavingIds] = useState<Record<string, boolean>>({});
  const [zipErrorsById, setZipErrorsById] = useState<Record<string, AppError>>({});
  const [zipNoticesById, setZipNoticesById] = useState<Record<string, ZipNotice>>({});

  // The shared file history state: pins and the same-name default.
  const historyRef = useRef<HistoryState>(initialHistoryState);
  const historyUnavailableRef = useRef<number | null>(null);
  const closedRef = useRef(false);
  /** Bumped when `historyRef` pins change, so the list re-reads them. */
  const [pinsRevision, setPinsRevision] = useState(0);
  /** Bumped when a Set press settles, so its box drops the pending state. */
  const [pressSeq, setPressSeq] = useState(0);
  /** The name whose Set waits for the server, or null. */
  const [setBusyName, setSetBusyName] = useState<string | null>(null);
  const setBusyNameRef = useRef<string | null>(null);
  /** The listing's versions, for the applied period the rows show. */
  const [historyListing, setHistoryListing] = useState<readonly ListingHistoryVersion[]>([]);
  /** Said on the start screen when the stored list itself could not be read. */
  const [brokenList, setBrokenList] = useState<AppError | null>(null);
  /** Names whose versions are open in the list. */
  const [expandedKeys, setExpandedKeys] = useState<ReadonlySet<string>>(() => new Set());
  /** The last list change, read out by screen readers. */
  const [liveMessage, setLiveMessage] = useState<string | null>(null);
  const historyPeriodsSeq = useRef(0);
  /** Counts Set answers; `pinAnswers` keeps the count per pressed name. */
  const pinAnswerSeq = useRef(0);
  const pinAnswers = useRef(new Map<string, number>());

  // App asks for the leave confirmation while this tab holds a file or a result.
  useEffect(() => {
    onHoldsChange?.(extractHolds(state));
  }, [onHoldsChange, state.entries.length]);

  const nextId = useRef(0);
  const running = useRef<{ id: string; controller: AbortController } | null>(null);
  const zipRequests = useRef<Map<string, AbortController>>(new Map());
  const rootRef = useRef<HTMLDivElement>(null);
  const statusRef = useRef<HTMLDivElement | null>(null);
  const resultHeading = useRef<HTMLHeadingElement>(null);
  const startHeading = useRef<HTMLHeadingElement>(null);
  const pendingFocus = useRef<FocusTarget | null>(null);
  const lastFocused = useRef<Element | null>(null);

  const selected = selectedEntry(state);
  const selectedZipError = selected ? (zipErrorsById[selected.id] ?? null) : null;
  const historyRows = useMemo(
    () => fileHistoryRows(state.entries, historyRef.current, historyListing, setBusyName, pressSeq),
    // `pinsRevision` stands for `historyRef.current.pins`, which a Set press
    // changes without replacing the entry list.
    [state.entries, historyListing, setBusyName, pinsRevision, pressSeq],
  );
  const nameChoices = useMemo(
    () => historyRows.map((row) => ({ key: row.key, name: row.name })),
    [historyRows],
  );
  const activeNameKey = selected ? nameKey(selected.name) : null;

  // The status line counts names like the list: the version each row shows.
  const baselineIds = useMemo(
    () => new Set(historyRows.flatMap((row) => row.versions.filter((v) => v.isBaseline).map((v) => v.fileId))),
    [historyRows],
  );
  const { status, unreadFiles } = statusWithFiles(state, baselineIds, selectedZipError !== null);
  const problems = useMemo(() => unreadReasons(state.entries), [state.entries]);

  useEffect(() => {
    const anyBusy = state.entries.some((e) => e.status === 'reading' || e.status === 'queued');
    const anyDone = state.entries.some((e) => e.status === 'done');
    const anyError = state.entries.some((e) => e.status === 'error');
    const hasFailure = (anyError && !anyDone) || selectedZipError !== null;
    const activity: AppTabStatus = activityStatus(anyBusy, hasFailure, anyDone);
    onActivityChange?.(activity);
  }, [onActivityChange, state.entries, selectedZipError]);

  // Another tab stored a file or changed a pin, or the settings tab deleted
  // versions: the list is read again and shown here too.
  const historySync = useHistorySync('extract', state.entries, {
    ask: async () => {
      const askedAt = pinAnswerSeq.current;
      const known = storedVersionIds(stateRef.current.entries);
      return { listing: await fetchExtractHistoryListing(), askedAt, known };
    },
    apply: ({ listing, askedAt, known }) => {
      if (closedRef.current) return;
      // The user is on another tab: removing files must not move focus. A
      // version stored after the list was asked for is not in it yet and stays.
      const focusBefore = pendingFocus.current;
      for (const id of filesGoneFromListing(stateRef.current.entries, listing, known)) removeEntry(id);
      pendingFocus.current = focusBefore;
      applyHistoryListing(listing, askedAt);
    },
    // Reading a file goes on while the list changes, and its result stays.
    isBusy: () => false,
  });

  /** Puts the stored list's versions, or the news that it could not be read, on screen. */
  const showListing = (listing: HistoryListing) => {
    setHistoryListing(flattenListing(listing));
    setBrokenList(brokenListNotice(listing));
  };

  /**
   * Records that the server cannot keep history here (403/409) and shows the
   * short notice once; the tab keeps working with the files on screen.
   */
  const setHistoryUnavailableNotice = (statusCode: number | null) => {
    if (historyUnavailableRef.current !== null) return;
    historyUnavailableRef.current = statusCode;
    dispatchSynced({ type: 'showNotice', error: historyUnavailableNotice(statusCode), sticky: true });
  };

  /**
   * Re-reads the stored list for the applied periods the rows show. The pins
   * are left alone (a Set press may be in flight).
   */
  const refreshHistoryPeriods = () => {
    const seq = historyPeriodsSeq.current + 1;
    historyPeriodsSeq.current = seq;
    void fetchExtractHistoryListing()
      .then((listing) => {
        if (closedRef.current || seq !== historyPeriodsSeq.current) return;
        showListing(listing);
      })
      .catch(() => {
        // The rows keep the periods they had; a later save or reopen retries.
      });
  };

  /**
   * Brings the list to the baselines `historyRef` names: a baseline never
   * read yet is queued, an entry that lost its baseline goes back on hold,
   * and the result column shows the requested name's baseline (or the active
   * entry while it is still a baseline).
   */
  const syncBaselines = (options: { activeEntryId?: string | null; preferName?: string | null } = {}) => {
    const cur = stateRef.current;
    const plan = planBaselineSync(cur.entries, historyRef.current, {
      activeEntryId: options.activeEntryId === undefined ? cur.selectedId : options.activeEntryId,
      preferName: options.preferName ?? null,
    });
    if (plan.holdIds.length > 0) dispatchSynced({ type: 'hold', ids: plan.holdIds });
    if (plan.queueIds.length > 0) dispatchSynced({ type: 'queue', ids: plan.queueIds });
    if (plan.selectId !== null && plan.selectId !== stateRef.current.selectedId) {
      dispatchSynced({ type: 'select', id: plan.selectId });
    }
  };

  /**
   * Stores each added file as a new version on this PC. A 403/409 switches the
   * tab to screen-only files with one short notice; any other failure keeps
   * the file on screen and names every failed file in one notice at the end.
   */
  const pushHistoryFiles = (items: readonly { id: string; name: string; file: Blob }[]) => {
    const save = (stored: (versionId: string) => void) =>
      saveHistoryFiles(items, {
        isClosed: () => closedRef.current,
        read: (file) => readFileAsBase64(file),
        add: (request) => addHistoryFile(request),
        saved: (mapping) => {
          stored(mapping.versionId);
          dispatchSynced({ type: 'markFilesSaved', mappings: [mapping] });
          // The server's own insert time can move the baseline of a name.
          syncBaselines();
        },
        unavailable: (statusCode) => setHistoryUnavailableNotice(statusCode),
        failed: (names) => {
          dispatchSynced({ type: 'showNotice', error: historySaveFailedNotice(names), sticky: false });
        },
      });
    void historySync.whileSaving(save).finally(() => {
      // The new versions now have the server's applied period.
      if (!closedRef.current) refreshHistoryPeriods();
    });
  };

  /** Puts the server's pins on screen after a Set press was not applied as sent. */
  const syncPinsFromServer = (name: string, listing: HistoryListing) => {
    const next: HistoryState = {
      ...historyRef.current,
      pins: pinsFromListing(listing),
      policy: listing.policy,
    };
    const missing = missingPinnedEntries(stateRef.current.entries, listing);
    if (missing.length > 0) dispatchSynced({ type: 'restoreHistory', items: missing });
    historyRef.current = next;
    pinAnswerSeq.current += 1;
    pinAnswers.current.set(name, pinAnswerSeq.current);
    showListing(listing);
    setPinsRevision((value) => value + 1);
    syncBaselines({ preferName: name });
    historySync.pinsRead(listing);
  };

  /**
   * Applies the stored list, already narrowed to this tab's formats: pins, the
   * same-name default, the stored versions not on screen yet (one the user
   * took off stays off), and the baseline of each name.
   */
  const applyHistoryListing = (stored: HistoryListing, askedAt: number) => {
    const listing = historySync.forScreen(stored, storedVersionIds(stateRef.current.entries));
    const historyBefore = historyRef.current;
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
    const prevSelected = stateRef.current.selectedId;
    const added = newRestoredEntries(stateRef.current.entries, listing);
    if (added.length > 0) dispatchSynced({ type: 'restoreHistory', items: added });
    syncBaselines({ activeEntryId: prevSelected });
  };

  const readHistoryListing = () => {
    const askedAt = pinAnswerSeq.current;
    void fetchExtractHistoryListing()
      .then((listing) => {
        if (closedRef.current) return;
        applyHistoryListing(listing, askedAt);
      })
      .catch((error: unknown) => {
        if (closedRef.current) return;
        if (isHistoryUnavailable(error)) {
          setHistoryUnavailableNotice(isAppError(error) ? error.status ?? null : null);
        }
      });
  };

  // Lists the stored history when the tab opens and shows its versions again.
  useEffect(() => {
    readHistoryListing();
  }, []);

  // A same-name default another tab (the settings tab) saved re-reads the
  // list, so each name uses the baseline that value names.
  useEffect(() => {
    const onPicked = (event: Event) => {
      const policy = pickedPolicyFrom(event);
      if (closedRef.current || policy === null) return;
      if (claimPickedPolicy(historyRef.current.policy, policy) === null) return;
      const applyPolicy = (nextPolicy: HistoryState['policy']) => {
        if (closedRef.current) return;
        const before = historyRef.current;
        if (before.policy === nextPolicy) return;
        historyRef.current = { ...before, policy: nextPolicy };
        setPinsRevision((value) => value + 1);
        syncBaselines();
      };
      void fetchExtractHistoryListing()
        .then((listing) => applyPolicy(listing.policy))
        .catch(() => applyPolicy(policy));
    };
    window.addEventListener(PICKED_POLICY_EVENT, onPicked);
    return () => window.removeEventListener(PICKED_POLICY_EVENT, onPicked);
  }, []);

  /**
   * The content to read for an entry: a file picked here as it is, a stored
   * version on screen only as a placeholder fetched with `fetchHistoryFile`.
   */
  const readQueuedEntry = async (
    entry: ExtractEntry,
    used: ExtractSettings,
    signal: AbortSignal,
  ): Promise<ReadOutcome> => {
    if (entry.file.size > 0) return readEntry({ file: entry.file, name: entry.name }, used, signal);
    try {
      const original = await originalFile(
        entry,
        (request, options) => fetchHistoryFile(request, options ?? {}),
        signal,
      );
      if (signal.aborted) return { type: 'aborted' };
      if (original instanceof File) dispatchSynced({ type: 'contentLoaded', id: entry.id, file: original });
      return readEntry({ file: original, name: entry.name }, used, signal);
    } catch (error) {
      if (signal.aborted || (isAppError(error) && error.kind === 'aborted')) return { type: 'aborted' };
      if (isHistoryUnavailable(error)) {
        setHistoryUnavailableNotice(isAppError(error) ? error.status ?? null : null);
      }
      return { type: 'fail', error: historyFilesUnreadableError([entry.name], toAppError(error).detail) };
    }
  };

  // Read the next waiting file once nothing else is being read.
  useEffect(() => {
    if (running.current) return;
    const next = nextQueued(state);
    if (!next) return;
    const controller = new AbortController();
    running.current = { id: next.id, controller };
    const used = settings;
    dispatchSynced({ type: 'start', id: next.id, settings: used, now: Date.now() });
    void readQueuedEntry(next, used, controller.signal).then((outcome) => {
      // Free the slot before the state change, so the next file starts right after it.
      if (running.current?.controller === controller) running.current = null;
      if (outcome.type === 'succeed') {
        dispatchSynced({ type: 'succeed', id: next.id, result: outcome.result, now: Date.now() });
        syncBaselines();
      } else if (outcome.type === 'fail') {
        dispatchSynced({ type: 'fail', id: next.id, error: outcome.error, now: Date.now() });
        syncBaselines();
      }
    });
  }, [state, settings]);

  // Stop a read or ZIP download in progress when the tab goes away. The flag
  // is set again on each setup, because development mounts effects twice.
  useEffect(() => {
    closedRef.current = false;
    return () => {
      closedRef.current = true;
      running.current?.controller.abort();
      for (const controller of zipRequests.current.values()) controller.abort();
      zipRequests.current.clear();
    };
  }, []);

  // A control scrolled into view by focus stays clear of the sticky status
  // line, whose height changes as its text wraps (see ExtractTab.module.css).
  // The same value moves the workspace's sticky bottom row up
  // (Workspace.module.css reads --tab-status-height).
  useLayoutEffect(() => {
    const root = rootRef.current;
    const status = statusRef.current;
    if (!root || !status) return undefined;
    const measure = () => {
      const height = `${status.offsetHeight}px`;
      root.style.setProperty('--extract-status-height', height);
      root.style.setProperty(tabStatusHeight, height);
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(status);
    return () => observer.disconnect();
  }, [selected]);

  // Move focus where the user expects it after a change that removed the
  // focused control; and never leave focus on <body>.
  useTabFocusRestore(pendingFocus, lastFocused, resultHeading, startHeading);

  const omitEntryKey = <T,>(map: Record<string, T>, id: string): Record<string, T> => {
    if (!(id in map)) return map;
    const next = { ...map };
    delete next[id];
    return next;
  };

  const clearZipError = (id: string) => setZipErrorsById((prev) => omitEntryKey(prev, id));
  const clearZipNotice = (id: string) => setZipNoticesById((prev) => omitEntryKey(prev, id));

  const abortZipSave = (id: string) => {
    const controller = zipRequests.current.get(id);
    if (controller) {
      controller.abort();
      zipRequests.current.delete(id);
    }
    setZipSavingIds((prev) => omitEntryKey(prev, id));
    clearZipError(id);
    clearZipNotice(id);
  };

  const toggleExpanded = (key: string) => {
    const opening = !expandedKeys.has(key);
    setExpandedKeys((previous) => {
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

  /** The result picker: show the baseline result of the chosen name. */
  const selectNameByKey = (key: string) => {
    const row = historyRows.find((entry) => entry.key === key);
    if (row === undefined) return;
    syncBaselines({ preferName: row.name });
  };

  /** The status line's button: show why this file could not be read. */
  const showFailedFile = (id: string) => {
    pendingFocus.current = 'result';
    dispatchSynced({ type: 'select', id });
  };

  const consumedHandoffId = useRef<number | null>(null);
  const addFiles = (files: File[], focus?: FocusTarget, replaceId?: string) => {
    if (files.length === 0) return;
    if (replaceId !== undefined) abortZipSave(replaceId);
    if (focus) pendingFocus.current = focus;
    const now = Date.now();
    const added = files.map((file, index) => {
      nextId.current += 1;
      return {
        id: `file-${nextId.current}`,
        file,
        name: file.name,
        size: file.size,
        error: checkExtractFile(file),
        insertedAt: now + index,
        source: 'memory' as const,
      };
    });
    const valid = added.filter((entry) => entry.error === null);
    // A new version that is not its name's baseline (Set pin or Oldest) is
    // stored and waits; it is read once it becomes the baseline.
    const heldIds = heldNewEntryIds(stateRef.current.entries, valid, historyRef.current);
    dispatchSynced({
      type: 'add',
      files: added,
      heldIds,
      now,
      ...(replaceId !== undefined ? { replaceId } : {}),
    });
    syncBaselines();
    if (valid.length > 0) pushHistoryFiles(valid);
  };

  useEffect(() => {
    if (!incomingHandoff || incomingHandoff.id === consumedHandoffId.current) return;
    consumedHandoffId.current = incomingHandoff.id;
    onConsumeHandoff?.(incomingHandoff.id);
    addFiles(incomingHandoff.files, 'result');
  }, [incomingHandoff, onConsumeHandoff]);

  const saveZipForEntry = async (entryId: string, bundleId: string) => {
    if (zipRequests.current.has(entryId)) return;
    const controller = new AbortController();
    zipRequests.current.set(entryId, controller);
    clearZipNotice(entryId);
    clearZipError(entryId);
    setZipSavingIds((prev) => ({ ...prev, [entryId]: true }));
    const outcome = await fetchZip(bundleId, controller.signal);
    if (zipRequests.current.get(entryId) === controller) {
      zipRequests.current.delete(entryId);
    }
    setZipSavingIds((prev) => omitEntryKey(prev, entryId));
    if (outcome.type === 'aborted') return;
    switch (outcome.type) {
      case 'ok':
        saveBlob(outcome.blob, outcome.fileName);
        dispatchSynced({ type: 'zipFetched', id: entryId });
        dispatchSynced({ type: 'exported', id: entryId });
        setZipNoticesById((prev) => ({
          ...prev,
          [entryId]: { text: exportCopy.saveStarted(outcome.fileName), ok: true },
        }));
        return;
      case 'missing':
        dispatchSynced({ type: 'zipMissing', id: entryId });
        setZipNoticesById((prev) => ({
          ...prev,
          [entryId]: { text: exportCopy.zipMissing, ok: false },
        }));
        return;
      case 'failed': {
        const mapped = outcome.status === null ? networkError() : errorFromResponse(outcome.status, '');
        setZipErrorsById((prev) => ({ ...prev, [entryId]: mapped }));
      }
    }
  };

  const removeEntry = (id: string) => {
    const removed = stateRef.current.entries.find((entry) => entry.id === id);
    if (running.current?.id === id) {
      running.current.controller.abort();
      running.current = null;
    }
    abortZipSave(id);
    pendingFocus.current = stateRef.current.entries.length > 1 ? 'result' : 'start';
    // Taking the pinned version out of the screen unpins its name, so the name
    // falls back to the tab default instead of vanishing from the list.
    if (removed !== undefined && pinnedIdOf(historyRef.current, removed.name) === modelId(removed)) {
      historyRef.current = pinnedStateFor(historyRef.current, removed.name, null);
      setPinsRevision((value) => value + 1);
    }
    dispatchSynced({ type: 'remove', id });
    syncBaselines();
  };

  /** [빼기] in the list. A stored version stays in this PC's history, and the list says so. */
  const handleRemoveVersion = (id: string) => {
    const entry = stateRef.current.entries.find((item) => item.id === id);
    if (entry?.serverVersionId !== undefined) {
      setLiveMessage(announceFor({ kind: 'removed', name: entry.name }));
    }
    removeEntry(id);
  };

  /**
   * One press of a version's Set box: pin it (or unpin the name) on the
   * server, then show the baseline the name now uses. The pins only change
   * after the server answers, so a refused request puts the box back.
   */
  const handleToggleSet = (press: { name: string; versionId: string; next: boolean }) => {
    if (setBusyNameRef.current !== null) {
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
      { list: () => fetchExtractHistoryListing(), pin: (request) => pinHistoryVersion(request) },
    )
      .then((outcome) => {
        if (closedRef.current) return;
        if (outcome.kind === 'changed') {
          setSetBusyName(null);
          setPressSeq((value) => value + 1);
          setLiveMessage(null);
          syncPinsFromServer(press.name, outcome.listing);
          dispatchSynced({ type: 'showNotice', error: historyPinChangedNotice(), sticky: false });
          return;
        }
        const next = applyServerPin(historyRef.current, press.name, outcome.pinned);
        historyRef.current = next;
        pinAnswerSeq.current += 1;
        pinAnswers.current.set(press.name, pinAnswerSeq.current);
        setPinsRevision((value) => value + 1);
        setSetBusyName(null);
        setPressSeq((value) => value + 1);
        setLiveMessage(announceFor({ kind: 'pin', name: press.name, set: decision.versionId !== null }));
        syncBaselines({ preferName: press.name });
        historySync.pinAnswered(press.name, outcome.pinned);
      })
      .catch(async (error: unknown) => {
        if (closedRef.current || (isAppError(error) && error.kind === 'aborted')) return;
        setSetBusyName(null);
        setPressSeq((value) => value + 1);
        setLiveMessage(null);
        // The answer may be lost after the server applied the press, so the
        // server's pins are read back and shown; a failed read keeps the box.
        try {
          const listing = await fetchExtractHistoryListing();
          if (!closedRef.current) syncPinsFromServer(press.name, listing);
        } catch {
          // The box stays as it was; the next press or reopen reads the pins.
        }
        if (!closedRef.current) {
          dispatchSynced({ type: 'showNotice', error: historyPinFailedNotice(), sticky: false });
        }
      })
      .finally(() => {
        setBusyNameRef.current = null;
      });
  };

  const pagesValid = parsePageSpec(settings.pages).ok;
  /** The last page of a read file when the page list goes past it, or null. */
  const missingPageLimit = (entry: ExtractEntry | null): number | null => {
    const last = entry?.status === 'done' ? (entry.result?.document.pageCount ?? 0) : 0;
    return pagesPastEnd(settings.pages, last) ? last : null;
  };

  const handleHandoffToTab = (targetTab: FileTabId) => {
    const matching = state.entries.filter(
      (entry) =>
        entry.status === 'error' &&
        entry.error?.kind === 'unsupportedFile' &&
        suggestTabForFile(entry, 'extract') === targetTab,
    );
    if (matching.length === 0 || !onHandoffFiles) return;
    const filesToSend = matching.map((entry) =>
      entry.file instanceof File ? entry.file : new File([entry.file], entry.name),
    );
    if (onHandoffFiles(targetTab, filesToSend) === false) return;
    for (const entry of matching) {
      abortZipSave(entry.id);
      dispatchSynced({ type: 'remove', id: entry.id });
    }
    syncBaselines();
    pendingFocus.current = state.entries.length > matching.length ? 'result' : 'start';
  };

  const rereadEntry = (id: string) => {
    const target = state.entries.find((entry) => entry.id === id);
    // A read that is sure to fail must not replace a good result with an error.
    if (target?.status === 'done' && (!pagesValid || missingPageLimit(target) !== null)) return;
    abortZipSave(id);
    pendingFocus.current = 'result';
    dispatchSynced({ type: 'retry', id });
    syncBaselines();
  };

  const result = selected?.result ?? null;
  const selectedName = selected?.name;
  const body = useMemo(() => {
    if (!result) return null;
    return buildBody({
      markdown: result.markdown,
      tables: result.tables,
      visuals: result.visuals,
      unit: unitForFormat(result.document.format || formatFromName(selectedName ?? '')),
      ...(selectedName !== undefined ? { fileName: selectedName } : {}),
    });
  }, [result, selectedName]);

  const settingsPanel = (
    <SettingsPanel
      settings={settings}
      onChange={setSettings}
      isExpanded={settingsOpen}
      onExpandedChange={setSettingsOpen}
    />
  );

  const pageLimit = missingPageLimit(selected);
  const rereadBlocked = !pagesValid || pageLimit !== null;
  const rereadMessage = (entry: ExtractEntry): string => {
    if (pageLimit === null) return rereadCopy.changed(entry.name);
    const unit = unitForFormat(entry.result?.document.format || formatFromName(entry.name));
    return rereadCopy.pageRange(extractErrorCopy.pageRange.why[unit](pageLimit));
  };
  const rereadOffer =
    selected?.status === 'done' && selected.settings && !sameReadSettings(selected.settings, settings)
      ? { message: rereadMessage(selected), onReread: () => rereadEntry(selected.id), disabled: rereadBlocked }
      : null;

  return (
    <div
      ref={rootRef}
      className={styles.root}
      onFocus={(event) => {
        lastFocused.current = event.target;
      }}
    >
      <StepIndicator current={stepFor(state)} />

      {state.noticeError ? (
        <div className={styles.notice}>
          <ErrorNotice
            error={state.noticeError}
            actions={
              <Button onPress={() => dispatchSynced({ type: 'dismissNotice' })}>{buttonCopy.close}</Button>
            }
          />
        </div>
      ) : null}

      {selected ? (
        <Workspace
          list={
            <FileList
              rows={historyRows}
              onToggleSet={handleToggleSet}
              expandedKeys={expandedKeys}
              onToggleExpanded={toggleExpanded}
              onRemoveVersion={handleRemoveVersion}
              liveMessage={liveMessage}
              problems={problems}
              nameChoices={nameChoices}
              activeNameKey={activeNameKey}
              onSelectName={selectNameByKey}
              onFiles={(files) => addFiles(files)}
              settings={settingsPanel}
              reread={rereadOffer}
            />
          }
          result={
            <ResultView
              entry={selected}
              body={body}
              view={view}
              onViewChange={setView}
              headingRef={resultHeading}
              onPickOther={(files) => addFiles(files, 'result', selected.id)}
              onHandoff={onHandoffFiles ? handleHandoffToTab : undefined}
              onRemove={() => removeEntry(selected.id)}
              onRetry={() => rereadEntry(selected.id)}
              onExported={() => dispatchSynced({ type: 'exported', id: selected.id })}
            />
          }
          evidence={hasEvidence(selected) ? <EvidencePanel entry={selected} /> : null}
          exportBar={
            selected.status === 'done' && selected.result && body ? (
              <ExportBar
                key={selected.id}
                result={selected.result}
                extractCrops={selected.settings?.extractCrops ?? true}
                includeChunks={selected.settings?.includeChunks ?? true}
                copyText={body.copyText}
                expired={isZipExpired(state, selected)}
                zipSaving={Boolean(zipSavingIds[selected.id])}
                zipError={selectedZipError}
                zipNotice={zipNoticesById[selected.id] ?? null}
                onExported={() => dispatchSynced({ type: 'exported', id: selected.id })}
                onSaveZip={() => void saveZipForEntry(selected.id, selected.result!.bundleId)}
                onClearZipNotice={() => clearZipNotice(selected.id)}
                rereadDisabled={rereadBlocked}
                onReread={() => rereadEntry(selected.id)}
              />
            ) : undefined
          }
          status={null}
        />
      ) : (
        <StartScreen
          headingRef={startHeading}
          onFiles={(files) => addFiles(files, 'result')}
          samples={samplesByTab.extract}
          copy={startCopy}
          problem={brokenList}
          settings={settingsPanel}
        />
      )}

      {/* One status line for both screens, so its live region stays in place and every change is read out. */}
      <div ref={(node) => { statusRef.current = node; }} className={styles.status} data-tab-status>
        <StatusBar
          message={status.message}
          tone={status.tone}
          startedAt={status.startedAt}
          endedAt={status.endedAt}
          actions={unreadFiles.length > 0 ? <FailedFileButtons files={unreadFiles} onShow={showFailedFile} /> : null}
        />
      </div>
    </div>
  );
}
