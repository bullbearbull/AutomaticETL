/**
 * What the user set by hand in the search tab for one stored document
 * version: the document type and the provision dates. It is kept in this
 * browser under the id the file history gave the version, so it comes back
 * after a reload with that version only and goes when its record is deleted.
 * Blocked storage and broken values quietly become "nothing remembered".
 */
import { asRecord, resolveStorage, type StorageLike } from './tabMemory.ts';

export const SEARCH_VERSION_EDITS_KEY = 'autoetl.searchVersionEdits.v1';

export type RememberedDocType = 'general' | 'provision';

/** The dates set by hand for one provision; `label` tells whether an id still names the same one. */
export interface RememberedProvisionDates {
  docId: string;
  label?: string;
  startDate?: string;
  endDate?: string;
}

export interface SearchVersionEdits {
  docType?: RememberedDocType;
  /** Keyed by provision id. */
  dates?: Record<string, RememberedProvisionDates>;
}

export type SearchVersionEditsMap = ReadonlyMap<string, SearchVersionEdits>;

const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

function isoDate(value: unknown): string | undefined {
  return typeof value === 'string' && ISO_DATE.test(value) ? value : undefined;
}

function readDates(raw: unknown): RememberedProvisionDates | null {
  const rec = asRecord(raw);
  if (!rec || typeof rec.docId !== 'string') return null;
  const startDate = isoDate(rec.startDate);
  const endDate = isoDate(rec.endDate);
  if (startDate === undefined && endDate === undefined) return null;
  return {
    docId: rec.docId,
    ...(typeof rec.label === 'string' ? { label: rec.label } : {}),
    ...(startDate === undefined ? {} : { startDate }),
    ...(endDate === undefined ? {} : { endDate }),
  };
}

function readEdits(raw: unknown): SearchVersionEdits | null {
  const rec = asRecord(raw);
  if (!rec) return null;
  const dates: Array<[string, RememberedProvisionDates]> = [];
  for (const [provisionId, value] of Object.entries(asRecord(rec.dates) ?? {})) {
    const entry = readDates(value);
    if (entry) dates.push([provisionId, entry]);
  }
  const edits: SearchVersionEdits = {
    ...(rec.docType === 'general' || rec.docType === 'provision' ? { docType: rec.docType } : {}),
    ...(dates.length > 0 ? { dates: Object.fromEntries(dates) } : {}),
  };
  return isEmpty(edits) ? null : edits;
}

function isEmpty(edits: SearchVersionEdits): boolean {
  return edits.docType === undefined && Object.keys(edits.dates ?? {}).length === 0;
}

/** Everything remembered, by version id. */
export function loadSearchVersionEdits(storage?: StorageLike | null): Map<string, SearchVersionEdits> {
  const found = new Map<string, SearchVersionEdits>();
  try {
    const raw = resolveStorage(storage)?.getItem(SEARCH_VERSION_EDITS_KEY);
    for (const [versionId, value] of Object.entries(asRecord(JSON.parse(raw ?? '{}')) ?? {})) {
      const edits = readEdits(value);
      if (edits) found.set(versionId, edits);
    }
  } catch {
    return new Map();
  }
  return found;
}

function writeAll(all: SearchVersionEditsMap, storage?: StorageLike | null): void {
  const target = resolveStorage(storage);
  try {
    if (all.size === 0) target?.removeItem(SEARCH_VERSION_EDITS_KEY);
    else target?.setItem(SEARCH_VERSION_EDITS_KEY, JSON.stringify(Object.fromEntries(all)));
  } catch {
    // Blocked or full storage: the edits stay on this screen only.
  }
}

/** Replaces what is remembered for the versions in `updates`; an empty entry is forgotten. */
export function saveSearchVersionEdits(updates: SearchVersionEditsMap, storage?: StorageLike | null): void {
  if (updates.size === 0) return;
  const all = loadSearchVersionEdits(storage);
  for (const [versionId, edits] of updates) {
    if (isEmpty(edits)) all.delete(versionId);
    else all.set(versionId, edits);
  }
  writeAll(all, storage);
}

/** Keeps only the versions `isKept` accepts: the others' records are gone. */
export function keepSearchVersionEdits(
  isKept: (versionId: string) => boolean,
  storage?: StorageLike | null,
): void {
  const all = loadSearchVersionEdits(storage);
  const kept = new Map([...all].filter(([versionId]) => isKept(versionId)));
  if (kept.size !== all.size) writeAll(kept, storage);
}
