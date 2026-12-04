import { applyPinByName, historyFromVersions, resolveVersion, type FileHistory } from '../../lib/fileHistory.ts';
import { databaseErrorCopy } from './copy.ts';
import { AppError, isAppError } from '../../lib/errors.ts';
import type { HistoryListing } from './api.ts';
import type { DatabaseFileViewItem } from './state.ts';

/**
 * Keeps the DB build tab's file list in step with the shared file history
 * (`lib/fileHistory.ts`):
 * - the version used for a name follows `resolveVersion` (pin > tab default),
 * - analyze and save send exactly one base version per name,
 * - a file the server kept is read back only when a request needs it.
 *
 * `historyFromFiles`, `restoredFiles` and `pickHistoryVersion` are pure;
 * `collectRequestFiles` reads originals through an injected function so it
 * runs in a unit test.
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

/** The version id the shared model uses for a file: the server's id when there is one. */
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
    // The content is fetched only when a request needs it.
    file: new File([], name),
    name,
    size,
    insertedAt: insertDateMs,
    source: 'server',
    serverVersionId: versionId,
  };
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

export type CollectedFiles =
  | { type: 'ready'; files: DatabaseFileViewItem[] }
  | { type: 'unavailable'; status: number | null };

/**
 * The files one analyze/save request should send. A version held only on the
 * server is read back through `fetchContent` first; when that read fails for
 * another reason, the version is skipped so a broken record never blocks the
 * rest. A 403/409 means the server cannot keep or serve history here, and the
 * caller falls back to the files this screen holds.
 */
export async function collectRequestFiles(
  files: readonly DatabaseFileViewItem[],
  state: HistoryState,
  fetchContent: (version: HistoryFetch) => Promise<File>,
): Promise<CollectedFiles> {
  const picked = pickHistoryVersion(files, state);
  const ready: DatabaseFileViewItem[] = [];
  for (const file of picked) {
    if (file.source === 'memory' || file.serverVersionId === undefined) {
      ready.push(file);
      continue;
    }
    let content: File;
    try {
      content = await fetchContent({
        name: file.name,
        insertDateMs: file.insertedAt,
        versionId: file.serverVersionId,
      });
    } catch (error) {
      if (isAppError(error) && (error.status === 403 || error.status === 409)) {
        return { type: 'unavailable', status: error.status };
      }
      continue;
    }
    ready.push({ ...file, file: content, size: content.size });
  }
  return { type: 'ready', files: ready };
}

/** Files the server can no longer serve (403/409) go back to the copies held in this screen. */
export function fallbackToMemoryFiles(files: readonly DatabaseFileViewItem[]): DatabaseFileViewItem[] {
  return files.filter((file) => file.source === 'memory');
}

/** Short notice for the fallback; analysis still runs with the files on screen. */
export function historyUnavailableNotice(status: number | null): AppError {
  return new AppError({
    kind: status === 403 ? 'forbidden' : 'request',
    ...databaseErrorCopy.historyNotSaved,
    status: status ?? undefined,
  });
}
