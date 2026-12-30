import { useEffect, useLayoutEffect, useMemo, useReducer, useRef, useState } from 'react';
import type { TabProps } from '../../app/TabContent.tsx';
import {
  FileHistoryList,
  StartScreen,
  StatusBar,
  StepIndicator,
  Workspace,
  activityStatus,
  type AppTabStatus,
} from '../../components/index.ts';
import { fileHistoryListCopy } from '../../copy/fileHistory.ts';
import { AppError, isAppError, toAppError } from '../../lib/errors.ts';
import { formatBytes, readFileAsBase64 } from '../../lib/files.ts';
import {
  addHistoryFile,
  brokenListNotice,
  fetchHistoryFile,
  fetchHistoryListing,
  filesGoneFromListing,
  pinHistoryVersion,
  storedVersionIds,
  type HistoryListing,
} from '../../lib/historyApi.ts';
import {
  announceFor,
  applyServerPin,
  decidePin,
  listingHistoryVersions,
  pinnedIdOf,
  screenHistoryRows,
  sendPinPress,
  type HistoryState,
  type ListingHistoryVersion,
} from '../../lib/historyList.ts';
import { PICKED_POLICY_EVENT, pickedPolicyFrom } from '../../lib/historyPolicy.ts';
import { saveHistoryFiles } from '../../lib/historySave.ts';
import { searchHolds } from '../../lib/leaveGuard.ts';
import { samplesByTab } from '../../lib/samples.ts';
import {
  planHandoffFollowup,
  prepareTabUploadBatch,
  resolveActiveHandoff,
  type HandoffOffer,
  type HandoffState,
} from '../../lib/tabFormats.ts';
import { useHistorySync } from '../../lib/useHistorySync.ts';
import { useTabFocusRestore, type TabFocusTarget } from '../../lib/useTabFocusRestore.ts';
import {
  keepSearchVersionEdits,
  loadSearchVersionEdits,
  saveSearchVersionEdits,
} from '../../lib/searchVersionEdits.ts';
import {
  loadRememberedSearchSettings,
  saveRememberedSearchSettings,
} from '../../lib/tabMemory.ts';
import {
  buildDocIndex,
  fetchDocProvisions,
  queryDocIndex,
  queryDocTableSql,
  readDocSection,
  updateProvisionDates,
  type DocIndexBuildResult,
  type DocProvisionsResult,
  type DocSectionContent,
  type DocTableQueryResult,
  type DocumentTypeSelection,
  type ProvisionDateEditRequest,
} from './api.ts';
import {
  evidenceCopy,
  listCopy,
  provisionCopy,
  searchErrorCopy,
  settingsCopy,
  startCopy,
} from './copy.ts';
import { DocumentList } from './DocumentList.tsx';
import { EvidencePanel } from './EvidencePanel.tsx';
import {
  baseFileName,
  buildRejectedSearchFilesError,
  checkCombinedUploadSize,
  checkSearchFile,
} from './formats.ts';
import { partitionHitsByRelevance } from './highlight.ts';
import {
  baselineSearchFiles,
  historyAfterListing,
  historyFromListing,
  historyPinChangedNotice,
  historyPinFailedNotice,
  historyRestoreTooLargeNotice,
  historySaveFailedNotice,
  historyUnavailableNotice,
  historyUnreadableError,
  missingPinnedFiles,
  needsStoredContent,
  restorableSearchFiles,
  restoredSearchFiles,
  searchListing,
} from './history.ts';
import type { ProvisionDateFeedback } from './ProvisionTreePanel.tsx';
import {
  collectReplayableDateOverrides,
  collectVersionTimestamps,
  indexProvisionsById,
  patchProvisionInResult,
  updateSavedDateOverrides,
  type SavedProvisionDateOverride,
} from './provisions.ts';
import { ResultPanel, type SearchSubTabId } from './ResultPanel.tsx';
import { SettingsPanel } from './SettingsPanel.tsx';
import {
  canSearch,
  DEFAULT_SEARCH_SETTINGS,
  shouldRerunSearchOnScopeChange,
  initialSearchState,
  isIndexStale,
  isReusableExpiredRebuild,
  searchReducer,
  statusFor,
  stepFor,
  type ExpiredRebuild,
  type SearchAction,
  type SearchFileItem,
  type SearchSettings,
  type SearchState,
} from './state.ts';
import {
  editsToRemember,
  rememberedDocType,
  withoutDocType,
  withRememberedDates,
} from './versionEdits.ts';
import styles from './SearchTab.module.css';

type FocusTarget = TabFocusTarget;

function hasUnappliedSearchSettings(
  state: SearchState,
  stale: boolean,
  lastSearchedSettings: SearchSettings | null,
): boolean {
  if (!state.searchResult || stale || !state.query.trim() || !lastSearchedSettings) return false;
  return (
    lastSearchedSettings.topK !== state.settings.topK ||
    lastSearchedSettings.synonyms.trim() !== state.settings.synonyms.trim() ||
    lastSearchedSettings.reranker !== state.settings.reranker ||
    (state.settings.reranker === 'onnx' &&
      lastSearchedSettings.rerankerModel.trim() !== state.settings.rerankerModel.trim())
  );
}

function visibleTablesForScope(index: DocIndexBuildResult | null, docFilterId: string) {
  if (!index) return [];
  return docFilterId ? index.tables.filter((t) => t.docId === docFilterId) : index.tables;
}

function isAbortedFailure(signal: AbortSignal, error: unknown): boolean {
  return signal.aborted || (isAppError(error) && error.kind === 'aborted');
}

async function runWithExpiredIndexRetry<T>(args: {
  initialIndex: DocIndexBuildResult;
  fileRevision: number;
  signal: AbortSignal;
  isStaleRun: () => boolean;
  rebuildAfterExpired: (fileRev: number, expiredId: string) => Promise<DocIndexBuildResult | null>;
  run: (index: DocIndexBuildResult) => Promise<T>;
}): Promise<{ value: T; usedIndex: DocIndexBuildResult } | null> {
  try {
    return { value: await args.run(args.initialIndex), usedIndex: args.initialIndex };
  } catch (error) {
    if (isAbortedFailure(args.signal, error)) return null;
    if (!(isAppError(error) && error.kind === 'expired')) throw error;
    const rebuilt = await args.rebuildAfterExpired(args.fileRevision, args.initialIndex.indexId);
    if (args.signal.aborted || args.isStaleRun() || !rebuilt) return null;
    return { value: await args.run(rebuilt), usedIndex: rebuilt };
  }
}

async function replayManualDateOverrides(
  built: DocIndexBuildResult,
  overrides: ReadonlyMap<string, SavedProvisionDateOverride>,
  signal: AbortSignal,
): Promise<{
  retained: Map<string, SavedProvisionDateOverride>;
  downloadToken?: string | null;
}> {
  const { retained, replayList } = collectReplayableDateOverrides(overrides, built.documents);
  let latestToken: string | null | undefined;
  for (const item of replayList) {
    if (signal.aborted) break;
    try {
      const target = { index_id: built.indexId, provision_id: item.provisionId };
      let res = await updateProvisionDates({ ...target, ...item.patch }, { signal });
      if (item.label !== undefined && res.provision.label !== item.label) {
        // The document is read into other provisions now, so this id names
        // another one: it gets its own dates back and the edit is dropped.
        retained.delete(item.provisionId);
        res = await updateProvisionDates({ ...target, start_date: null, end_date: null }, { signal });
      }
      latestToken = res.downloadToken;
    } catch (error) {
      if (isAbortedFailure(signal, error)) throw error;
      if (isAppError(error) && error.status === 404 && error.kind !== 'expired') {
        retained.delete(item.provisionId);
      }
    }
  }
  return { retained, downloadToken: latestToken };
}

function resolveTargetSectionId(
  index: DocIndexBuildResult,
  docId: string,
  selectedSectionId: string | null,
  hasSectionContent: boolean,
  resetExisting: boolean,
): string | null {
  const sections = docId ? index.sections.filter((s) => s.docId === docId) : index.sections;
  const firstSec = sections[0];
  if (!firstSec) return null;
  const keepCurrent =
    !resetExisting &&
    hasSectionContent &&
    sections.some((s) => s.sectionId === selectedSectionId);
  return keepCurrent ? null : firstSec.sectionId;
}

function resolveTargetTableUid(
  index: DocIndexBuildResult,
  docId: string,
  selectedTableUid: string | null,
  hasTableState: boolean,
  resetExisting: boolean,
): string | null {
  const tables = docId ? index.tables.filter((t) => t.docId === docId) : index.tables;
  const firstTbl = tables[0];
  if (!firstTbl) return null;
  const hasSelectedInScope =
    selectedTableUid !== null && tables.some((t) => t.tableUid === selectedTableUid);
  return resetExisting || !hasTableState || !hasSelectedInScope ? firstTbl.tableUid : null;
}

function resolveTargetProvisionDocId(
  index: DocIndexBuildResult,
  scopeDocId: string,
  currentProvisionDocId: string | null,
  loadedDocId: string | null,
  resetExisting: boolean,
): string | null {
  const provisionDocs = index.documents.filter((d) => d.docType === 'provision');
  const scopeMatches = Boolean(scopeDocId) && provisionDocs.some((d) => d.docId === scopeDocId);
  const currentMatches =
    currentProvisionDocId !== null && provisionDocs.some((d) => d.docId === currentProvisionDocId);
  let targetDocId: string | null = provisionDocs[0]?.docId ?? null;
  if (scopeMatches) targetDocId = scopeDocId;
  else if (!resetExisting && currentMatches) targetDocId = currentProvisionDocId;
  if (!targetDocId) return null;
  return resetExisting || loadedDocId !== targetDocId ? targetDocId : null;
}

function pickNextProvisionId(
  result: DocProvisionsResult,
  preferredId: string | null | undefined,
): string | null {
  if (preferredId && result.provisions.some((item) => item.provisionId === preferredId)) {
    return preferredId;
  }
  return result.tree[0]?.provisionId ?? result.provisions[0]?.provisionId ?? null;
}

function resolveProvisionEditOutcomeFeedback(
  refreshed: DocProvisionsResult | null,
  downloadError: string | null,
  intent: 'save' | 'resetStart' | 'resetEnd',
): { text: string; tone: ProvisionDateFeedback['tone']; clearProvisionsError: boolean } {
  if (!refreshed) {
    return {
      text: provisionCopy.dates.refreshFailedWarning,
      tone: 'warning',
      clearProvisionsError: true,
    };
  }
  if (downloadError) {
    return {
      text: provisionCopy.dates.savedWithoutDownload,
      tone: 'warning',
      clearProvisionsError: false,
    };
  }
  return {
    text: intent === 'save' ? provisionCopy.dates.saved : provisionCopy.dates.resetDone,
    tone: 'ok',
    clearProvisionsError: false,
  };
}

function deriveProvisionSelection(
  index: DocIndexBuildResult | null,
  provisionData: DocProvisionsResult | null,
  selectedProvisionId: string | null,
) {
  const provisionDocs = index ? index.documents.filter((d) => d.docType === 'provision') : [];
  if (!provisionData) {
    return {
      provisionDocs,
      selectedProvision: null,
      selectedProvisionDocName: null,
      provisionVersions: [] as number[],
    };
  }
  const byId = indexProvisionsById(provisionData.tree, provisionData.provisions);
  const firstProvision = provisionData.tree[0] ?? provisionData.provisions[0] ?? null;
  const lookedUp = selectedProvisionId ? byId.get(selectedProvisionId) : undefined;
  const selectedProvision = lookedUp ?? firstProvision;
  const doc = index?.documents.find((d) => d.docId === provisionData.docId) ?? null;
  const selectedProvisionDocName = doc ? baseFileName(doc.sourcePath) || doc.title : null;
  return {
    provisionDocs,
    selectedProvision,
    selectedProvisionDocName,
    provisionVersions: collectVersionTimestamps(provisionData.provisions),
  };
}

function patchDocProvisionsIfMatching(
  prev: DocProvisionsResult | null,
  docId: string,
  edited: DocProvisionsResult['provisions'][number],
): DocProvisionsResult | null {
  return prev?.docId === docId ? patchProvisionInResult(prev, edited) : prev;
}

function formatProvisionSaveError(error: unknown): string {
  const appErr = toAppError(error);
  return appErr.status === 400 ? provisionCopy.dates.errors.serverRejected : appErr.what;
}

function isActiveRevisionRun(
  mySeq: number,
  currentSeq: number,
  startFileRev: number,
  currentFileRev: number,
): boolean {
  return mySeq === currentSeq && startFileRev === currentFileRev;
}

async function applyReplayOverridesIfNeeded(
  built: DocIndexBuildResult,
  overridesRef: { current: Map<string, SavedProvisionDateOverride> },
  signal: AbortSignal,
): Promise<DocIndexBuildResult> {
  if (overridesRef.current.size === 0) return built;
  const replayed = await replayManualDateOverrides(built, overridesRef.current, signal);
  overridesRef.current = replayed.retained;
  return replayed.downloadToken === undefined
    ? built
    : { ...built, downloadToken: replayed.downloadToken };
}

function deriveSearchTabViewState(args: {
  state: SearchState;
  activeTab: SearchSubTabId;
  sectionContent: DocSectionContent | null;
  selectedSectionId: string | null;
  selectedTableUid: string | null;
  tableResult: DocTableQueryResult | null;
  provisionDocId: string | null;
  provisionData: DocProvisionsResult | null;
  selectedProvisionId: string | null;
  savingProvisionDocId: string | null;
}) {
  const { state } = args;
  const stale = isIndexStale(state);
  const status = statusFor(state);
  const showWorkspace = state.files.length > 0 || state.index !== null || state.error !== null;
  const { primary: primaryHits } =
    state.partitionedHits ??
    (state.searchResult
      ? partitionHitsByRelevance(state.searchResult.hits, state.searchResult.query)
      : { primary: [] });
  const selectedHit =
    primaryHits.find((h) => h.sectionId === state.selectedHitId) ??
    state.searchResult?.hits.find((h) => h.sectionId === state.selectedHitId) ??
    primaryHits[0] ??
    null;
  const visibleTables = visibleTablesForScope(state.index, state.docFilterId);
  const selectedTable =
    visibleTables.find((t) => t.tableUid === args.selectedTableUid) ?? visibleTables[0] ?? null;
  const matchedSectionContent =
    args.sectionContent &&
    (!args.selectedSectionId || args.sectionContent.section.sectionId === args.selectedSectionId)
      ? args.sectionContent
      : null;
  const matchedTableResult =
    selectedTable && args.tableResult?.tableUid === selectedTable.tableUid
      ? args.tableResult
      : null;
  const { provisionDocs, selectedProvision, selectedProvisionDocName, provisionVersions } =
    deriveProvisionSelection(state.index, args.provisionData, args.selectedProvisionId);
  const effectiveSubTab: SearchSubTabId =
    args.activeTab === 'provisions' && provisionDocs.length === 0 ? 'results' : args.activeTab;
  const savingActiveProvisionDates =
    args.savingProvisionDocId !== null && args.savingProvisionDocId === args.provisionDocId;
  const hasEvidencePrimaryAction =
    (effectiveSubTab === 'results' && selectedHit !== null) ||
    (effectiveSubTab === 'outline' && matchedSectionContent !== null) ||
    (effectiveSubTab === 'provisions' && selectedProvision !== null);

  return {
    stale,
    status,
    showWorkspace,
    selectedHit,
    selectedTable,
    matchedSectionContent,
    matchedTableResult,
    provisionDocs,
    selectedProvision,
    selectedProvisionDocName,
    provisionVersions,
    effectiveSubTab,
    savingActiveProvisionDates,
    hasEvidencePrimaryAction,
    showEvidence: Boolean(state.index || state.error),
  };
}

export type SearchTabProps = Pick<
  TabProps,
  | 'onHoldsChange'
  | 'onActivityChange'
  | 'onHandoffFiles'
  | 'incomingHandoff'
  | 'onConsumeHandoff'
  | 'memoryResetVersion'
  | 'onUploadFilesChange'
>;

const DEFAULT_TABLE_SQL = 'SELECT * FROM tbl';

/**
 * Entry of the "문서 내용 검색" tab (loaded lazily by App.tsx into
 * `assets/SearchTab.js` and `assets/SearchTab.css`).
 *
 * - Documents auto-prepare as soon as dropped/picked (`POST /api/docindex/build`),
 *   with no separate "검색 준비하기" button.
 * - StepIndicator tracks 1 넣기 → 2 확인·다듬기 → 3 내보내기 (reached when
 *   [찾은 부분 복사하기], [이 목차 항목 복사하기], or table copy succeeds).
 * - No bottom export bar: results have nothing to download as a file; copy lives
 *   in the 근거 panel and tables.
 */
export default function SearchTab({
  onHoldsChange,
  onActivityChange,
  onHandoffFiles,
  incomingHandoff = null,
  onConsumeHandoff,
  memoryResetVersion = 0,
  onUploadFilesChange,
}: Readonly<SearchTabProps> = {}) {
  const [state, dispatch] = useReducer(searchReducer, undefined, () => ({
    ...initialSearchState,
    settings: loadRememberedSearchSettings(DEFAULT_SEARCH_SETTINGS),
  }));
  const appliedMemoryReset = useRef(memoryResetVersion);
  const [handoffState, setHandoffState] = useState<HandoffState | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [evidenceOpen, setEvidenceOpen] = useState(false);
  const [queryInput, setQueryInput] = useState('');
  const [activeTab, setActiveTab] = useState<SearchSubTabId>('results');
  const [selectedSectionId, setSelectedSectionId] = useState<string | null>(null);
  const [sectionContent, setSectionContent] = useState<DocSectionContent | null>(null);
  const [loadingSection, setLoadingSection] = useState(false);
  const [selectedTableUid, setSelectedTableUid] = useState<string | null>(null);
  const [tableSql, setTableSql] = useState('');
  const [tableResult, setTableResult] = useState<DocTableQueryResult | null>(null);
  const [tableError, setTableError] = useState<AppError | null>(null);
  const [loadingTable, setLoadingTable] = useState(false);
  const [provisionDocId, setProvisionDocId] = useState<string | null>(null);
  const [provisionData, setProvisionData] = useState<DocProvisionsResult | null>(null);
  const [loadingProvisions, setLoadingProvisions] = useState(false);
  const [provisionsError, setProvisionsError] = useState<AppError | null>(null);
  const [selectedProvisionId, setSelectedProvisionId] = useState<string | null>(null);
  const [savingProvisionDocId, setSavingProvisionDocId] = useState<string | null>(null);
  const [provisionDateFeedback, setProvisionDateFeedback] =
    useState<ProvisionDateFeedback | null>(null);
  const [modelPathError, setModelPathError] = useState<string | null>(null);
  const [lastSearchedSettings, setLastSearchedSettings] = useState<SearchSettings | null>(null);

  const nextId = useRef(0);
  const buildSeq = useRef(0);
  const searchSeq = useRef(0);
  const docFilterSeq = useRef(0);
  const sectionSeq = useRef(0);
  const tableSeq = useRef(0);
  const provisionSeq = useRef(0);
  const provisionEditSeq = useRef(0);
  const provisionFeedbackSeq = useRef(0);
  const provisionDocIdRef = useRef<string | null>(null);
  const manualDateOverridesRef = useRef<Map<string, SavedProvisionDateOverride>>(new Map());
  const buildController = useRef<AbortController | null>(null);
  const searchController = useRef<AbortController | null>(null);
  const sectionController = useRef<AbortController | null>(null);
  const tableController = useRef<AbortController | null>(null);
  const provisionController = useRef<AbortController | null>(null);
  const provisionEditController = useRef<AbortController | null>(null);
  const expiredRebuildRef = useRef<ExpiredRebuild | null>(null);

  const rootRef = useRef<HTMLDivElement>(null);
  const statusRef = useRef<HTMLDivElement | null>(null);
  const resultHeading = useRef<HTMLHeadingElement>(null);
  const startHeading = useRef<HTMLHeadingElement>(null);
  const pendingFocus = useRef<FocusTarget | null>(null);
  const lastFocused = useRef<Element | null>(null);

  const stateRef = useRef(state);
  stateRef.current = state;

  /** Applies an action to `stateRef` at once, so the next step of a callback reads its result. */
  const dispatchSynced = (action: SearchAction): SearchState => {
    const next = searchReducer(stateRef.current, action);
    stateRef.current = next;
    dispatch(action);
    return next;
  };

  // The same-name list: the stored versions' applied dates, which names are
  // open, the name whose Set waits for the server, and what to read out.
  const [historyListing, setHistoryListing] = useState<readonly ListingHistoryVersion[]>([]);
  /** Said on the start screen when the stored list itself could not be read. */
  const [brokenList, setBrokenList] = useState<AppError | null>(null);
  const [expandedNames, setExpandedNames] = useState<ReadonlySet<string>>(() => new Set());
  const [liveMessage, setLiveMessage] = useState<string | null>(null);
  const [setBusyName, setSetBusyName] = useState<string | null>(null);
  const setBusyNameRef = useRef<string | null>(null);
  /** Bumped when a Set press settles, so its box follows the rows again. */
  const [pressSeq, setPressSeq] = useState(0);
  /** True once the tab is gone: late answers change nothing. */
  const closedRef = useRef(false);
  /** True once the server said it cannot keep history here (403/409). */
  const historyUnavailableRef = useRef(false);
  /** The last insert time handed out, so two documents added together keep their order. */
  const lastInsertedAt = useRef(0);
  /**
   * Counts the Set answers applied so far; `pinAnswers` keeps, per pressed
   * name, the count its last answer got. A stored list asked for before an
   * answer arrived is older than that answer for its name.
   */
  const pinAnswerSeq = useRef(0);
  const pinAnswers = useRef(new Map<string, number>());
  /**
   * The history saves run one batch after another, so the server stores the
   * versions in the order they were added and a reload lists them the same way.
   */
  const historySaveChain = useRef<Promise<void>>(Promise.resolve());

  const historyRows = useMemo(
    () =>
      screenHistoryRows(state.files, state.history, historyListing, {
        busyName: setBusyName,
        pressSeq,
      }),
    [state.files, state.history, historyListing, setBusyName, pressSeq],
  );
  const baselineBytes = useMemo(
    () => baselineSearchFiles(state.files, state.history).reduce((sum, file) => sum + file.size, 0),
    [state.files, state.history],
  );

  // App asks for the leave confirmation while this tab holds a file or a result.
  useEffect(() => {
    onHoldsChange?.(searchHolds(state));
  }, [onHoldsChange, state.files.length, state.index]);

  const onUploadFilesChangeRef = useRef(onUploadFilesChange);
  onUploadFilesChangeRef.current = onUploadFilesChange;
  // A handoff from another tab is checked against what the index gets: one
  // baseline version per name.
  useEffect(() => {
    onUploadFilesChangeRef.current?.(
      baselineSearchFiles(state.files, state.history).map((f) => ({ name: f.name, size: f.size })),
    );
  }, [state.files, state.history]);

  useEffect(() => {
    const busy = state.buildPhase === 'building' || state.searching;
    const hasErr = state.error !== null || state.lastSearchFailed || state.buildPhase === 'error';
    const done = state.index !== null;
    const activity: AppTabStatus = activityStatus(busy, hasErr, done);
    onActivityChange?.(activity);
  }, [onActivityChange, state.buildPhase, state.searching, state.error, state.lastSearchFailed, state.index]);

  useEffect(() => {
    closedRef.current = false;
    return () => {
      closedRef.current = true;
      buildController.current?.abort();
      searchController.current?.abort();
      sectionController.current?.abort();
      tableController.current?.abort();
      provisionController.current?.abort();
      provisionEditController.current?.abort();
    };
  }, []);

  // Keeps focused controls clear of the status line. The line wraps, so it is
  // measured; the start screen has it too, so the effect runs when it mounts.
  useLayoutEffect(() => {
    const root = rootRef.current;
    const statusEl = statusRef.current;
    if (!root || !statusEl) return undefined;
    const measure = () =>
      root.style.setProperty('--search-status-height', `${statusEl.offsetHeight}px`);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(statusEl);
    return () => observer.disconnect();
  }, [state.files.length, state.index, state.error]);

  useTabFocusRestore(pendingFocus, lastFocused, resultHeading, startHeading);

  const setActiveProvisionDocId = (docId: string | null) => {
    provisionDocIdRef.current = docId;
    setProvisionDocId(docId);
  };

  const resetSubViews = () => {
    sectionController.current?.abort();
    tableController.current?.abort();
    provisionController.current?.abort();
    provisionEditController.current?.abort();
    provisionSeq.current += 1;
    provisionEditSeq.current += 1;
    setSelectedSectionId(null);
    setSectionContent(null);
    setLoadingSection(false);
    setSelectedTableUid(null);
    setTableSql('');
    setTableResult(null);
    setTableError(null);
    setLoadingTable(false);
    setActiveProvisionDocId(null);
    setProvisionData(null);
    setLoadingProvisions(false);
    setProvisionsError(null);
    setSelectedProvisionId(null);
    setSavingProvisionDocId(null);
    setProvisionDateFeedback(null);
  };

  const pushProvisionDateFeedback = (text: string, tone: ProvisionDateFeedback['tone']) => {
    provisionFeedbackSeq.current += 1;
    setProvisionDateFeedback({ text, tone, seq: provisionFeedbackSeq.current });
  };

  /**
   * Remembers the document type and the provision dates of the versions the
   * index holds, so they come back with those versions after a reload.
   */
  const rememberEdits = (index: DocIndexBuildResult | null, docType: DocumentTypeSelection) => {
    if (!index) return;
    const cur = stateRef.current;
    saveSearchVersionEdits(
      editsToRemember({
        baseline: baselineSearchFiles(cur.files, cur.history),
        documents: index.documents,
        overrides: manualDateOverridesRef.current,
        docType,
        remembered: loadSearchVersionEdits(),
      }),
    );
  };

  /**
   * The content of each baseline document. A version restored from the file
   * history is read back from the server here, once: the list then keeps the
   * content for later builds. Names whose stored content could not be read
   * are returned in `unreadable`.
   */
  const readBaselineContents = async (
    baseline: readonly SearchFileItem[],
    signal: AbortSignal,
  ): Promise<{ files: Array<{ name: string; file: File }>; unreadable: string[] }> => {
    const unreadable: string[] = [];
    const read = await Promise.all(
      baseline.map(async (item) => {
        if (!needsStoredContent(item)) return { name: item.name, file: item.file };
        try {
          const file = await fetchHistoryFile(
            { name: item.name, insertDateMs: item.insertedAt },
            { signal },
          );
          if (!closedRef.current) dispatchSynced({ type: 'historyContent', id: item.id, file });
          return { name: item.name, file };
        } catch (error) {
          if (isAbortedFailure(signal, error)) throw error;
          unreadable.push(item.name);
          return null;
        }
      }),
    );
    return { files: read.filter((entry) => entry !== null), unreadable };
  };

  const buildIndexForFiles = async (
    items: readonly SearchFileItem[],
    fileRevision: number,
    options: {
      abortInFlightSubRequests?: boolean;
      preferredDocFilterId?: string;
      docType?: DocumentTypeSelection;
      /** The history that picks each name's baseline; the current one by default. */
      history?: HistoryState;
    } = {},
  ): Promise<DocIndexBuildResult | null> => {
    // One version per name goes into the index: the pinned one, or the tab default.
    const baseline = baselineSearchFiles(items, options.history ?? stateRef.current.history);
    if (baseline.length === 0) return null;
    buildController.current?.abort();
    if (options.abortInFlightSubRequests !== false) {
      searchController.current?.abort();
      sectionController.current?.abort();
      tableController.current?.abort();
      provisionController.current?.abort();
      provisionEditController.current?.abort();
    }
    const controller = new AbortController();
    buildController.current = controller;
    const seq = ++buildSeq.current;
    const buildStartFilterSeq = docFilterSeq.current;
    const effectiveDocType = options.docType ?? stateRef.current.docType;

    dispatch({ type: 'startBuild', now: Date.now() });
    try {
      const contents = await readBaselineContents(baseline, controller.signal);
      if (seq !== buildSeq.current || stateRef.current.fileRevision !== fileRevision) return null;
      if (contents.unreadable.length > 0) {
        dispatch({
          type: 'buildFailed',
          error: historyUnreadableError(contents.unreadable),
          fileRevision,
          now: Date.now(),
        });
        return null;
      }
      const encoded = await Promise.all(
        contents.files.map(async (item) => ({
          filename: item.name,
          content_base64: await readFileAsBase64(item.file, { signal: controller.signal }),
        })),
      );
      const built = await buildDocIndex(
        { files: encoded, doc_type: effectiveDocType },
        { signal: controller.signal },
      );
      if (seq !== buildSeq.current || stateRef.current.fileRevision !== fileRevision) return null;
      if (built.summary.documentsIndexed === 0 && built.documents.length === 0) {
        dispatch({
          type: 'buildFailed',
          error: new AppError({
            kind: 'unreadable',
            ...searchErrorCopy.noDocumentsIndexed,
            detail: built.summary.warnings.join('\n') || undefined,
          }),
          fileRevision,
          now: Date.now(),
        });
        return null;
      }
      manualDateOverridesRef.current = withRememberedDates(
        manualDateOverridesRef.current,
        baseline,
        loadSearchVersionEdits(),
      );
      const indexForState = await applyReplayOverridesIfNeeded(
        built,
        manualDateOverridesRef,
        controller.signal,
      );
      if (!isActiveRevisionRun(seq, buildSeq.current, fileRevision, stateRef.current.fileRevision)) {
        return null;
      }
      dispatch({
        type: 'buildSucceeded',
        result: indexForState,
        fileRevision,
        docType: effectiveDocType,
        now: Date.now(),
      });
      rememberEdits(indexForState, effectiveDocType);
      const filterChangedDuringBuild = docFilterSeq.current !== buildStartFilterSeq;
      const candidateFilter = filterChangedDuringBuild
        ? stateRef.current.docFilterId
        : (options.preferredDocFilterId ?? stateRef.current.docFilterId);
      const nextFilter =
        candidateFilter && indexForState.documents.some((d) => d.docId === candidateFilter)
          ? candidateFilter
          : '';
      if (nextFilter && nextFilter !== stateRef.current.docFilterId) {
        dispatch({ type: 'setDocFilter', docId: nextFilter });
      }
      if (options.abortInFlightSubRequests !== false && stateRef.current.query.trim() !== '') {
        const activeQuery = stateRef.current.query.trim();
        void executeSearch(activeQuery, nextFilter, {
          preserveTab: true,
          forceReadyIndex: indexForState,
          forceFileRevision: fileRevision,
        });
      }
      return indexForState;
    } catch (error) {
      if (controller.signal.aborted || (isAppError(error) && error.kind === 'aborted')) return null;
      if (seq !== buildSeq.current || stateRef.current.fileRevision !== fileRevision) return null;
      dispatch({
        type: 'buildFailed',
        error: toAppError(error),
        fileRevision,
        now: Date.now(),
      });
      return null;
    }
  };

  const rebuildAfterExpired = (
    startFileRev: number,
    expiredIndexId: string,
  ): Promise<DocIndexBuildResult | null> => {
    const latest = stateRef.current;
    if (latest.files.length === 0 || latest.fileRevision !== startFileRev) {
      return Promise.resolve(null);
    }
    if (
      latest.index !== null &&
      latest.indexedFileRevision === startFileRev &&
      latest.index.indexId !== expiredIndexId &&
      latest.buildPhase === 'ready'
    ) {
      return Promise.resolve(latest.index);
    }
    const active = expiredRebuildRef.current;
    if (active && isReusableExpiredRebuild(active, startFileRev, expiredIndexId)) {
      return active.promise;
    }
    const promise = buildIndexForFiles(latest.files, startFileRev, {
      abortInFlightSubRequests: false,
    }).finally(() => {
      if (expiredRebuildRef.current?.promise === promise) {
        expiredRebuildRef.current = null;
      }
    });
    expiredRebuildRef.current = {
      fileRevision: startFileRev,
      expiredIndexId,
      promise,
    };
    return promise;
  };

  /**
   * Builds the index again after the documents it gets changed (another
   * baseline version, a restored name): the old sub-views belong to the old
   * index.
   */
  const rebuildForBaseline = (next: SearchState) => {
    expiredRebuildRef.current = null;
    resetSubViews();
    setActiveTab('results');
    if (next.files.length === 0) return;
    void buildIndexForFiles(next.files, next.fileRevision, {
      preferredDocFilterId: next.docFilterId,
      history: next.history,
    });
  };

  // Another tab stored a document or changed a pin, or the settings tab
  // deleted versions: the list is read again and shown here too.
  const historySync = useHistorySync('search', state.files, {
    ask: async () => {
      const askedAt = pinAnswerSeq.current;
      const known = storedVersionIds(stateRef.current.files);
      return { own: searchListing(await fetchHistoryListing()), askedAt, known };
    },
    apply: ({ own, askedAt, known }) => {
      if (closedRef.current) return;
      // The user is on another tab: removing files must not move focus. A
      // version stored after the list was asked for is not in it yet and stays.
      const focusBefore = pendingFocus.current;
      removeFiles(filesGoneFromListing(stateRef.current.files, own, known));
      pendingFocus.current = focusBefore;
      restoreFromListing(own, askedAt);
    },
    // Another baseline builds the index again, which ends a build, a search
    // or a date save that still runs; those finish first.
    isBusy: () =>
      stateRef.current.buildPhase === 'building' ||
      stateRef.current.searching ||
      savingProvisionDocId !== null,
  });
  useEffect(() => {
    historySync.resume();
  }, [historySync, state.buildPhase, state.searching, savingProvisionDocId]);

  /** Puts the stored list's versions, or the news that it could not be read, on screen. */
  const showListing = (listing: HistoryListing) => {
    setHistoryListing(listingHistoryVersions(listing));
    setBrokenList(brokenListNotice(listing));
  };

  /** Applies another history (pins or policy); a new baseline rebuilds the index. */
  const applyHistory = (history: HistoryState) => {
    const before = stateRef.current;
    const next = dispatchSynced({ type: 'setHistory', history });
    if (next.fileRevision !== before.fileRevision) rebuildForBaseline(next);
  };

  /** Notes a Set answer for `name`: stored lists asked for before it keep its pin. */
  const notePinAnswer = (name: string) => {
    pinAnswerSeq.current += 1;
    pinAnswers.current.set(name, pinAnswerSeq.current);
  };

  /**
   * Takes the stored list: its pins and policy, and the versions it names
   * that are not on screen (`items`). A name whose Set answer arrived after
   * the list was asked for (`askedAt`) keeps that answer's pin. A new
   * baseline rebuilds the index.
   */
  const applyStoredListing = (listing: HistoryListing, items: SearchFileItem[], askedAt: number) => {
    showListing(listing);
    const before = stateRef.current;
    const answeredSince = new Set<string>();
    for (const [name, seq] of pinAnswers.current) {
      if (seq > askedAt) answeredSince.add(name);
    }
    const history = historyAfterListing(listing, before.history, answeredSince);
    let next = dispatchSynced({ type: 'restoreHistory', items, history });
    if (before.files.length === 0 && before.docType === 'auto') {
      // The tab opens with stored versions: the type picked for them comes back.
      const docType = rememberedDocType(
        baselineSearchFiles(next.files, next.history),
        loadSearchVersionEdits(),
      );
      next = dispatchSynced({ type: 'setDocType', docType });
    }
    if (next.fileRevision !== before.fileRevision) rebuildForBaseline(next);
  };

  /**
   * Shows the stored versions this screen has not met yet. The index build
   * takes 50MB at most, so the oldest names that would not fit stay in this
   * PC's history only and are named once.
   */
  const restoreFromListing = (own: HistoryListing, askedAt: number) => {
    const onScreen = storedVersionIds(stateRef.current.files);
    const listed = storedVersionIds(restoredSearchFiles(own));
    keepSearchVersionEdits((id) => listed.has(id) || onScreen.has(id));
    const listing = historySync.forScreen(own, onScreen);
    const stored = restoredSearchFiles(listing);
    const { items, skippedNames } = restorableSearchFiles(
      stateRef.current.files,
      stored,
      historyFromListing(listing),
    );
    historySync.met(storedVersionIds(stored));
    applyStoredListing(listing, items, askedAt);
    if (skippedNames.length > 0) showHistoryNotice(historyRestoreTooLargeNotice(skippedNames));
  };

  /** Re-reads the stored list for the applied dates the rows show. */
  const refreshHistoryDates = () => {
    void fetchHistoryListing()
      .then((listing) => {
        if (!closedRef.current) showListing(searchListing(listing));
      })
      .catch(() => {
        // The rows keep the dates they had.
      });
  };

  const showHistoryNotice = (notice: AppError) => dispatch({ type: 'setHistoryNotice', notice });

  /**
   * Keeps each new document on this PC as its own version. A failure leaves
   * the screen's copy in place and shows one short notice; once the server
   * says it cannot keep history here (403/409) nothing more is sent.
   */
  const storeInHistory = (items: readonly SearchFileItem[]) => {
    if (historyUnavailableRef.current || items.length === 0) return;
    void historySync.whileSaving((noteStored) => {
      historySaveChain.current = historySaveChain.current
        .then(() => {
          if (closedRef.current || historyUnavailableRef.current) return;
          return saveBatchInHistory(items, noteStored);
        })
        .catch(() => undefined);
      return historySaveChain.current;
    });
  };

  const saveBatchInHistory = (
    items: readonly SearchFileItem[],
    noteStored: (versionId: string) => void,
  ) =>
    saveHistoryFiles(items, {
      isClosed: () => closedRef.current,
      read: (file) => readFileAsBase64(file),
      add: (request) => addHistoryFile(request),
      saved: (stored) => {
        noteStored(stored.versionId);
        const before = stateRef.current;
        const next = dispatchSynced({ type: 'historySaved', id: stored.id, versionId: stored.versionId });
        if (next.fileRevision !== before.fileRevision) rebuildForBaseline(next);
        else if (!isIndexStale(next)) rememberEdits(next.index, next.docType);
      },
      unavailable: (status) => {
        if (historyUnavailableRef.current) return;
        historyUnavailableRef.current = true;
        showHistoryNotice(historyUnavailableNotice(status));
      },
      failed: (names) => showHistoryNotice(historySaveFailedNotice(names)),
    }).finally(() => {
      if (!closedRef.current) refreshHistoryDates();
    });

  // Lists the stored history on first open and shows this tab's versions again.
  useEffect(() => {
    const askedAt = pinAnswerSeq.current;
    void fetchHistoryListing()
      .then((listing) => {
        if (closedRef.current) return;
        restoreFromListing(searchListing(listing), askedAt);
      })
      .catch(() => {
        // Nothing to restore: the first add that meets the same failure says so.
      });
  }, []);

  // A same-name policy the settings tab saved picks the baseline from now on.
  useEffect(() => {
    const onPicked = (event: Event) => {
      const policy = pickedPolicyFrom(event);
      if (closedRef.current || policy === null) return;
      if (policy === stateRef.current.history.policy) return;
      applyHistory({ ...stateRef.current.history, policy });
    };
    window.addEventListener(PICKED_POLICY_EVENT, onPicked);
    return () => window.removeEventListener(PICKED_POLICY_EVENT, onPicked);
  }, []);

  /** After a press the server may have changed: show the pins it holds now. */
  const syncPinsFromServer = (listing: HistoryListing, askedAt: number) => {
    const own = searchListing(listing);
    applyStoredListing(own, missingPinnedFiles(stateRef.current.files, own), askedAt);
    historySync.pinsRead(own);
  };

  /**
   * A Set press: pins the version as its name's baseline, or unpins the name.
   * The server answers first; the index is built again when the baseline is
   * another version now.
   */
  const handleToggleSet = (press: { name: string; versionId: string; next: boolean }) => {
    const decision =
      setBusyNameRef.current === null
        ? decidePin(stateRef.current.history, {
            name: press.name,
            serverId: press.versionId,
            next: press.next,
          })
        : null;
    if (decision === null || decision.type === 'inert') {
      // Another name is waiting, or nothing changes: the box goes back.
      setPressSeq((value) => value + 1);
      return;
    }
    setBusyNameRef.current = press.name;
    setSetBusyName(press.name);
    const settle = () => {
      setBusyNameRef.current = null;
      setSetBusyName(null);
      setPressSeq((value) => value + 1);
    };
    void sendPinPress(
      {
        name: press.name,
        versionId: decision.versionId,
        shown: pinnedIdOf(stateRef.current.history, press.name),
      },
      { list: () => fetchHistoryListing(), pin: (request) => pinHistoryVersion(request) },
    )
      .then((outcome) => {
        if (closedRef.current) return;
        settle();
        if (outcome.kind === 'changed') {
          // Another window pinned another version meanwhile: its pin stays.
          setLiveMessage(null);
          syncPinsFromServer(outcome.listing, pinAnswerSeq.current);
          notePinAnswer(press.name);
          showHistoryNotice(historyPinChangedNotice());
          return;
        }
        setLiveMessage(announceFor({ kind: 'pin', name: press.name, set: decision.versionId !== null }));
        // Applied to the history as it is now, not to the snapshot at the press.
        notePinAnswer(press.name);
        applyHistory(applyServerPin(stateRef.current.history, press.name, outcome.pinned));
        historySync.pinAnswered(press.name, outcome.pinned);
      })
      .catch(async () => {
        if (closedRef.current) return;
        settle();
        setLiveMessage(null);
        // The answer may be lost after the server applied the press, so the
        // server's pins are read back; a failed read keeps the box.
        // Another Set answered while this list loads is newer than the list.
        const askedAt = pinAnswerSeq.current;
        try {
          const listing = await fetchHistoryListing();
          if (!closedRef.current) syncPinsFromServer(listing, askedAt);
        } catch {
          // The next press or reopen reads the pins.
        }
        if (!closedRef.current) showHistoryNotice(historyPinFailedNotice());
      });
  };

  const toggleExpanded = (key: string) => {
    const opening = !expandedNames.has(key);
    setExpandedNames((previous) => {
      const next = new Set(previous);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
    const row = historyRows.find((entry) => entry.key === key);
    setLiveMessage(opening && row?.baselineIsLatest ? announceFor({ kind: 'latest', name: row.name }) : null);
  };

  const consumedHandoffId = useRef<number | null>(null);
  const addFiles = (
    incoming: File[],
    focus?: FocusTarget,
    options?: { fromHandoff?: boolean },
  ) => {
    if (incoming.length === 0) return;

    // Every accepted document is a new version (a name already on screen
    // keeps its versions), so the size check measures what the index would
    // get after the add: one baseline per name.
    const batch = prepareTabUploadBatch(incoming, [], {
      currentTab: 'search',
      hasActiveResult: Boolean(stateRef.current.index),
      fromHandoff: Boolean(options?.fromHandoff),
      validateFile: checkSearchFile,
      createItem: (file): SearchFileItem => {
        nextId.current += 1;
        lastInsertedAt.current = Math.max(Date.now(), lastInsertedAt.current + 1);
        return {
          id: `searchfile-${nextId.current}`,
          file,
          name: file.name,
          size: file.size,
          insertedAt: lastInsertedAt.current,
        };
      },
      buildRejectedError: buildRejectedSearchFilesError,
      checkCombinedSizeForItems: (_combined, newItems) =>
        checkCombinedUploadSize(
          baselineSearchFiles([...stateRef.current.files, ...newItems], stateRef.current.history),
        ),
    });

    if (batch.kind === 'rejected') {
      if (batch.focusResult) pendingFocus.current = 'result';
      setHandoffState(batch.handoffState);
      dispatch({ type: 'setValidationError', error: batch.error });
      return;
    }

    if (focus && batch.focusWhenEmpty) pendingFocus.current = focus;
    const nextFileRevision = stateRef.current.fileRevision + 1;
    setHandoffState(batch.handoffState);
    const prevDocFilterId = stateRef.current.docFilterId;
    const nextFiles = [...stateRef.current.files, ...batch.newItems];
    expiredRebuildRef.current = null;
    resetSubViews();
    setActiveTab('results');
    dispatch({ type: 'mergeFiles', items: batch.newItems, skippedNotice: batch.skippedNotice });
    // Keep each new document on this PC as its own version; a failure leaves
    // this screen's copy in place and shows a short notice.
    storeInHistory(batch.newItems);
    buildIndexForFiles(nextFiles, nextFileRevision, { preferredDocFilterId: prevDocFilterId }).catch(
      () => undefined,
    );
  };

  useEffect(() => {
    if (!incomingHandoff || incomingHandoff.id === consumedHandoffId.current) return;
    consumedHandoffId.current = incomingHandoff.id;
    onConsumeHandoff?.(incomingHandoff.id);
    addFiles(incomingHandoff.files, 'result', { fromHandoff: true });
  }, [incomingHandoff, onConsumeHandoff]);

  const handleHandoffOffer = (offer: HandoffOffer) => {
    if (!onHandoffFiles || offer.files.length === 0) return;
    if (onHandoffFiles(offer.targetTab, offer.files) === false) return;
    const { nextState, action } = planHandoffFollowup(
      handoffState,
      offer.targetTab,
      buildRejectedSearchFilesError,
      stateRef.current.files.length > 0,
    );
    setHandoffState(nextState);
    switch (action.type) {
      case 'updateSkipped':
        dispatch({ type: 'setSkippedNotice', notice: action.notice });
        break;
      case 'updateError':
        dispatch({ type: 'setValidationError', error: action.notice });
        break;
      case 'dismissSkipped':
        dispatch({ type: 'dismissSkippedNotice' });
        break;
      case 'dismissNotice':
        dispatch({ type: 'dismissNoticeError' });
        break;
      case 'dismissValidationError':
        dispatch({ type: 'dismissValidationError' });
        break;
      case 'clearAll':
        manualDateOverridesRef.current.clear();
        dispatch({ type: 'clearAll' });
        break;
    }
  };

  /** [빼기] in the list. A stored version stays in this PC's history, and the list says so. */
  const handleRemoveVersion = (id: string) => {
    const file = stateRef.current.files.find((item) => item.id === id);
    if (file?.serverVersionId !== undefined) {
      setLiveMessage(announceFor({ kind: 'removed', name: file.name }));
    }
    removeFiles([id]);
  };

  /** Takes files off the screen and builds the index once for those that stay. */
  const removeFiles = (ids: readonly string[]) => {
    if (ids.length === 0) return;
    setHandoffState(null);
    const removing = new Set(ids);
    const remaining = stateRef.current.files.filter((f) => !removing.has(f.id));
    const prevDocFilterId = stateRef.current.docFilterId;
    expiredRebuildRef.current = null;
    resetSubViews();
    setActiveTab('results');

    if (remaining.length === 0) {
      buildController.current?.abort();
      searchController.current?.abort();
      manualDateOverridesRef.current.clear();
      setLastSearchedSettings(null);
      setEvidenceOpen(false);
      pendingFocus.current = 'start';
      for (const id of ids) dispatchSynced({ type: 'removeFile', id });
      return;
    }

    for (const id of ids) dispatchSynced({ type: 'removeFile', id });
    // Each removal moves the revision on; the build belongs to the last one.
    void buildIndexForFiles(remaining, stateRef.current.fileRevision, {
      preferredDocFilterId: prevDocFilterId,
    });
  };

  const executeSearch = async (
    queryText: string,
    docIdOverride?: string,
    options: {
      preserveTab?: boolean;
      forceReadyIndex?: DocIndexBuildResult;
      forceFileRevision?: number;
    } = {},
  ) => {
    const cur = stateRef.current;
    const trimmed = queryText.trim();
    const activeIndex = options.forceReadyIndex ?? cur.index;
    const activeFileRev = options.forceFileRevision ?? cur.fileRevision;
    const ready = options.forceReadyIndex ? activeFileRev === cur.fileRevision : canSearch(cur);
    if (!trimmed || !ready || !activeIndex) return;

    if (cur.settings.reranker === 'onnx' && cur.settings.rerankerModel.trim() === '') {
      searchSeq.current += 1;
      searchController.current?.abort();
      dispatch({ type: 'setQuery', query: trimmed });
      setModelPathError(settingsCopy.rerankerModel.missingError);
      setSettingsOpen(true);
      dispatch({
        type: 'searchFailed',
        error: new AppError({
          kind: 'request',
          ...searchErrorCopy.missingRerankerModel,
        }),
        fileRevision: activeFileRev,
        now: Date.now(),
        beforeRequest: true,
      });
      return;
    }
    setModelPathError(null);

    const startFileRev = activeFileRev;
    const attemptedIndexId = activeIndex.indexId;
    const mySeq = ++searchSeq.current;
    let settled = false;
    searchController.current?.abort();
    const controller = new AbortController();
    searchController.current = controller;
    const effectiveDocId = docIdOverride ?? cur.docFilterId;

    dispatch({ type: 'startSearch', query: trimmed, now: Date.now() });

    const runWithIndexId = async (indexId: string) => {
      const latest = stateRef.current;
      const pack = await queryDocIndex(
        {
          index_id: indexId,
          query: trimmed,
          top_k: latest.settings.topK,
          doc_id: effectiveDocId || null,
          reranker: latest.settings.reranker,
          reranker_model:
            latest.settings.reranker === 'onnx'
              ? latest.settings.rerankerModel.trim() || null
              : null,
          synonyms: latest.settings.synonyms.trim() || null,
        },
        { signal: controller.signal },
      );
      if (mySeq !== searchSeq.current) {
        settled = true;
        return;
      }
      if (stateRef.current.fileRevision !== startFileRev) {
        settled = true;
        dispatch({ type: 'cancelSearch', now: Date.now() });
        return;
      }
      settled = true;
      setLastSearchedSettings({ ...latest.settings });
      dispatch({
        type: 'searchSucceeded',
        result: pack,
        fileRevision: startFileRev,
        now: Date.now(),
      });
      if (!options.preserveTab) setActiveTab('results');
    };

    try {
      await runWithIndexId(attemptedIndexId);
    } catch (error) {
      if (controller.signal.aborted || (isAppError(error) && error.kind === 'aborted')) return;
      if (isAppError(error) && error.kind === 'expired') {
        const rebuilt = await rebuildAfterExpired(startFileRev, attemptedIndexId);
        if (controller.signal.aborted || mySeq !== searchSeq.current) {
          settled = true;
          return;
        }
        if (!rebuilt) {
          settled = true;
          dispatch({ type: 'cancelSearch', now: Date.now() });
          return;
        }
        try {
          await runWithIndexId(rebuilt.indexId);
          return;
        } catch (retryError) {
          if (controller.signal.aborted || (isAppError(retryError) && retryError.kind === 'aborted')) {
            return;
          }
          settled = true;
          const retryAppErr = toAppError(retryError);
          if (retryAppErr.what === searchErrorCopy.missingRerankerModel.what) {
            setModelPathError(settingsCopy.rerankerModel.missingError);
            setSettingsOpen(true);
          } else if (retryAppErr.what === searchErrorCopy.rerankerError.what) {
            setModelPathError(null);
            setSettingsOpen(true);
          }
          dispatch({
            type: 'searchFailed',
            error: retryAppErr,
            fileRevision: startFileRev,
            now: Date.now(),
          });
          return;
        }
      }
      settled = true;
      const appErr = toAppError(error);
      if (appErr.what === searchErrorCopy.missingRerankerModel.what) {
        setModelPathError(settingsCopy.rerankerModel.missingError);
        setSettingsOpen(true);
      } else if (appErr.what === searchErrorCopy.rerankerError.what) {
        setModelPathError(null);
        setSettingsOpen(true);
      }
      dispatch({
        type: 'searchFailed',
        error: appErr,
        fileRevision: startFileRev,
        now: Date.now(),
      });
    } finally {
      if (!settled && mySeq === searchSeq.current && !controller.signal.aborted) {
        dispatch({ type: 'cancelSearch', now: Date.now() });
      }
    }
  };

  const loadSection = async (sectionId: string) => {
    const cur = stateRef.current;
    if (!cur.index || isIndexStale(cur)) return;

    const startFileRev = cur.fileRevision;
    const attemptedIndexId = cur.index.indexId;
    const mySeq = ++sectionSeq.current;
    sectionController.current?.abort();
    const controller = new AbortController();
    sectionController.current = controller;
    setSelectedSectionId(sectionId);
    setSectionContent((prev) => (prev?.section.sectionId === sectionId ? prev : null));
    setLoadingSection(true);

    const runRead = async (indexId: string) => {
      const content = await readDocSection(
        { index_id: indexId, section_id: sectionId },
        { signal: controller.signal },
      );
      if (mySeq !== sectionSeq.current || stateRef.current.fileRevision !== startFileRev) return;
      setSectionContent(content);
    };

    try {
      await runRead(attemptedIndexId);
    } catch (error) {
      if (controller.signal.aborted || (isAppError(error) && error.kind === 'aborted')) return;
      if (isAppError(error) && error.kind === 'expired') {
        const rebuilt = await rebuildAfterExpired(startFileRev, attemptedIndexId);
        if (controller.signal.aborted || mySeq !== sectionSeq.current || !rebuilt) return;
        try {
          await runRead(rebuilt.indexId);
          return;
        } catch (retryErr) {
          if (controller.signal.aborted || (isAppError(retryErr) && retryErr.kind === 'aborted')) {
            return;
          }
          dispatch({
            type: 'setNoticeError',
            error: toAppError(retryErr),
            fileRevision: startFileRev,
            now: Date.now(),
          });
          return;
        }
      }
      dispatch({
        type: 'setNoticeError',
        error: toAppError(error),
        fileRevision: startFileRev,
        now: Date.now(),
      });
    } finally {
      if (mySeq === sectionSeq.current) setLoadingSection(false);
    }
  };

  const runTableSql = async (tableUid: string, sql: string) => {
    const cur = stateRef.current;
    if (!cur.index || isIndexStale(cur)) return;

    const startFileRev = cur.fileRevision;
    const attemptedIndexId = cur.index.indexId;
    const mySeq = ++tableSeq.current;
    tableController.current?.abort();
    const controller = new AbortController();
    tableController.current = controller;
    setSelectedTableUid(tableUid);
    setTableError(null);
    setTableResult((prev) => (prev?.tableUid === tableUid ? prev : null));
    setLoadingTable(true);

    const runQuery = async (indexId: string) => {
      const res = await queryDocTableSql(
        { index_id: indexId, table_uid: tableUid, sql: sql.trim() || DEFAULT_TABLE_SQL },
        { signal: controller.signal },
      );
      if (mySeq !== tableSeq.current || stateRef.current.fileRevision !== startFileRev) return;
      setTableError(null);
      setTableResult(res);
    };

    try {
      await runQuery(attemptedIndexId);
    } catch (error) {
      if (controller.signal.aborted || (isAppError(error) && error.kind === 'aborted')) return;
      if (isAppError(error) && error.kind === 'expired') {
        const rebuilt = await rebuildAfterExpired(startFileRev, attemptedIndexId);
        if (controller.signal.aborted || mySeq !== tableSeq.current || !rebuilt) return;
        try {
          await runQuery(rebuilt.indexId);
          return;
        } catch (retryErr) {
          if (controller.signal.aborted || (isAppError(retryErr) && retryErr.kind === 'aborted')) {
            return;
          }
          setTableResult(null);
          setTableError(toAppError(retryErr));
          return;
        }
      }
      setTableResult(null);
      setTableError(toAppError(error));
    } finally {
      if (mySeq === tableSeq.current) setLoadingTable(false);
    }
  };

  const loadProvisions = async (
    docId: string,
    options: {
      keepSelectedId?: string | null;
      silentLoading?: boolean;
      forceIndex?: DocIndexBuildResult;
      forceFileRev?: number;
    } = {},
  ): Promise<DocProvisionsResult | null> => {
    const cur = stateRef.current;
    const activeIndex = options.forceIndex ?? cur.index;
    const startFileRev = options.forceFileRev ?? cur.fileRevision;
    if (!activeIndex || (!options.forceIndex && isIndexStale(cur))) return null;

    const mySeq = ++provisionSeq.current;
    provisionController.current?.abort();
    const controller = new AbortController();
    provisionController.current = controller;
    setActiveProvisionDocId(docId);
    if (!options.silentLoading) {
      setProvisionsError(null);
      setProvisionData((prev) => (prev?.docId === docId ? prev : null));
      setLoadingProvisions(true);
    }

    try {
      const attempt = await runWithExpiredIndexRetry({
        initialIndex: activeIndex,
        fileRevision: startFileRev,
        signal: controller.signal,
        isStaleRun: () => mySeq !== provisionSeq.current,
        rebuildAfterExpired,
        run: (idx) => fetchDocProvisions({ index_id: idx.indexId, doc_id: docId }, { signal: controller.signal }),
      });
      if (!attempt || mySeq !== provisionSeq.current || stateRef.current.fileRevision !== startFileRev) {
        return null;
      }
      setProvisionsError(null);
      setProvisionData(attempt.value);
      setSelectedProvisionId((prev) =>
        pickNextProvisionId(attempt.value, options.keepSelectedId ?? prev),
      );
      return attempt.value;
    } catch (error) {
      if (isAbortedFailure(controller.signal, error)) return null;
      setProvisionsError(toAppError(error));
      return null;
    } finally {
      if (mySeq === provisionSeq.current) setLoadingProvisions(false);
    }
  };

  const handleSaveProvisionDates = async (
    provisionId: string,
    patch: Pick<ProvisionDateEditRequest, 'start_date' | 'end_date'>,
    intent: 'save' | 'resetStart' | 'resetEnd',
  ) => {
    const cur = stateRef.current;
    const activeDocId = provisionData?.docId ?? provisionDocId;
    if (!cur.index || isIndexStale(cur) || !activeDocId) return;

    const startFileRev = cur.fileRevision;
    const myEditSeq = ++provisionEditSeq.current;
    provisionEditController.current?.abort();
    const controller = new AbortController();
    provisionEditController.current = controller;
    setSavingProvisionDocId(activeDocId);
    setProvisionDateFeedback(null);

    try {
      const attempt = await runWithExpiredIndexRetry({
        initialIndex: cur.index,
        fileRevision: startFileRev,
        signal: controller.signal,
        isStaleRun: () => myEditSeq !== provisionEditSeq.current,
        rebuildAfterExpired,
        run: (idx) =>
          updateProvisionDates(
            { index_id: idx.indexId, provision_id: provisionId, ...patch },
            { signal: controller.signal },
          ),
      });
      if (
        !attempt ||
        !isActiveRevisionRun(myEditSeq, provisionEditSeq.current, startFileRev, stateRef.current.fileRevision)
      ) {
        return;
      }

      const edited = attempt.value;
      dispatch({
        type: 'updateDownloadToken',
        downloadToken: edited.downloadToken,
        fileRevision: startFileRev,
      });
      manualDateOverridesRef.current = updateSavedDateOverrides(
        manualDateOverridesRef.current,
        activeDocId,
        edited.provision,
      );
      rememberEdits(stateRef.current.index, stateRef.current.docType);

      if (provisionDocIdRef.current !== activeDocId) return;
      setProvisionData((prev) => patchDocProvisionsIfMatching(prev, activeDocId, edited.provision));

      const refreshed = await loadProvisions(activeDocId, {
        keepSelectedId: edited.provision.provisionId,
        silentLoading: true,
        forceIndex: attempt.usedIndex,
        forceFileRev: startFileRev,
      });
      const stillCurrent =
        isActiveRevisionRun(myEditSeq, provisionEditSeq.current, startFileRev, stateRef.current.fileRevision) &&
        provisionDocIdRef.current === activeDocId;
      if (!stillCurrent) return;

      const outcome = resolveProvisionEditOutcomeFeedback(refreshed, edited.downloadError, intent);
      if (outcome.clearProvisionsError) setProvisionsError(null);
      pushProvisionDateFeedback(outcome.text, outcome.tone);
    } catch (error) {
      if (isAbortedFailure(controller.signal, error) || myEditSeq !== provisionEditSeq.current) return;
      if (provisionDocIdRef.current !== activeDocId) return;
      pushProvisionDateFeedback(formatProvisionSaveError(error), 'error');
    } finally {
      if (myEditSeq === provisionEditSeq.current) setSavingProvisionDocId(null);
    }
  };

  const syncActiveSubView = (tab: SearchSubTabId, docId: string, resetExisting: boolean) => {
    const cur = stateRef.current;
    if (!cur.index || isIndexStale(cur)) return;

    if (tab === 'outline') {
      const targetSectionId = resolveTargetSectionId(
        cur.index,
        docId,
        selectedSectionId,
        Boolean(sectionContent),
        resetExisting,
      );
      if (targetSectionId) void loadSection(targetSectionId);
    } else if (tab === 'tables') {
      const targetTableUid = resolveTargetTableUid(
        cur.index,
        docId,
        selectedTableUid,
        Boolean(tableResult || tableError),
        resetExisting,
      );
      if (targetTableUid) {
        setTableSql('');
        void runTableSql(targetTableUid, DEFAULT_TABLE_SQL);
      }
    } else if (tab === 'provisions') {
      const targetDocId = resolveTargetProvisionDocId(
        cur.index,
        docId,
        provisionDocId,
        provisionData?.docId ?? null,
        resetExisting,
      );
      if (targetDocId) {
        setProvisionDateFeedback(null);
        void loadProvisions(targetDocId);
      }
    }
  };

  const handleOpenProvisions = (docId: string) => {
    setProvisionDateFeedback(null);
    setActiveTab('provisions');
    void loadProvisions(docId);
  };

  const handleTabChange = (tab: SearchSubTabId) => {
    setActiveTab(tab);
    syncActiveSubView(tab, stateRef.current.docFilterId, false);
  };

  const handleDocFilterChange = (docId: string) => {
    const cur = stateRef.current;
    if (docId === cur.docFilterId) return;
    docFilterSeq.current += 1;
    const shouldRerun = shouldRerunSearchOnScopeChange(cur);
    const rerunQuery = cur.query;

    searchSeq.current += 1;
    searchController.current?.abort();
    dispatch({ type: 'setDocFilter', docId });
    resetSubViews();
    syncActiveSubView(activeTab, docId, true);
    if (shouldRerun) {
      void executeSearch(rerunQuery, docId, { preserveTab: true });
    }
  };

  const renderFileRevision = state.fileRevision;
  const view = deriveSearchTabViewState({
    state,
    activeTab,
    sectionContent,
    selectedSectionId,
    selectedTableUid,
    tableResult,
    provisionDocId,
    provisionData,
    selectedProvisionId,
    savingProvisionDocId,
  });
  const hasUnappliedSettings = hasUnappliedSearchSettings(state, view.stale, lastSearchedSettings);

  useEffect(() => {
    if (appliedMemoryReset.current === memoryResetVersion) return;
    appliedMemoryReset.current = memoryResetVersion;
    setModelPathError(null);
    dispatch({ type: 'setSettings', patch: DEFAULT_SEARCH_SETTINGS });
  }, [memoryResetVersion]);

  const updateSearchSettings = (patch: Partial<SearchSettings>) => {
    saveRememberedSearchSettings(patch);
    if (
      patch.reranker === 'none' ||
      (patch.rerankerModel !== undefined && patch.rerankerModel.trim() !== '')
    ) {
      setModelPathError(null);
    }
    dispatch({ type: 'setSettings', patch });
  };

  const handleDocTypeChange = (docType: DocumentTypeSelection) => {
    const cur = stateRef.current;
    if (docType === cur.docType) return;
    if (docType === 'auto') {
      saveSearchVersionEdits(
        withoutDocType(baselineSearchFiles(cur.files, cur.history), loadSearchVersionEdits()),
      );
    }
    const action: SearchAction = { type: 'setDocType', docType };
    stateRef.current = searchReducer(cur, action);
    dispatch(action);
    if (cur.files.length === 0) return;

    const nextFileRevision = stateRef.current.fileRevision;
    const prevDocFilterId = cur.docFilterId;
    expiredRebuildRef.current = null;
    resetSubViews();
    setActiveTab('results');
    void buildIndexForFiles(cur.files, nextFileRevision, {
      preferredDocFilterId: prevDocFilterId,
      docType,
    });
  };

  const handleSwitchToFastSearch = () => {
    updateSearchSettings({ reranker: 'none' });
    dispatch({ type: 'dismissNoticeError' });
  };

  const handleReSearch = () => void executeSearch(state.query || queryInput);

  const settingsPanel = (
    <SettingsPanel
      settings={state.settings}
      onChange={updateSearchSettings}
      docType={state.docType}
      onDocTypeChange={handleDocTypeChange}
      isExpanded={settingsOpen}
      onExpandedChange={setSettingsOpen}
      disabled={state.buildPhase === 'building'}
      modelPathError={modelPathError}
      onSwitchToFastSearch={handleSwitchToFastSearch}
      hasUnappliedChanges={hasUnappliedSettings}
      onReSearch={handleReSearch}
    />
  );

  const activeHandoff = resolveActiveHandoff(handoffState, {
    error: state.error,
    noticeError: state.noticeError,
    skippedFilesNotice: state.skippedFilesNotice,
  });

  const handleOpenTableFromPanel = (tableUid: string) => {
    const cur = stateRef.current;
    const target = cur.index?.tables.find((t) => t.tableUid === tableUid);
    if (cur.docFilterId && target && target.docId !== cur.docFilterId) {
      const shouldRerun = shouldRerunSearchOnScopeChange(cur);
      const rerunQuery = cur.query;
      searchSeq.current += 1;
      searchController.current?.abort();
      dispatch({ type: 'setDocFilter', docId: target.docId });
      resetSubViews();
      setActiveTab('tables');
      setTableSql('');
      void runTableSql(tableUid, DEFAULT_TABLE_SQL);
      if (shouldRerun) {
        void executeSearch(rerunQuery, target.docId, { preserveTab: true });
      }
      return;
    }
    setActiveTab('tables');
    setTableError(null);
    setTableSql('');
    void runTableSql(tableUid, DEFAULT_TABLE_SQL);
  };

  const handleDismissNotice = () => {
    if (handoffState?.source === 'notice') setHandoffState(null);
    dispatch({ type: 'dismissNoticeError' });
  };

  const handleDismissSkippedNotice = () => {
    if (handoffState?.source === 'skipped') setHandoffState(null);
    dispatch({ type: 'dismissSkippedNotice' });
  };

  const handleSelectHit = (sectionId: string) => {
    dispatch({ type: 'selectHit', sectionId });
    setEvidenceOpen(true);
  };

  const handleSelectTable = (tableUid: string) => {
    setTableError(null);
    setTableSql('');
    void runTableSql(tableUid, DEFAULT_TABLE_SQL);
  };

  const handleRunTableSql = (sql?: string) => {
    const targetUid = view.selectedTable?.tableUid;
    if (targetUid) void runTableSql(targetUid, sql ?? tableSql);
  };

  const handleResetTable = () => {
    const targetUid = view.selectedTable?.tableUid;
    setTableSql('');
    if (targetUid) void runTableSql(targetUid, DEFAULT_TABLE_SQL);
  };

  const handleSelectProvisionDoc = (docId: string) => {
    setProvisionDateFeedback(null);
    void loadProvisions(docId);
  };

  const handleRetryProvisions = () => {
    const targetDoc = provisionDocId ?? view.provisionDocs[0]?.docId;
    if (targetDoc) void loadProvisions(targetDoc);
  };

  const handleSelectProvision = (id: string) => {
    setProvisionDateFeedback(null);
    setSelectedProvisionId(id);
  };

  const activeProvisionDocForList =
    view.effectiveSubTab === 'provisions' ? provisionDocId : null;
  const handoffHandler = onHandoffFiles ? handleHandoffOffer : undefined;

  return (
    <div
      ref={rootRef}
      className={styles.root}
      onFocus={(event) => {
        lastFocused.current = event.target;
      }}
    >
      <StepIndicator current={stepFor(state)} />

      {view.showWorkspace ? (
        <Workspace
          evidenceOpen={evidenceOpen}
          onEvidenceOpenChange={setEvidenceOpen}
          evidenceToggleLabel={view.hasEvidencePrimaryAction ? evidenceCopy.showWithCopy : undefined}
          list={
            <DocumentList
              fileList={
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
                  disabled={state.buildPhase === 'building'}
                  copy={fileHistoryListCopy}
                />
              }
              historyNotice={state.historyNotice}
              onDismissHistoryNotice={() => dispatch({ type: 'dismissHistoryNotice' })}
              onFiles={(files) => addFiles(files)}
              index={state.index}
              docFilterId={state.docFilterId}
              onDocFilterChange={handleDocFilterChange}
              selectedDocType={state.indexedDocType}
              activeProvisionDocId={activeProvisionDocForList}
              onOpenProvisions={handleOpenProvisions}
              settings={settingsPanel}
              disabled={state.buildPhase === 'building'}
            />
          }
          result={
            <ResultPanel
              headingRef={resultHeading}
              buildPhase={state.buildPhase}
              isStale={view.stale}
              hasFiles={state.files.length > 0}
              index={state.index}
              docFilterId={state.docFilterId}
              error={state.error}
              noticeError={state.noticeError}
              onDismissNotice={handleDismissNotice}
              skippedFilesNotice={state.skippedFilesNotice}
              onDismissSkippedNotice={handleDismissSkippedNotice}
              handoffOffers={activeHandoff.offers}
              handoffSource={activeHandoff.source}
              onHandoff={handoffHandler}
              onPickOther={(files) => addFiles(files, 'result')}
              onRetryBuild={() => void buildIndexForFiles(state.files, state.fileRevision)}
              queryInput={queryInput}
              onQueryInputChange={(val) => setQueryInput(val)}
              onSubmitSearch={() => void executeSearch(queryInput)}
              searching={state.searching}
              searchResult={state.searchResult}
              partitionedHits={state.partitionedHits}
              selectedHitId={state.selectedHitId}
              onSelectHit={handleSelectHit}
              activeTab={view.effectiveSubTab}
              onTabChange={handleTabChange}
              selectedSectionId={selectedSectionId}
              sectionContent={view.matchedSectionContent}
              loadingSection={loadingSection}
              onSelectSection={(sectionId) => void loadSection(sectionId)}
              selectedTableUid={view.selectedTable?.tableUid ?? null}
              tableSql={tableSql}
              onTableSqlChange={setTableSql}
              tableResult={view.matchedTableResult}
              tableError={tableError}
              loadingTable={loadingTable}
              onSelectTable={handleSelectTable}
              onOpenTable={handleOpenTableFromPanel}
              onRunTableSql={handleRunTableSql}
              onResetTable={handleResetTable}
              selectedProvisionDocId={provisionDocId}
              onSelectProvisionDoc={handleSelectProvisionDoc}
              provisionData={provisionData}
              loadingProvisions={loadingProvisions}
              provisionsError={provisionsError}
              onRetryProvisions={handleRetryProvisions}
              selectedProvisionId={view.selectedProvision?.provisionId ?? selectedProvisionId}
              onSelectProvision={handleSelectProvision}
              savingProvisionDates={view.savingActiveProvisionDates}
              provisionDateFeedback={provisionDateFeedback}
              onSaveProvisionDates={(id, patch, intent) =>
                void handleSaveProvisionDates(id, patch, intent)
              }
              onCopied={() =>
                dispatch({ type: 'markCopied', fileRevision: renderFileRevision })
              }
              hasEvidencePrimaryAction={view.hasEvidencePrimaryAction}
            />
          }
          evidence={
            view.showEvidence ? (
              <EvidencePanel
                index={state.index}
                error={state.error}
                fileRevision={renderFileRevision}
                activeTab={view.effectiveSubTab}
                searchResult={state.searchResult}
                selectedHit={view.selectedHit}
                sectionContent={view.matchedSectionContent}
                selectedTable={view.selectedTable}
                selectedProvision={view.selectedProvision}
                selectedProvisionDocName={view.selectedProvisionDocName}
                provisionVersions={view.provisionVersions}
                onCopied={(copiedFileRev) =>
                  dispatch({ type: 'markCopied', fileRevision: copiedFileRev })
                }
              />
            ) : null
          }
          exportBar={undefined}
          status={undefined}
        />
      ) : (
        <StartScreen
          headingRef={startHeading}
          onFiles={(files) => addFiles(files, 'result')}
          samples={samplesByTab.search}
          copy={startCopy}
          problem={brokenList}
          settings={settingsPanel}
        />
      )}

      <div ref={(node) => { statusRef.current = node; }} className={styles.status} data-tab-status>
        <StatusBar
          message={view.status.message}
          tone={view.status.tone}
          startedAt={view.status.startedAt}
          endedAt={view.status.endedAt}
        />
      </div>
    </div>
  );
}
