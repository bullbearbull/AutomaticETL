/**
 * The extract tab's side of the shared same-name file list (`lib/historyList.ts`):
 * it turns the entries on screen into the list history and picks the version
 * whose extraction result each name shows.
 *
 * Everything here is pure, so the list can be tested without a DOM.
 */
import {
  groupsOf,
  resolveBaseline,
  rowForGroup,
  type HistoryRow,
  type HistoryState,
  type ListingHistoryVersion,
} from '../../lib/historyList.ts';
import { listCopy } from './copy.ts';
import { listHistoryFromState, modelId, serverIdsOf, type ExtractHistoryRef } from './history.ts';
import type { ExtractEntry } from './state.ts';

/**
 * The whole list: one row per name, with the version the tab reads for it.
 * `busyName` marks the name whose Set waits for the server.
 */
export function fileHistoryRows(
  entries: readonly ExtractHistoryRef[],
  state: HistoryState,
  listing: readonly ListingHistoryVersion[],
  busyName: string | null,
  pressSeq: number,
): HistoryRow[] {
  const history = listHistoryFromState(entries, state, listing);
  const maps = {
    serverIds: serverIdsOf(entries),
    fileIds: new Map(entries.map((entry) => [modelId(entry), entry.id])),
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

/** The total size of the baseline versions, one per name. */
export function baselineTotalBytes(entries: readonly ExtractEntry[], state: HistoryState): number {
  const history = listHistoryFromState(entries, state);
  let total = 0;
  const byId = new Map(entries.map((entry) => [modelId(entry), entry]));
  for (const group of groupsOf(history)) {
    const version = resolveBaseline(history, group.name, state.policy);
    if (version === null) continue;
    total += byId.get(version.id)?.size ?? 0;
  }
  return total;
}
