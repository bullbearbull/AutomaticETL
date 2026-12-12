import { useEffect, useLayoutEffect, useReducer, useRef, useState } from 'react';
import type { TabProps } from '../../app/TabContent.tsx';
import { StartScreen, StatusBar, StepIndicator, Workspace, activityStatus, type AppTabStatus } from '../../components/index.ts';
import { AppError, isAppError, toAppError } from '../../lib/errors.ts';
import { readFileAsBase64 } from '../../lib/files.ts';
import { searchHolds } from '../../lib/leaveGuard.ts';
import {
  planHandoffFollowup,
  prepareTabUploadBatch,
  resolveActiveHandoff,
  type HandoffOffer,
  type HandoffState,
} from '../../lib/tabFormats.ts';
import { useTabFocusRestore, type TabFocusTarget } from '../../lib/useTabFocusRestore.ts';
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
import { provisionCopy, searchErrorCopy, settingsCopy, startCopy } from './copy.ts';
import { DocumentList } from './DocumentList.tsx';
import { EvidencePanel } from './EvidencePanel.tsx';
import {
  baseFileName,
  buildRejectedSearchFilesError,
  checkCombinedUploadSize,
  checkSearchFile,
} from './formats.ts';
import { partitionHitsByRelevance } from './highlight.ts';
import type { ProvisionDateFeedback } from './ProvisionTreePanel.tsx';
import {
  collectVersionTimestamps,
  indexProvisionsById,
  patchProvisionInResult,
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
  const [tableSql, setTableSql] = useState(DEFAULT_TABLE_SQL);
  const [tableResult, setTableResult] = useState<DocTableQueryResult | null>(null);
  const [tableError, setTableError] = useState<AppError | null>(null);
  const [loadingTable, setLoadingTable] = useState(false);
  const [provisionDocId, setProvisionDocId] = useState<string | null>(null);
  const [provisionData, setProvisionData] = useState<DocProvisionsResult | null>(null);
  const [loadingProvisions, setLoadingProvisions] = useState(false);
  const [provisionsError, setProvisionsError] = useState<AppError | null>(null);
  const [selectedProvisionId, setSelectedProvisionId] = useState<string | null>(null);
  const [savingProvisionDates, setSavingProvisionDates] = useState(false);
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

  // App asks for the leave confirmation while this tab holds a file or a result.
  useEffect(() => {
    onHoldsChange?.(searchHolds(state));
  }, [onHoldsChange, state.files.length, state.index]);

  const onUploadFilesChangeRef = useRef(onUploadFilesChange);
  onUploadFilesChangeRef.current = onUploadFilesChange;
  useEffect(() => {
    onUploadFilesChangeRef.current?.(state.files.map((f) => ({ name: f.name, size: f.size })));
  }, [state.files]);

  useEffect(() => {
    const busy = state.buildPhase === 'building' || state.searching;
    const hasErr = state.error !== null || state.lastSearchFailed || state.buildPhase === 'error';
    const done = state.index !== null;
    const activity: AppTabStatus = activityStatus(busy, hasErr, done);
    onActivityChange?.(activity);
  }, [onActivityChange, state.buildPhase, state.searching, state.error, state.lastSearchFailed, state.index]);

  useEffect(
    () => () => {
      buildController.current?.abort();
      searchController.current?.abort();
      sectionController.current?.abort();
      tableController.current?.abort();
      provisionController.current?.abort();
      provisionEditController.current?.abort();
    },
    [],
  );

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
    setTableSql(DEFAULT_TABLE_SQL);
    setTableResult(null);
    setTableError(null);
    setLoadingTable(false);
    setProvisionDocId(null);
    setProvisionData(null);
    setLoadingProvisions(false);
    setProvisionsError(null);
    setSelectedProvisionId(null);
    setSavingProvisionDates(false);
    setProvisionDateFeedback(null);
  };

  const pushProvisionDateFeedback = (text: string, tone: ProvisionDateFeedback['tone']) => {
    provisionFeedbackSeq.current += 1;
    setProvisionDateFeedback({ text, tone, seq: provisionFeedbackSeq.current });
  };

  const buildIndexForFiles = async (
    items: readonly SearchFileItem[],
    fileRevision: number,
    options: {
      abortInFlightSubRequests?: boolean;
      preferredDocFilterId?: string;
      docType?: DocumentTypeSelection;
    } = {},
  ): Promise<DocIndexBuildResult | null> => {
    if (items.length === 0) return null;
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
      const encoded = await Promise.all(
        items.map(async (item) => ({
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
      dispatch({
        type: 'buildSucceeded',
        result: built,
        fileRevision,
        docType: effectiveDocType,
        now: Date.now(),
      });
      const filterChangedDuringBuild = docFilterSeq.current !== buildStartFilterSeq;
      const candidateFilter = filterChangedDuringBuild
        ? stateRef.current.docFilterId
        : (options.preferredDocFilterId ?? stateRef.current.docFilterId);
      const nextFilter =
        candidateFilter && built.documents.some((d) => d.docId === candidateFilter)
          ? candidateFilter
          : '';
      if (nextFilter && nextFilter !== stateRef.current.docFilterId) {
        dispatch({ type: 'setDocFilter', docId: nextFilter });
      }
      if (options.abortInFlightSubRequests !== false && stateRef.current.query.trim() !== '') {
        const activeQuery = stateRef.current.query.trim();
        void executeSearch(activeQuery, nextFilter, {
          preserveTab: true,
          forceReadyIndex: built,
          forceFileRevision: fileRevision,
        });
      }
      return built;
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

  const consumedHandoffId = useRef<number | null>(null);
  const addFiles = (
    incoming: File[],
    focus?: FocusTarget,
    options?: { fromHandoff?: boolean },
  ) => {
    if (incoming.length === 0) return;

    const batch = prepareTabUploadBatch(incoming, stateRef.current.files, {
      currentTab: 'search',
      hasActiveResult: Boolean(stateRef.current.index),
      fromHandoff: Boolean(options?.fromHandoff),
      validateFile: checkSearchFile,
      createItem: (file): SearchFileItem => {
        nextId.current += 1;
        return { id: `searchfile-${nextId.current}`, file, name: file.name, size: file.size };
      },
      buildRejectedError: buildRejectedSearchFilesError,
      checkCombinedSize: checkCombinedUploadSize,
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
    expiredRebuildRef.current = null;
    resetSubViews();
    setActiveTab('results');
    dispatch({ type: 'mergeFiles', items: batch.newItems, skippedNotice: batch.skippedNotice });
    buildIndexForFiles(batch.combined, nextFileRevision, { preferredDocFilterId: prevDocFilterId }).catch(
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
        dispatch({ type: 'clearAll' });
        break;
    }
  };

  const removeFile = (id: string) => {
    setHandoffState(null);
    const remaining = stateRef.current.files.filter((f) => f.id !== id);
    const nextFileRevision = stateRef.current.fileRevision + 1;
    const prevDocFilterId = stateRef.current.docFilterId;
    expiredRebuildRef.current = null;
    resetSubViews();
    setActiveTab('results');

    if (remaining.length === 0) {
      buildController.current?.abort();
      searchController.current?.abort();
      setLastSearchedSettings(null);
      setEvidenceOpen(false);
      pendingFocus.current = 'start';
      dispatch({ type: 'removeFile', id });
      return;
    }

    dispatch({ type: 'removeFile', id });
    void buildIndexForFiles(remaining, nextFileRevision, { preferredDocFilterId: prevDocFilterId });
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
    setProvisionDocId(docId);
    if (!options.silentLoading) {
      setProvisionsError(null);
      setProvisionData((prev) => (prev?.docId === docId ? prev : null));
      setLoadingProvisions(true);
    }

    const runFetch = async (indexId: string): Promise<DocProvisionsResult> => {
      const result = await fetchDocProvisions(
        { index_id: indexId, doc_id: docId },
        { signal: controller.signal },
      );
      if (mySeq !== provisionSeq.current || stateRef.current.fileRevision !== startFileRev) {
        return result;
      }
      setProvisionsError(null);
      setProvisionData(result);
      setSelectedProvisionId((prev) => {
        const preferred = options.keepSelectedId ?? prev;
        if (preferred && result.provisions.some((item) => item.provisionId === preferred)) {
          return preferred;
        }
        return result.tree[0]?.provisionId ?? result.provisions[0]?.provisionId ?? null;
      });
      return result;
    };

    try {
      return await runFetch(activeIndex.indexId);
    } catch (error) {
      if (controller.signal.aborted || (isAppError(error) && error.kind === 'aborted')) {
        return null;
      }
      if (isAppError(error) && error.kind === 'expired') {
        const rebuilt = await rebuildAfterExpired(startFileRev, activeIndex.indexId);
        if (controller.signal.aborted || mySeq !== provisionSeq.current || !rebuilt) return null;
        try {
          return await runFetch(rebuilt.indexId);
        } catch (retryErr) {
          if (controller.signal.aborted || (isAppError(retryErr) && retryErr.kind === 'aborted')) {
            return null;
          }
          setProvisionsError(toAppError(retryErr));
          return null;
        }
      }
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
    if (!cur.index || isIndexStale(cur)) return;

    const startFileRev = cur.fileRevision;
    const activeDocId = provisionData?.docId ?? provisionDocId;
    if (!activeDocId) return;

    let activeIndex = cur.index;
    const myEditSeq = ++provisionEditSeq.current;
    provisionEditController.current?.abort();
    const controller = new AbortController();
    provisionEditController.current = controller;
    setSavingProvisionDates(true);
    setProvisionDateFeedback(null);

    const runEdit = async (indexObj: DocIndexBuildResult) => {
      activeIndex = indexObj;
      return updateProvisionDates(
        {
          index_id: indexObj.indexId,
          provision_id: provisionId,
          ...patch,
        },
        { signal: controller.signal },
      );
    };

    try {
      let edited;
      try {
        edited = await runEdit(cur.index);
      } catch (error) {
        if (controller.signal.aborted || (isAppError(error) && error.kind === 'aborted')) return;
        if (isAppError(error) && error.kind === 'expired') {
          const rebuilt = await rebuildAfterExpired(startFileRev, cur.index.indexId);
          if (controller.signal.aborted || myEditSeq !== provisionEditSeq.current || !rebuilt) {
            return;
          }
          edited = await runEdit(rebuilt);
        } else {
          throw error;
        }
      }

      if (myEditSeq !== provisionEditSeq.current || stateRef.current.fileRevision !== startFileRev) {
        return;
      }

      dispatch({
        type: 'updateDownloadToken',
        downloadToken: edited.downloadToken,
        fileRevision: startFileRev,
      });
      setProvisionData((prev) => (prev ? patchProvisionInResult(prev, edited.provision) : prev));

      const refreshed = await loadProvisions(activeDocId, {
        keepSelectedId: edited.provision.provisionId,
        silentLoading: true,
        forceIndex: activeIndex,
        forceFileRev: startFileRev,
      });
      if (myEditSeq !== provisionEditSeq.current || stateRef.current.fileRevision !== startFileRev) {
        return;
      }
      if (!refreshed) {
        setProvisionsError(null);
        pushProvisionDateFeedback(provisionCopy.dates.refreshFailedWarning, 'warning');
      } else if (edited.downloadError) {
        pushProvisionDateFeedback(provisionCopy.dates.savedWithoutDownload, 'warning');
      } else {
        pushProvisionDateFeedback(
          intent === 'save' ? provisionCopy.dates.saved : provisionCopy.dates.resetDone,
          'ok',
        );
      }
    } catch (error) {
      if (controller.signal.aborted || (isAppError(error) && error.kind === 'aborted')) return;
      if (myEditSeq !== provisionEditSeq.current) return;
      const appErr = toAppError(error);
      pushProvisionDateFeedback(
        appErr.status === 400 ? provisionCopy.dates.errors.serverRejected : appErr.what,
        'error',
      );
    } finally {
      if (myEditSeq === provisionEditSeq.current) setSavingProvisionDates(false);
    }
  };

  const syncActiveSubView = (tab: SearchSubTabId, docId: string, resetExisting: boolean) => {
    const cur = stateRef.current;
    if (!cur.index || isIndexStale(cur)) return;

    if (tab === 'outline') {
      const sections = docId
        ? cur.index.sections.filter((s) => s.docId === docId)
        : cur.index.sections;
      const firstSec = sections[0];
      if (
        firstSec &&
        (resetExisting || !sectionContent || !sections.some((s) => s.sectionId === selectedSectionId))
      ) {
        void loadSection(firstSec.sectionId);
      }
    } else if (tab === 'tables') {
      const tables = docId
        ? cur.index.tables.filter((t) => t.docId === docId)
        : cur.index.tables;
      const firstTbl = tables[0];
      const hasSelectedInScope =
        selectedTableUid !== null && tables.some((t) => t.tableUid === selectedTableUid);
      if (
        firstTbl &&
        (resetExisting || (!tableResult && !tableError) || !hasSelectedInScope)
      ) {
        setTableSql(DEFAULT_TABLE_SQL);
        void runTableSql(firstTbl.tableUid, DEFAULT_TABLE_SQL);
      }
    } else if (tab === 'provisions') {
      const provisionDocs = cur.index.documents.filter((d) => d.docType === 'provision');
      const docScopeIsProvision = Boolean(docId) && provisionDocs.some((d) => d.docId === docId);
      const currentIsProvision =
        provisionDocId !== null && provisionDocs.some((d) => d.docId === provisionDocId);
      let targetDocId: string | null = provisionDocs[0]?.docId ?? null;
      if (docScopeIsProvision) {
        targetDocId = docId;
      } else if (!resetExisting && currentIsProvision) {
        targetDocId = provisionDocId;
      }
      if (
        targetDocId &&
        (resetExisting || !provisionData || provisionData.docId !== targetDocId)
      ) {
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

  const stale = isIndexStale(state);
  const status = statusFor(state);
  const renderFileRevision = state.fileRevision;
  const showWorkspace = state.files.length > 0 || state.index !== null || state.error !== null;
  const hasUnappliedSettings = hasUnappliedSearchSettings(state, stale, lastSearchedSettings);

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
      onSwitchToFastSearch={() => {
        updateSearchSettings({ reranker: 'none' });
        dispatch({ type: 'dismissNoticeError' });
      }}
      hasUnappliedChanges={hasUnappliedSettings}
      onReSearch={() => void executeSearch(state.query || queryInput)}
    />
  );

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
    visibleTables.find((t) => t.tableUid === selectedTableUid) ?? visibleTables[0] ?? null;

  const matchedSectionContent =
    sectionContent && (!selectedSectionId || sectionContent.section.sectionId === selectedSectionId)
      ? sectionContent
      : null;
  const matchedTableResult =
    selectedTable && tableResult?.tableUid === selectedTable.tableUid
      ? tableResult
      : null;

  const provisionDocs = state.index
    ? state.index.documents.filter((d) => d.docType === 'provision')
    : [];
  const effectiveSubTab: SearchSubTabId =
    activeTab === 'provisions' && provisionDocs.length === 0 ? 'results' : activeTab;

  const provisionNodesById = provisionData
    ? indexProvisionsById(provisionData.tree, provisionData.provisions)
    : null;
  const firstProvision = provisionData?.tree[0] ?? provisionData?.provisions[0] ?? null;
  const lookedUpProvision =
    selectedProvisionId && provisionNodesById
      ? provisionNodesById.get(selectedProvisionId)
      : undefined;
  const selectedProvision = lookedUpProvision ?? firstProvision;
  const selectedProvisionDoc = provisionData
    ? state.index?.documents.find((d) => d.docId === provisionData.docId) ?? null
    : null;
  const selectedProvisionDocName = selectedProvisionDoc
    ? baseFileName(selectedProvisionDoc.sourcePath) || selectedProvisionDoc.title
    : null;
  const provisionVersions = provisionData
    ? collectVersionTimestamps(provisionData.provisions)
    : [];

  const activeHandoff = resolveActiveHandoff(handoffState, {
    error: state.error,
    noticeError: state.noticeError,
    skippedFilesNotice: state.skippedFilesNotice,
  });

  const hasEvidencePrimaryAction =
    (effectiveSubTab === 'results' && selectedHit !== null) ||
    (effectiveSubTab === 'outline' && matchedSectionContent !== null) ||
    (effectiveSubTab === 'provisions' && selectedProvision !== null);

  return (
    <div
      ref={rootRef}
      className={styles.root}
      onFocus={(event) => {
        lastFocused.current = event.target;
      }}
    >
      <StepIndicator current={stepFor(state, effectiveSubTab)} />

      {showWorkspace ? (
        <Workspace
          evidenceOpen={evidenceOpen}
          onEvidenceOpenChange={setEvidenceOpen}
          list={
            <DocumentList
              files={state.files}
              onFiles={(files) => addFiles(files)}
              onRemoveFile={removeFile}
              index={state.index}
              docFilterId={state.docFilterId}
              onDocFilterChange={handleDocFilterChange}
              selectedDocType={state.indexedDocType}
              activeProvisionDocId={effectiveSubTab === 'provisions' ? provisionDocId : null}
              onOpenProvisions={handleOpenProvisions}
              settings={settingsPanel}
              disabled={state.buildPhase === 'building'}
            />
          }
          result={
            <ResultPanel
              headingRef={resultHeading}
              buildPhase={state.buildPhase}
              isStale={stale}
              hasFiles={state.files.length > 0}
              index={state.index}
              docFilterId={state.docFilterId}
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
              handoffOffers={activeHandoff.offers}
              handoffSource={activeHandoff.source}
              onHandoff={onHandoffFiles ? handleHandoffOffer : undefined}
              onPickOther={(files) => addFiles(files, 'result')}
              onRetryBuild={() => void buildIndexForFiles(state.files, state.fileRevision)}
              queryInput={queryInput}
              onQueryInputChange={(val) => setQueryInput(val)}
              onSubmitSearch={() => void executeSearch(queryInput)}
              searching={state.searching}
              searchResult={state.searchResult}
              partitionedHits={state.partitionedHits}
              selectedHitId={state.selectedHitId}
              onSelectHit={(sectionId) => {
                dispatch({ type: 'selectHit', sectionId });
                setEvidenceOpen(true);
              }}
              activeTab={effectiveSubTab}
              onTabChange={handleTabChange}
              selectedSectionId={selectedSectionId}
              sectionContent={matchedSectionContent}
              loadingSection={loadingSection}
              onSelectSection={(sectionId) => void loadSection(sectionId)}
              selectedTableUid={selectedTable?.tableUid ?? null}
              tableSql={tableSql}
              onTableSqlChange={setTableSql}
              tableResult={matchedTableResult}
              tableError={tableError}
              loadingTable={loadingTable}
              onSelectTable={(tableUid) => {
                setTableError(null);
                setTableSql(DEFAULT_TABLE_SQL);
                void runTableSql(tableUid, DEFAULT_TABLE_SQL);
              }}
              onOpenTable={(tableUid) => {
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
                  setTableSql(DEFAULT_TABLE_SQL);
                  void runTableSql(tableUid, DEFAULT_TABLE_SQL);
                  if (shouldRerun) {
                    void executeSearch(rerunQuery, target.docId, { preserveTab: true });
                  }
                  return;
                }
                setActiveTab('tables');
                setTableError(null);
                setTableSql(DEFAULT_TABLE_SQL);
                void runTableSql(tableUid, DEFAULT_TABLE_SQL);
              }}
              onRunTableSql={(sql) => {
                const targetUid = selectedTable?.tableUid;
                if (targetUid) void runTableSql(targetUid, sql ?? tableSql);
              }}
              onResetTable={() => {
                const targetUid = selectedTable?.tableUid;
                setTableSql(DEFAULT_TABLE_SQL);
                if (targetUid) void runTableSql(targetUid, DEFAULT_TABLE_SQL);
              }}
              selectedProvisionDocId={provisionDocId}
              onSelectProvisionDoc={(docId) => {
                setProvisionDateFeedback(null);
                void loadProvisions(docId);
              }}
              provisionData={provisionData}
              loadingProvisions={loadingProvisions}
              provisionsError={provisionsError}
              onRetryProvisions={() => {
                const targetDoc = provisionDocId ?? provisionDocs[0]?.docId;
                if (targetDoc) void loadProvisions(targetDoc);
              }}
              selectedProvisionId={selectedProvision?.provisionId ?? selectedProvisionId}
              onSelectProvision={(id) => {
                setProvisionDateFeedback(null);
                setSelectedProvisionId(id);
              }}
              savingProvisionDates={savingProvisionDates}
              provisionDateFeedback={provisionDateFeedback}
              onSaveProvisionDates={(id, patch, intent) =>
                void handleSaveProvisionDates(id, patch, intent)
              }
              onCopied={() =>
                dispatch({ type: 'markCopied', fileRevision: renderFileRevision })
              }
              hasEvidencePrimaryAction={hasEvidencePrimaryAction}
            />
          }
          evidence={
            state.index || state.error ? (
              <EvidencePanel
                index={state.index}
                error={state.error}
                fileRevision={renderFileRevision}
                activeTab={effectiveSubTab}
                searchResult={state.searchResult}
                selectedHit={selectedHit}
                sectionContent={matchedSectionContent}
                selectedTable={selectedTable}
                selectedProvision={selectedProvision}
                selectedProvisionDocName={selectedProvisionDocName}
                provisionVersions={provisionVersions}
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
          copy={startCopy}
          settings={settingsPanel}
        />
      )}

      <div ref={(node) => { statusRef.current = node; }} className={styles.status} data-tab-status>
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
