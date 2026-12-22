/**
 * What the settings tab's "이 PC에 남긴 파일 기록" section shows and does,
 * without a screen: storage size units (MB·GB), usage text, confirm dialog
 * wording, delete/cancel plans, failure kinds, and the cross-tab event.
 * Everything here runs in a unit test without a DOM.
 */
import { isAppError } from '../../lib/errors.ts';
import { formatInsertDate } from '../../lib/fileHistory.ts';
import { HISTORY_CHANGED_EVENT } from '../../lib/historyPolicy.ts';
import { historyStorageCopy } from './historyStorageCopy.ts';
import type {
  HistoryListing,
  HistoryNameGroup,
  HistoryUsage,
  HistoryVersion,
} from './historyStorageApi.ts';

/** The same shape as the shared ErrorNotice's error content, kept here so this module has no DOM import. */
export interface HistoryStorageNotice {
  what: string;
  why: string;
  how: string;
  detail?: string;
}

const MEGABYTE = 1024 * 1024;
const GIGABYTE = 1024 * MEGABYTE;

/** Values below 10 keep one decimal; 10 and above round to a whole number. */
function roundedSize(value: number): number {
  return value >= 10 ? Math.round(value) : Math.round(value * 10) / 10;
}

/**
 * A stored size in MB or GB (1024-based, matching the upload limit). Zero or
 * an unusable value reads `0MB`; a positive size under 0.1MB reads
 * `0.1MB 미만` rather than a misleading `0MB`.
 */
export function formatStorageSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0MB';
  if (bytes >= GIGABYTE) return `${roundedSize(bytes / GIGABYTE)}GB`;
  const roundedMegabytes = roundedSize(bytes / MEGABYTE);
  if (roundedMegabytes < 0.1) return '0.1MB 미만';
  if (roundedMegabytes >= 1024) return `${roundedSize(roundedMegabytes / 1024)}GB`;
  return `${roundedMegabytes}MB`;
}

/** The one usage line: how many files and how much space. */
export function usageText(usage: HistoryUsage): string {
  return historyStorageCopy.usage(usage.file_count, formatStorageSize(usage.total_bytes));
}

/** What went wrong with a history call, and whether the history does not work here (403·409). */
export type HistoryStorageFailure =
  | { kind: 'forbidden' | 'conflict'; unavailable: true }
  | { kind: 'network' | 'request' | 'server' | 'unknown'; unavailable: false };

export type HistoryStorageFailureKind = HistoryStorageFailure['kind'];

/** Classifies a thrown request error by HTTP status (through AppError) and kind. */
export function historyStorageFailure(error: unknown): HistoryStorageFailure {
  if (!isAppError(error)) {
    return error instanceof TypeError
      ? { kind: 'network', unavailable: false }
      : { kind: 'unknown', unavailable: false };
  }
  if (error.status === 403) return { kind: 'forbidden', unavailable: true };
  if (error.status === 409) return { kind: 'conflict', unavailable: true };
  if (error.kind === 'network') return { kind: 'network', unavailable: false };
  if (error.kind === 'server') return { kind: 'server', unavailable: false };
  return { kind: 'request', unavailable: false };
}

/** The reason the section shows when the history does not work here (403·409). */
export function unavailableNotice(kind: 'forbidden' | 'conflict'): HistoryStorageNotice {
  return { ...historyStorageCopy.unavailable[kind] };
}

/** The failure notice for any other request error; the raw server text goes under 자세히. */
export function failureNotice(
  kind: Exclude<HistoryStorageFailureKind, 'forbidden' | 'conflict'>,
  detail?: string,
): HistoryStorageNotice {
  const base = historyStorageCopy.failure[kind];
  return detail ? { ...base, detail } : { ...base };
}

/** One confirm dialog's words: what it asks, what it deletes, and any pin warning. */
export interface DeleteDialogContent {
  title: string;
  body: string;
  /** The Set-pin warning when pinned versions are among what is deleted, else null. */
  pinNote: string | null;
  confirmLabel: string;
}

export type DeleteDialog =
  | { kind: 'version'; versionId: string; content: DeleteDialogContent }
  | { kind: 'all'; content: DeleteDialogContent };

/** How many stored versions the listing holds across all names. */
export function countVersions(listing: HistoryListing): number {
  let total = 0;
  for (const group of listing.names) total += group.versions.length;
  return total;
}

/** True when `versionId` is the version this name fixed with Set. */
export function isPinnedVersion(group: HistoryNameGroup, versionId: string): boolean {
  if (group.pinned === null || group.pinned !== versionId) return false;
  return group.versions.some((version) => version.version_id === versionId);
}

/**
 * Whether "delete all" has anything to clear. The usage counts the stored
 * files too: a version whose original could not be removed leaves the list but
 * keeps its file, and only "delete all" can reclaim that space.
 */
export function canClearAll(listing: HistoryListing, usage: HistoryUsage): boolean {
  return countVersions(listing) > 0 || usage.file_count > 0 || usage.total_bytes > 0;
}

/** How many names hold a Set pin that points at a version it still has. */
export function countPinnedVersions(listing: HistoryListing): number {
  let total = 0;
  for (const group of listing.names) {
    if (group.pinned !== null && isPinnedVersion(group, group.pinned)) total += 1;
  }
  return total;
}

/** The confirm dialog before deleting one version; a pinned version says its pin will be released. */
export function versionDeleteDialog(
  group: HistoryNameGroup,
  version: HistoryVersion,
): DeleteDialog {
  const pinned = isPinnedVersion(group, version.version_id);
  const dateText = formatInsertDate(version.insert_date_ms);
  const sizeText = formatStorageSize(version.size);
  return {
    kind: 'version',
    versionId: version.version_id,
    content: {
      title: historyStorageCopy.deleteVersion.title,
      body: historyStorageCopy.deleteVersion.body(group.name, dateText, sizeText),
      pinNote: pinned ? historyStorageCopy.deleteVersion.pinnedNote : null,
      confirmLabel: historyStorageCopy.deleteVersion.confirm,
    },
  };
}

/** The confirm dialog before deleting everything: count, size, and how many pins will be released. */
export function deleteAllDialog(listing: HistoryListing, usage: HistoryUsage): DeleteDialog {
  const pinnedCount = countPinnedVersions(listing);
  const sizeText = formatStorageSize(usage.total_bytes);
  return {
    kind: 'all',
    content: {
      title: historyStorageCopy.deleteAll.title,
      body: historyStorageCopy.deleteAll.body(
        countVersions(listing),
        listing.names.length,
        sizeText,
      ),
      pinNote: pinnedCount > 0 ? historyStorageCopy.deleteAll.pinnedNote(pinnedCount) : null,
      confirmLabel: historyStorageCopy.deleteAll.confirm,
    },
  };
}

/** Cancel, Esc, or a closed dialog: nothing is deleted. */
export function closeDeleteDialog(): null {
  return null;
}

export type DeletePlan =
  | { kind: 'version'; versionId: string }
  | { kind: 'all' };

/** The request a confirm press sends; a cancelled (null) dialog sends nothing. */
export function deletePlanFor(dialog: DeleteDialog | null): DeletePlan | null {
  if (dialog === null) return null;
  if (dialog.kind === 'all') return { kind: 'all' };
  return { kind: 'version', versionId: dialog.versionId };
}

/** The line shown after a delete succeeds; mentions the pin when one was released. */
export function deletedNoticeFor(dialog: DeleteDialog): string {
  const pinned = dialog.content.pinNote !== null;
  if (dialog.kind === 'version') return historyStorageCopy.deletedVersionNotice(pinned);
  return historyStorageCopy.deletedAllNotice(pinned);
}

/** The browser event that tells the other tabs the stored history changed. */
export { HISTORY_CHANGED_EVENT };

/**
 * Tells the other tabs the history changed, carrying no detail. A page
 * without `window` (a unit test without a target) does nothing.
 */
export function announceHistoryChanged(
  options: { target?: { dispatchEvent: (event: Event) => boolean } | null } = {},
): void {
  const target = options.target === undefined ? globalThis.window : options.target;
  if (!target) return;
  try {
    target.dispatchEvent(new CustomEvent(HISTORY_CHANGED_EVENT));
  } catch {
    // No listener is fine: a tab that opens later reads the history itself.
  }
}
