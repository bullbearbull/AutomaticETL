import type { AnalyzeResult, ColumnMappingInfo, ColumnOverrideSpec, MaskingPolicy, SchemaOverrideSpec } from './api.ts';
import type { DatabaseSettings } from './state.ts';
import type { KeyColumnKind } from './pii.ts';

/**
 * Matches the backend `ColumnOverride.target_column` constraint
 * (`^[\p{L}][\p{L}\p{Nd}_]*$` plus a 63-byte UTF-8 limit in
 * `autoetl.contracts.names.validate_name`).
 */
export const IDENTIFIER_PATTERN = /^\p{L}[\p{L}\p{Nd}_]*$/u;

/** PostgreSQL `NAMEDATALEN - 1` (UTF-8 bytes), matching the backend. */
export const IDENTIFIER_MAX_BYTES = 63;

export interface ColumnOverrideDraft {
  /** Edited DB target column name, or undefined if untouched. */
  targetColumn?: string;
  /** Explicit UNIQUE constraint override, or undefined if untouched. */
  unique?: boolean;
  /** PII protection policy override, or undefined if untouched. */
  masking?: MaskingPolicy;
}

export type MappingRowKind = 'editable' | 'surrogate' | 'decomposed';

export interface ClassifiedMapping {
  mapping: ColumnMappingInfo;
  kind: MappingRowKind;
}

/**
 * Classifies each mapping row in `tablePlan.columnMappings` so that generated
 * surrogate PK rows (`__surrogate__`) and decomposed string slot rows share
 * deterministic UI identity by `targetColumn` and stay read-only instead of
 * colliding on `sourceColumn`.
 */
export function classifyTableMappings(mappings: readonly ColumnMappingInfo[]): ClassifiedMapping[] {
  const seenSourceColumns = new Set<string>();
  return mappings.map((mapping) => {
    if (
      mapping.sourceColumn === '__surrogate__' ||
      mapping.transform === 'generated_always_as_identity'
    ) {
      return { mapping, kind: 'surrogate' };
    }
    const isSlotTransform =
      mapping.transform.startsWith('NULLIF(regexp_extract(') ||
      mapping.transform.includes('regexp_extract(') ||
      mapping.transform.includes('split_part(') ||
      mapping.transform.includes('substr(');
    if (seenSourceColumns.has(mapping.sourceColumn) || isSlotTransform) {
      return { mapping, kind: 'decomposed' };
    }
    seenSourceColumns.add(mapping.sourceColumn);
    return { mapping, kind: 'editable' };
  });
}

export function overrideKey(table: string, sourceColumn: string): string {
  return `${table}\0${sourceColumn}`;
}

/** Which file (and sheet) a table was read from; stable when other files are added or removed. */
function sourceIdentity(source: AnalyzeResult['tables'][number]['source']): string {
  return `${source.sourcePath}\0${source.sheetName ?? ''}`;
}

/**
 * The name `result` uses for the old table `table`, or null when the old table
 * cannot be followed. Tables are matched by the file and sheet they came from,
 * not by `tableId`: the server numbers ids by position (`t0`, `t1`, ...), so
 * adding or removing a file would move an edit onto another file's table.
 */
function followedTableName(
  table: string,
  previous: AnalyzeResult,
  result: AnalyzeResult,
): string | null {
  const old = previous.tables.find((t) => t.source.tableName === table);
  if (!old) return null;
  const identity = sourceIdentity(old.source);
  const matches = result.tables.filter((t) => sourceIdentity(t.source) === identity);
  return matches.length === 1 ? matches[0]!.source.tableName : null;
}

/**
 * Moves draft keys from one table name set to another by the file and sheet
 * each table came from, so a name style switch (`고객명단` → `customer_name_dan`)
 * keeps every user edit. A draft whose table cannot be followed is kept under
 * its old key rather than dropped, so the payload builder can still match it.
 */
export function rekeyOverridesForAnalysis(
  drafts: Readonly<Record<string, ColumnOverrideDraft>>,
  previous: AnalyzeResult | null,
  result: AnalyzeResult,
): Record<string, ColumnOverrideDraft> {
  if (!previous) return { ...drafts };
  const rekeyed: Record<string, ColumnOverrideDraft> = {};
  for (const [key, draft] of Object.entries(drafts)) {
    const { table, column } = draftColumnOf(key);
    const nextTable = column ? followedTableName(table, previous, result) : null;
    if (nextTable === null) {
      rekeyed[key] = draft;
      continue;
    }
    rekeyed[overrideKey(nextTable, column)] = draft;
  }
  return rekeyed;
}

export function getOverrideDraft(
  drafts: Readonly<Record<string, ColumnOverrideDraft>>,
  table: string,
  sourceColumn: string,
): ColumnOverrideDraft {
  return drafts[overrideKey(table, sourceColumn)] ?? {};
}

/** Counts string length in UTF-8 bytes, matching the backend's 63-byte limit. */
export function identifierByteLength(value: string): number {
  return new TextEncoder().encode(value).length;
}

export type TargetColumnProblem =
  | { reason: 'empty' }
  | { reason: 'pattern' }
  | { reason: 'tooLong'; byteLength: number };

/**
 * Says what is wrong with an edited DB column name, or null when it may be
 * saved. An empty name is allowed: it means "keep the automatic name".
 */
export function targetColumnProblem(value: string): TargetColumnProblem | null {
  const trimmed = value.trim();
  if (trimmed === '') return { reason: 'empty' };
  if (!IDENTIFIER_PATTERN.test(trimmed)) return { reason: 'pattern' };
  const byteLength = identifierByteLength(trimmed);
  return byteLength > IDENTIFIER_MAX_BYTES ? { reason: 'tooLong', byteLength } : null;
}

/** Empty string means "keep automatic name"; non-empty must match the backend name rule. */
export function isValidTargetColumnName(value: string): boolean {
  const problem = targetColumnProblem(value);
  return problem === null || problem.reason === 'empty';
}

/** The server's effective name of a column; SQLite keeps it in lower case. */
function normalizeEffectiveName(value: string): string {
  return value.normalize('NFC').toLowerCase();
}

function editableColumnSet(analysis: AnalyzeResult): Map<string, Set<string>> {
  const map = new Map<string, Set<string>>();
  for (const plan of analysis.loadPlan.tablePlans) {
    const editable = new Set<string>();
    for (const item of classifyTableMappings(plan.columnMappings)) {
      if (item.kind === 'editable') editable.add(item.mapping.sourceColumn);
    }
    map.set(plan.sourceTable, editable);
  }
  return map;
}

export interface InvalidTargetColumnInfo {
  table: string;
  displayName: string;
  sourceColumn: string;
  value: string;
}

/** Reads a `<table>\<source column>` key written by `overrideKey`. */
function draftColumnOf(key: string): { table: string; column: string } {
  const sep = key.indexOf('\0');
  return sep > 0 ? { table: key.slice(0, sep), column: key.slice(sep + 1) } : { table: key, column: '' };
}

/**
 * The DB name shown and sent for a column: the user's edit when they typed one,
 * otherwise the engine's own name for that column (`original` keeps the Korean
 * name, `english` gives the English one).
 */
export function effectiveTargetColumn(
  draft: ColumnOverrideDraft,
  autoTargetColumn: string,
): string {
  return draft.targetColumn?.trim() || autoTargetColumn;
}

/**
 * Lists every active edited DB column name that violates the backend name rule,
 * enriched with the user-facing file `displayName`.
 */
export function findInvalidTargetColumns(
  drafts: Readonly<Record<string, ColumnOverrideDraft>>,
  analysis: AnalyzeResult | null = null,
): InvalidTargetColumnInfo[] {
  const editableMap = analysis ? editableColumnSet(analysis) : null;
  const displayNameMap = new Map(
    (analysis?.tables ?? []).map((t) => [t.source.tableName, t.source.displayName]),
  );
  const invalid: InvalidTargetColumnInfo[] = [];
  for (const [key, draft] of Object.entries(drafts)) {
    if (draft.targetColumn === undefined || isValidTargetColumnName(draft.targetColumn)) continue;
    const { table, column } = draftColumnOf(key);
    if (!column) continue;
    if (editableMap && !editableMap.get(table)?.has(column)) continue;
    invalid.push({
      table,
      displayName: displayNameMap.get(table) ?? table,
      sourceColumn: column,
      value: draft.targetColumn,
    });
  }
  return invalid;
}

/**
 * Returns duplicate effective target column names within a single table
 * (excluding invalid or empty names). Names are compared the way the server
 * stores them: normalized and in lower case, so `Name` and `name` collide.
 */
export function findDuplicateTargetColumns(
  drafts: Readonly<Record<string, ColumnOverrideDraft>>,
  analysis: AnalyzeResult | null,
  tableName: string,
): string[] {
  if (!analysis) return [];
  const plan = analysis.loadPlan.tablePlans.find((tp) => tp.sourceTable === tableName);
  if (!plan) return [];
  const counts = new Map<string, { name: string; count: number }>();
  for (const item of classifyTableMappings(plan.columnMappings)) {
    // Only the editable row takes the user's name; generated rows that share its
    // source column (surrogate key, split parts) keep their own DB name.
    const draft =
      item.kind === 'editable' ? getOverrideDraft(drafts, tableName, item.mapping.sourceColumn) : {};
    const effective = effectiveTargetColumn(draft, item.mapping.targetColumn);
    if (!effective || !isValidTargetColumnName(effective)) continue;
    const key = normalizeEffectiveName(effective);
    const entry = counts.get(key);
    if (entry) entry.count += 1;
    else counts.set(key, { name: effective, count: 1 });
  }
  return [...counts.values()].filter((entry) => entry.count > 1).map((entry) => entry.name);
}

/**
 * True when any edited DB column name violates the server identifier rule.
 * When `analysis` is passed, drafts belonging to removed tables/columns are ignored.
 */
export function hasInvalidTargetColumnNames(
  drafts: Readonly<Record<string, ColumnOverrideDraft>>,
  analysis: AnalyzeResult | null = null,
): boolean {
  return findInvalidTargetColumns(drafts, analysis).length > 0;
}

/**
 * Returns a new draft map with the specified field updated; removes empty drafts.
 * A blank DB name is kept as typed so the box can be emptied while editing;
 * it means "keep the automatic name" everywhere it is read.
 */
export function setOverrideDraft(
  drafts: Readonly<Record<string, ColumnOverrideDraft>>,
  table: string,
  sourceColumn: string,
  patch: Partial<ColumnOverrideDraft>,
): Record<string, ColumnOverrideDraft> {
  const key = overrideKey(table, sourceColumn);
  const current = drafts[key] ?? {};
  const next: ColumnOverrideDraft = { ...current, ...patch };
  if (next.targetColumn === undefined && next.unique === undefined && next.masking === undefined) {
    const copy = { ...drafts };
    delete copy[key];
    return copy;
  }
  return { ...drafts, [key]: next };
}

/** Counts how many columns have at least one user override set, optionally scoped to `tableName`. */
export function countActiveOverrides(
  drafts: Readonly<Record<string, ColumnOverrideDraft>>,
  analysis: AnalyzeResult | null = null,
  tableName?: string,
): number {
  const editableMap = analysis ? editableColumnSet(analysis) : null;
  let total = 0;
  for (const [key, draft] of Object.entries(drafts)) {
    const hasValue =
      (draft.targetColumn !== undefined && draft.targetColumn.trim() !== '') ||
      draft.unique !== undefined ||
      draft.masking !== undefined;
    if (!hasValue) continue;
    const { table, column } = draftColumnOf(key);
    if (tableName !== undefined && table !== tableName) continue;
    if (editableMap) {
      if (!column) continue;
      if (!editableMap.get(table)?.has(column)) continue;
    }
    total += 1;
  }
  return total;
}

/**
 * Protects every unmasked PII column while preserving existing target column
 * names and unique toggles. Used by `[가리고 저장하기]`. A key column gets
 * `hash`, since the server cannot mask part of a key; every other column
 * gets `mask`. A text that carries the values of those columns is left to the
 * server: it saves the whole text as a code and keeps the link found in it,
 * which a policy set here would drop.
 */
export function applyMaskToUnmaskedColumns(
  drafts: Readonly<Record<string, ColumnOverrideDraft>>,
  unmasked: ReadonlyArray<{
    table: string;
    sourceColumn: string;
    keyKind?: KeyColumnKind | null;
    textSources?: readonly string[];
  }>,
): Record<string, ColumnOverrideDraft> {
  let next: Record<string, ColumnOverrideDraft> = { ...drafts };
  for (const item of unmasked) {
    if (item.textSources && item.textSources.length > 0) continue;
    const masking = item.keyKind ? 'hash' : 'mask';
    next = setOverrideDraft(next, item.table, item.sourceColumn, { masking });
  }
  return next;
}

function baseName(value: string): string {
  const slash = Math.max(value.lastIndexOf('/'), value.lastIndexOf('\\'));
  return slash >= 0 ? value.slice(slash + 1) : value;
}

/** Returns the set of `source.tableName` values owned by `fileName` in `analysis`. */
export function tablesOwnedByFile(analysis: AnalyzeResult | null, fileName: string): Set<string> {
  const tables = new Set<string>();
  if (!analysis) return tables;
  const normalizedTarget = fileName.trim().normalize('NFC');
  for (const t of analysis.tables) {
    const srcPath = t.source.sourcePath.trim().normalize('NFC');
    const isMissingSourcePath = !srcPath || srcPath === t.source.tableName.normalize('NFC');
    if (!isMissingSourcePath) {
      if (srcPath === normalizedTarget || baseName(srcPath) === normalizedTarget) {
        tables.add(t.source.tableName);
      }
      continue;
    }
    const display = t.source.displayName.normalize('NFC');
    if (display === normalizedTarget || display.startsWith(`${normalizedTarget}::`)) {
      tables.add(t.source.tableName);
    }
  }
  return tables;
}

/** Removes drafts belonging to source tables no longer present in `removedTableNames`. */
export function pruneOverridesForTables(
  drafts: Readonly<Record<string, ColumnOverrideDraft>>,
  removedTableNames: ReadonlySet<string>,
): Record<string, ColumnOverrideDraft> {
  if (removedTableNames.size === 0) return { ...drafts };
  const next: Record<string, ColumnOverrideDraft> = {};
  for (const [key, draft] of Object.entries(drafts)) {
    const sep = key.indexOf('\0');
    const table = sep > 0 ? key.slice(0, sep) : '';
    if (!removedTableNames.has(table)) next[key] = draft;
  }
  return next;
}

/**
 * Builds the `SchemaOverrideSpec` payload sent to `/api/analyze-tables` and
 * `/api/etl/load-db`. Drops overrides referencing surrogate/decomposed columns,
 * columns absent from the current analysis, or invalid target column names.
 */
export function buildSchemaOverrideSpec(
  drafts: Readonly<Record<string, ColumnOverrideDraft>>,
  settings: Pick<DatabaseSettings, 'orphanPolicy' | 'includeAuditColumns' | 'includeManagementTables'>,
  analysis: AnalyzeResult | null,
): SchemaOverrideSpec {
  const validColumnsByTable = analysis ? editableColumnSet(analysis) : null;

  const columns: ColumnOverrideSpec[] = [];
  for (const [key, draft] of Object.entries(drafts)) {
    const { table, column: sourceColumn } = draftColumnOf(key);
    if (!sourceColumn) continue;
    if (validColumnsByTable) {
      const known = validColumnsByTable.get(table);
      if (!known?.has(sourceColumn)) continue;
    }

    // An override is the user's choice and always wins.
    const trimmedTarget = draft.targetColumn?.trim();
    const validTarget =
      trimmedTarget !== undefined && trimmedTarget !== '' && isValidTargetColumnName(trimmedTarget)
        ? trimmedTarget
        : undefined;

    if (validTarget === undefined && draft.unique === undefined && draft.masking === undefined) {
      continue;
    }

    const spec: ColumnOverrideSpec = {
      table,
      source_column: sourceColumn,
      ...(validTarget !== undefined ? { target_column: validTarget } : {}),
      ...(draft.unique !== undefined ? { unique: draft.unique } : {}),
      ...(draft.masking !== undefined ? { masking: draft.masking } : {}),
    };
    columns.push(spec);
  }

  return {
    columns,
    orphan_policy: settings.orphanPolicy,
    include_audit_columns: settings.includeAuditColumns,
    include_management_tables: settings.includeManagementTables,
  };
}
