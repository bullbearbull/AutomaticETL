import {
  applyPinByName,
  historyFromVersions,
  nameKey,
  resolveVersion,
  type FileHistory,
} from '../../lib/fileHistory.ts';
import { databaseErrorCopy, fileHistoryCopy } from './copy.ts';
import { AppError, isAppError } from '../../lib/errors.ts';
import { formatBytes, MAX_UPLOAD_BYTES } from '../../lib/files.ts';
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
 * `mergeRestoredFiles`, `planHistoryRestore`, `restoreReady`,
 * `baselineIdsChanged`, `requestFilesAfterAdd` and `saveHistoryFiles` (with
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
export function modelId(file: Pick<DatabaseFileViewItem, 'id' | 'serverVersionId'>): string {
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

/**
 * A version left out before reading because the size the history list reports
 * is over the upload limit. It is never fetched from the server.
 */
export interface TooLargeVersion extends UnreadableVersion {
  size: number;
}

export type CollectedFiles =
  | {
      type: 'ready';
      files: DatabaseFileViewItem[];
      unreadable: string[];
      /** The same versions as `unreadable`, with the on-screen id each one has. */
      failed: UnreadableVersion[];
      /** Versions over the size limit, with the listed size that held them back. */
      tooLarge: TooLargeVersion[];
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
      /** Versions over the size limit, with the listed size that held them back. */
      tooLarge: TooLargeVersion[];
    };

/**
 * The files to send when history is unavailable: only versions whose content
 * this screen holds, one per name.
 *
 * - A name whose version (`pickHistoryVersion`) has content is sent as it is.
 * - A name whose version is a placeholder gets the newest version of the same
 *   name that this screen holds, so a name never silently drops out.
 * - A name the screen holds no usable version of is left out.
 *
 * Versions are matched by the shared model's name key (`nameKey`), so two
 * spellings of one name (NFC/NFD) count as one name.
 */
export function fallbackFiles(
  files: readonly DatabaseFileViewItem[],
  state: HistoryState,
): DatabaseFileViewItem[] {
  const result: DatabaseFileViewItem[] = [];
  for (const file of pickHistoryVersion(files, state)) {
    const chosen = hasContent(file) ? file : latestHeldOfName(files, nameKey(file.name));
    if (chosen !== null) result.push(chosen);
  }
  return result;
}

/** The newest version of `key` that this screen holds, or `null`. */
function latestHeldOfName(
  files: readonly DatabaseFileViewItem[],
  key: string,
): DatabaseFileViewItem | null {
  const held = files
    .filter((file) => nameKey(file.name) === key && hasContent(file))
    .sort((a, b) => b.insertedAt - a.insertedAt || b.id.localeCompare(a.id));
  return held[0] ?? null;
}

/**
 * The baseline version of `name` among `files` (pin first, then the tab
 * default), or `null` when no version of the name is left.
 */
function repickBaseline(
  files: readonly DatabaseFileViewItem[],
  name: string,
  state: HistoryState,
): DatabaseFileViewItem | null {
  const key = nameKey(name);
  const sameName = files.filter((file) => nameKey(file.name) === key);
  if (sameName.length === 0) return null;
  return pickHistoryVersion(sameName, state)[0] ?? null;
}

/** The request one `fetchContent` call describes. */
function fetchOf(file: DatabaseFileViewItem): HistoryFetch {
  return { name: file.name, insertDateMs: file.insertedAt, versionId: file.serverVersionId ?? file.id };
}

/**
 * The files of a 403/409 fallback: versions already read are kept as they are
 * and every name not read yet is replaced by its on-screen version.
 */
function fallbackAfterUnavailable(
  ready: readonly DatabaseFileViewItem[],
  files: readonly DatabaseFileViewItem[],
  state: HistoryState,
): DatabaseFileViewItem[] {
  const result = [...ready];
  for (const file of fallbackFiles(files, state)) {
    const key = nameKey(file.name);
    if (result.some((entry) => nameKey(entry.name) === key)) continue;
    result.push(file);
  }
  return result;
}

type ReadOutcome =
  | { kind: 'content'; file: DatabaseFileViewItem }
  | { kind: 'failed'; file: DatabaseFileViewItem }
  | { kind: 'tooLarge'; file: DatabaseFileViewItem }
  | { kind: 'unavailable'; status: number };

/**
 * Reads one placeholder's content; failures are reported, not thrown (abort is).
 * A placeholder whose listed size is over `maxBytes` is never fetched.
 */
async function readPlaceholder(
  file: DatabaseFileViewItem,
  fetchContent: (version: HistoryFetch) => Promise<File>,
  maxBytes: number,
): Promise<ReadOutcome> {
  if (file.size > maxBytes) return { kind: 'tooLarge', file };
  try {
    const content = await fetchContent(fetchOf(file));
    return { kind: 'content', file: { ...file, file: content, size: content.size } };
  } catch (error) {
    if (isAppError(error) && error.kind === 'aborted') throw error;
    if (isAppError(error) && (error.status === 403 || error.status === 409)) {
      return { kind: 'unavailable', status: error.status };
    }
    return { kind: 'failed', file };
  }
}

/** Names and ids of the versions that could not be read or were too large. */
type FailedLists = Pick<Extract<CollectedFiles, { type: 'ready' }>, 'unreadable' | 'failed' | 'tooLarge'>;

function failedLists(
  failed: readonly DatabaseFileViewItem[],
  tooLarge: readonly DatabaseFileViewItem[],
): FailedLists {
  return {
    unreadable: failed.map((file) => file.name),
    failed: failed.map((file) => ({ name: file.name, id: file.id })),
    tooLarge: tooLarge.map((file) => ({ name: file.name, id: file.id, size: file.size })),
  };
}

/** What one read pass collected: versions to send, failures, and the stop status. */
interface ReadPass {
  ready: DatabaseFileViewItem[];
  failed: DatabaseFileViewItem[];
  tooLarge: DatabaseFileViewItem[];
  unavailableStatus: number | null;
}

/**
 * Reads every placeholder of one candidate list and sorts the files into what
 * to send and what failed. Returns the 403/409 status as `unavailableStatus`
 * and stops at that version, keeping the files read so far.
 */
async function readCandidates(
  picked: readonly DatabaseFileViewItem[],
  fetchContent: (version: HistoryFetch) => Promise<File>,
  maxBytes: number,
): Promise<ReadPass> {
  const pass: ReadPass = { ready: [], failed: [], tooLarge: [], unavailableStatus: null };
  for (const file of picked) {
    if (hasContent(file)) {
      pass.ready.push(file);
      continue;
    }
    const outcome = await readPlaceholder(file, fetchContent, maxBytes);
    if (outcome.kind === 'unavailable') {
      pass.unavailableStatus = outcome.status;
      return pass;
    }
    if (outcome.kind === 'failed') pass.failed.push(outcome.file);
    else if (outcome.kind === 'tooLarge') pass.tooLarge.push(outcome.file);
    else pass.ready.push(outcome.file);
  }
  return pass;
}

/**
 * The state with the failed names' pins removed, so each re-pick uses the tab
 * default. Pins are stored under the name the listing reported, which may be
 * spelled differently (NFC/NFD) from the failed name, so keys are matched by
 * the shared name key.
 */
function withoutPins(state: HistoryState, names: Iterable<string>): HistoryState {
  const keys = new Set(names);
  const pins: Record<string, string> = {};
  for (const [name, versionId] of Object.entries(state.pins)) {
    if (!keys.has(nameKey(name))) pins[name] = versionId;
  }
  return { ...state, pins };
}

/**
 * The files one analyze/save request should send. A placeholder for a version
 * held only on the server is read back through `fetchContent` first; a file
 * whose content this screen already holds is sent as it is.
 *
 * When a version's content cannot be read (anything except 403/409/cancel),
 * that version is named in `unreadable` and leaves the candidates, and the
 * name's baseline is picked again among the versions that remain: content the
 * screen holds is sent, another placeholder is read back. The name is only
 * dropped when no version of it is left.
 *
 * A 403/409 means the server cannot keep or serve history here. Versions
 * already read are kept and every name not read yet is replaced by its
 * on-screen version (`fallbackFiles`), together with `unavailableStatus`.
 * Versions that failed before stay in `unreadable`, so the caller shows them.
 *
 * A cancelled read (a newer analysis replaced this one) is not a failure of
 * the stored version: it is rethrown as it is, so the caller keeps the file
 * list untouched.
 */
export async function collectRequestFiles(
  files: readonly DatabaseFileViewItem[],
  state: HistoryState,
  fetchContent: (version: HistoryFetch) => Promise<File>,
  maxBytes: number = MAX_UPLOAD_BYTES,
): Promise<CollectedFiles> {
  const ready: DatabaseFileViewItem[] = [];
  const failed: DatabaseFileViewItem[] = [];
  const tooLarge: DatabaseFileViewItem[] = [];
  // Names already settled (sent or read): a later failure of another name must
  // not pick them again, or one name would be sent twice in the same request.
  const settled = new Set<string>();
  let recheckState = state;
  let picked = pickHistoryVersion(files, state);
  while (picked.length > 0) {
    const pass = await readCandidates(picked, fetchContent, maxBytes);
    ready.push(...pass.ready);
    failed.push(...pass.failed);
    tooLarge.push(...pass.tooLarge);
    for (const file of pass.ready) settled.add(nameKey(file.name));
    if (pass.unavailableStatus !== null) {
      return {
        type: 'ready',
        files: fallbackAfterUnavailable(ready, files, state),
        ...failedLists(failed, tooLarge),
        unavailableStatus: pass.unavailableStatus,
      };
    }
    // Only the names that failed in this pass are picked again.
    const unseen = [...pass.failed, ...pass.tooLarge];
    const retryNames = new Set(unseen.map((file) => nameKey(file.name)));
    recheckState = withoutPins(recheckState, retryNames);
    const recheck = repickAfterFailures(
      files,
      [...failed, ...tooLarge],
      retryNames,
      recheckState,
      settled,
    );
    picked = recheck.read;
    // A re-picked version is sent once per name, even when the name is picked
    // again in a later pass.
    for (const file of recheck.send) {
      if (ready.some((entry) => nameKey(entry.name) === nameKey(file.name))) continue;
      ready.push(file);
      settled.add(nameKey(file.name));
    }
  }
  if (ready.length === 0 && (failed.length > 0 || tooLarge.length > 0)) {
    return { type: 'empty', ...failedLists(failed, tooLarge) };
  }
  return { type: 'ready', files: ready, ...failedLists(failed, tooLarge), unavailableStatus: null };
}

/**
 * What each name that failed in the current pass does next: send its re-picked
 * baseline when the screen holds the content, read it when it is another
 * placeholder, or drop the name when no version of it is left. A name in
 * `settled` was already sent or read for this request and is left alone.
 */
function repickAfterFailures(
  files: readonly DatabaseFileViewItem[],
  failed: readonly DatabaseFileViewItem[],
  retryNames: ReadonlySet<string>,
  state: HistoryState,
  settled: ReadonlySet<string>,
): { read: DatabaseFileViewItem[]; send: DatabaseFileViewItem[] } {
  const failedIds = new Set(failed.map((file) => file.id));
  const remaining = files.filter((file) => !failedIds.has(file.id));
  const read: DatabaseFileViewItem[] = [];
  const send: DatabaseFileViewItem[] = [];
  for (const name of retryNames) {
    if (settled.has(name)) continue;
    const baseline = repickBaseline(remaining, name, state);
    if (baseline === null) continue;
    if (hasContent(baseline)) send.push(baseline);
    else if (!read.some((entry) => entry.id === baseline.id)) read.push(baseline);
  }
  return { read, send };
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

/**
 * Short, non-sticky notice for files a save could not store (500, network):
 * the screen keeps them and analysis continues with them.
 */
export function historySaveFailedNotice(names: readonly string[]): AppError {
  return new AppError({ kind: 'request', ...databaseErrorCopy.historySaveFailed(names) });
}

/**
 * Short notice for a Set press the server refused (403/409/500/network): the
 * list puts the box back and shows this once, then the user can try again.
 */
export function historyPinFailedNotice(): AppError {
  return new AppError({ kind: 'request', ...fileHistoryCopy.setFailed });
}

/**
 * Short notice for an unpin this screen did not send: another window pinned
 * another version of the name meanwhile, so that pin is kept and the list
 * shows it.
 */
export function historyPinChangedNotice(): AppError {
  return new AppError({ kind: 'request', ...fileHistoryCopy.setChanged });
}

/** Error for stored versions the server could not return, naming each one. */
export function unreadableVersionError(names: readonly string[]): AppError {
  return new AppError({ kind: 'unreadable', ...databaseErrorCopy.historyFilesUnreadable(names) });
}

/**
 * Error for stored versions left out before reading because the size the
 * history list reports is over the limit. Names the files and the size limit.
 */
export function historyVersionTooLargeError(
  versions: readonly { name: string; size: number }[],
  maxBytes: number = MAX_UPLOAD_BYTES,
): AppError {
  const names = versions.map((version) => version.name);
  const largest = versions.reduce((max, version) => Math.max(max, version.size), 0);
  return new AppError({
    kind: 'tooLarge',
    ...databaseErrorCopy.historyVersionTooLarge(names, formatBytes(largest), formatBytes(maxBytes)),
  });
}

/** One skipped-file entry per version the request could not use, with its reason. */
export function collectedRejectedEntries(collected: {
  unreadable: readonly string[];
  tooLarge: readonly TooLargeVersion[];
}): Array<{ name: string; error: AppError }> {
  const entries = collected.unreadable.map((name) => ({
    name,
    error: unreadableVersionError([name]),
  }));
  for (const version of collected.tooLarge) {
    entries.push({ name: version.name, error: historyVersionTooLargeError([version]) });
  }
  return entries;
}

/** The on-screen ids of every version the request left out (unreadable or too large). */
export function collectedFailedIds(collected: {
  failed: readonly UnreadableVersion[];
  tooLarge: readonly TooLargeVersion[];
}): string[] {
  return [...collected.failed, ...collected.tooLarge].map((version) => version.id);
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
  tooLarge: readonly TooLargeVersion[] = [],
): AppError {
  if (unreadable.length > 0) return unreadableVersionError(unreadable);
  if (tooLarge.length > 0) return historyVersionTooLargeError(tooLarge);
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
 * The name and insert time that identify a file without a server version id,
 * shared with the reducer's `restoreHistory`.
 */
export function storedKey(file: Pick<DatabaseFileViewItem, 'name' | 'insertedAt'>): string {
  return `${nameKey(file.name)}\u0000${file.insertedAt}`;
}

/**
 * Two rows are the same stored version when both carry a server version id and
 * the ids match. A version id decides alone: an unsaved file with no id stays
 * next to the stored version of the same name and time.
 */
export function isSameStoredVersion(
  left: Pick<DatabaseFileViewItem, 'name' | 'insertedAt' | 'serverVersionId'>,
  right: Pick<DatabaseFileViewItem, 'name' | 'insertedAt' | 'serverVersionId'>,
): boolean {
  if (left.serverVersionId !== undefined || right.serverVersionId !== undefined) {
    return left.serverVersionId !== undefined && left.serverVersionId === right.serverVersionId;
  }
  return storedKey(left) === storedKey(right);
}

/**
 * The listing's versions plus the files already on screen, without a file that
 * appears twice. A stored version is left out when the screen already shows a
 * file with the same server version id (a saved file next to the listing's
 * placeholder). Only when one of the two has no version id is it matched by
 * the same name at the same millisecond instead, so a list that arrives twice
 * does not double an entry while a stored copy stays next to an unsaved pick.
 */
export function mergeRestoredFiles(
  existing: readonly DatabaseFileViewItem[],
  listing: HistoryListing,
): DatabaseFileViewItem[] {
  const added: DatabaseFileViewItem[] = [];
  for (const file of restoredFiles(listing)) {
    if (existing.some((known) => isSameStoredVersion(known, file))) continue;
    if (added.some((known) => isSameStoredVersion(known, file))) continue;
    added.push(file);
  }
  return [...existing, ...added].sort((a, b) => a.insertedAt - b.insertedAt);
}

/**
 * The pinned stored versions of `listing` that are not on screen. Another
 * window can pin a version this screen never loaded; without its placeholder
 * the pin names nothing here, and a request falls back to another version of
 * the name.
 */
export function missingPinnedVersions(
  existing: readonly DatabaseFileViewItem[],
  listing: HistoryListing,
): DatabaseFileViewItem[] {
  const pinned = new Set(Object.values(pinsFromListing(listing)));
  return restoredFiles(listing).filter(
    (file) =>
      file.serverVersionId !== undefined &&
      pinned.has(file.serverVersionId) &&
      !existing.some((known) => isSameStoredVersion(known, file)),
  );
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

/**
 * Whether a stored list that arrived earlier can be merged into the screen
 * now. A save, a running analysis or revalidation, or the DB auto-download
 * would otherwise be replaced by the merged list's analysis, so the merge waits
 * for the screen to settle.
 */
export function restoreReady(input: {
  savingDb: boolean;
  phase: string;
  autoDownloading: boolean;
}): boolean {
  if (input.savingDb || input.autoDownloading) return false;
  return input.phase !== 'analyzing' && input.phase !== 'revalidating';
}

/**
 * The file ids one analyze request sends for `files` under `state`, one
 * baseline version per name (`pickHistoryVersion`).
 */
function baselineIds(files: readonly DatabaseFileViewItem[], state: HistoryState): string[] {
  return pickHistoryVersion(files, state).map((file) => file.id);
}

/**
 * True when the baseline `pickHistoryVersion` picks changed between two
 * history states, so a listing's new pins or policy must start a new analysis
 * even when it adds no file to the screen.
 */
export function baselineIdsChanged(
  files: readonly DatabaseFileViewItem[],
  before: HistoryState,
  after: HistoryState,
): boolean {
  const prev = baselineIds(files, before);
  const next = baselineIds(files, after);
  return prev.length !== next.length || prev.some((id, index) => id !== next[index]);
}

/**
 * True when storing files moved the baseline to another version. The server's
 * insert time replaces the one the screen picked (`markFilesSaved`), so a
 * file can become the newest or the oldest of its name only once it is
 * stored. A version is compared by its stored id once it has one, so a saved
 * file and the placeholder of the same stored version are the same baseline.
 */
export function savedBaselineChanged(
  before: readonly DatabaseFileViewItem[],
  after: readonly DatabaseFileViewItem[],
  state: HistoryState,
): boolean {
  const afterById = new Map(after.map((file) => [file.id, file]));
  const keyOf = (file: DatabaseFileViewItem) =>
    (afterById.get(file.id) ?? file).serverVersionId ?? file.id;
  const prev = pickHistoryVersion(before, state).map(keyOf);
  const next = pickHistoryVersion(after, state).map(keyOf);
  return prev.length !== next.length || prev.some((key, index) => key !== next[index]);
}

/**
 * Whether the stored list under a `reanalyze` plan compares its baseline
 * against `before` later. The analysis that was running may still be running
 * when the merge is tried, so the history from before the listing arrived is
 * kept for the merge that follows, in the same way as a deferred save.
 */
export function keepPendingHistoryBefore(plan: HistoryRestorePlan): boolean {
  return plan === 'defer' || plan === 'reanalyze';
}

/** The files a request would send for the files on screen plus `newItems`. */
export function requestFilesAfterAdd<T extends DatabaseFileViewItem>(
  files: readonly T[],
  newItems: readonly T[],
  state: HistoryState,
): DatabaseFileViewItem[] {
  return pickHistoryVersion([...files, ...newItems], state);
}

/** Placeholder items for handoff files that have not joined the screen yet. */
function handoffPlaceholders<T extends DatabaseFileViewItem>(
  files: readonly T[],
  newItems: readonly T[],
  reservedHandoffFiles: readonly File[],
): DatabaseFileViewItem[] {
  const latestExisting = files.reduce((max, item) => Math.max(max, item.insertedAt), 0);
  const latestNew = newItems.reduce((max, item) => Math.max(max, item.insertedAt), 0);
  const baseInsertedAt = Math.max(Date.now(), latestExisting, latestNew) + 1;
  return reservedHandoffFiles.map((file, index) => ({
    id: `pending-handoff-${index}`,
    file,
    name: file.name,
    size: file.size,
    insertedAt: baseInsertedAt + index,
    source: 'memory',
  }));
}

/**
 * The files a request would send after `newItems` and deferred handoff files both join.
 * Matches `requestFilesAfterAdd` under Latest, Oldest, and Set pins so unapplied
 * same-name replacements do not double-count or consume capacity while pinned/oldest.
 */
export function requestFilesAfterAddWithReserved<T extends DatabaseFileViewItem>(
  files: readonly T[],
  newItems: readonly T[],
  reservedHandoffFiles: readonly File[],
  state: HistoryState,
): DatabaseFileViewItem[] {
  if (reservedHandoffFiles.length === 0) {
    return requestFilesAfterAdd(files, newItems, state);
  }
  const pendingItems = handoffPlaceholders(files, newItems, reservedHandoffFiles);
  return pickHistoryVersion([...files, ...newItems, ...pendingItems], state);
}

/** The same file object appears once, in the order the lists give it. */
function uniqueFiles(...lists: ReadonlyArray<readonly DatabaseFileViewItem[]>): DatabaseFileViewItem[] {
  const seen = new Set<DatabaseFileViewItem>();
  const result: DatabaseFileViewItem[] = [];
  for (const list of lists) {
    for (const file of list) {
      if (seen.has(file)) continue;
      seen.add(file);
      result.push(file);
    }
  }
  return result;
}

/**
 * Every file the server receives for an add: each new item is stored in the
 * history (`POST /api/history/add`) and the baseline picked after they join is
 * sent for analysis (`POST /api/analyze-tables`). A file in both lists is
 * counted once.
 */
export function sentFilesAfterAdd<T extends DatabaseFileViewItem>(
  files: readonly T[],
  newItems: readonly T[],
  state: HistoryState,
): DatabaseFileViewItem[] {
  const analyzed = pickHistoryVersion([...files, ...newItems], state);
  return uniqueFiles(analyzed, newItems);
}

/**
 * Every file the server receives once `reservedHandoffFiles` also join after
 * this add: the new items and the handoff files stored in the history, plus the
 * baseline picked among all of them for analysis.
 */
export function sentFilesAfterAddWithReserved<T extends DatabaseFileViewItem>(
  files: readonly T[],
  newItems: readonly T[],
  reservedHandoffFiles: readonly File[],
  state: HistoryState,
): DatabaseFileViewItem[] {
  if (reservedHandoffFiles.length === 0) {
    return sentFilesAfterAdd(files, newItems, state);
  }
  const pendingItems = handoffPlaceholders(files, newItems, reservedHandoffFiles);
  const analyzed = pickHistoryVersion([...files, ...newItems, ...pendingItems], state);
  return uniqueFiles(analyzed, newItems, pendingItems);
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
  /** A 403/409: the server cannot keep history for this client. */
  unavailable: (status: number | null) => void;
  /**
   * Files this run could not store for any other reason (500, network). The
   * run ends with one short notice that names them; it does not retry them
   * itself. `retryIds` holds the screen's file ids of those the server surely
   * did not store (their content could not be read, or the server answered
   * with an error status): the next DB save tries them once more
   * (`filesToStoreAgain`). A file whose answer never arrived (network) may be
   * stored already, so it is not sent again. Files stored later in the same
   * save are still reported through `saved`.
   */
  failed?: (names: readonly string[], retryIds: readonly string[]) => void;
}

/**
 * The files a DB save stores again: those the server surely did not store in
 * an earlier run (see `HistorySaveDeps.failed`) that are still on screen with
 * their content and still have no stored version.
 */
export function filesToStoreAgain(
  files: readonly DatabaseFileViewItem[],
  failedIds: ReadonlySet<string>,
): DatabaseFileViewItem[] {
  return files.filter(
    (file) => failedIds.has(file.id) && file.serverVersionId === undefined && hasContent(file),
  );
}

/** What saving one file does next: keep going, or end the run. */
type SaveStep = {
  step: 'next' | 'stop';
  failed: boolean;
  /** For a failed file: true when the server surely did not store it. */
  retry?: boolean;
};

/**
 * Reads and stores one file. Returns `'stop'` when the tab closed or the
 * server cannot keep history here (403/409 ends the run after one notice);
 * every other failure leaves the screen's copy in place and is named once at
 * the end of the run, without retrying.
 */
async function saveOneHistoryFile(
  item: DatabaseFileViewItem,
  deps: HistorySaveDeps,
): Promise<SaveStep> {
  let contentBase64: string;
  try {
    contentBase64 = await deps.read(item.file);
  } catch {
    return { step: 'next', failed: true, retry: true };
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
    // An error status means the server answered without storing the file; with
    // no answer (network) the file may be stored already.
    return { step: 'next', failed: true, retry: isAppError(error) && error.status !== undefined };
  }
  return { step: 'next', failed: false };
}

/**
 * Saves every file into the history, one after another, and reports each one
 * as soon as the server answers.
 *
 * A run is never cancelled by a later add: files accepted on screen must reach
 * the server, so only closing the tab stops the run (between two files).
 * Another failure leaves the screen's copy in place and is reported once, with
 * every failed name, when the run ends; it is not retried here.
 * A 403/409 means no further file can be stored here, so the run ends after
 * reporting it once.
 */
export async function saveHistoryFiles(
  items: readonly DatabaseFileViewItem[],
  deps: HistorySaveDeps,
): Promise<void> {
  const failed: string[] = [];
  const retryIds: string[] = [];
  for (const item of items) {
    if (deps.isClosed()) break;
    const outcome = await saveOneHistoryFile(item, deps);
    if (outcome.failed) {
      failed.push(item.name);
      if (outcome.retry) retryIds.push(item.id);
    }
    if (outcome.step === 'stop') break;
  }
  if (failed.length > 0) deps.failed?.(failed, retryIds);
}
