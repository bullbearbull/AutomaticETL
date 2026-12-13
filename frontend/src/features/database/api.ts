/**
 * API client and defensive normalizers for `/api/analyze-tables`,
 * `/api/etl/load-db`, and `/api/download/<token>`.
 */
import { getJson, postJson, type RequestOptions } from '../../api/http.ts';
import { errorCopy } from '../../copy/common.ts';
import { resolveDownloadFileName } from '../../lib/contentDisposition.ts';
import { AppError, isAbortError } from '../../lib/errors.ts';
import { displayText } from '../../lib/strings.ts';
import { databaseErrorCopy } from './copy.ts';

export type Purpose = 'oltp' | 'analytics' | 'archive';
export type DbEngine = 'sqlite' | 'duckdb';
export type MaskingPolicy = 'none' | 'mask' | 'hash';
export type OrphanPolicy = 'quarantine' | 'reject_all';
/** How the engine names DB tables and columns: the file's own names, or English ones. */
export type NameStyle = 'original' | 'english';

export interface ColumnOverrideSpec {
  table: string;
  source_column: string;
  target_column?: string | null;
  unique?: boolean | null;
  masking?: MaskingPolicy;
}

export interface SchemaOverrideSpec {
  columns: ColumnOverrideSpec[];
  orphan_policy: OrphanPolicy;
  include_audit_columns: boolean;
  include_management_tables: boolean;
}

export interface AnalyzeTablesOptions {
  purpose: Purpose;
  decompose_strings: boolean;
  /** `original` keeps the file's own (Korean) names; omitted means the engine default. */
  name_style?: NameStyle;
}

/**
 * The `options` body both `/api/analyze-tables` and `/api/etl/load-db` take.
 * `original` is the engine default, so it is left out of the request and only
 * `english` is sent.
 */
export function analysisOptions(options: {
  purpose: Purpose;
  decomposeStrings: boolean;
  nameStyle: NameStyle;
}): AnalyzeTablesOptions {
  const base: AnalyzeTablesOptions = {
    purpose: options.purpose,
    decompose_strings: options.decomposeStrings,
  };
  return options.nameStyle === 'english' ? { ...base, name_style: 'english' } : base;
}

export interface AnalyzeUploadFile {
  filename: string;
  content_base64: string;
}

export type AnalyzeTablesRequest =
  | {
      files: AnalyzeUploadFile[];
      options: AnalyzeTablesOptions;
      overrides?: SchemaOverrideSpec;
    }
  | {
      session_id: string;
      options: AnalyzeTablesOptions;
      overrides: SchemaOverrideSpec;
    };

export interface LoadDbRequest {
  session_id: string;
  db_engine: DbEngine;
  options: AnalyzeTablesOptions;
  overrides: SchemaOverrideSpec;
  notes: string;
}

export interface TablePatternMask {
  mask: string;
  count: number;
  rate: number;
}

export interface ColumnProfileInfo {
  column: string;
  count: number;
  missingCount: number;
  missingRate: number;
  uniqueCount: number;
  topPatterns: TablePatternMask[];
}

export interface ColumnClassificationInfo {
  column: string;
  physicalType: string;
  semanticType: string;
  category: string;
  missingCount: number;
  missingRate: number;
  uniqueCount: number;
  likelySurrogateIndex: boolean;
  reasons: string[];
}

export interface TableSourceMeta {
  tableId: string;
  tableName: string;
  displayName: string;
  sourcePath: string;
  sourceKind: string;
  sheetName: string | null;
  rowCount: number;
  columnCount: number;
}

export interface AnalyzedTableInfo {
  source: TableSourceMeta;
  encoding: string;
  profiles: ColumnProfileInfo[];
  classifications: ColumnClassificationInfo[];
  warnings: string[];
}

export interface PrimaryKeyInfo {
  tableName: string;
  columns: string[];
  isComposite: boolean;
  recommendSurrogate: boolean;
  surrogateColumnName: string | null;
  referencedByCount: number;
  reasons: string[];
}

export interface ForeignKeyInfo {
  childTable: string;
  childColumns: string[];
  childSlotName: string | null;
  parentTable: string;
  parentColumns: string[];
  cardinality: string;
  inclusionRate: number;
  orphanRows: number;
  reasons: string[];
}

export interface ColumnMappingInfo {
  sourceColumn: string;
  targetTable: string;
  targetColumn: string;
  transform: string;
  typeCast: string;
  nullHandling: string;
}

export interface TableLoadPlanInfo {
  sourceTable: string;
  targetTable: string;
  sourceEncoding: string;
  loadOrderIndex: number;
  dependsOn: string[];
  primaryKey: string[];
  usesSurrogateKey: boolean;
  incrementMode: string;
  columnMappings: ColumnMappingInfo[];
  sensitiveColumns: string[];
  columnMasking: Record<string, MaskingPolicy>;
  confirmedUniqueColumns: string[];
  expectedRowCount: number;
  notes: string[];
}

export interface ScorecardInfo {
  candidateId: string;
  weightedTotal: number;
  integrityScore: number;
  redundancyScore: number;
  fitnessScore: number;
  trialLoadExecuted: boolean;
  trialLoadOk: boolean;
  constraintViolationCount: number;
  castFailureCount: number;
}

export interface LoadOrderItem {
  table: string;
  dependsOn: string[];
}

export interface AnalyzeResult {
  sessionId: string;
  bundleId: string;
  elapsedSeconds: number;
  purpose: Purpose;
  selectedCandidateId: string;
  tables: AnalyzedTableInfo[];
  relations: {
    primaryKeys: Record<string, PrimaryKeyInfo>;
    foreignKeys: ForeignKeyInfo[];
  };
  loadPlan: {
    selectedCandidateId: string;
    scorecards: ScorecardInfo[];
    loadOrder: LoadOrderItem[];
    tablePlans: TableLoadPlanInfo[];
    ddlSql: string;
    indexDdlSql: string;
    commentDdlSql: string;
    erdMermaid: string;
    cycleWarnings: string[];
  };
  managementDdlSql: string;
  analysisReportMarkdown: string;
  warnings: string[];
}

export interface TableLoadOutcomeInfo {
  targetTable: string;
  datasetKind: string;
  sourceName: string;
  rowsRead: number;
  rowsLoaded: number;
  rowsQuarantined: number;
  maskedColumns: string[];
  skippedDuplicateFile: boolean;
}

export interface QuarantineRowInfo {
  targetTable: string;
  sourceRowNumber: number;
  errorColumn: string;
  errorCategory: string;
  errorDetail: string;
}

export interface LoadDbResult {
  downloadToken: string | null;
  downloadFilename: string;
  loadResult: {
    batchId: string;
    loadedAt: string;
    dbEngine: DbEngine;
    status: 'succeeded' | 'partial' | 'failed' | 'skipped_duplicate';
    tables: TableLoadOutcomeInfo[];
    totalRowsRead: number;
    totalRowsLoaded: number;
    totalRowsQuarantined: number;
    warnings: string[];
  };
  quarantine: QuarantineRowInfo[];
  managementDdlSql: string;
  maskingKeyCreated: boolean;
  maskingKeyAvailable: boolean;
}

export interface MaskingKeyStatus {
  exists: boolean;
  keyId: string | null;
  createdAt: string | null;
  hasPermissionWarning: boolean;
  /** True when the server refused to report key status (remote-access mode, HTTP 403). */
  unavailable: boolean;
}

export function extractEmptyDataFileName(error: AppError): string | null {
  if (error.kind !== 'unreadable' || !error.detail) return null;
  const marker = '데이터 행이 0건인 빈 테이블 파일이다(';
  const start = error.detail.indexOf(marker);
  if (start >= 0) {
    const afterStart = error.detail.slice(start + marker.length);
    const fullSuffix = '). 헤더 외에 최소 1행 이상의 데이터가 필요하다.';
    const fullIdx = afterStart.lastIndexOf(fullSuffix);
    const fallbackIdx = fullIdx >= 0 ? fullIdx : afterStart.lastIndexOf('). 헤더');
    const rawName =
      fallbackIdx >= 0
        ? afterStart.slice(0, fallbackIdx)
        : afterStart.replace(/\)\.?$/, '');
    return rawName.split(/[\\/]/).pop()?.trim() || null;
  }
  const emptyCsvMatch = /빈 CSV:\s*(.+)/.exec(error.detail);
  if (emptyCsvMatch?.[1]) {
    return emptyCsvMatch[1].split(/[\\/]/).pop()?.trim() || null;
  }
  return null;
}

export async function analyzeTables(request: AnalyzeTablesRequest, options: RequestOptions = {}): Promise<AnalyzeResult> {
  try {
    const raw = await postJson<unknown>('/api/analyze-tables', request, options);
    return normalizeAnalyzeResponse(raw);
  } catch (error) {
    if (error instanceof AppError) {
      const emptyFile = extractEmptyDataFileName(error);
      if (emptyFile) {
        throw new AppError({
          kind: 'unreadable',
          ...databaseErrorCopy.noDataRows(emptyFile),
          detail: error.detail,
          status: error.status,
        });
      }
    }
    throw error;
  }
}

export async function loadDatabase(request: LoadDbRequest, options: RequestOptions = {}): Promise<LoadDbResult> {
  const raw = await postJson<unknown>('/api/etl/load-db', request, options);
  return normalizeLoadDbResponse(raw);
}

export async function fetchMaskingKeyStatus(options: RequestOptions = {}): Promise<MaskingKeyStatus> {
  let raw: unknown;
  try {
    raw = await getJson<unknown>('/api/etl/masking-key/status', options);
  } catch (error) {
    if (error instanceof AppError && error.status === 403) {
      return { exists: false, keyId: null, createdAt: null, hasPermissionWarning: false, unavailable: true };
    }
    throw error;
  }
  const body = rec(raw);
  return {
    exists: body.exists === true,
    keyId: optStr(body.key_id),
    createdAt: optStr(body.created_at),
    hasPermissionWarning: body.has_permission_warning === true,
    unavailable: false,
  };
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
}

/**
 * True when the server cannot keep history at all for this client: remote
 * access is not allowed (403) or the history folder can't be read or written
 * (409). The screen then keeps files in memory only.
 */
export function isHistoryUnavailable(error: unknown): boolean {
  return error instanceof AppError && (error.status === 403 || error.status === 409);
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
  return {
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

export async function exportMaskingKeyFile(
  signal: AbortSignal,
  deps: DownloadDeps = browserDownloadDeps,
): Promise<DownloadOutcome> {
  let response: Response;
  try {
    response = await deps.fetch('/api/etl/masking-key/export', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: '{}',
      credentials: 'same-origin',
      signal,
    });
  } catch (error) {
    return signal.aborted || isAbortError(error) ? { type: 'aborted' } : { type: 'failed', status: null };
  }
  if (response.status === 404) return { type: 'missing' };
  if (response.status !== 200) {
    let message: string | undefined;
    try {
      const payload = (await response.json()) as { error?: unknown };
      if (typeof payload?.error === 'string' && payload.error.trim()) {
        message = payload.error.trim();
      }
    } catch {
      // Ignore non-JSON error payloads and fall back to status code.
    }
    return { type: 'failed', status: response.status, ...(message ? { message } : {}) };
  }
  try {
    const blob = await response.blob();
    if (signal.aborted) return { type: 'aborted' };
    return {
      type: 'ok',
      blob,
      fileName: downloadFileName(
        response.headers.get('Content-Disposition'),
        'autoetl_masking_key.json',
      ),
    };
  } catch (error) {
    return signal.aborted || isAbortError(error) ? { type: 'aborted' } : { type: 'failed', status: response.status };
  }
}

export function downloadPath(token: string): string {
  return `/api/download/${encodeURIComponent(token)}`;
}

function downloadSuffix(maskedCount: number, unmaskedPiiCount: number): '' | '_masked' | '_unmasked' {
  if (unmaskedPiiCount > 0) return '_unmasked';
  if (maskedCount > 0) return '_masked';
  return '';
}

/**
 * Appends `_masked` or `_unmasked` before the file extension so saved DB files
 * are distinguishable on disk without overwriting either variant.
 */
export function buildDbDownloadFilename(
  baseFilename: string,
  options: { maskedCount: number; unmaskedPiiCount: number },
): string {
  const dot = baseFilename.lastIndexOf('.');
  const stem = dot > 0 ? baseFilename.slice(0, dot) : baseFilename;
  const ext = dot > 0 ? baseFilename.slice(dot) : '';
  const suffix = downloadSuffix(options.maskedCount, options.unmaskedPiiCount);
  if (!suffix || stem.endsWith('_masked') || stem.endsWith('_unmasked')) {
    return baseFilename;
  }
  return `${stem}${suffix}${ext}`;
}

export function downloadFileName(contentDisposition: string | null, fallbackName: string): string {
  return resolveDownloadFileName(contentDisposition ?? '', fallbackName);
}

export type DownloadOutcome =
  | { type: 'ok'; blob: Blob; fileName: string }
  | { type: 'missing' }
  | { type: 'failed'; status: number | null; message?: string }
  | { type: 'aborted' };

export interface DownloadDeps {
  fetch: (url: string, init: RequestInit) => Promise<Response>;
}

export const browserDownloadDeps: DownloadDeps = {
  fetch: (url, init) => fetch(url, init),
};

export async function fetchDownloadFile(
  token: string,
  fallbackName: string,
  signal: AbortSignal,
  deps: DownloadDeps = browserDownloadDeps,
): Promise<DownloadOutcome> {
  let response: Response;
  try {
    response = await deps.fetch(downloadPath(token), { credentials: 'same-origin', signal });
  } catch (error) {
    return signal.aborted || isAbortError(error) ? { type: 'aborted' } : { type: 'failed', status: null };
  }
  if (response.status === 404) return { type: 'missing' };
  if (response.status !== 200) {
    let message: string | undefined;
    try {
      const payload = (await response.json()) as { error?: unknown };
      if (typeof payload?.error === 'string' && payload.error.trim()) {
        message = payload.error.trim();
      }
    } catch {
      // Ignore non-JSON error payloads and fall back to status code.
    }
    return { type: 'failed', status: response.status, ...(message ? { message } : {}) };
  }
  try {
    const blob = await response.blob();
    if (signal.aborted) return { type: 'aborted' };
    return { type: 'ok', blob, fileName: downloadFileName(response.headers.get('Content-Disposition'), fallbackName) };
  } catch (error) {
    return signal.aborted || isAbortError(error) ? { type: 'aborted' } : { type: 'failed', status: response.status };
  }
}

/** Triggers a local browser file download from an already-fetched Blob. */
export function saveBlobAsFile(blob: Blob, fileName: string): void {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = fileName;
  link.hidden = true;
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

type Json = Record<string, unknown>;

function rec(value: unknown): Json {
  return typeof value === 'object' && value !== null && !Array.isArray(value) ? (value as Json) : {};
}

function arr(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

function str(value: unknown, fallback = ''): string {
  return typeof value === 'string' ? value : fallback;
}

function optStr(value: unknown): string | null {
  return typeof value === 'string' && value.trim() !== '' ? value : null;
}

function strList(value: unknown): string[] {
  return arr(value).filter((v): v is string => typeof v === 'string');
}

function nonNegInt(value: unknown, fallback = 0): number {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0 ? Math.floor(value) : fallback;
}

function finiteNum(value: unknown, fallback = 0): number {
  return typeof value === 'number' && Number.isFinite(value) ? value : fallback;
}

function purposeFrom(value: unknown): Purpose {
  if (value === 'analytics' || value === 'archive') return value;
  return 'oltp';
}

function maskingFrom(value: unknown): MaskingPolicy {
  if (value === 'mask' || value === 'hash') return value;
  return 'none';
}

function dbEngineFrom(value: unknown): DbEngine {
  return value === 'duckdb' ? 'duckdb' : 'sqlite';
}

function loadStatusFrom(value: unknown): LoadDbResult['loadResult']['status'] {
  if (value === 'succeeded' || value === 'partial' || value === 'failed' || value === 'skipped_duplicate') {
    return value;
  }
  throw new AppError({
    kind: 'server',
    ...errorCopy.server,
    detail: `알 수 없는 DB 저장 상태: ${displayText(value)}`,
  });
}

export function normalizeAnalyzeResponse(raw: unknown): AnalyzeResult {
  const body = rec(raw);
  const sessionId = str(body.session_id).trim();
  const tablesRaw = arr(body.tables);
  if (!sessionId || tablesRaw.length === 0) {
    throw new AppError({
      kind: tablesRaw.length === 0 ? 'unreadable' : 'server',
      ...(tablesRaw.length === 0 ? databaseErrorCopy.noTablesFound : errorCopy.server),
    });
  }

  const tables: AnalyzedTableInfo[] = tablesRaw.map((item, idx) => {
    const t = rec(item);
    const src = rec(t.source);
    const ingest = rec(t.ingest);
    const files = arr(ingest.files).map(rec);
    const encoding = str(files[0]?.encoding, 'utf-8');
    const tableName = str(src.table_name, `table_${idx + 1}`);
    return {
      source: {
        tableId: str(src.table_id, `t${idx}`),
        tableName,
        displayName: str(src.display_name, tableName),
        sourcePath: str(src.source_path, tableName),
        sourceKind: str(src.source_kind, 'csv'),
        sheetName: optStr(src.sheet_name),
        rowCount: nonNegInt(src.row_count),
        columnCount: nonNegInt(src.column_count),
      },
      encoding,
      profiles: arr(t.profiles).map((pItem) => {
        const p = rec(pItem);
        return {
          column: str(p.column),
          count: nonNegInt(p.count),
          missingCount: nonNegInt(p.missing_count),
          missingRate: finiteNum(p.missing_rate),
          uniqueCount: nonNegInt(p.unique_count),
          topPatterns: arr(p.top_patterns).map((mItem) => {
            const m = rec(mItem);
            return {
              mask: str(m.mask),
              count: nonNegInt(m.count),
              rate: finiteNum(m.rate),
            };
          }),
        };
      }),
      classifications: arr(t.classifications).map((cItem) => {
        const c = rec(cItem);
        const indexMeta = rec(c.index_meta);
        return {
          column: str(c.column),
          physicalType: str(c.physical_type, 'string'),
          semanticType: str(c.semantic_type, 'free_text'),
          category: str(c.category, 'free_text'),
          missingCount: nonNegInt(c.missing_count),
          missingRate: finiteNum(c.missing_rate),
          uniqueCount: nonNegInt(c.unique_count),
          likelySurrogateIndex: indexMeta.likely_surrogate_index === true,
          reasons: strList(c.reasons),
        };
      }),
      warnings: strList(t.warnings),
    };
  });

  const rel = rec(body.relations);
  const pksRaw = rec(rel.primary_keys);
  const primaryKeys: Record<string, PrimaryKeyInfo> = {};
  for (const [k, v] of Object.entries(pksRaw)) {
    const pk = rec(v);
    primaryKeys[k] = {
      tableName: str(pk.table_name, k),
      columns: strList(pk.columns),
      isComposite: pk.is_composite === true,
      recommendSurrogate: pk.recommend_surrogate === true,
      surrogateColumnName: optStr(pk.surrogate_column_name),
      referencedByCount: nonNegInt(pk.referenced_by_count),
      reasons: strList(pk.reasons),
    };
  }

  const foreignKeys: ForeignKeyInfo[] = arr(rel.foreign_keys).map((fkItem) => {
    const fk = rec(fkItem);
    return {
      childTable: str(fk.child_table),
      childColumns: strList(fk.child_columns),
      childSlotName: optStr(fk.child_slot_name),
      parentTable: str(fk.parent_table),
      parentColumns: strList(fk.parent_columns),
      cardinality: str(fk.cardinality, 'N:1'),
      inclusionRate: finiteNum(fk.inclusion_rate),
      orphanRows: nonNegInt(fk.orphan_rows),
      reasons: strList(fk.reasons),
    };
  });

  const lp = rec(body.load_plan);
  const scorecards: ScorecardInfo[] = arr(lp.scorecards).map((scItem) => {
    const sc = rec(scItem);
    const val = rec(sc.validation);
    return {
      candidateId: str(sc.candidate_id),
      weightedTotal: finiteNum(sc.weighted_total),
      integrityScore: finiteNum(rec(sc.integrity).score),
      redundancyScore: finiteNum(rec(sc.redundancy).score),
      fitnessScore: finiteNum(rec(sc.fitness).score),
      trialLoadExecuted: val.trial_load_executed === true,
      trialLoadOk: val.trial_load_ok === true,
      constraintViolationCount: nonNegInt(val.constraint_violation_count),
      castFailureCount: nonNegInt(val.cast_failure_count),
    };
  });

  const loadOrder: LoadOrderItem[] = arr(lp.load_order).map((loItem) => {
    if (typeof loItem === 'string') return { table: loItem, dependsOn: [] };
    const lo = rec(loItem);
    return { table: str(lo.table), dependsOn: strList(lo.depends_on) };
  });

  const tablePlans: TableLoadPlanInfo[] = arr(lp.table_plans).map((tpItem) => {
    const tp = rec(tpItem);
    const rawMasking = rec(tp.column_masking);
    const columnMasking = Object.create(null) as Record<string, MaskingPolicy>;
    for (const [col, policy] of Object.entries(rawMasking)) {
      columnMasking[col] = maskingFrom(policy);
    }
    return {
      sourceTable: str(tp.source_table),
      targetTable: str(tp.target_table),
      sourceEncoding: str(tp.source_encoding, 'utf-8'),
      loadOrderIndex: nonNegInt(tp.load_order_index),
      dependsOn: strList(tp.depends_on),
      primaryKey: strList(tp.primary_key),
      usesSurrogateKey: tp.uses_surrogate_key === true,
      incrementMode: str(tp.increment_mode, 'append'),
      columnMappings: arr(tp.column_mappings).map((mItem) => {
        const m = rec(mItem);
        return {
          sourceColumn: str(m.source_column),
          targetTable: str(m.target_table),
          targetColumn: str(m.target_column),
          transform: str(m.transform, 'identity'),
          typeCast: str(m.type_cast, 'varchar'),
          nullHandling: str(m.null_handling, 'null'),
        };
      }),
      sensitiveColumns: strList(tp.sensitive_columns),
      columnMasking,
      confirmedUniqueColumns: strList(tp.confirmed_unique_columns),
      expectedRowCount: nonNegInt(tp.expected_row_count),
      notes: strList(tp.notes),
    };
  });

  return {
    sessionId,
    bundleId: str(body.bundle_id),
    elapsedSeconds: finiteNum(body.elapsed_seconds),
    purpose: purposeFrom(body.purpose),
    selectedCandidateId: str(body.selected_candidate_id, str(lp.selected_candidate_id)),
    tables,
    relations: { primaryKeys, foreignKeys },
    loadPlan: {
      selectedCandidateId: str(lp.selected_candidate_id, str(body.selected_candidate_id)),
      scorecards,
      loadOrder,
      tablePlans,
      ddlSql: str(lp.ddl_sql),
      indexDdlSql: str(lp.index_ddl_sql),
      commentDdlSql: str(lp.comment_ddl_sql),
      erdMermaid: str(lp.erd_mermaid),
      cycleWarnings: strList(lp.cycle_warnings),
    },
    managementDdlSql: str(body.management_ddl_sql),
    analysisReportMarkdown: str(body.analysis_report_markdown),
    warnings: strList(body.warnings),
  };
}

export function normalizeLoadDbResponse(raw: unknown): LoadDbResult {
  const body = rec(raw);
  const lr = rec(body.load_result);
  const engine = dbEngineFrom(lr.db_engine);
  const fallbackName = engine === 'duckdb' ? 'autoetl_data.duckdb' : 'autoetl_data.sqlite';
  const cat = rec(body.catalog);

  const warnings = strList(lr.warnings);
  const inferredCreated = warnings.some((w) => w.includes('비밀 키를 만들었습니다'));

  return {
    downloadToken: optStr(body.download_token),
    downloadFilename: str(body.download_filename, fallbackName),
    loadResult: {
      batchId: str(lr.batch_id),
      loadedAt: str(lr.loaded_at),
      dbEngine: engine,
      status: loadStatusFrom(lr.status),
      tables: arr(lr.tables).map((tItem) => {
        const t = rec(tItem);
        return {
          targetTable: str(t.target_table),
          datasetKind: str(t.dataset_kind),
          sourceName: str(t.source_name),
          rowsRead: nonNegInt(t.rows_read),
          rowsLoaded: nonNegInt(t.rows_loaded),
          rowsQuarantined: nonNegInt(t.rows_quarantined),
          maskedColumns: strList(t.masked_columns),
          skippedDuplicateFile: t.skipped_duplicate_file === true,
        };
      }),
      totalRowsRead: nonNegInt(lr.total_rows_read),
      totalRowsLoaded: nonNegInt(lr.total_rows_loaded),
      totalRowsQuarantined: nonNegInt(lr.total_rows_quarantined),
      warnings,
    },
    quarantine: arr(cat.quarantine).map((qItem) => {
      const q = rec(qItem);
      return {
        targetTable: str(q.target_table),
        sourceRowNumber: nonNegInt(q.source_row_number),
        errorColumn: str(q.error_column),
        errorCategory: str(q.error_category),
        errorDetail: str(q.error_detail),
      };
    }),
    managementDdlSql: str(body.management_ddl_sql),
    // The server's own flags win: in remote mode it sends false for both even
    // when the load warning says a key was made. The warning is only a
    // fallback for a response without the flags.
    maskingKeyCreated: typeof body.masking_key_created === 'boolean' ? body.masking_key_created : inferredCreated,
    maskingKeyAvailable:
      typeof body.masking_key_available === 'boolean' ? body.masking_key_available : inferredCreated,
  };
}
