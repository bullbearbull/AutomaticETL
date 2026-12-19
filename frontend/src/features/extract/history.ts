/**
 * The extract tab's side of the shared file history (`lib/fileHistory.ts`,
 * `lib/historyApi.ts`, `lib/historyList.ts`): which stored versions belong to
 * this tab, which version is the baseline of each name, and the save/restore
 * flow that keeps the tab in step with the server.
 *
 * Everything except the browser calls runs in a unit test without a DOM; the
 * save loop takes its server calls as dependencies.
 */
import { fileHistoryCopy } from '../../copy/fileHistory.ts';
import { AppError, isAppError } from '../../lib/errors.ts';
import { nameKey } from '../../lib/fileHistory.ts';
import {
  isHistoryUnavailable,
  type HistoryListing,
  type HistoryVersionInfo,
} from '../../lib/historyApi.ts';
import {
  groupsOf,
  normalizedPins,
  resolveBaseline,
  type HistoryListVersion,
  type HistoryState,
  type ListingHistoryVersion,
  type ListHistory,
} from '../../lib/historyList.ts';
import { extractErrorCopy } from './copy.ts';
import { checkExtractFile } from './formats.ts';
import type { ExtractEntry } from './state.ts';

/**
 * The part of a version the history model needs: the on-screen id, the
 * server version id once stored, the name and the insert time.
 */
export type ExtractHistoryRef = Pick<ExtractEntry, 'id' | 'name' | 'insertedAt' | 'serverVersionId'>;

/** The version id the shared model uses for an entry: the server's id when there is one. */
export function modelId(entry: Pick<ExtractEntry, 'id' | 'serverVersionId'>): string {
  return entry.serverVersionId ?? entry.id;
}

/** True when the version passes the extract tab's own format check (name and size). */
export function isExtractHistoryVersion(version: Pick<HistoryVersionInfo, 'name' | 'size'>): boolean {
  return checkExtractFile({ name: version.name, size: version.size }) === null;
}

/**
 * The listing narrowed to versions this tab can read. The history folder is
 * shared by every tab, so another tab's types (for example CSV) are dropped
 * silently: they never belong in this tab's list and need no notice.
 */
export function filterExtractListing(listing: HistoryListing): HistoryListing {
  const names = listing.names
    .map((group) => ({
      ...group,
      versions: group.versions.filter(isExtractHistoryVersion),
    }))
    .filter((group) => group.versions.length > 0);
  return { names, policy: listing.policy };
}

/** The listing's versions, flat, with the applied dates the rows show. */
export function flattenListing(listing: HistoryListing): ListingHistoryVersion[] {
  return listing.names.flatMap((group) =>
    group.versions.map((version) => ({
      versionId: version.versionId,
      name: version.name,
      insertDateMs: version.insertDateMs,
      ...(version.effectiveStartDate !== undefined
        ? { effectiveStartDate: version.effectiveStartDate }
        : {}),
      ...(version.effectiveEndDate !== undefined
        ? { effectiveEndDate: version.effectiveEndDate }
        : {}),
    })),
  );
}

/** The server's pinned version ids, keyed by name. */
export function pinsFromListing(listing: HistoryListing): Record<string, string> {
  const pins: Record<string, string> = {};
  for (const group of listing.names) {
    if (group.pinned !== null) pins[group.name] = group.pinned;
  }
  return pins;
}

/** Placeholder entry for a version that is on the server only. */
function historyPlaceholder(version: HistoryVersionInfo): ExtractEntry {
  return {
    id: `history-${version.versionId}`,
    // Empty until its extraction needs the content; see `originalFile`.
    file: new File([], version.name),
    name: version.name,
    size: version.size,
    status: 'stored',
    startedAt: null,
    endedAt: null,
    settings: null,
    result: null,
    error: null,
    exported: false,
    zipMark: 0,
    zipGone: false,
    insertedAt: version.insertDateMs,
    source: 'server',
    serverVersionId: version.versionId,
  };
}

/**
 * The versions the server stored, in the order they were inserted. They show
 * as folded versions until their name's baseline is read; their content is
 * fetched only for that extraction.
 */
export function restoredEntries(listing: HistoryListing): ExtractEntry[] {
  const entries: ExtractEntry[] = [];
  for (const group of listing.names) {
    for (const version of [...group.versions].reverse()) entries.push(historyPlaceholder(version));
  }
  return entries.sort((a, b) => a.insertedAt - b.insertedAt);
}

/**
 * The name and insert time that identify a version without a server id.
 */
export function storedKey(entry: Pick<ExtractEntry, 'name' | 'insertedAt'>): string {
  return `${nameKey(entry.name)}\u0000${entry.insertedAt}`;
}

/**
 * Two entries are the same stored version when both carry a server version id
 * and the ids match. A version id decides alone: an unsaved file with no id
 * stays next to the stored version of the same name and time.
 */
export function isSameStoredVersion(
  left: Pick<ExtractEntry, 'name' | 'insertedAt' | 'serverVersionId'>,
  right: Pick<ExtractEntry, 'name' | 'insertedAt' | 'serverVersionId'>,
): boolean {
  if (left.serverVersionId !== undefined || right.serverVersionId !== undefined) {
    return left.serverVersionId !== undefined && left.serverVersionId === right.serverVersionId;
  }
  return storedKey(left) === storedKey(right);
}

/** The stored versions of `listing` that are not on screen yet. */
export function newRestoredEntries(
  existing: readonly ExtractEntry[],
  listing: HistoryListing,
): ExtractEntry[] {
  const added: ExtractEntry[] = [];
  for (const entry of restoredEntries(listing)) {
    if (existing.some((known) => isSameStoredVersion(known, entry))) continue;
    if (added.some((known) => isSameStoredVersion(known, entry))) continue;
    added.push(entry);
  }
  return added;
}

/** The listing's versions plus the entries already on screen, without a version shown twice. */
export function mergeRestoredEntries(
  existing: readonly ExtractEntry[],
  listing: HistoryListing,
): ExtractEntry[] {
  const added = newRestoredEntries(existing, listing);
  if (added.length === 0) return [...existing];
  return [...existing, ...added].sort((a, b) => a.insertedAt - b.insertedAt);
}

/**
 * The pinned stored versions of `listing` that are not on screen. Another
 * window can pin a version this screen never loaded; without its placeholder
 * the pin names nothing here.
 */
export function missingPinnedEntries(
  existing: readonly ExtractEntry[],
  listing: HistoryListing,
): ExtractEntry[] {
  const pinned = new Set(Object.values(pinsFromListing(listing)));
  return restoredEntries(listing).filter(
    (entry) =>
      entry.serverVersionId !== undefined &&
      pinned.has(entry.serverVersionId) &&
      !existing.some((known) => isSameStoredVersion(known, entry)),
  );
}

/** One version as the list model ranks it, with the listing's applied dates. */
function allVersions(
  entries: readonly ExtractHistoryRef[],
  listing: readonly ListingHistoryVersion[],
): HistoryListVersion[] {
  const dates = new Map(
    listing.map((version) => [
      version.versionId,
      {
        ...(version.effectiveStartDate !== undefined
          ? { effectiveStartDate: version.effectiveStartDate }
          : {}),
        ...(version.effectiveEndDate !== undefined
          ? { effectiveEndDate: version.effectiveEndDate }
          : {}),
      },
    ]),
  );
  return entries
    .map((entry): HistoryListVersion => {
      const id = modelId(entry);
      return { id, name: entry.name, insertedAt: entry.insertedAt, ...dates.get(id) };
    })
    .sort((a, b) => a.insertedAt - b.insertedAt);
}

/** The entries as the shared list history under `state`. */
export function listHistoryFromState(
  entries: readonly ExtractHistoryRef[],
  state: HistoryState,
  listing: readonly ListingHistoryVersion[] = [],
): ListHistory {
  return { versions: allVersions(entries, listing), pinned: normalizedPins(state.pins) };
}

/** The server version id of every model id on screen, for the rows and Set presses. */
export function serverIdsOf(entries: readonly ExtractHistoryRef[]): Map<string, string> {
  const ids = new Map<string, string>();
  for (const entry of entries) {
    if (entry.serverVersionId !== undefined) ids.set(modelId(entry), entry.serverVersionId);
  }
  return ids;
}

/**
 * The baseline version of `name` under `state` (Set pin first, then the tab
 * default), or null when the tab holds no version of the name.
 */
export function baselineEntryForName(
  entries: readonly ExtractEntry[],
  state: HistoryState,
  name: string,
): ExtractEntry | null {
  const key = nameKey(name);
  const history = listHistoryFromState(entries, state);
  const version = resolveBaseline(history, name, state.policy);
  if (version === null) return null;
  const entry = entries.find((candidate) => modelId(candidate) === version.id);
  if (entry === undefined) return null;
  return nameKey(entry.name) === key ? entry : null;
}

/**
 * One entry per name, the one its baseline names, in the order the names were
 * first inserted. Only the baselines are read; the other versions wait in the
 * history list.
 */
export function pickBaseline(
  entries: readonly ExtractEntry[],
  state: HistoryState,
): ExtractEntry[] {
  const history = listHistoryFromState(entries, state);
  const byId = new Map(entries.map((entry) => [modelId(entry), entry]));
  const result: ExtractEntry[] = [];
  for (const group of groupsOf(history)) {
    const version = resolveBaseline(history, group.name, state.policy);
    if (version === null) continue;
    const entry = byId.get(version.id);
    if (entry !== undefined) result.push(entry);
  }
  return result;
}

/**
 * The new entries that are not a name's baseline right after they join, so
 * they are kept as stored versions and not read yet.
 */
export function heldNewEntryIds(
  existing: readonly ExtractEntry[],
  added: readonly ExtractHistoryRef[],
  state: HistoryState,
): string[] {
  const history = listHistoryFromState([...existing, ...added], state);
  const baselineIds = new Set<string>();
  for (const group of groupsOf(history)) {
    const version = resolveBaseline(history, group.name, state.policy);
    if (version !== null) baselineIds.add(version.id);
  }
  return added.filter((entry) => !baselineIds.has(modelId(entry))).map((entry) => entry.id);
}

/** What the tab does after a history change to keep baselines and reads in step. */
export interface BaselineSyncPlan {
  /** Entries waiting to be read that are no longer a baseline. */
  holdIds: string[];
  /** Baseline entries never read yet; they should be read now. */
  queueIds: string[];
  /** The entry the result column should show, or null. */
  selectId: string | null;
}

/**
 * The baseline of every name under `state`, and what to do about it:
 * - a baseline never read yet is queued (`queueIds`),
 * - an entry only waiting to be read that lost its baseline is held again (`holdIds`),
 * - the result column shows the baseline of `preferName` when given, otherwise
 *   the active entry while it is still a baseline, or the baseline of its name.
 */
export function planBaselineSync(
  entries: readonly ExtractEntry[],
  state: HistoryState,
  options: { activeEntryId?: string | null; preferName?: string | null } = {},
): BaselineSyncPlan {
  const baselines = pickBaseline(entries, state);
  const baselineIds = new Set(baselines.map((entry) => entry.id));
  const holdIds = entries
    .filter((entry) => entry.status === 'queued' && !baselineIds.has(entry.id))
    .map((entry) => entry.id);
  const queueIds = baselines
    .filter((entry) => entry.status === 'stored')
    .map((entry) => entry.id);
  return { holdIds, queueIds, selectId: selectBaselineId(entries, baselines, baselineIds, options) };
}

function selectBaselineId(
  entries: readonly ExtractEntry[],
  baselines: readonly ExtractEntry[],
  baselineIds: ReadonlySet<string>,
  options: { activeEntryId?: string | null; preferName?: string | null },
): string | null {
  if (options.preferName !== undefined && options.preferName !== null) {
    const key = nameKey(options.preferName);
    const preferred = baselines.find((entry) => nameKey(entry.name) === key);
    return preferred?.id ?? baselines[0]?.id ?? null;
  }
  const active =
    options.activeEntryId === undefined || options.activeEntryId === null
      ? undefined
      : entries.find((entry) => entry.id === options.activeEntryId);
  if (active !== undefined) {
    if (baselineIds.has(active.id)) return active.id;
    const sameName = baselines.find((entry) => nameKey(entry.name) === nameKey(active.name));
    if (sameName !== undefined) return sameName.id;
  }
  return baselines[0]?.id ?? null;
}

/**
 * The original content of one version. A file picked in this screen is used
 * as it is; a stored version on screen only as a placeholder is fetched from
 * the server through `fetchFile` (`fetchHistoryFile`).
 */
export async function originalFile(
  entry: Pick<ExtractEntry, 'file' | 'name' | 'insertedAt'>,
  fetchFile: (
    request: { name: string; insertDateMs: number },
    options?: { signal?: AbortSignal },
  ) => Promise<File>,
  signal?: AbortSignal,
): Promise<Blob> {
  if (entry.file.size > 0) return entry.file;
  return fetchFile({ name: entry.name, insertDateMs: entry.insertedAt }, signal === undefined ? {} : { signal });
}

/** Short, non-sticky notice when the server cannot keep history here (403/409). */
export function historyUnavailableNotice(status: number | null): AppError {
  return new AppError({
    kind: status === 403 ? 'forbidden' : 'request',
    ...extractErrorCopy.historyNotSaved,
    status: status ?? undefined,
  });
}

/** Short, non-sticky notice for files this PC could not store (500, network). */
export function historySaveFailedNotice(names: readonly string[]): AppError {
  return new AppError({ kind: 'request', ...extractErrorCopy.historySaveFailed(names) });
}

/** Short notice for a stored version the server could not return. */
export function historyFilesUnreadableError(names: readonly string[], detail?: string): AppError {
  return new AppError({
    kind: 'unreadable',
    ...extractErrorCopy.historyFilesUnreadable(names),
    ...(detail !== undefined ? { detail } : {}),
  });
}

/** Short notice for a Set press the server refused. */
export function historyPinFailedNotice(): AppError {
  return new AppError({ kind: 'request', ...fileHistoryCopy.setFailed });
}

/** Short notice for an unpin this screen did not send because another window changed it. */
export function historyPinChangedNotice(): AppError {
  return new AppError({ kind: 'request', ...fileHistoryCopy.setChanged });
}

/** One file the history save stores. */
export interface HistorySaveItem {
  id: string;
  name: string;
  file: Blob;
}

/** What a history save run needs from the screen; everything else is pure. */
export interface HistorySaveDeps {
  /** True once the tab is gone; the run then stops between files. */
  isClosed: () => boolean;
  /** Reads the file's content as base64, ready for `/api/history/add`. */
  read: (file: Blob) => Promise<string>;
  /** Stores one version and returns the server's own insert time and id. */
  add: (request: { filename: string; contentBase64: string }) => Promise<{
    insertDateMs: number;
    versionId: string;
  }>;
  /** Records that the screen's entry now has a stored version. */
  saved: (mapping: { id: string; insertDateMs: number; versionId: string }) => void;
  /** A 403/409: the server cannot keep history for this client. */
  unavailable: (status: number | null) => void;
  /** Files this run could not store for any other reason, named once at the end. */
  failed?: (names: readonly string[]) => void;
}

type SaveStep = {
  step: 'next' | 'stop';
  failed: boolean;
};

/**
 * Reads and stores one file. Returns `'stop'` when the tab closed or the
 * server cannot keep history here (403/409 ends the run after one notice);
 * every other failure leaves the screen's copy in place and is named once at
 * the end of the run, without retrying.
 */
async function saveOneHistoryFile(item: HistorySaveItem, deps: HistorySaveDeps): Promise<SaveStep> {
  let contentBase64: string;
  try {
    contentBase64 = await deps.read(item.file);
  } catch {
    return { step: 'next', failed: true };
  }
  if (deps.isClosed()) return { step: 'stop', failed: false };
  try {
    const stored = await deps.add({ filename: item.name, contentBase64 });
    if (deps.isClosed()) return { step: 'stop', failed: false };
    deps.saved({ id: item.id, insertDateMs: stored.insertDateMs, versionId: stored.versionId });
  } catch (error) {
    if (isHistoryUnavailable(error)) {
      deps.unavailable(isAppError(error) ? error.status ?? null : null);
      return { step: 'stop', failed: false };
    }
    return { step: 'next', failed: true };
  }
  return { step: 'next', failed: false };
}

/**
 * Saves every added file into the history, one after another, and reports
 * each one as soon as the server answers. Closing the tab stops the run
 * between two files; a 403/409 ends it after reporting once; any other
 * failure is reported once at the end with every failed name.
 */
export async function saveHistoryFiles(
  items: readonly HistorySaveItem[],
  deps: HistorySaveDeps,
): Promise<void> {
  const failed: string[] = [];
  for (const item of items) {
    if (deps.isClosed()) break;
    const outcome = await saveOneHistoryFile(item, deps);
    if (outcome.failed) failed.push(item.name);
    if (outcome.step === 'stop') break;
  }
  if (failed.length > 0) deps.failed?.(failed);
}
