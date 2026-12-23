/**
 * Central table of file extensions accepted by each file-handling tab and pure
 * helpers for routing unsupported files across tabs.
 */
import { tabLabels } from '../copy/common.ts';
import { AppError, fileTooLargeError, unsupportedFileError } from './errors.ts';
import { nameKey } from './fileHistory.ts';
import { checkFile, fileExtension, formatBytes, MAX_UPLOAD_BYTES } from './files.ts';

export type FileTabId = 'extract' | 'database' | 'search';

/** Display / fallback priority when picking a destination tab for a file extension. */
export const FILE_TAB_ORDER: readonly FileTabId[] = ['extract', 'database', 'search'];

/** Single source of truth for file extensions accepted per tab. */
export const TAB_EXTENSIONS: Readonly<Record<FileTabId, readonly string[]>> = {
  extract: ['.doc', '.docx', '.hwp', '.hwpx', '.pdf', '.ppt', '.pptx', '.xlsx'],
  database: ['.csv', '.tsv', '.xlsx'],
  search: ['.doc', '.docx', '.hwp', '.hwpx', '.pdf', '.ppt', '.pptx', '.xlsx'],
};

/** Every extension the app reads: those the document reader reports and the DB tab's own table files. */
export function readableExtensions(reported: readonly string[]): string[] {
  return [...new Set([...reported, ...TAB_EXTENSIONS.database])].sort((a, b) => (a < b ? -1 : 1));
}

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
  targetError: AppError;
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
  targetError: AppError,
): HandoffState | null {
  const { handoffGroups } = partitionFilesForTab(rejectedFiles, currentTab);
  if (handoffGroups.length === 0) return null;
  const offers: HandoffOffer[] = handoffGroups.map((group) => ({
    targetTab: group.targetTab,
    files: group.files.map((item) => item.file),
  }));
  return {
    source,
    targetError,
    offers,
    remainingRejected: [...rejectedFiles],
    acceptedCount,
  };
}

/** Returns handoff offers only when their bound `AppError` instance is still displayed. */
export function resolveActiveHandoff(
  handoffState: HandoffState | null,
  activeErrors: {
    error: AppError | null;
    noticeError: AppError | null;
    skippedFilesNotice: AppError | null;
  },
): { offers: readonly HandoffOffer[]; source: HandoffSource | null } {
  if (!handoffState) return { offers: [], source: null };
  let activeSlot: AppError | null;
  if (handoffState.source === 'skipped') activeSlot = activeErrors.skippedFilesNotice;
  else if (handoffState.source === 'notice') activeSlot = activeErrors.noticeError;
  else activeSlot = activeErrors.error;
  if (activeSlot !== handoffState.targetError) return { offers: [], source: null };
  return { offers: handoffState.offers, source: handoffState.source };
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
            targetError: current.targetError,
            offers: remainingOffers,
            remainingRejected,
            acceptedCount: current.acceptedCount,
          }
        : null,
    remaining: remainingRejected,
    acceptedCount: current.acceptedCount,
  };
}

/** Removes `tabId`'s queued handoff only if its `id` matches `handoffId`. */
export function consumePendingHandoff(
  current: Partial<Record<FileTabId, TabHandoff>>,
  tabId: FileTabId,
  handoffId: number,
): Partial<Record<FileTabId, TabHandoff>> {
  if (current[tabId]?.id !== handoffId) return current;
  return { ...current, [tabId]: undefined };
}

/** Appends incoming handoff files onto any unconsumed handoff queued for `targetTab`. */
export function enqueueHandoff(
  current: Partial<Record<FileTabId, TabHandoff>>,
  targetTab: FileTabId,
  files: readonly File[],
  id: number,
): Partial<Record<FileTabId, TabHandoff>> {
  if (files.length === 0) return current;
  const existing = current[targetTab]?.files ?? [];
  const seen = new Set<File>(existing);
  const merged = [...existing];
  for (const file of files) {
    if (!seen.has(file)) {
      seen.add(file);
      merged.push(file);
    }
  }
  return { ...current, [targetTab]: { id, targetTab, files: merged } };
}

/** Creates new tab items and replaces same-named items while appending new ones. */
export function mergeIncomingFileItems<T extends { name: string }>(
  existing: readonly T[],
  incoming: readonly File[],
  createItem: (file: File) => T,
): { newItems: T[]; combined: T[] } {
  const newItems = incoming.map(createItem);
  const combined = [...existing];
  for (const item of newItems) {
    const existingIdx = combined.findIndex((cur) => cur.name === item.name);
    if (existingIdx >= 0) combined[existingIdx] = item;
    else combined.push(item);
  }
  return { newItems, combined };
}

export type HandoffFollowupAction =
  | { type: 'updateSkipped'; notice: AppError }
  | { type: 'updateError'; notice: AppError }
  | { type: 'dismissSkipped' }
  | { type: 'dismissNotice' }
  | { type: 'dismissValidationError' }
  | { type: 'clearAll' };

/** Resolves updated handoff state and notice/error cleanup after routing one target tab. */
export function planHandoffFollowup(
  handoffState: HandoffState | null,
  targetTab: FileTabId,
  buildSummary: (remaining: RejectedFileWithSource[], acceptedCount: number) => AppError,
  hasFiles: boolean,
): { nextState: HandoffState | null; action: HandoffFollowupAction } {
  const { nextState, remaining, acceptedCount } = consumeHandoffTarget(handoffState, targetTab);
  const prevSource = handoffState?.source ?? 'error';
  if (remaining.length > 0) {
    const notice =
      acceptedCount === 0 && remaining.length === 1
        ? remaining[0]!.error
        : buildSummary(remaining, acceptedCount);
    return {
      nextState: nextState ? { ...nextState, targetError: notice } : null,
      action: prevSource === 'skipped' ? { type: 'updateSkipped', notice } : { type: 'updateError', notice },
    };
  }
  if (prevSource === 'skipped') return { nextState, action: { type: 'dismissSkipped' } };
  if (prevSource === 'notice') return { nextState, action: { type: 'dismissNotice' } };
  return { nextState, action: hasFiles ? { type: 'dismissValidationError' } : { type: 'clearAll' } };
}

/** Shared single-file upload validator producing consistent cross-tab guidance and empty-file errors. */
export function validateTabUploadFile(
  file: { name: string; size: number },
  options: {
    currentTab: FileTabId;
    supportedLabel: string;
    maxBytes: number;
    emptyError: (name: string) => { what: string; why: string; how: string };
  },
): AppError | null {
  const checked = checkFile(file, {
    allowedExtensions: TAB_EXTENSIONS[options.currentTab],
    maxBytes: options.maxBytes,
  });
  if (!checked.ok) {
    if (checked.reason === 'extension') {
      const base = unsupportedFileError(checked.extension, {
        supported: options.supportedLabel,
        suggestedTab: suggestTabForExtension(checked.extension, options.currentTab),
        detail: `${file.name} (${checked.extension || '확장자 없음'})`,
      });
      return new AppError({
        kind: base.kind,
        what: base.what,
        why: `${file.name}: ${base.why}`,
        how: base.how,
        detail: base.detail,
      });
    }
    return fileTooLargeError(formatBytes(checked.size), formatBytes(checked.maxBytes));
  }
  if (file.size === 0) {
    return new AppError({
      kind: 'unreadable',
      ...options.emptyError(file.name),
    });
  }
  return null;
}

function formatFileNameSummary(names: readonly string[]): string {
  return names.length <= 2 ? names.join(', ') : `${names.slice(0, 2).join(', ')} 외 ${names.length - 2}개`;
}

/** Shared summary builder for files skipped out of a mixed upload batch. */
export function summarizeRejectedUploadFiles(
  rejected: ReadonlyArray<{ name: string; error: AppError }>,
  acceptedCount: number,
  options: {
    currentTab: FileTabId;
    skippedWhat: (rejectedCount: number, nameSummary: string, acceptedCount: number) => string;
  },
): AppError {
  const first = rejected[0]!;
  const names = rejected.map((r) => r.name);
  const hasXls = rejected.some((r) => fileExtension(r.name).toLowerCase() === '.xls');
  const nameSummary = formatFileNameSummary(names);
  const what =
    acceptedCount > 0
      ? options.skippedWhat(rejected.length, nameSummary, acceptedCount)
      : first.error.what;
  const why = rejected
    .map((r) => {
      const trimmedWhy = r.error.why.replace(`${r.name}: `, '');
      return trimmedWhy.includes(r.name) ? trimmedWhy : `${r.name}: ${trimmedWhy}`;
    })
    .join(' / ');
  const suggestedTab = rejected.find(
    (r) => suggestTabForExtension(fileExtension(r.name), options.currentTab) !== null,
  );
  const how = hasXls
    ? '구형 엑셀(.xls)은 엑셀에서 .xlsx로 다시 저장한 뒤 넣어 주세요. 다른 파일로 바꾸려면 [다른 파일 넣기]를 눌러 주세요.'
    : (suggestedTab?.error.how ?? first.error.how);
  const detail = rejected
    .map((r) => {
      const suffix = r.error.detail ? ` (${r.error.detail})` : '';
      return `[${r.name}] ${r.error.what} — ${r.error.why}${suffix}`;
    })
    .join('\n');
  return new AppError({
    kind: hasXls || rejected.some((r) => r.error.kind === 'unsupportedFile') ? 'unsupportedFile' : first.error.kind,
    what,
    why,
    how,
    detail,
  });
}

/** Validates combined upload size against `maxBytes`. */
export function checkTotalUploadBytes(
  files: ReadonlyArray<{ size: number }>,
  maxBytes: number = MAX_UPLOAD_BYTES,
): AppError | null {
  const total = files.reduce((sum, item) => sum + (Number.isFinite(item.size) ? item.size : 0), 0);
  if (total > maxBytes) {
    return fileTooLargeError(formatBytes(total), formatBytes(maxBytes));
  }
  return null;
}

/**
 * Rebinds a `skipped` handoff state when an async retry rebuilds `skippedFilesNotice`
 * (e.g. dropping a header-only CSV) so existing unsupported-file handoff offers stay visible.
 */
export function rebindSkippedHandoffState(
  current: HandoffState | null,
  newNotice: AppError,
  additionalSkipped: RejectedFileWithSource,
  acceptedCount: number,
): HandoffState | null {
  if (current?.source !== 'skipped') return current;
  const alreadyTracked = current.remainingRejected.some(
    (item) => item.file === additionalSkipped.file && item.name === additionalSkipped.name,
  );
  const remainingRejected = alreadyTracked
    ? current.remainingRejected
    : [...current.remainingRejected, additionalSkipped];
  return {
    ...current,
    targetError: newNotice,
    remainingRejected,
    acceptedCount,
  };
}

/**
 * Preserves handed-off filenames + reduction guidance and keeps any rejected sibling
 * files' handoff offers when `checkCombinedUploadSize` blocks a batch.
 */
export function buildCombinedSizeRejection(
  baseError: AppError,
  validIncoming: readonly File[],
  rejected: readonly RejectedFileWithSource[],
  options: {
    currentTab: FileTabId;
    source: 'error' | 'notice';
    fromHandoff: boolean;
  },
): { error: AppError; handoffState: HandoffState | null } {
  const names = validIncoming.map((file) => file.name);
  let error = baseError;
  if (options.fromHandoff && names.length > 0) {
    const nameSummary = formatFileNameSummary(names);
    error = new AppError({
      kind: baseError.kind,
      what: baseError.what,
      why: `넘겨받은 파일(${nameSummary})을 합치면 용량이 제한을 넘어요. ${baseError.why}`,
      how: '이 탭의 파일을 줄인 뒤 다시 넣어 주세요.',
      detail: names.join('\n'),
    });
  }
  const handoffState =
    rejected.length > 0
      ? createHandoffState(options.source, rejected, 0, options.currentTab, error)
      : null;
  return { error, handoffState };
}

export interface UploadFileMeta {
  name: string;
  size: number;
  /**
   * DB tab only: true when a new file of the same name would not take this
   * file's place in the request (the tab keeps the oldest version, or the
   * name is pinned), so both are sent.
   */
  keptOnSameName?: boolean;
}

/**
 * The files `targetTab` would send once `incoming` joins `existing`, for the
 * handoff size check. Other tabs replace a file of the same name. The DB tab
 * stores every new file in its history, so each incoming file counts, and an
 * existing file of the same name still counts when it stays in the request
 * (`keptOnSameName`); incoming files are marked so, since a later handoff of
 * the same name stores them too.
 */
export function combineHandoffFiles(
  targetTab: FileTabId,
  existing: ReadonlyArray<UploadFileMeta>,
  incoming: readonly File[],
): UploadFileMeta[] {
  if (targetTab !== 'database') {
    return mergeIncomingFileItems(existing, incoming, (file) => ({ name: file.name, size: file.size }))
      .combined;
  }
  const incomingNames = new Set(incoming.map((file) => nameKey(file.name)));
  const kept = existing.filter(
    (file) => file.keptOnSameName === true || !incomingNames.has(nameKey(file.name)),
  );
  return [
    ...kept,
    ...incoming.map((file) => ({ name: file.name, size: file.size, keptOnSameName: true })),
  ];
}

export function isValidSingleFileForTab(
  file: { name: string; size: number },
  targetTab: FileTabId,
  maxBytes: number = MAX_UPLOAD_BYTES,
): boolean {
  return file.size > 0 && checkFile(file, { allowedExtensions: TAB_EXTENSIONS[targetTab], maxBytes }).ok;
}

/**
 * Checks whether adding `incoming` files to `existing` files on `targetTab` fits within the
 * target tab's combined upload limit (ignoring files that fail per-file validation on target),
 * returning an AppError if blocked or `null` when allowed.
 */
export function checkHandoffCapacity(
  targetTab: FileTabId,
  existing: ReadonlyArray<UploadFileMeta>,
  incoming: readonly File[],
  maxBytes: number = MAX_UPLOAD_BYTES,
): AppError | null {
  if (targetTab === 'extract' || incoming.length === 0) return null;
  const validIncoming = incoming.filter((file) => isValidSingleFileForTab(file, targetTab, maxBytes));
  if (validIncoming.length === 0) return null;
  const combined = combineHandoffFiles(targetTab, existing, validIncoming);
  const baseError = checkTotalUploadBytes(combined, maxBytes);
  if (!baseError) return null;
  const names = validIncoming.map((file) => file.name);
  const nameSummary = formatFileNameSummary(names);
  return new AppError({
    kind: baseError.kind,
    what: baseError.what,
    why: `넘길 파일(${nameSummary})과 '${tabLabels[targetTab]}' 탭의 파일을 합치면 한도를 넘어요. ${baseError.why}`,
    how: '대상 탭의 파일을 일부 지운 뒤 다시 넘기기 버튼을 눌러 주세요.',
    detail: names.join('\n'),
  });
}

/**
 * Validates combined upload size for a direct upload while reserving capacity for
 * unconsumed incoming handoff files that pass per-file validation on `targetTab`,
 * replacing same-named items just as `mergeIncomingFileItems` does when consumed.
 */
export function checkCombinedSizeWithReservedHandoff(
  combined: ReadonlyArray<UploadFileMeta>,
  pendingHandoffFiles: readonly File[],
  targetTab: FileTabId,
  maxBytes: number = MAX_UPLOAD_BYTES,
  combineWithReserved?: (reserved: readonly File[]) => ReadonlyArray<{ size: number }>,
): AppError | null {
  const directError = checkTotalUploadBytes(combined, maxBytes);
  if (directError) return directError;
  const reserved = pendingHandoffFiles.filter((file) =>
    isValidSingleFileForTab(file, targetTab, maxBytes),
  );
  if (reserved.length === 0) return null;
  const withReserved = combineWithReserved
    ? combineWithReserved(reserved)
    : mergeIncomingFileItems(combined, reserved, (file) => ({
        name: file.name,
        size: file.size,
      })).combined;
  const reservedError = checkTotalUploadBytes(withReserved, maxBytes);
  if (!reservedError) return null;
  const names = reserved.map((file) => file.name);
  return new AppError({
    kind: reservedError.kind,
    what: reservedError.what,
    why: `다른 탭에서 넘겨받아 대기 중인 파일(${formatFileNameSummary(names)})이 들어갈 자리를 남겨 두어야 해요. ${reservedError.why}`,
    how: '기존 파일을 일부 지운 뒤 다시 넣어 주세요.',
    detail: names.join('\n'),
  });
}

/** True when any tab still has an unconsumed incoming file handoff queued. */
export function hasPendingTabHandoffs(
  pending: Partial<Record<FileTabId, TabHandoff>>,
): boolean {
  return Object.values(pending).some((handoff) => (handoff?.files.length ?? 0) > 0);
}

export type PreparedUploadBatch<T> =
  | {
      kind: 'rejected';
      error: AppError;
      handoffState: HandoffState | null;
      focusResult: boolean;
    }
  | {
      kind: 'accepted';
      newItems: T[];
      combined: T[];
      rejected: RejectedFileWithSource[];
      skippedNotice: AppError | null;
      handoffState: HandoffState | null;
      focusWhenEmpty: boolean;
    };

function partitionValidatedFiles(
  incoming: readonly File[],
  validateFile: (file: File) => AppError | null,
): { validIncoming: File[]; rejected: RejectedFileWithSource[] } {
  const validIncoming: File[] = [];
  const rejected: RejectedFileWithSource[] = [];
  for (const file of incoming) {
    const fileError = validateFile(file);
    if (fileError) rejected.push({ file, name: file.name, error: fileError });
    else validIncoming.push(file);
  }
  return { validIncoming, rejected };
}

/** Validates, splits, and merges an incoming file batch for a file-handling tab. */
export function prepareTabUploadBatch<T extends { name: string; size: number }>(
  incoming: readonly File[],
  existing: readonly T[],
  options: {
    currentTab: FileTabId;
    hasActiveResult: boolean;
    fromHandoff: boolean;
    validateFile: (file: File) => AppError | null;
    createItem: (file: File) => T;
    buildRejectedError: (
      rejected: ReadonlyArray<{ name: string; error: AppError }>,
      acceptedCount: number,
    ) => AppError;
    checkCombinedSize?: (files: ReadonlyArray<T>) => AppError | null;
    /**
     * Use when the check needs every accepted incoming item: `combined` has
     * same-name items collapsed to the last one, `newItems` keeps them all.
     */
    checkCombinedSizeForItems?: (
      combined: ReadonlyArray<T>,
      newItems: ReadonlyArray<T>,
    ) => AppError | null;
  },
): PreparedUploadBatch<T> {
  const source = options.hasActiveResult ? 'notice' : 'error';
  const focusWhenEmpty = !options.hasActiveResult;
  const { validIncoming, rejected } = partitionValidatedFiles(incoming, options.validateFile);

  if (validIncoming.length === 0) {
    const err =
      rejected.length > 1 ? options.buildRejectedError(rejected, 0) : rejected[0]!.error;
    return {
      kind: 'rejected',
      error: err,
      handoffState: createHandoffState(source, rejected, 0, options.currentTab, err),
      focusResult: focusWhenEmpty,
    };
  }

  const { newItems, combined } = mergeIncomingFileItems(existing, validIncoming, options.createItem);
  const totalError = options.checkCombinedSizeForItems
    ? options.checkCombinedSizeForItems(combined, newItems)
    : (options.checkCombinedSize?.(combined) ?? null);
  if (totalError) {
    const { error, handoffState } = buildCombinedSizeRejection(totalError, validIncoming, rejected, {
      currentTab: options.currentTab,
      source,
      fromHandoff: options.fromHandoff,
    });
    return {
      kind: 'rejected',
      error,
      handoffState,
      focusResult: focusWhenEmpty,
    };
  }

  const skippedNotice =
    rejected.length > 0 ? options.buildRejectedError(rejected, validIncoming.length) : null;
  const handoffState = skippedNotice
    ? createHandoffState('skipped', rejected, validIncoming.length, options.currentTab, skippedNotice)
    : null;
  return {
    kind: 'accepted',
    newItems,
    combined,
    rejected,
    skippedNotice,
    handoffState,
    focusWhenEmpty,
  };
}
