/**
 * The tab's files and what happened to each: a reducer plus the status
 * line and step they lead to. Files are read one at a time, in list order.
 */
import type { AppError } from '../../lib/errors.ts';
import type { ParseResult } from './api.ts';
import { listCopy, statusText } from './copy.ts';
import { listMeta } from './routing.ts';
import type { ExtractSettings } from './settings.ts';

export type EntryStatus = 'queued' | 'reading' | 'done' | 'error';

/** The same values as StatusBar's `tone` and StepIndicator's `current` (kept here so tests need no JSX). */
export type StatusTone = 'idle' | 'busy' | 'done' | 'warning' | 'error';
export type StepNumber = 1 | 2 | 3;

export interface ExtractEntry {
  id: string;
  file: Blob;
  name: string;
  size: number;
  status: EntryStatus;
  /** `Date.now()` when the last read started and ended. */
  startedAt: number | null;
  endedAt: number | null;
  /** The settings the last read used; `null` before the first read. */
  settings: ExtractSettings | null;
  result: ParseResult | null;
  error: AppError | null;
  /** The user copied or saved something from this result (step 3). */
  exported: boolean;
  /** `zipCount` when this result's ZIP was made or last fetched; see isZipExpired. */
  zipMark: number;
  /** The server answered 404 for this result's ZIP. */
  zipGone: boolean;
}

export interface ExtractState {
  entries: ExtractEntry[];
  selectedId: string | null;
  /** How many ZIPs this tab has had the server make. */
  zipCount: number;
  /** Newly added queued entries that should claim focus once finished reading. */
  pendingBatchIds: string[];
  /** Entry id automatically selected upon finishing from a subsequent add batch. */
  autoSwitchedId: string | null;
}

export type ExtractAction =
  | {
      type: 'add';
      files: { id: string; file: Blob; name: string; size: number; error: AppError | null }[];
      /** Replaces an existing entry in-place (used by [다른 파일 넣기] on an error entry). */
      replaceId?: string;
    }
  | { type: 'start'; id: string; settings: ExtractSettings; now: number }
  | { type: 'succeed'; id: string; result: ParseResult; now: number }
  | { type: 'fail'; id: string; error: AppError; now: number }
  | { type: 'retry'; id: string }
  | { type: 'remove'; id: string }
  | { type: 'select'; id: string }
  | { type: 'exported'; id: string }
  | { type: 'zipFetched'; id: string }
  | { type: 'zipMissing'; id: string };

export const initialState: ExtractState = {
  entries: [],
  selectedId: null,
  zipCount: 0,
  pendingBatchIds: [],
  autoSwitchedId: null,
};

/**
 * The server keeps the last 10 ZIPs it made (`_MAX_CACHED_BUNDLES`) and drops
 * the least recently used one. Once this tab has made 10 newer ZIPs, this one
 * is surely gone. It can be gone earlier too: the classic page and other
 * tools fill the same store, and a restart empties it. So the count is
 * only an early hint; the ZIP button asks the server (zipMissing).
 */
export const SERVER_KEEPS_ZIPS = 10;

function update(state: ExtractState, id: string, change: (entry: ExtractEntry) => ExtractEntry): ExtractState {
  let found = false;
  const entries = state.entries.map((entry) => {
    if (entry.id !== id) return entry;
    found = true;
    return change(entry);
  });
  return found ? { ...state, entries } : state;
}

type AddAction = Extract<ExtractAction, { type: 'add' }>;
type StartAction = Extract<ExtractAction, { type: 'start' }>;
type SucceedAction = Extract<ExtractAction, { type: 'succeed' }>;
type FailAction = Extract<ExtractAction, { type: 'fail' }>;

function toAddedEntry(file: AddAction['files'][number]): ExtractEntry {
  return {
    id: file.id,
    file: file.file,
    name: file.name,
    size: file.size,
    status: file.error ? 'error' : 'queued',
    startedAt: null,
    endedAt: null,
    settings: null,
    result: null,
    error: file.error,
    exported: false,
    zipMark: 0,
    zipGone: false,
  };
}

function mergeAddedEntries(
  entries: readonly ExtractEntry[],
  added: readonly ExtractEntry[],
  replaceIndex: number,
): ExtractEntry[] {
  if (replaceIndex < 0) return [...entries, ...added];
  return [...entries.slice(0, replaceIndex), ...added, ...entries.slice(replaceIndex + 1)];
}

function addEntries(state: ExtractState, action: AddAction): ExtractState {
  if (action.files.length === 0) return state;
  const added = action.files.map(toAddedEntry);
  const replaceIndex =
    action.replaceId === undefined ? -1 : state.entries.findIndex((entry) => entry.id === action.replaceId);
  const entries = mergeAddedEntries(state.entries, added, replaceIndex);
  const selected = state.entries.find((entry) => entry.id === state.selectedId);
  const replacedSelected = replaceIndex >= 0 && state.selectedId === action.replaceId;
  // Keep showing a result the user is looking at while reading; switch to each new file as it finishes.
  const selectNew = !selected || selected.status === 'error' || replacedSelected;
  const existingPending =
    replaceIndex >= 0
      ? state.pendingBatchIds.filter((id) => id !== action.replaceId)
      : state.pendingBatchIds;
  const queuedIds = added.filter((entry) => entry.status === 'queued').map((entry) => entry.id);
  const pendingBatchIds =
    queuedIds.length > 0 ? [...new Set([...existingPending, ...queuedIds])] : existingPending;
  const clearAutoSwitched =
    queuedIds.length > 0 || (replaceIndex >= 0 && state.autoSwitchedId === action.replaceId);
  return {
    ...state,
    entries,
    selectedId: selectNew ? (added[0]?.id ?? state.selectedId) : state.selectedId,
    pendingBatchIds,
    autoSwitchedId: clearAutoSwitched ? null : state.autoSwitchedId,
  };
}

function startEntry(state: ExtractState, action: StartAction): ExtractState {
  return update(state, action.id, (entry) => ({
    ...entry,
    status: 'reading',
    startedAt: action.now,
    endedAt: null,
    settings: action.settings,
    result: null,
    error: null,
    exported: false,
  }));
}

function succeedEntry(state: ExtractState, action: SucceedAction): ExtractState {
  if (!state.entries.some((entry) => entry.id === action.id)) return state;
  const zipCount = state.zipCount + 1;
  const next = update(state, action.id, (entry) => ({
    ...entry,
    status: 'done',
    endedAt: action.now,
    result: action.result,
    error: null,
    zipMark: zipCount,
    zipGone: false,
  }));
  const inBatch = state.pendingBatchIds.includes(action.id);
  const pendingBatchIds = state.pendingBatchIds.filter((id) => id !== action.id);
  const movedFromOther = state.entries.length > 1 && state.selectedId !== action.id;
  return {
    ...next,
    zipCount,
    selectedId: inBatch ? action.id : state.selectedId,
    pendingBatchIds,
    autoSwitchedId: inBatch && movedFromOther ? action.id : state.autoSwitchedId,
  };
}

function failEntry(state: ExtractState, action: FailAction): ExtractState {
  const next = update(state, action.id, (entry) => ({
    ...entry,
    status: 'error',
    endedAt: action.now,
    result: null,
    error: action.error,
  }));
  const pendingBatchIds = state.pendingBatchIds.filter((id) => id !== action.id);
  return pendingBatchIds.length === state.pendingBatchIds.length
    ? next
    : { ...next, pendingBatchIds };
}

function retryEntry(state: ExtractState, id: string): ExtractState {
  const next = update(state, id, (entry) =>
    entry.status === 'reading' || entry.status === 'queued' ? entry : { ...entry, status: 'queued', error: null },
  );
  return state.autoSwitchedId === id ? { ...next, autoSwitchedId: null } : next;
}

function removeEntry(state: ExtractState, id: string): ExtractState {
  const index = state.entries.findIndex((entry) => entry.id === id);
  if (index < 0) return state;
  const entries = state.entries.filter((entry) => entry.id !== id);
  let selectedId = state.selectedId;
  if (selectedId === id) {
    // The next file takes its place; at the end of the list, the one before.
    selectedId = (entries[index] ?? entries[index - 1])?.id ?? null;
  }
  return {
    ...state,
    entries,
    selectedId,
    pendingBatchIds: state.pendingBatchIds.filter((pendingId) => pendingId !== id),
    autoSwitchedId: state.autoSwitchedId === id ? null : state.autoSwitchedId,
  };
}

export function extractReducer(state: ExtractState, action: ExtractAction): ExtractState {
  switch (action.type) {
    case 'add':
      return addEntries(state, action);
    case 'start':
      return startEntry(state, action);
    case 'succeed':
      return succeedEntry(state, action);
    case 'fail':
      return failEntry(state, action);
    case 'retry':
      return retryEntry(state, action.id);
    case 'remove':
      return removeEntry(state, action.id);
    case 'select':
      return state.entries.some((entry) => entry.id === action.id)
        ? { ...state, selectedId: action.id, autoSwitchedId: null }
        : state;
    case 'exported':
      return update(state, action.id, (entry) => (entry.exported ? entry : { ...entry, exported: true }));
    case 'zipFetched':
      return update(state, action.id, (entry) => ({ ...entry, zipMark: state.zipCount }));
    case 'zipMissing':
      return update(state, action.id, (entry) => (entry.zipGone ? entry : { ...entry, zipGone: true }));
    default:
      return state;
  }
}

export function selectedEntry(state: ExtractState): ExtractEntry | null {
  return state.entries.find((entry) => entry.id === state.selectedId) ?? null;
}

/** The next file to read, in list order. */
export function nextQueued(state: ExtractState): ExtractEntry | null {
  return state.entries.find((entry) => entry.status === 'queued') ?? null;
}

/** The short line under a file name in the list: "2쪽 · 표 1개", "읽는 중", … */
export function entryMeta(entry: ExtractEntry): string {
  switch (entry.status) {
    case 'queued':
      return listCopy.queued;
    case 'reading':
      return listCopy.reading;
    case 'done':
      return entry.result ? listMeta(entry.result) : '';
    case 'error':
      return entry.error?.kind === 'unsupportedFile' ? listCopy.unsupported : listCopy.failed;
    default:
      return '';
  }
}

/** Whether the server has surely dropped this result's ZIP: it said so, or 10 newer ZIPs exist. */
export function isZipExpired(state: ExtractState, entry: ExtractEntry): boolean {
  return entry.status === 'done' && (entry.zipGone || state.zipCount - entry.zipMark >= SERVER_KEEPS_ZIPS);
}

export interface StatusLine {
  message: string;
  tone: StatusTone;
  startedAt: number | null;
  endedAt: number | null;
}

/** What the status line says. It never uses the word "단계". */
export function statusFor(state: ExtractState): StatusLine {
  const { entries } = state;
  // A queued file is about to start, so it reads as busy too (never "다 읽었어요" too early).
  const active = entries.find((entry) => entry.status === 'reading') ?? nextQueued(state);
  if (active) {
    const position = entries.length > 1 ? { index: entries.indexOf(active) + 1, total: entries.length } : null;
    return {
      message: statusText.reading(active.name, position),
      tone: 'busy',
      startedAt: active.status === 'reading' ? active.startedAt : null,
      endedAt: null,
    };
  }
  if (entries.length === 0) {
    return { message: statusText.ready, tone: 'idle', startedAt: null, endedAt: null };
  }
  const done = entries.filter((entry) => entry.status === 'done');
  const failed = entries.length - done.length;
  if (entries.length === 1) {
    const only = entries[0] as ExtractEntry;
    if (only.status === 'done' && only.result) {
      return {
        message: statusText.doneOne(only.name, only.result.tables.length, only.result.visuals.length),
        tone: 'done',
        startedAt: only.startedAt,
        endedAt: only.endedAt,
      };
    }
    return { message: statusText.failedOne(only.name), tone: 'error', startedAt: null, endedAt: null };
  }
  const switchedNote =
    state.autoSwitchedId !== null && state.autoSwitchedId === state.selectedId
      ? ` · ${statusText.autoSwitchedTail}`
      : '';
  if (failed === 0) {
    return {
      message: `${statusText.doneAll(entries.length)}${switchedNote}`,
      tone: 'done',
      startedAt: null,
      endedAt: null,
    };
  }
  if (done.length === 0) return { message: statusText.failedAll(entries.length), tone: 'error', startedAt: null, endedAt: null };
  return {
    message: `${statusText.doneSome(entries.length, done.length, failed)}${switchedNote}`,
    tone: 'warning',
    startedAt: null,
    endedAt: null,
  };
}

/** 1 넣기 until a result exists, 2 확인·다듬기, 3 내보내기 once the shown result was copied or saved. */
export function stepFor(state: ExtractState): StepNumber {
  const selected = selectedEntry(state);
  if (selected?.status === 'done' && selected.exported) return 3;
  return state.entries.some((entry) => entry.status === 'done') ? 2 : 1;
}
