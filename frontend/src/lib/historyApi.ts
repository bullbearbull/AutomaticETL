/**
 * The server's file history (`/api/history/*`), shared by the tabs that keep
 * every insert of a same-name file as its own version.
 *
 * Each call parses the answer defensively and throws an `AppError` when the
 * answer lacks what the caller needs.
 */
import { getJson, postJson, type RequestOptions } from '../api/http.ts';
import { errorCopy } from '../copy/common.ts';
import { fileListBrokenCopy } from '../copy/fileHistory.ts';
import { AppError } from './errors.ts';
import { fileExtension } from './files.ts';
import { TAB_EXTENSIONS, type FileTabId } from './tabFormats.ts';

type Json = Record<string, unknown>;

function rec(value: unknown): Json {
  return typeof value === 'object' && value !== null && !Array.isArray(value) ? (value as Json) : {};
}

function optStr(value: unknown): string | null {
  return typeof value === 'string' && value.trim() !== '' ? value : null;
}

/** One version as `GET /api/history` reports it (no original content). */
export interface HistoryVersionInfo {
  versionId: string;
  name: string;
  insertDateMs: number;
  size: number;
  effectiveStartDate?: string;
  effectiveEndDate?: string;
}

export interface HistoryListing {
  /** Versions of each name, newest first, in the order the server stores them. */
  names: Array<{ name: string; versions: HistoryVersionInfo[]; pinned: string | null }>;
  policy: 'latest' | 'oldest';
  /** True when the stored list could not be read and nothing has been kept since. */
  listBroken?: boolean;
}

/**
 * The screen's files whose stored version is no longer in `listing`, because
 * the settings tab deleted it. Only versions in `known` (the ids the screen
 * had when the list was asked for) count: a file stored after that is not in
 * the list yet and stays.
 */
export function filesGoneFromListing(
  files: ReadonlyArray<{ id: string; serverVersionId?: string }>,
  listing: HistoryListing,
  known: ReadonlySet<string>,
): string[] {
  const kept = new Set<string>();
  for (const group of listing.names) {
    for (const version of group.versions) kept.add(version.versionId);
  }
  return files
    .filter(
      (file) =>
        file.serverVersionId !== undefined &&
        known.has(file.serverVersionId) &&
        !kept.has(file.serverVersionId),
    )
    .map((file) => file.id);
}

/** The stored version ids of the screen's files, to pass as `known` above. */
export function storedVersionIds(files: ReadonlyArray<{ serverVersionId?: string }>): Set<string> {
  const ids = new Set<string>();
  for (const file of files) if (file.serverVersionId !== undefined) ids.add(file.serverVersionId);
  return ids;
}

/**
 * True when the server cannot keep history at all for this client: remote
 * access is not allowed (403) or the history folder can't be read or written
 * (409). The screen then keeps files in memory only.
 */
export function isHistoryUnavailable(error: unknown): boolean {
  return error instanceof AppError && (error.status === 403 || error.status === 409);
}

/** The notice for a tab that opens empty because the stored list could not be read, else null. */
export function brokenListNotice(listing: HistoryListing): AppError | null {
  return listing.listBroken === true
    ? new AppError({ kind: 'unreadable', ...fileListBrokenCopy })
    : null;
}

function normalizeHistoryVersion(raw: unknown): HistoryVersionInfo | null {
  const body = rec(raw);
  const versionId = optStr(body.version_id);
  const name = optStr(body.name);
  const insertDateMs = typeof body.insert_date_ms === 'number' ? body.insert_date_ms : Number.NaN;
  if (!versionId || !name || !Number.isFinite(insertDateMs)) return null;
  const size = typeof body.size === 'number' ? body.size : 0;
  const start = optStr(body.effective_start_date);
  const end = optStr(body.effective_end_date);
  return {
    versionId,
    name,
    insertDateMs,
    size,
    ...(start ? { effectiveStartDate: start } : {}),
    ...(end ? { effectiveEndDate: end } : {}),
  };
}

/** Parses `GET /api/history` defensively; versions without an id or name are dropped. */
export function normalizeHistoryListing(raw: unknown): HistoryListing {
  const body = rec(raw);
  const names = Array.isArray(body.names) ? body.names : [];
  const brokenCopies = body.broken_index_copies;
  return {
    ...(names.length === 0 && typeof brokenCopies === 'number' && brokenCopies > 0
      ? { listBroken: true }
      : {}),
    names: names.map((entry) => {
      const group = rec(entry);
      const versions = Array.isArray(group.versions) ? group.versions : [];
      return {
        name: optStr(group.name) ?? '',
        pinned: optStr(group.pinned),
        versions: versions
          .map(normalizeHistoryVersion)
          .filter((version): version is HistoryVersionInfo => version !== null),
      };
    }),
    policy: body.policy === 'oldest' ? 'oldest' : 'latest',
  };
}

/**
 * The listing with only the names `tab` can open. Every tab keeps its files in
 * the same store, so a tab that restores the list leaves out the names of
 * another tab's formats (a PDF in the DB tab, a CSV in the search tab). A
 * format two tabs both open (XLSX) shares one history.
 */
export function listingForTab(listing: HistoryListing, tab: FileTabId): HistoryListing {
  const allowed = new Set(TAB_EXTENSIONS[tab]);
  return {
    ...listing,
    names: listing.names.filter((group) => allowed.has(fileExtension(group.name))),
  };
}

/** GET the stored history (names, versions, pins, policy). */
export async function fetchHistoryListing(options: RequestOptions = {}): Promise<HistoryListing> {
  return normalizeHistoryListing(await getJson<unknown>('/api/history', options));
}

/**
 * Pins one stored version as a name's baseline (`POST /api/history/pin`).
 * `versionId` null unpins the name, so it goes back to the tab default.
 * Returns the pin the server reports ({name, pinned}).
 */
export async function pinHistoryVersion(
  request: { name: string; versionId: string | null },
  options: RequestOptions = {},
): Promise<{ name: string; pinned: string | null }> {
  const body = rec(
    await postJson<unknown>(
      '/api/history/pin',
      { name: request.name, version_id: request.versionId },
      options,
    ),
  );
  const name = optStr(body.name) ?? request.name;
  return { name, pinned: optStr(body.pinned) };
}

/** Keeps a copy of an uploaded file as a new version and returns the stored version. */
export async function addHistoryFile(
  file: { filename: string; contentBase64: string },
  options: RequestOptions = {},
): Promise<HistoryVersionInfo> {
  const raw = await postJson<unknown>(
    '/api/history/add',
    { filename: file.filename, content_base64: file.contentBase64 },
    options,
  );
  const version = normalizeHistoryVersion(rec(raw).version);
  if (version === null) {
    throw new AppError({
      kind: 'server',
      ...errorCopy.server,
      detail: '파일 이력 응답에 버전 정보가 없다.',
    });
  }
  return version;
}

/** The original content of one stored version, as a `File` with the stored name. */
export async function fetchHistoryFile(
  request: { name: string; insertDateMs: number },
  options: RequestOptions = {},
): Promise<File> {
  const raw = await postJson<unknown>(
    '/api/history/get',
    { name: request.name, insert_date_ms: request.insertDateMs },
    options,
  );
  const body = rec(raw);
  const content = optStr(body.content_base64);
  const version = normalizeHistoryVersion(body.version);
  if (content === null || version === null) {
    throw new AppError({
      kind: 'server',
      ...errorCopy.server,
      detail: '파일 이력 응답에 원본 내용이 없다.',
    });
  }
  return new File([base64ToBytes(content)], version.name, { type: historyFileType(version.name) });
}

/** MIME type for a rebuilt file; the server does not store the upload's type. */
function historyFileType(name: string): string {
  const ext = name.slice(name.lastIndexOf('.') + 1).toLowerCase();
  if (ext === 'csv') return 'text/csv';
  if (ext === 'tsv') return 'text/tab-separated-values';
  return 'application/octet-stream';
}

function base64ToBytes(value: string): Uint8Array<ArrayBuffer> {
  const binary = atob(value);
  const bytes = new Uint8Array(binary.length);
  // `atob` only produces ASCII, whose code point and code unit are the same.
  for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.codePointAt(i) ?? 0;
  return bytes;
}
