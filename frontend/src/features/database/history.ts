import {
  applyPinByName,
  historyFromVersions,
  resolveVersion,
  type FileHistory,
} from '../../lib/fileHistory.ts';
import { databaseErrorCopy } from './copy.ts';
import { AppError, fileTooLargeError, isAppError } from '../../lib/errors.ts';
import { formatBytes } from '../../lib/files.ts';
import { MAX_TOTAL_UPLOAD_BYTES } from './formats.ts';
import { isHistoryUnavailable, type HistoryListing } from './api.ts';
import type { DatabaseFileViewItem } from './state.ts';

/**
 * Keeps the DB build tab's file list in step with the shared file history
 * (`lib/fileHistory.ts`):
 * - the version used for a name follows `resolveVersion` (pin > tab default),
 * - analyze and save send exactly one base version per name,
 * - a file the server kept is read back only when a request needs it.
 *
 * `historyFromFiles`, `restoredFiles`, `pickHistoryVersion`, `fallbackFiles`,
 * `mergeRestoredFiles`, `planHistoryRestore`, `historyInsertError`,
 * `historyAfterRemoval`, `dropStaleHistoryEntries` and `saveHistoryFiles` (with
 * its dependencies injected) run in a unit test without a DOM.
 */

export interface HistoryState {
  /** Tab default when no version of the name is pinned. */
  policy: 'latest' | 'oldest';
  /** Name → pinned version id, as `GET /api/history` reports it. */
  pins: Readonly<Record<string, string>>;
}

export const initialHistoryState: HistoryState = { policy: 'latest', pins: {} };

/** A version the request reads back from the server. */
export type HistoryFetch = { name: string; insertDateMs: number; versionId: string };

/**
 * The version id the shared model uses for a file: the server's id when there is one.
 * A saved file keeps the id it had on screen, so it shares no id with the server placeholder.
 */
function modelId(file: DatabaseFileViewItem): string {
  return file.serverVersionId ?? file.id;
}

function toVersion(file: DatabaseFileViewItem) {
  return { id: modelId(file), name: file.name, insertedAt: file.insertedAt, file: file.file };
}

/** Versions on screen plus the server pins, ready for `resolveVersion`. */
export function historyFromFiles(
  files: readonly DatabaseFileViewItem[],
  state: HistoryState,
): FileHistory {
  let history = historyFromVersions(files.map(toVersion));
  for (const [name, versionId] of Object.entries(state.pins)) {
    history = applyPinByName(history, name, versionId);
  }
  return history;
}

/**
 * One file per name in the order each name first appears: the pinned version
 * when the server's pin is on screen, otherwise the tab default (newest or
 * oldest insert). A pinned version that is not on screen yet is left out
 * rather than replaced by the default, so a pin is never silently ignored.
 */
export function pickHistoryVersion(
  files: readonly DatabaseFileViewItem[],
  state: HistoryState,
): DatabaseFileViewItem[] {
  const history = historyFromFiles(files, state);
  const byId = new Map(files.map((file) => [modelId(file), file]));
  const result: DatabaseFileViewItem[] = [];
  const chosen = new Set<string>();
  const seenNames = new Set<string>();
  for (const file of files) {
    if (seenNames.has(file.name)) continue;
    seenNames.add(file.name);
    const version = resolveVersion(history, file.name, state.policy);
    if (version === null || chosen.has(version.id)) continue;
    const match = byId.get(version.id);
    if (match === undefined) continue;
    chosen.add(version.id);
    result.push(match);
  }
  return result;
}

/** The server's pinned version ids, keyed by name. */
export function pinsFromListing(listing: HistoryListing): Readonly<Record<string, string>> {
  const pins: Record<string, string> = {};
  for (const group of listing.names) {
    if (group.pinned !== null) pins[group.name] = group.pinned;
  }
  return pins;
}

/** Placeholder file for a version that is on the server only. */
function historyPlaceholder(versionId: string, name: string, insertDateMs: number, size: number): DatabaseFileViewItem {
  return {
    id: `history-${versionId}`,
    // Empty until a request needs the content; see `hasContent`.
    file: new File([], name),
    name,
    size,
    insertedAt: insertDateMs,
    source: 'server',
    serverVersionId: versionId,
  };
}

/**
 * True when this screen already holds the file's content. A saved file keeps
 * its own `File` and only gains a server version id; a restored placeholder
 * has none, so only placeholders are read back from the server.
 */
function hasContent(file: DatabaseFileViewItem): boolean {
  return file.file.size > 0;
}

/**
 * The list for a freshly opened tab: versions the server stored, in the order
 * they were inserted. They show the same way as files picked in this screen;
 * their content is read back only for an analyze/save request.
 */
export function restoredFiles(listing: HistoryListing): DatabaseFileViewItem[] {
  const files: DatabaseFileViewItem[] = [];
  for (const group of listing.names) {
    for (const version of [...group.versions].reverse()) {
      files.push(historyPlaceholder(version.versionId, version.name, version.insertDateMs, version.size));
    }
  }
  return files.sort((a, b) => a.insertedAt - b.insertedAt);
}

/** A version the server could not return: its name for the notice, its id for the list. */
export interface UnreadableVersion {
  name: string;
  id: string;
}

export type CollectedFiles =
  | {
      type: 'ready';
      files: DatabaseFileViewItem[];
      unreadable: string[];
      /** The same versions as `unreadable`, with the on-screen id each one has. */
      failed: UnreadableVersion[];
      /**
       * Set when the server cannot keep or serve history here (403/409). The
       * caller shows the notice and keeps working with the `files` above.
       */
      unavailableStatus: number | null;
    }
  | {
      /**
       * Nothing left to send: the screen holds no content and the server did
       * not answer 403/409 (every version was unreadable).
       */
      type: 'empty';
      unreadable: string[];
      /** The same versions as `unreadable`, with the on-screen id each one has. */
      failed: UnreadableVersion[];
    };

/**
 * The files to send when history is unavailable: one per name, keeping the
 * pinned version or the tab default (`pickHistoryVersion`) and only versions
 * whose content this screen holds. When that chosen version is a placeholder
 * whose original cannot be read, an older version of the same name that the
 * screen does hold is sent instead, so a name never silently drops out.
 * A name the screen holds no usable version of is left out.
 */
export function fallbackFiles(
  files: readonly DatabaseFileViewItem[],
  state: HistoryState,
): DatabaseFileViewItem[] {
  const picked = pickHistoryVersion(files, state);
  const fallback = picked.map((file): DatabaseFileViewItem | null => {
    if (hasContent(file)) return file;
    const sameName = files.filter((other) => other.name === file.name);
    const older = [...sameName]
      .filter(hasContent)
      .sort((a, b) => b.insertedAt - a.insertedAt || b.id.localeCompare(a.id));
    return older[0] ?? null;
  });
  return fallback.filter((file): file is DatabaseFileViewItem => file !== null);
}

/**
 * The files one analyze/save request should send. A placeholder for a version
 * held only on the server is read back through `fetchContent` first; a file
 * whose content this screen already holds is sent as it is.
 *
 * A 403/409 means the server cannot keep or serve history here. The result
 * then holds the versions this screen can still send (`fallbackFiles`), or
 * none at all, together with `unavailableStatus`. Any other failure (404 for a
 * version the server no longer has, 500, a dropped connection) skips that one
 * version and names it in `unreadable`, so the caller reports it rather than
 * silently sending fewer files.
 *
 * A cancelled read (a newer analysis replaced this one) is not a failure of
 * the stored version: it is rethrown as it is, so the caller keeps the file
 * list untouched.
 */
export async function collectRequestFiles(
  files: readonly DatabaseFileViewItem[],
  state: HistoryState,
  fetchContent: (version: HistoryFetch) => Promise<File>,
): Promise<CollectedFiles> {
  const picked = pickHistoryVersion(files, state);
  const ready: DatabaseFileViewItem[] = [];
  const failed: UnreadableVersion[] = [];
  const unreadable: string[] = [];
  for (const file of picked) {
    if (hasContent(file)) {
      ready.push(file);
      continue;
    }
    let content: File;
    try {
      content = await fetchContent({
        name: file.name,
        insertDateMs: file.insertedAt,
        versionId: file.serverVersionId ?? file.id,
      });
    } catch (error) {
      if (isAppError(error) && error.kind === 'aborted') {
        throw error;
      }
      if (isAppError(error) && (error.status === 403 || error.status === 409)) {
        return {
          type: 'ready',
          files: fallbackFiles(files, state),
          unreadable,
          failed,
          unavailableStatus: error.status,
        };
      }
      unreadable.push(file.name);
      failed.push({ name: file.name, id: file.id });
      continue;
    }
    ready.push({ ...file, file: content, size: content.size });
  }
  if (ready.length === 0 && unreadable.length > 0) return { type: 'empty', unreadable, failed };
  return { type: 'ready', files: ready, unreadable, failed, unavailableStatus: null };
}

/** Files the server can no longer serve (403/409) go back to the copies held in this screen. */
export function fallbackToMemoryFiles(files: readonly DatabaseFileViewItem[]): DatabaseFileViewItem[] {
  // A saved file keeps its content and only gains a server id, so both kinds
  // of file this screen holds are usable without the server.
  return files.filter((file) => hasContent(file));
}

/** Short notice for the fallback; analysis still runs with the files on screen. */
export function historyUnavailableNotice(status: number | null): AppError {
  return new AppError({
    kind: status === 403 ? 'forbidden' : 'request',
    ...databaseErrorCopy.historyNotSaved,
    status: status ?? undefined,
  });
}

/** Error for stored versions the server could not return, naming each one. */
export function unreadableVersionError(names: readonly string[]): AppError {
  return new AppError({ kind: 'unreadable', ...databaseErrorCopy.historyFilesUnreadable(names) });
}

/**
 * Why a version of this size cannot be added to the history, or `null` when it
 * can. The analysis path refuses a file over `MAX_TOTAL_UPLOAD_BYTES`, so the
 * history refuses the same size here with the same message, before the file is
 * read or sent, instead of failing after it was already accepted on screen.
 */
export function historyInsertError(size: number): AppError | null {
  if (!Number.isFinite(size) || size <= MAX_TOTAL_UPLOAD_BYTES) return null;
  return fileTooLargeError(formatBytes(size), formatBytes(MAX_TOTAL_UPLOAD_BYTES));
}

/**
 * The error that ends a request that can send nothing.
 *
 * - Versions the server could not return are named, so the user knows which
 *   files to add again.
 * - With `unavailableStatus` set, the server cannot serve history and the
 *   screen holds no usable copy (only restore placeholders): the user is asked
 *   to add the files again.
 * - Otherwise the failure that started the retry (an expired session) is shown.
 *
 * A request that would send no file at all must end in one of these errors,
 * never in an "analyzing" state left behind by an empty send.
 */
export function historyRetryFailure(
  unreadable: readonly string[],
  fallback: AppError,
  unavailableStatus: number | null = null,
): AppError {
  if (unreadable.length > 0) return unreadableVersionError(unreadable);
  if (unavailableStatus !== null) {
    return new AppError({
      kind: unavailableStatus === 403 ? 'forbidden' : 'request',
      ...databaseErrorCopy.historyNothingToSend,
      status: unavailableStatus,
    });
  }
  return fallback;
}

/**
 * The listing's versions plus the files already on screen, without a file that
 * appears twice. A stored version is left out when a file with the same name
 * was inserted at the same millisecond, so saving-then-reloading, or a list
 * that arrives twice, does not double an entry.
 */
export function mergeRestoredFiles(
  existing: readonly DatabaseFileViewItem[],
  listing: HistoryListing,
): DatabaseFileViewItem[] {
  const known = new Set(existing.map((file) => `${file.name}\u0000${file.insertedAt}`));
  const added = restoredFiles(listing).filter(
    (file) => !known.has(`${file.name}\u0000${file.insertedAt}`),
  );
  return [...existing, ...added].sort((a, b) => a.insertedAt - b.insertedAt);
}

/**
 * What the screen does with the stored list when it arrives.
 *
 * - `restore`: nothing is on screen, so the stored versions show and their
 *   files are analyzed.
 * - `defer`: new files are being saved; the list is kept and merged once the
 *   save settles (`takePendingRestore`).
 * - `reanalyze`: files picked before the list arrived keep the analysis that
 *   is running; once it ends, the caller re-runs it with the merged list so the
 *   stored versions are not dropped.
 */
export type HistoryRestorePlan = 'restore' | 'defer' | 'reanalyze' | 'none';

export function planHistoryRestore(input: {
  restoredCount: number;
  fileCount: number;
  savingDb: boolean;
}): HistoryRestorePlan {
  if (input.restoredCount === 0) return 'none';
  if (input.savingDb) return 'defer';
  if (input.fileCount === 0) return 'restore';
  return 'reanalyze';
}

/** What a save run needs from the screen; everything else is pure. */
export interface HistorySaveDeps {
  /** True once the tab is gone; the run then stops between files. */
  isClosed: () => boolean;
  /** Reads the file's content as base64, ready for `/api/history/add`. */
  read: (file: File) => Promise<string>;
  /** Stores one version and returns the server's own insert time and id. */
  add: (request: { filename: string; contentBase64: string }) => Promise<{
    insertDateMs: number;
    versionId: string;
  }>;
  /** Records that the screen's file now has a stored version. */
  saved: (mapping: { id: string; insertDateMs: number; versionId: string }) => void;
  /** A file is too large to be added, with the reason to show. */
  rejected: (file: DatabaseFileViewItem, error: AppError) => void;
  /** A 403/409: the server cannot keep history for this client. */
  unavailable: (status: number | null) => void;
}

/**
 * Saves every file into the history, one after another, and reports each one
 * as soon as the server answers.
 *
 * A file over the analysis path's size limit is never read or sent: it is
 * reported through `rejected` and keeps its version free for a later add.
 * A run is never cancelled by a later add: files accepted on screen must reach
 * the server, so only closing the tab stops the run (between two files).
 * Another failure leaves the screen's copy in place for the next add to retry.
 * A 403/409 means no further file can be stored here, so the run ends after
 * reporting it once.
 */
export async function saveHistoryFiles(
  items: readonly DatabaseFileViewItem[],
  deps: HistorySaveDeps,
): Promise<void> {
  for (const item of items) {
    if (deps.isClosed()) return;
    const tooLarge = historyInsertError(item.size);
    if (tooLarge !== null) {
      deps.rejected(item, tooLarge);
      continue;
    }
    let contentBase64: string;
    try {
      contentBase64 = await deps.read(item.file);
      if (deps.isClosed()) return;
    } catch {
      continue;
    }
    try {
      const stored = await deps.add({ filename: item.name, contentBase64 });
      if (deps.isClosed()) return;
      deps.saved({ id: item.id, insertDateMs: stored.insertDateMs, versionId: stored.versionId });
    } catch (error) {
      if (isHistoryUnavailable(error)) {
        deps.unavailable(isAppError(error) ? error.status ?? null : null);
        return;
      }
    }
  }
}

/**
 * Where a file that is no longer in the history belongs: `null` keeps it,
 * `'drop'` removes the whole file and `'forget-version'` keeps the file but
 * clears the stored version id it can no longer read back.
 */
export type StaleFilePlan = 'drop' | 'forget-version' | null;

/**
 * What to do with `keep` after `removed` left the history. A file whose own
 * stored version was removed is dropped when it was only a stored copy, and
 * kept with its on-screen content when this screen still holds it. A file that
 * was never removed stays.
 */
export function planStaleFile(
  file: DatabaseFileViewItem,
  removed: ReadonlySet<string>,
): StaleFilePlan {
  if (!removed.has(modelId(file))) return null;
  return hasContent(file) ? 'forget-version' : 'drop';
}

/**
 * The screen's files without versions that were deleted from the history.
 *
 * - A file that was only a stored copy is removed.
 * - A file whose content is still on screen keeps it and loses its stored
 *   version id, so the next request sends the copy on screen instead of
 *   looking up a version the server no longer has.
 *
 * Returns `files` itself when no file was affected.
 */
export function dropStaleHistoryEntries(
  files: readonly DatabaseFileViewItem[],
  removedVersionIds: ReadonlySet<string>,
): DatabaseFileViewItem[] {
  let changed = false;
  const next: DatabaseFileViewItem[] = [];
  for (const file of files) {
    const plan = planStaleFile(file, removedVersionIds);
    if (plan === null) {
      next.push(file);
      continue;
    }
    changed = true;
    if (plan === 'forget-version') {
      const { serverVersionId: _removedVersionId, ...rest } = file;
      next.push({ ...rest, source: 'memory' });
    }
  }
  return changed ? next : (files as DatabaseFileViewItem[]);
}

/**
 * The history after `removedVersionIds` were deleted: no pin points at one of
 * them any more, so `resolveVersion` falls back to the newest or oldest version
 * that remains. Returns `state` itself when nothing changed.
 */
export function historyAfterRemoval(
  state: HistoryState,
  removedVersionIds: ReadonlySet<string>,
): HistoryState {
  if (removedVersionIds.size === 0) return state;
  const pins: Record<string, string> = {};
  let changed = false;
  for (const [name, versionId] of Object.entries(state.pins)) {
    if (removedVersionIds.has(versionId)) changed = true;
    else pins[name] = versionId;
  }
  return changed ? { ...state, pins } : state;
}
