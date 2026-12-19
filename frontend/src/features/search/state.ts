import type { AppError } from '../../lib/errors.ts';
import { initialHistoryState, type HistoryState } from '../../lib/historyList.ts';
import type {
  DocIndexBuildResult,
  DocumentTypeSelection,
  EvidenceHitInfo,
  RerankerKind,
  SearchEvidencePack,
} from './api.ts';
import { statusText } from './copy.ts';
import { partitionHitsByRelevance } from './highlight.ts';
import {
  baselineChanged,
  baselineSearchFiles,
  mergeRestoredFiles,
  withStoredContent,
  withStoredVersion,
} from './history.ts';

export type StatusTone = 'idle' | 'busy' | 'done' | 'warning' | 'error';
export type StepNumber = 1 | 2 | 3;

/**
 * A document the tab holds. It is also a version in the file history:
 * `insertedAt` (milliseconds) orders the versions of one name, and
 * `serverVersionId` is set once the server kept a copy (or for a version
 * restored from the stored history), so a reload shows it again.
 */
export interface SearchFileItem {
  id: string;
  file: File;
  name: string;
  size: number;
  insertedAt: number;
  serverVersionId?: string;
}

export interface SearchSettings {
  topK: number;
  synonyms: string;
  reranker: RerankerKind;
  rerankerModel: string;
}

export const DEFAULT_SEARCH_SETTINGS: SearchSettings = {
  topK: 5,
  synonyms: '',
  reranker: 'none',
  rerankerModel: '',
};

export const DEFAULT_DOCUMENT_TYPE: DocumentTypeSelection = 'auto';

export type BuildPhase = 'idle' | 'building' | 'ready' | 'error';

export interface SearchState {
  /** Every version on screen; the index gets one baseline per name (`baselineSearchFiles`). */
  files: SearchFileItem[];
  /** The same-name policy and the server pins that pick each name's baseline. */
  history: HistoryState;
  /** Non-blocking banner about keeping documents in the file history. */
  historyNotice: AppError | null;
  settings: SearchSettings;
  docType: DocumentTypeSelection;
  indexedDocType: DocumentTypeSelection | null;
  index: DocIndexBuildResult | null;
  buildPhase: BuildPhase;
  /** Monotonic revision bumped whenever `files` change. */
  fileRevision: number;
  /** The `fileRevision` that built `index`, or null when no index matches. */
  indexedFileRevision: number | null;
  /** Blocking error shown when no built index is available. */
  error: AppError | null;
  /** Blocking error/phase/timestamps captured before a validation error temporarily overlaid `error`. */
  errorBeforeValidation: {
    error: AppError | null;
    buildPhase: BuildPhase;
    startedAt: number | null;
    endedAt: number | null;
  } | null;
  /** Non-blocking banner shown while keeping the previous index visible. */
  noticeError: AppError | null;
  /** True when the latest search request itself failed (not a build, table or validation notice). */
  lastSearchFailed: boolean;
  /** Non-blocking banner for files skipped out of a mixed upload; persists across build. */
  skippedFilesNotice: AppError | null;
  /** Empty string searches all indexed documents; otherwise restricts to one `docId`. */
  docFilterId: string;
  query: string;
  searching: boolean;
  searchResult: SearchEvidencePack | null;
  partitionedHits: { primary: EvidenceHitInfo[]; lowRelevance: EvidenceHitInfo[] } | null;
  selectedHitId: string | null;
  /** True after [찾은 부분 복사하기] or table copy succeeded for the active revision. */
  copied: boolean;
  startedAt: number | null;
  endedAt: number | null;
}

export const initialSearchState: SearchState = {
  files: [],
  history: initialHistoryState,
  historyNotice: null,
  settings: DEFAULT_SEARCH_SETTINGS,
  docType: DEFAULT_DOCUMENT_TYPE,
  indexedDocType: null,
  index: null,
  buildPhase: 'idle',
  fileRevision: 0,
  indexedFileRevision: null,
  error: null,
  errorBeforeValidation: null,
  noticeError: null,
  lastSearchFailed: false,
  skippedFilesNotice: null,
  docFilterId: '',
  query: '',
  searching: false,
  searchResult: null,
  partitionedHits: null,
  selectedHitId: null,
  copied: false,
  startedAt: null,
  endedAt: null,
};

export type SearchAction =
  | { type: 'mergeFiles'; items: SearchFileItem[]; skippedNotice?: AppError | null }
  | { type: 'removeFile'; id: string }
  | { type: 'restoreHistory'; items: SearchFileItem[]; history: HistoryState }
  | { type: 'historySaved'; id: string; versionId: string }
  | { type: 'historyContent'; id: string; file: File }
  | { type: 'setHistory'; history: HistoryState }
  | { type: 'setHistoryNotice'; notice: AppError }
  | { type: 'dismissHistoryNotice' }
  | { type: 'clearAll' }
  | { type: 'setValidationError'; error: AppError }
  | { type: 'dismissValidationError' }
  | { type: 'dismissNoticeError' }
  | { type: 'dismissSkippedNotice' }
  | { type: 'setSkippedNotice'; notice: AppError | null }
  | { type: 'setSettings'; patch: Partial<SearchSettings> }
  | { type: 'setDocType'; docType: DocumentTypeSelection }
  | { type: 'setDocFilter'; docId: string }
  | { type: 'setQuery'; query: string }
  | { type: 'setNoticeError'; error: AppError; fileRevision: number; now: number }
  | { type: 'startBuild'; now: number }
  | {
      type: 'buildSucceeded';
      result: DocIndexBuildResult;
      fileRevision: number;
      docType?: DocumentTypeSelection;
      now: number;
    }
  | { type: 'buildFailed'; error: AppError; fileRevision: number; now: number }
  | { type: 'startSearch'; query: string; now: number }
  | { type: 'searchSucceeded'; result: SearchEvidencePack; fileRevision: number; now: number }
  | {
      type: 'searchFailed';
      error: AppError;
      fileRevision: number;
      now: number;
      /** The check before the request failed (no request was sent), so a scope change does not rerun it. */
      beforeRequest?: boolean;
    }
  | { type: 'cancelSearch'; now: number }
  | { type: 'selectHit'; sectionId: string }
  | { type: 'markCopied'; fileRevision: number }
  | { type: 'updateDownloadToken'; downloadToken: string | null; fileRevision: number };

/**
 * The list after an add. A document whose name is already on screen is
 * another version of that name, so nothing is replaced; the index takes one
 * baseline per name.
 */
function mergeFileLists(
  existing: readonly SearchFileItem[],
  added: readonly SearchFileItem[],
): SearchFileItem[] {
  return [...existing, ...added];
}

/**
 * The index no longer matches what it would be built from (a document type
 * change, or another baseline version): the file revision moves on and the
 * search result of the old index goes.
 */
function staleForFiles(state: SearchState): SearchState {
  return {
    ...state,
    fileRevision: state.fileRevision + 1,
    error: null,
    errorBeforeValidation: null,
    noticeError: null,
    lastSearchFailed: false,
    searching: false,
    searchResult: null,
    partitionedHits: null,
    selectedHitId: null,
    copied: false,
  };
}

/**
 * The state with another file list or history. Only a change of the
 * documents the index gets (`baselineChanged`) makes the index stale; another
 * version of a name that is not its baseline only changes the list.
 */
function withFileHistory(
  state: SearchState,
  files: SearchFileItem[],
  history: HistoryState,
): SearchState {
  const changed = baselineChanged(state, { files, history });
  const next = changed ? staleForFiles(state) : state;
  return { ...next, files, history };
}

/** True when no index exists or `files` changed since the current index was built. */
export function isIndexStale(state: SearchState): boolean {
  return state.index === null || state.indexedFileRevision !== state.fileRevision;
}

/** True only when an up-to-date search index is ready for querying. */
export function canSearch(state: SearchState): boolean {
  return state.index !== null && !isIndexStale(state) && state.buildPhase === 'ready';
}

/**
 * True when changing the document scope should re-run the current query: there is a result,
 * a search in flight, or the last search request failed. Other notices (table query, build,
 * validation) do not trigger a new search.
 */
export function shouldRerunSearchOnScopeChange(state: SearchState): boolean {
  return (
    (state.searchResult !== null || state.searching || state.lastSearchFailed) &&
    state.query.trim() !== '' &&
    canSearch(state)
  );
}

function applySearchValidationError(state: SearchState, error: AppError): SearchState {
  if (state.index) {
    return { ...state, noticeError: error, endedAt: Date.now() };
  }
  return {
    ...state,
    buildPhase: 'error',
    error,
    errorBeforeValidation: state.errorBeforeValidation ?? {
      error: state.error,
      buildPhase: state.buildPhase,
      startedAt: state.startedAt,
      endedAt: state.endedAt,
    },
    startedAt: null,
    endedAt: null,
  };
}

function dismissSearchValidationError(state: SearchState): SearchState {
  const prev = state.errorBeforeValidation;
  const restoredError = prev?.error ?? null;
  let restoredPhase: BuildPhase = 'idle';
  if (state.index) restoredPhase = 'ready';
  else if (restoredError) restoredPhase = 'error';
  else if (prev?.buildPhase === 'building') restoredPhase = 'building';
  return {
    ...state,
    error: restoredError,
    errorBeforeValidation: null,
    buildPhase: restoredPhase,
    startedAt: prev ? prev.startedAt : state.startedAt,
    endedAt: prev ? prev.endedAt : state.endedAt,
  };
}

export function searchReducer(state: SearchState, action: SearchAction): SearchState {
  switch (action.type) {
    case 'mergeFiles':
      return {
        ...state,
        files: mergeFileLists(state.files, action.items),
        fileRevision: state.fileRevision + 1,
        error: null,
        errorBeforeValidation: null,
        noticeError: null,
        lastSearchFailed: false,
        skippedFilesNotice: action.skippedNotice ?? null,
        searching: false,
        docFilterId: '',
        searchResult: null,
        partitionedHits: null,
        selectedHitId: null,
        copied: false,
      };
    case 'removeFile': {
      const remaining = state.files.filter((f) => f.id !== action.id);
      if (remaining.length === 0) {
        return {
          ...initialSearchState,
          settings: state.settings,
          docType: state.docType,
          history: state.history,
          historyNotice: state.historyNotice,
          query: state.query,
          fileRevision: state.fileRevision + 1,
        };
      }
      return {
        ...state,
        files: remaining,
        fileRevision: state.fileRevision + 1,
        error: null,
        errorBeforeValidation: null,
        noticeError: null,
        lastSearchFailed: false,
        skippedFilesNotice: null,
        searching: false,
        docFilterId: '',
        searchResult: null,
        partitionedHits: null,
        selectedHitId: null,
        copied: false,
      };
    }
    case 'restoreHistory':
      return withFileHistory(state, mergeRestoredFiles(state.files, action.items), action.history);
    case 'historySaved':
      return withFileHistory(state, withStoredVersion(state.files, action), state.history);
    case 'historyContent':
      return { ...state, files: withStoredContent(state.files, action.id, action.file) };
    case 'setHistory':
      return withFileHistory(state, state.files, action.history);
    case 'setHistoryNotice':
      return { ...state, historyNotice: action.notice };
    case 'dismissHistoryNotice':
      return { ...state, historyNotice: null };
    case 'clearAll':
      return {
        ...initialSearchState,
        settings: state.settings,
        docType: state.docType,
        history: state.history,
        fileRevision: state.fileRevision + 1,
      };
    case 'setValidationError':
      return applySearchValidationError(state, action.error);
    case 'dismissValidationError':
      return dismissSearchValidationError(state);
    case 'dismissNoticeError':
      return { ...state, noticeError: null, lastSearchFailed: false };
    case 'dismissSkippedNotice':
      return { ...state, skippedFilesNotice: null };
    case 'setSkippedNotice':
      return { ...state, skippedFilesNotice: action.notice };
    case 'setSettings':
      return {
        ...state,
        settings: { ...state.settings, ...action.patch },
      };
    case 'setDocType':
      if (action.docType === state.docType) return state;
      if (state.files.length === 0) {
        return { ...state, docType: action.docType };
      }
      return { ...staleForFiles(state), docType: action.docType };
    case 'setDocFilter':
      if (action.docId === state.docFilterId) return state;
      return {
        ...state,
        docFilterId: action.docId,
        searching: false,
        searchResult: null,
        partitionedHits: null,
        selectedHitId: null,
        noticeError: null,
        lastSearchFailed: false,
        copied: false,
      };
    case 'setQuery':
      return { ...state, query: action.query };
    case 'setNoticeError':
      if (action.fileRevision !== state.fileRevision) return state;
      return {
        ...state,
        noticeError: action.error,
        endedAt: state.searching ? state.endedAt : action.now,
      };
    case 'startBuild':
      return {
        ...state,
        buildPhase: 'building',
        error: null,
        errorBeforeValidation: null,
        noticeError: null,
        startedAt: action.now,
        endedAt: null,
      };
    case 'buildSucceeded':
      if (action.fileRevision !== state.fileRevision) return state;
      return {
        ...state,
        index: action.result,
        indexedFileRevision: action.fileRevision,
        indexedDocType: action.docType ?? state.docType,
        buildPhase: 'ready',
        error: null,
        errorBeforeValidation: null,
        noticeError: null,
        docFilterId: action.result.documents.some((d) => d.docId === state.docFilterId)
          ? state.docFilterId
          : '',
        endedAt: action.now,
      };
    case 'buildFailed':
      if (action.fileRevision !== state.fileRevision) return state;
      if (state.index) {
        return {
          ...state,
          buildPhase: 'error',
          errorBeforeValidation: null,
          indexedFileRevision: null,
          noticeError: action.error,
          endedAt: action.now,
        };
      }
      return {
        ...state,
        buildPhase: 'error',
        error: action.error,
        errorBeforeValidation: null,
        endedAt: action.now,
      };
    case 'startSearch':
      return {
        ...state,
        query: action.query,
        searching: true,
        noticeError: null,
        lastSearchFailed: false,
        copied: false,
        startedAt: action.now,
        endedAt: null,
      };
    case 'searchSucceeded': {
      if (action.fileRevision !== state.fileRevision) return state;
      const partitioned = partitionHitsByRelevance(action.result.hits, action.result.query);
      return {
        ...state,
        searching: false,
        searchResult: action.result,
        partitionedHits: partitioned,
        selectedHitId: partitioned.primary[0]?.sectionId ?? null,
        noticeError: null,
        lastSearchFailed: false,
        endedAt: action.now,
      };
    }
    case 'searchFailed':
      if (action.fileRevision !== state.fileRevision) {
        return state.searching ? { ...state, searching: false, endedAt: action.now } : state;
      }
      return {
        ...state,
        searching: false,
        searchResult: null,
        partitionedHits: null,
        selectedHitId: null,
        noticeError: action.error,
        lastSearchFailed: action.beforeRequest !== true,
        endedAt: action.now,
      };
    case 'cancelSearch':
      if (!state.searching) return state;
      return {
        ...state,
        searching: false,
        endedAt: action.now,
      };
    case 'selectHit':
      return { ...state, selectedHitId: action.sectionId };
    case 'markCopied':
      if (action.fileRevision !== state.fileRevision) return state;
      return { ...state, copied: true };
    case 'updateDownloadToken':
      if (action.fileRevision !== state.fileRevision || !state.index) return state;
      return {
        ...state,
        index: { ...state.index, downloadToken: action.downloadToken },
      };
    default:
      return state;
  }
}

export interface ExpiredRebuild {
  fileRevision: number;
  expiredIndexId: string;
  promise: Promise<DocIndexBuildResult | null>;
}

/** True when an in-flight rebuild already covers the same file revision and expired index. */
export function isReusableExpiredRebuild(
  active: ExpiredRebuild | null | undefined,
  startFileRev: number,
  expiredIndexId: string,
): boolean {
  if (!active) return false;
  return active.fileRevision === startFileRev && active.expiredIndexId === expiredIndexId;
}

/** Step 1 until search/browsing starts, Step 2 while searching/refining, Step 3 after copying an excerpt/table. */
export function stepFor(
  state: SearchState,
  activeTab: 'results' | 'outline' | 'tables' | 'provisions' = 'results',
): StepNumber {
  if (!state.index || isIndexStale(state)) return 1;
  if (state.copied) return 3;
  if (
    state.searching ||
    state.searchResult !== null ||
    activeTab === 'outline' ||
    activeTab === 'tables' ||
    activeTab === 'provisions'
  ) {
    return 2;
  }
  return 1;
}

export interface SearchStatusSummary {
  message: string;
  tone: StatusTone;
  startedAt: number | null;
  endedAt: number | null;
}

export function statusFor(state: SearchState): SearchStatusSummary {
  if (state.buildPhase === 'building') {
    return {
      message: statusText.preparing(baselineSearchFiles(state.files, state.history).length),
      tone: 'busy',
      startedAt: state.startedAt,
      endedAt: null,
    };
  }
  if (state.searching) {
    return {
      message: statusText.searching(state.query.trim()),
      tone: 'busy',
      startedAt: state.startedAt,
      endedAt: null,
    };
  }
  if (state.error && !state.index) {
    return {
      message: statusText.error,
      tone: 'error',
      startedAt: state.startedAt,
      endedAt: state.endedAt,
    };
  }
  if (state.index && isIndexStale(state)) {
    return {
      message: statusText.stale,
      tone: state.noticeError ? 'error' : 'warning',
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
  if (state.searchResult) {
    const { primary, lowRelevance } =
      state.partitionedHits ??
      partitionHitsByRelevance(state.searchResult.hits, state.searchResult.query);
    if (primary.length > 0) {
      return {
        message: statusText.searched(primary.length, state.searchResult.query),
        tone: 'done',
        startedAt: state.startedAt,
        endedAt: state.endedAt,
      };
    }
    return {
      message:
        lowRelevance.length > 0
          ? statusText.searchedFragmentOnly(state.searchResult.query, lowRelevance.length)
          : statusText.searched(0, state.searchResult.query),
      tone: 'warning',
      startedAt: state.startedAt,
      endedAt: state.endedAt,
    };
  }
  if (state.index) {
    return {
      message: statusText.ready(
        state.index.summary.documentsIndexed,
        state.index.summary.sectionsIndexed,
        state.index.elapsedSeconds,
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
