/**
 * Stores the files a tab accepted as new versions of the shared file history
 * (`POST /api/history/add`), one after another. The tab passes the calls in
 * (`HistorySaveDeps`), so the run is tested without a server.
 */
import { isAppError } from './errors.ts';
import { isHistoryUnavailable } from './historyApi.ts';

/** A file to store: its on-screen id, the name to store it under, and its content. */
export interface HistorySaveItem<F extends Blob = File> {
  id: string;
  name: string;
  file: F;
}

/** What a save run needs from the screen; everything else is pure. */
export interface HistorySaveDeps<F extends Blob = File> {
  /** True once the tab is gone; the run then stops between files. */
  isClosed: () => boolean;
  /** Reads the file's content as base64, ready for `/api/history/add`. */
  read: (file: F) => Promise<string>;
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
   * with an error status): the tab may try them once more (the DB tab: its
   * next save, `filesToStoreAgain`). A file whose answer never arrived
   * (network) may be stored already, so it is not sent again. Files stored
   * later in the same save are still reported through `saved`.
   */
  failed?: (names: readonly string[], retryIds: readonly string[]) => void;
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
async function saveOneHistoryFile<F extends Blob>(
  item: HistorySaveItem<F>,
  deps: HistorySaveDeps<F>,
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
export async function saveHistoryItems<F extends Blob>(
  items: readonly HistorySaveItem<F>[],
  deps: HistorySaveDeps<F>,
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

/** `saveHistoryItems` for the tabs that keep each added file as a `File`. */
export function saveHistoryFiles(
  items: readonly HistorySaveItem[],
  deps: HistorySaveDeps,
): Promise<void> {
  return saveHistoryItems(items, deps);
}
