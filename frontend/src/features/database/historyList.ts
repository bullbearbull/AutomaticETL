/**
 * The DB tab's side of the shared same-name file list (`lib/historyList.ts`):
 * it turns the files on screen into the list history and picks the version
 * analyze/save send for each name.
 *
 * Everything here is pure, so the list can be tested without a DOM.
 */
import {
  groupsOf,
  normalizedPins,
  resolveBaseline,
  rowForGroup,
  type HistoryListVersion,
  type HistoryRow,
  type HistoryState,
  type ListHistory,
  type ListingHistoryVersion,
} from '../../lib/historyList.ts';
import { listCopy } from './copy.ts';
import { modelId } from './history.ts';
import type { DatabaseFileItemWithHistory } from './state.ts';

/**
 * The versions on screen with the applied period the listing reports for the
 * same id (a version the screen holds has no dates of its own), ordered by
 * insert. The listing never adds a version: the list shows what analyze/save
 * can send.
 */
function allVersions(
  files: readonly DatabaseFileItemWithHistory[],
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
  return files
    .map((file): HistoryListVersion => {
      const id = modelId(file);
      return { id, name: file.name, insertedAt: file.insertedAt, ...dates.get(id) };
    })
    .sort((a, b) => a.insertedAt - b.insertedAt);
}

/**
 * The server pins as the list uses them, keyed by the shared name key
 * (`nameKey`, NFC). `resolveVersion` looks a pin up by that key, while the
 * listing and the server report names as they were stored (macOS may send an
 * NFD name), so the raw keys are normalized here. The row, the Set box and the
 * total size then pick the same version analyze sends, which normalizes its
 * pins the same way (`historyFromFiles`).
 */
function pinsForScreen(state: HistoryState): Record<string, string> {
  return normalizedPins(state.pins);
}

/** The screen's files as the list history under `state`. */
export function listHistoryFromState(
  files: readonly DatabaseFileItemWithHistory[],
  state: HistoryState,
  listing: readonly ListingHistoryVersion[],
): ListHistory {
  return { versions: allVersions(files, listing), pinned: pinsForScreen(state) };
}

/**
 * The stored version id of every model id on screen, for the rows and Set
 * presses: a saved file carries its own id, and a restored placeholder (whose
 * model id is the stored id) is stored already.
 */
export function serverIdsOf(
  files: readonly DatabaseFileItemWithHistory[],
  listing: readonly ListingHistoryVersion[],
): Map<string, string> {
  const ids = new Map<string, string>();
  for (const file of files) {
    if (file.serverVersionId !== undefined) ids.set(modelId(file), file.serverVersionId);
  }
  for (const version of listing) ids.set(version.versionId, version.versionId);
  return ids;
}

/**
 * The whole list: one row per name, with the version analyze/save would send.
 * `busyName` marks the name whose Set waits for the server.
 */
export function fileHistoryRows(
  files: readonly DatabaseFileItemWithHistory[],
  state: HistoryState,
  listing: readonly ListingHistoryVersion[],
  busyName: string | null,
  pressSeq: number,
): HistoryRow[] {
  const history = listHistoryFromState(files, state, listing);
  const maps = {
    serverIds: serverIdsOf(files, listing),
    fileIds: new Map(files.map((file) => [modelId(file), file.id])),
    removeLabel: listCopy.removeFile,
  };
  const rows: HistoryRow[] = [];
  for (const group of groupsOf(history)) {
    const baseline = resolveBaseline(history, group.name, state.policy);
    if (baseline === null) continue;
    rows.push(rowForGroup(group, baseline, state, maps, busyName, pressSeq));
  }
  return rows;
}

/** The on-screen file each name's baseline version is, in first-inserted order. */
export function pickBaseline(
  files: readonly DatabaseFileItemWithHistory[],
  state: HistoryState,
): DatabaseFileItemWithHistory[] {
  const history: ListHistory = {
    versions: allVersions(files, []),
    pinned: pinsForScreen(state),
  };
  const byId = new Map(files.map((file) => [modelId(file), file]));
  const result: DatabaseFileItemWithHistory[] = [];
  for (const group of groupsOf(history)) {
    const version = resolveBaseline(history, group.name, state.policy);
    if (version === null) continue;
    const file = byId.get(version.id);
    if (file !== undefined) result.push(file);
  }
  return result;
}

/** The total size of the versions one row per name would send. */
export function baselineTotalBytes(
  files: readonly DatabaseFileItemWithHistory[],
  state: HistoryState,
): number {
  return pickBaseline(files, state).reduce((sum, file) => sum + file.size, 0);
}
