/**
 * Browser storage for remembered tab settings (Search & Database options).
 * All reads and writes guard against private-browsing/SecurityError or corrupt
 * JSON so blocked storage quietly becomes a no-op.
 */
import type { DbEngine, OrphanPolicy, Purpose } from '../features/database/api.ts';
import type { DatabaseSettings } from '../features/database/state.ts';
import type { RerankerKind } from '../features/search/api.ts';
import type { SearchSettings } from '../features/search/state.ts';

export const TAB_MEMORY_STORAGE_KEY = 'autoetl.tabMemory.v1';

export type StorageLike = Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>;

export interface RememberedDatabaseSettings {
  purpose?: Purpose;
  dbEngine?: DbEngine;
  orphanPolicy?: OrphanPolicy;
  decomposeStrings?: boolean;
  includeAuditColumns?: boolean;
  includeManagementTables?: boolean;
}

export interface TabMemorySnapshot {
  search?: Partial<SearchSettings>;
  database?: RememberedDatabaseSettings;
}

const VALID_PURPOSES = new Set<string>(['oltp', 'analytics', 'archive']);
const VALID_ENGINES = new Set<string>(['sqlite', 'duckdb']);
const VALID_ORPHAN_POLICIES = new Set<string>(['quarantine', 'reject_all']);
const VALID_RERANKERS = new Set<string>(['none', 'onnx']);

/** The storage to use: the given one, or this browser's; null when it is blocked. */
export function resolveStorage(storage?: StorageLike | null): StorageLike | null {
  if (storage !== undefined) return storage;
  try {
    return typeof globalThis.localStorage === 'object' ? globalThis.localStorage : null;
  } catch {
    return null;
  }
}

export function asRecord(value: unknown): Record<string, unknown> | null {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) return null;
  return value as Record<string, unknown>;
}

function clampTopK(value: unknown): number | undefined {
  if (typeof value !== 'number' || !Number.isFinite(value)) return undefined;
  return Math.max(1, Math.min(20, Math.trunc(value)));
}

function sanitizeSearch(raw: unknown): Partial<SearchSettings> | undefined {
  const rec = asRecord(raw);
  if (!rec) return undefined;
  const out: Partial<SearchSettings> = {};
  const topK = clampTopK(rec.topK);
  if (topK !== undefined) out.topK = topK;
  if (typeof rec.synonyms === 'string' && rec.synonyms.length <= 4000) {
    out.synonyms = rec.synonyms;
  }
  if (typeof rec.reranker === 'string' && VALID_RERANKERS.has(rec.reranker)) {
    out.reranker = rec.reranker as RerankerKind;
  }
  if (typeof rec.rerankerModel === 'string' && rec.rerankerModel.length <= 1000) {
    out.rerankerModel = rec.rerankerModel;
  }
  return Object.keys(out).length > 0 ? out : undefined;
}

function sanitizeDatabase(raw: unknown): RememberedDatabaseSettings | undefined {
  const rec = asRecord(raw);
  if (!rec) return undefined;
  const out: RememberedDatabaseSettings = {};
  if (typeof rec.purpose === 'string' && VALID_PURPOSES.has(rec.purpose)) {
    out.purpose = rec.purpose as Purpose;
  }
  if (typeof rec.dbEngine === 'string' && VALID_ENGINES.has(rec.dbEngine)) {
    out.dbEngine = rec.dbEngine as DbEngine;
  }
  if (typeof rec.orphanPolicy === 'string' && VALID_ORPHAN_POLICIES.has(rec.orphanPolicy)) {
    out.orphanPolicy = rec.orphanPolicy as OrphanPolicy;
  }
  if (typeof rec.decomposeStrings === 'boolean') out.decomposeStrings = rec.decomposeStrings;
  if (typeof rec.includeAuditColumns === 'boolean') out.includeAuditColumns = rec.includeAuditColumns;
  if (typeof rec.includeManagementTables === 'boolean') {
    out.includeManagementTables = rec.includeManagementTables;
  }
  return Object.keys(out).length > 0 ? out : undefined;
}

export function loadTabMemory(storage?: StorageLike | null): TabMemorySnapshot {
  const target = resolveStorage(storage);
  if (!target) return {};
  let raw: string | null = null;
  try {
    raw = target.getItem(TAB_MEMORY_STORAGE_KEY);
  } catch {
    return {};
  }
  if (!raw) return {};
  try {
    const parsed = asRecord(JSON.parse(raw));
    if (!parsed) return {};
    const search = sanitizeSearch(parsed.search);
    const database = sanitizeDatabase(parsed.database);
    return {
      ...(search ? { search } : {}),
      ...(database ? { database } : {}),
    };
  } catch {
    return {};
  }
}

function writeTabMemory(snapshot: TabMemorySnapshot, storage?: StorageLike | null): boolean {
  const target = resolveStorage(storage);
  if (!target) return false;
  try {
    target.setItem(TAB_MEMORY_STORAGE_KEY, JSON.stringify(snapshot));
    return true;
  } catch {
    return false;
  }
}

export function loadRememberedSearchSettings(
  defaults: SearchSettings,
  storage?: StorageLike | null,
): SearchSettings {
  const { search } = loadTabMemory(storage);
  return search ? { ...defaults, ...search } : defaults;
}

export function saveRememberedSearchSettings(
  patch: Partial<SearchSettings>,
  storage?: StorageLike | null,
): boolean {
  const sanitized = sanitizeSearch({
    ...(patch.topK !== undefined ? { topK: clampTopK(patch.topK) } : {}),
    ...(patch.synonyms !== undefined ? { synonyms: patch.synonyms.slice(0, 4000) } : {}),
    ...(patch.reranker !== undefined ? { reranker: patch.reranker } : {}),
    ...(patch.rerankerModel !== undefined
      ? { rerankerModel: patch.rerankerModel.slice(0, 1000) }
      : {}),
  });
  if (!sanitized) return false;
  const current = loadTabMemory(storage);
  return writeTabMemory(
    {
      ...current,
      search: { ...current.search, ...sanitized },
    },
    storage,
  );
}

export function loadRememberedDatabaseSettings(
  defaults: DatabaseSettings,
  storage?: StorageLike | null,
): DatabaseSettings {
  const { database } = loadTabMemory(storage);
  return database ? { ...defaults, ...database } : defaults;
}

export function saveRememberedDatabaseSettings(
  patch: Partial<DatabaseSettings>,
  storage?: StorageLike | null,
): boolean {
  const sanitized = sanitizeDatabase(patch);
  if (!sanitized) return false;
  const current = loadTabMemory(storage);
  return writeTabMemory(
    {
      ...current,
      database: { ...current.database, ...sanitized },
    },
    storage,
  );
}

export function hasRememberedSettings(storage?: StorageLike | null): boolean {
  const memory = loadTabMemory(storage);
  return memory.search !== undefined || memory.database !== undefined;
}

export function clearTabMemory(storage?: StorageLike | null): boolean {
  const target = resolveStorage(storage);
  if (!target) return false;
  try {
    target.removeItem(TAB_MEMORY_STORAGE_KEY);
    return true;
  } catch {
    return false;
  }
}
