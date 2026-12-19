/**
 * The DB tab's side of the shared same-name file list (`lib/historyList.ts`):
 * it turns the files on screen into the list history and picks the version
 * analyze/save send for each name.
 *
 * Everything here is pure, so the list can be tested without a DOM.
 */
import {
  screenBaselineFiles,
  screenHistoryRows,
  screenListHistory,
  screenServerIds,
  type HistoryRow,
  type HistoryState,
  type ListHistory,
  type ListingHistoryVersion,
} from '../../lib/historyList.ts';
import { listCopy } from './copy.ts';
import type { DatabaseFileItemWithHistory } from './state.ts';

/** The screen's files as the list history under `state`. */
export function listHistoryFromState(
  files: readonly DatabaseFileItemWithHistory[],
  state: HistoryState,
  listing: readonly ListingHistoryVersion[],
): ListHistory {
  return screenListHistory(files, state, listing);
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
  return screenServerIds(files, listing);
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
  return screenHistoryRows(files, state, listing, {
    busyName,
    pressSeq,
    removeLabel: listCopy.removeFile,
  });
}

/** The on-screen file each name's baseline version is, in first-inserted order. */
export function pickBaseline(
  files: readonly DatabaseFileItemWithHistory[],
  state: HistoryState,
): DatabaseFileItemWithHistory[] {
  return screenBaselineFiles(files, state);
}

/** The total size of the versions one row per name would send. */
export function baselineTotalBytes(
  files: readonly DatabaseFileItemWithHistory[],
  state: HistoryState,
): number {
  return pickBaseline(files, state).reduce((sum, file) => sum + file.size, 0);
}
