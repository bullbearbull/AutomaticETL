/**
 * API client and defensive normalizers for the stored file history's storage
 * endpoints: `GET /api/history/usage` (`{path, file_count, total_bytes}`),
 * `GET /api/history` (`{names: [{name, versions: [{version_id, ...}]}], policy,
 * broken_index_copies}`),
 * `POST /api/history/delete` (`{version_id}` → `{deleted}`), and
 * `POST /api/history/delete-all` (`{}` → `{}`). The screen works from the
 * responses as the server sends them; nothing here adds or renames fields.
 */
import { getJson, postJson, type RequestOptions } from '../../api/http.ts';

export interface HistoryUsage {
  path: string;
  file_count: number;
  total_bytes: number;
}

export interface HistoryVersion {
  version_id: string;
  name: string;
  insert_date_ms: number;
  size: number;
  sha256: string;
  stored_file: string;
  effective_start_date: string;
  effective_end_date: string;
  effective_start_set: boolean;
  effective_end_set: boolean;
}

export interface HistoryNameGroup {
  name: string;
  name_key: string;
  /** The version id fixed with Set, or null when this name has none. */
  pinned: string | null;
  versions: HistoryVersion[];
}

export interface HistoryListing {
  names: HistoryNameGroup[];
  policy: string;
  /** How many list files the server set aside because it could not read them. */
  broken_index_copies: number;
}

function asRecord(value: unknown): Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

function asString(value: unknown): string {
  return typeof value === 'string' ? value : '';
}

function asNonNegativeNumber(value: unknown): number {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0 ? value : 0;
}

function asFiniteNumber(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

/** Reads any JSON body into a full usage summary; missing or wrong fields become empty values. */
export function normalizeHistoryUsage(payload: unknown): HistoryUsage {
  const raw = asRecord(payload);
  return {
    path: asString(raw.path),
    file_count: asNonNegativeNumber(raw.file_count),
    total_bytes: asNonNegativeNumber(raw.total_bytes),
  };
}

function normalizeVersion(value: unknown): HistoryVersion | null {
  const raw = asRecord(value);
  const versionId = asString(raw.version_id).trim();
  if (versionId === '') return null;
  return {
    version_id: versionId,
    name: asString(raw.name),
    insert_date_ms: asFiniteNumber(raw.insert_date_ms) ?? 0,
    size: asNonNegativeNumber(raw.size),
    sha256: asString(raw.sha256),
    stored_file: asString(raw.stored_file),
    effective_start_date: asString(raw.effective_start_date),
    effective_end_date: asString(raw.effective_end_date),
    effective_start_set: raw.effective_start_set === true,
    effective_end_set: raw.effective_end_set === true,
  };
}

function normalizeGroup(value: unknown): HistoryNameGroup | null {
  const raw = asRecord(value);
  const name = asString(raw.name);
  if (name.trim() === '') return null;
  const rawVersions = Array.isArray(raw.versions) ? raw.versions : [];
  const versions = rawVersions
    .map(normalizeVersion)
    .filter((version): version is HistoryVersion => version !== null);
  if (versions.length === 0) return null;
  const pinned = asString(raw.pinned).trim();
  return {
    name,
    name_key: asString(raw.name_key).trim() || name,
    pinned: pinned === '' ? null : pinned,
    versions,
  };
}

/** Reads any JSON body into a full listing; names without a usable version are left out. */
export function normalizeHistoryListing(payload: unknown): HistoryListing {
  const raw = asRecord(payload);
  const rawNames = Array.isArray(raw.names) ? raw.names : [];
  const names = rawNames
    .map(normalizeGroup)
    .filter((group): group is HistoryNameGroup => group !== null);
  return {
    names,
    policy: asString(raw.policy) || 'latest',
    broken_index_copies: asNonNegativeNumber(raw.broken_index_copies),
  };
}

/** Reads the storage folder, file count and total size. */
export async function fetchHistoryUsage(options: RequestOptions = {}): Promise<HistoryUsage> {
  return normalizeHistoryUsage(await getJson<unknown>('/api/history/usage', options));
}

/** Reads every stored name with its versions and pin. */
export async function fetchHistoryListing(options: RequestOptions = {}): Promise<HistoryListing> {
  return normalizeHistoryListing(await getJson<unknown>('/api/history', options));
}

/** Deletes one stored version; `false` means it was already gone. */
export async function deleteHistoryVersion(
  versionId: string,
  options: RequestOptions = {},
): Promise<boolean> {
  const payload = asRecord(
    await postJson<unknown>('/api/history/delete', { version_id: versionId }, options),
  );
  return payload.deleted === true;
}

/** Deletes every stored version (the same-name baseline setting stays). */
export async function deleteAllHistory(options: RequestOptions = {}): Promise<void> {
  await postJson<unknown>('/api/history/delete-all', {}, options);
}
