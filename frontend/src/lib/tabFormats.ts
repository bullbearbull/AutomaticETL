/**
 * Central table of file extensions accepted by each file-handling tab and pure
 * helpers for routing unsupported files across tabs.
 */
import type { AppError } from './errors.ts';
import { fileExtension } from './files.ts';

export type FileTabId = 'extract' | 'database' | 'search';

/** Display / fallback priority when picking a destination tab for a file extension. */
export const FILE_TAB_ORDER: readonly FileTabId[] = ['extract', 'database', 'search'];

/** Single source of truth for file extensions accepted per tab. */
export const TAB_EXTENSIONS: Readonly<Record<FileTabId, readonly string[]>> = {
  extract: ['.doc', '.docx', '.hwp', '.hwpx', '.pdf', '.ppt', '.pptx', '.xlsx'],
  database: ['.csv', '.tsv', '.xlsx'],
  search: ['.doc', '.docx', '.hwp', '.hwpx', '.pdf', '.ppt', '.pptx', '.xlsx'],
};

const TAB_EXTENSION_SETS: Readonly<Record<FileTabId, ReadonlySet<string>>> = {
  extract: new Set(TAB_EXTENSIONS.extract),
  database: new Set(TAB_EXTENSIONS.database),
  search: new Set(TAB_EXTENSIONS.search),
};

export interface TabHandoff {
  id: number;
  targetTab: FileTabId;
  files: File[];
}

export interface HandoffOffer {
  targetTab: FileTabId;
  files: File[];
}

export interface RejectedFileWithSource {
  file: File;
  name: string;
  error: AppError;
}

export type HandoffSource = 'error' | 'notice' | 'skipped';

export interface HandoffState {
  source: HandoffSource;
  offers: HandoffOffer[];
  remainingRejected: RejectedFileWithSource[];
  acceptedCount: number;
}

/** True when `tab` is one of the file-handling tabs (`extract` | `database` | `search`). */
export function isFileTabId(value: string): value is FileTabId {
  return value === 'extract' || value === 'database' || value === 'search';
}

/** Returns the first other tab that accepts `extension`, or `null` when none does. */
export function suggestTabForExtension(extension: string, currentTab: FileTabId): FileTabId | null {
  const normalized = extension.trim().toLowerCase();
  if (!normalized || normalized === '.xls') return null;
  if (TAB_EXTENSION_SETS[currentTab].has(normalized)) return null;
  for (const tab of FILE_TAB_ORDER) {
    if (tab !== currentTab && TAB_EXTENSION_SETS[tab].has(normalized)) {
      return tab;
    }
  }
  return null;
}

/** Returns the first other tab that accepts `file` by its extension, or `null`. */
export function suggestTabForFile(file: { name: string }, currentTab: FileTabId): FileTabId | null {
  return suggestTabForExtension(fileExtension(file.name), currentTab);
}

/**
 * Splits a batch of files for `currentTab` into:
 * - `accepted`: files handled by `currentTab`
 * - `handoffGroups`: files unsupported by `currentTab` grouped by their suggested target tab
 * - `unsupported`: files that no tab accepts
 */
export function partitionFilesForTab<T extends { name: string }>(
  files: readonly T[],
  currentTab: FileTabId,
): {
  accepted: T[];
  handoffGroups: Array<{ targetTab: FileTabId; files: T[] }>;
  unsupported: T[];
} {
  const accepted: T[] = [];
  const grouped = new Map<FileTabId, T[]>();
  const unsupported: T[] = [];

  for (const file of files) {
    const ext = fileExtension(file.name);
    if (TAB_EXTENSION_SETS[currentTab].has(ext)) {
      accepted.push(file);
      continue;
    }
    const target = suggestTabForExtension(ext, currentTab);
    if (target) {
      const bucket = grouped.get(target);
      if (bucket) bucket.push(file);
      else grouped.set(target, [file]);
    } else {
      unsupported.push(file);
    }
  }

  const handoffGroups: Array<{ targetTab: FileTabId; files: T[] }> = [];
  for (const tab of FILE_TAB_ORDER) {
    const list = grouped.get(tab);
    if (list && list.length > 0) handoffGroups.push({ targetTab: tab, files: list });
  }
  return { accepted, handoffGroups, unsupported };
}

/** Builds target-tab handoff groups for rejected files, or `null` when none can move tabs. */
export function createHandoffState(
  source: HandoffSource,
  rejectedFiles: readonly RejectedFileWithSource[],
  acceptedCount: number,
  currentTab: FileTabId,
): HandoffState | null {
  const { handoffGroups } = partitionFilesForTab(rejectedFiles, currentTab);
  if (handoffGroups.length === 0) return null;
  const offers: HandoffOffer[] = handoffGroups.map((group) => ({
    targetTab: group.targetTab,
    files: group.files.map((item) => item.file),
  }));
  return {
    source,
    offers,
    remainingRejected: [...rejectedFiles],
    acceptedCount,
  };
}

/**
 * Applies a user click on `targetTab` inside `current`, removing only files routed to
 * `targetTab` and reporting the remaining rejected files + leftover handoff offers.
 */
export function consumeHandoffTarget(
  current: HandoffState | null,
  targetTab: FileTabId,
): {
  nextState: HandoffState | null;
  remaining: RejectedFileWithSource[];
  acceptedCount: number;
} {
  if (!current) {
    return { nextState: null, remaining: [], acceptedCount: 0 };
  }
  const targetOffer = current.offers.find((offer) => offer.targetTab === targetTab);
  const handedOff = new Set(targetOffer?.files ?? []);
  const remainingOffers = current.offers.filter((offer) => offer.targetTab !== targetTab);
  const remainingRejected = current.remainingRejected.filter((item) => !handedOff.has(item.file));
  return {
    nextState:
      remainingOffers.length > 0
        ? {
            source: current.source,
            offers: remainingOffers,
            remainingRejected,
            acceptedCount: current.acceptedCount,
          }
        : null,
    remaining: remainingRejected,
    acceptedCount: current.acceptedCount,
  };
}
