/**
 * Keeps the search tab's document list in step with the shared file history
 * (`lib/fileHistory.ts`, `lib/historyList.ts`):
 * - a document added with a name already on screen becomes a new version of
 *   that name; nothing is replaced,
 * - the index gets one baseline version per name (pin > tab default),
 * - a version the server kept is read back only when the index needs it.
 *
 * Everything here is pure, so it runs in a unit test without a DOM.
 */
import { fileHistoryCopy } from '../../copy/fileHistory.ts';
import { AppError } from '../../lib/errors.ts';
import { nameKey } from '../../lib/fileHistory.ts';
import { MAX_UPLOAD_BYTES } from '../../lib/files.ts';
import { listingForTab, type HistoryListing } from '../../lib/historyApi.ts';
import {
  normalizedPins,
  pinsAfterListing,
  pinsOfListing,
  screenBaselineFiles,
  type HistoryState,
} from '../../lib/historyList.ts';
import { searchErrorCopy } from './copy.ts';
import type { SearchFileItem } from './state.ts';

/** The part of the stored history this tab opens (its own document formats). */
export function searchListing(listing: HistoryListing): HistoryListing {
  return listingForTab(listing, 'search');
}

/** The same-name policy and the pins the stored list reports, keyed by `nameKey`. */
export function historyFromListing(listing: HistoryListing): HistoryState {
  return { policy: listing.policy, pins: normalizedPins(pinsOfListing(listing)) };
}

/**
 * The history a stored list leaves on screen. A Set answer that arrived after
 * the list was asked for is newer than the list, so the names in
 * `answeredSince` keep the pin `current` holds; every other name takes the
 * list's pin.
 */
export function historyAfterListing(
  listing: HistoryListing,
  current: HistoryState,
  answeredSince: ReadonlySet<string>,
): HistoryState {
  return { policy: listing.policy, pins: pinsAfterListing(pinsOfListing(listing), current, answeredSince) };
}

/**
 * The stored versions the tab puts on screen, kept under the combined upload
 * limit the index build has. Names already on screen come first, then the
 * other names, newest first. A name's versions are taken while the documents
 * the index would get still fit, or do not grow; the rest stay in this PC's
 * history only (`skippedNames`).
 */
export function restorableSearchFiles(
  onScreen: readonly SearchFileItem[],
  restored: readonly SearchFileItem[],
  history: HistoryState,
  maxBytes: number = MAX_UPLOAD_BYTES,
): { items: SearchFileItem[]; skippedNames: string[] } {
  const shownNames = new Set(onScreen.map((file) => nameKey(file.name)));
  const groups = new Map<string, SearchFileItem[]>();
  for (const file of restored) {
    const key = nameKey(file.name);
    groups.set(key, [...(groups.get(key) ?? []), file]);
  }
  const newest = (files: readonly SearchFileItem[]) => Math.max(...files.map((file) => file.insertedAt));
  const kept = new Set<string>();
  const skippedNames: string[] = [];
  const order = [...groups.entries()].sort(
    (a, b) =>
      Number(shownNames.has(b[0])) - Number(shownNames.has(a[0])) || newest(b[1]) - newest(a[1]),
  );
  const totalOf = (keys: ReadonlySet<string>) =>
    baselineSearchFiles(
      mergeRestoredFiles(
        onScreen,
        restored.filter((file) => keys.has(nameKey(file.name))),
      ),
      history,
    ).reduce((sum, file) => sum + file.size, 0);
  let total = totalOf(kept);
  for (const [key, files] of order) {
    const nextTotal = totalOf(new Set(kept).add(key));
    if (nextTotal <= maxBytes || nextTotal <= total) {
      kept.add(key);
      total = nextTotal;
    } else {
      skippedNames.push(files[0].name);
    }
  }
  return { items: restored.filter((file) => kept.has(nameKey(file.name))), skippedNames };
}

/**
 * The list for a freshly opened tab: every stored version, in the order it
 * was inserted. A version shows like a document picked in this screen; its
 * content stays on the server until the index needs it (`needsStoredContent`).
 */
export function restoredSearchFiles(listing: HistoryListing): SearchFileItem[] {
  const files: SearchFileItem[] = [];
  for (const group of listing.names) {
    for (const version of group.versions) {
      files.push({
        id: `history-${version.versionId}`,
        file: new File([], version.name),
        name: version.name,
        size: version.size,
        insertedAt: version.insertDateMs,
        serverVersionId: version.versionId,
      });
    }
  }
  return files.sort((a, b) => a.insertedAt - b.insertedAt);
}

/**
 * The pinned versions of `listing` that are not on screen: a version another
 * window pinned joins the list, so the pin shows and the index gets that
 * version. Versions taken out of this list stay out.
 */
export function missingPinnedFiles(
  files: readonly SearchFileItem[],
  listing: HistoryListing,
): SearchFileItem[] {
  const shown = new Set(files.map((file) => file.serverVersionId));
  const pinned = new Set(Object.values(pinsOfListing(listing)));
  return restoredSearchFiles(listing).filter(
    (file) => pinned.has(file.serverVersionId ?? '') && !shown.has(file.serverVersionId),
  );
}

/**
 * True for a restored version whose content this screen does not hold yet. A
 * document picked here keeps its own `File` after it is stored, so only
 * restored versions are read back.
 */
export function needsStoredContent(file: SearchFileItem): boolean {
  return file.serverVersionId !== undefined && file.file.size === 0 && file.size > 0;
}

/** The document each name's baseline version is, in first-inserted order. */
export function baselineSearchFiles(
  files: readonly SearchFileItem[],
  history: HistoryState,
): SearchFileItem[] {
  return screenBaselineFiles(files, history);
}

/**
 * True when the index would get other documents: a baseline is another
 * version now, a name joined, or a name left. The on-screen ids are compared
 * as a set, so storing a document (which only adds its server id) or an older
 * version joining a name changes nothing.
 */
export function baselineChanged(
  before: { files: readonly SearchFileItem[]; history: HistoryState },
  after: { files: readonly SearchFileItem[]; history: HistoryState },
): boolean {
  const ids = (input: typeof before) =>
    baselineSearchFiles(input.files, input.history).map((file) => file.id);
  const was = new Set(ids(before));
  const now = ids(after);
  return was.size !== now.length || now.some((id) => !was.has(id));
}

/**
 * The screen's documents plus the restored versions it does not show yet. A
 * version is matched by its server id, so a document this screen stored is
 * not listed twice.
 */
export function mergeRestoredFiles(
  files: readonly SearchFileItem[],
  restored: readonly SearchFileItem[],
): SearchFileItem[] {
  const shown = new Set<string>();
  for (const file of files) {
    if (file.serverVersionId !== undefined) shown.add(file.serverVersionId);
  }
  return [
    ...files,
    ...restored.filter((file) => file.serverVersionId === undefined || !shown.has(file.serverVersionId)),
  ];
}

/**
 * The list after the server stored one of the screen's documents: the
 * document gets the server's id, and a restored copy of the same version (a
 * list read while the save ran) leaves, so the version is listed once, with
 * the content this screen holds. The document keeps its own insert time, so
 * the list does not move when the answer arrives.
 */
export function withStoredVersion(
  files: readonly SearchFileItem[],
  stored: { id: string; versionId: string },
): SearchFileItem[] {
  if (!files.some((file) => file.id === stored.id)) return [...files];
  return files
    .filter((file) => file.id === stored.id || file.serverVersionId !== stored.versionId)
    .map((file) =>
      file.id === stored.id
        ? { ...file, serverVersionId: stored.versionId }
        : file,
    );
}

/** The list after a restored version's content was read back. */
export function withStoredContent(
  files: readonly SearchFileItem[],
  id: string,
  content: File,
): SearchFileItem[] {
  return files.map((file) => (file.id === id && needsStoredContent(file) ? { ...file, file: content } : file));
}

/** Short notice once the server cannot keep history here (403/409); searching goes on. */
export function historyUnavailableNotice(status: number | null): AppError {
  return new AppError({
    kind: status === 403 ? 'forbidden' : 'request',
    ...searchErrorCopy.historyNotSaved,
    status: status ?? undefined,
  });
}

/** Short notice for documents a save could not store (500, network); the screen keeps them. */
export function historySaveFailedNotice(names: readonly string[]): AppError {
  return new AppError({ kind: 'request', ...searchErrorCopy.historySaveFailed(names) });
}

/** Error for stored versions the server could not return, naming each one. */
export function historyUnreadableError(names: readonly string[]): AppError {
  return new AppError({ kind: 'unreadable', ...searchErrorCopy.historyFilesUnreadable(names) });
}

/** Short notice for stored documents left out on opening because they would not fit the index. */
export function historyRestoreTooLargeNotice(names: readonly string[]): AppError {
  return new AppError({ kind: 'tooLarge', ...searchErrorCopy.historyRestoreTooLarge(names) });
}

/** Short notice for a Set press the server refused; the box goes back. */
export function historyPinFailedNotice(): AppError {
  return new AppError({ kind: 'request', ...fileHistoryCopy.setFailed });
}

/** Short notice for an unpin not sent because another window pinned another version. */
export function historyPinChangedNotice(): AppError {
  return new AppError({ kind: 'request', ...fileHistoryCopy.setChanged });
}
