import { postJson, serverMessageFrom, type RequestOptions } from '../../api/http.ts';
import { errorCopy } from '../../copy/common.ts';
import {
  abortedError,
  AppError,
  errorFromResponse,
  isAbortError,
  isAppError,
  networkError,
} from '../../lib/errors.ts';
import { displayText } from '../../lib/strings.ts';
import { searchErrorCopy } from './copy.ts';

export type RerankerKind = 'none' | 'onnx';
export type DocumentType = 'general' | 'provision';
export type DocumentTypeSelection = 'auto' | DocumentType;
export type ProvisionStartSource = 'auto' | 'user' | 'insert';
export type ProvisionEndSource = 'auto' | 'user' | 'default';
export type StartRestoreSource = 'original' | 'version_fallback';

export interface ProvisionReferenceInfo {
  fromId: string;
  rawText: string;
  targetLabel: string;
  targetId: string | null;
  externalLaw: string | null;
}

export interface ProvisionNodeInfo {
  provisionId: string;
  docId: string;
  versionInsertDateMs: number;
  seq: number;
  kind: string;
  label: string;
  title: string;
  parentId: string | null;
  categoryPath: string[];
  text: string;
  effectiveStartDate: string;
  effectiveEndDate: string;
  startSource: ProvisionStartSource;
  endSource: ProvisionEndSource;
  needsReview: boolean;
  previousProvisionId: string | null;
  references: ProvisionReferenceInfo[];
  children: ProvisionNodeInfo[];
}

export interface DocProvisionsResult {
  docId: string;
  provisions: ProvisionNodeInfo[];
  tree: ProvisionNodeInfo[];
}

export interface ProvisionDateEditRequest {
  index_id: string;
  provision_id: string;
  start_date?: string | null;
  end_date?: string | null;
}

export interface ProvisionDateEditResponse {
  provision: ProvisionNodeInfo;
  downloadToken: string | null;
  downloadError: string | null;
  reviewChangedProvisionIds: string[];
  startRestoreSource: StartRestoreSource | null;
}

export interface DocumentTypeDetectionInfo {
  docType: DocumentType;
  articleCount: number;
  hasSupplement: boolean;
  hasEnforcementCue: boolean;
  articleRatio: number;
}

export interface IndexedDocumentInfo {
  docId: string;
  sourcePath: string;
  format: string;
  sha256: string;
  title: string;
  pageCount: number;
  sectionCount: number;
  tableCount: number;
  docType: DocumentType | null;
  detection: DocumentTypeDetectionInfo | null;
  detectedStartDate: string | null;
  detectedEndDate: string | null;
  needsReview: boolean;
}

export interface SectionNodeInfo {
  sectionId: string;
  docId: string;
  sourcePath: string;
  parentSectionId: string | null;
  headingLevel: number;
  title: string;
  sectionPath: string[];
  pageStart: number;
  pageEnd: number;
  charCount: number;
  tableIds: string[];
}

export interface IndexedTableInfo {
  tableUid: string;
  docId: string;
  sourcePath: string;
  tableId: string;
  page: number;
  caption: string | null;
  rowCount: number;
  colCount: number;
  headers: string[];
}

export interface IndexBuildSummary {
  documentsIndexed: number;
  documentsSkipped: number;
  sectionsIndexed: number;
  tablesIndexed: number;
  elapsedSeconds: number;
  warnings: string[];
}

export interface DocIndexBuildResult {
  indexId: string;
  downloadToken: string | null;
  elapsedSeconds: number;
  summary: IndexBuildSummary;
  documents: IndexedDocumentInfo[];
  sections: SectionNodeInfo[];
  tables: IndexedTableInfo[];
}

export interface EvidenceHitInfo {
  sectionId: string;
  docId: string;
  sourcePath: string;
  title: string;
  sectionPath: string[];
  pageStart: number;
  pageEnd: number;
  fullText: string;
  bm25Score: number;
  outlineBoost: number;
  rerankScore: number | null;
  finalScore: number;
  matchedTerms: string[];
  tableIds: string[];
}

export interface SearchEvidencePack {
  query: string;
  mode: string;
  rerankerModel: string | null;
  floorCalibrated: boolean;
  elapsedMs: number;
  totalCandidates: number;
  hits: EvidenceHitInfo[];
  tableHits: IndexedTableInfo[];
}

export interface DocSectionContent {
  section: SectionNodeInfo;
  fullText: string;
  tables: IndexedTableInfo[];
}

export interface DocTableQueryResult {
  tableUid: string;
  sourcePath: string;
  tableId: string;
  page: number;
  columns: string[];
  rows: string[][];
  totalMatched: number;
  truncated: boolean;
  sqlExecuted: string;
}

export interface DocIndexBuildRequest {
  files: Array<{ filename: string; content_base64: string }>;
  doc_type?: DocumentTypeSelection;
}

export interface DocIndexQueryRequest {
  index_id: string;
  query: string;
  top_k: number;
  doc_id?: string | null;
  reranker?: RerankerKind;
  reranker_model?: string | null;
  synonyms?: string | null;
}

export interface DocIndexSectionRequest {
  index_id: string;
  section_id: string;
}

export interface DocIndexTableSqlRequest {
  index_id: string;
  table_uid: string;
  sql: string;
}

export interface DocIndexProvisionsRequest {
  index_id: string;
  doc_id: string;
}

const MAX_PROVISION_TREE_DEPTH = 24;

function parseProvisionStartSource(value: unknown): ProvisionStartSource {
  if (value === 'user' || value === 'insert') return value;
  return 'auto';
}

function parseProvisionEndSource(value: unknown): ProvisionEndSource {
  if (value === 'user' || value === 'auto') return value;
  return 'default';
}

function parseStartRestoreSource(value: unknown): StartRestoreSource | null {
  if (value === 'original' || value === 'version_fallback') return value;
  return null;
}

function normalizeProvisionReference(raw: unknown): ProvisionReferenceInfo {
  const r = asRecord(raw);
  return {
    fromId: str(r.from_id),
    rawText: str(r.raw_text),
    targetLabel: str(r.target_label),
    targetId: optStr(r.target_id),
    externalLaw: optStr(r.external_law),
  };
}

function cloneNodeWithEmptyChildren(node: ProvisionNodeInfo): ProvisionNodeInfo {
  return { ...node, children: [] };
}

function normalizeProvisionNode(raw: unknown, depth = 0): ProvisionNodeInfo {
  const r = asRecord(raw);
  const children =
    depth < MAX_PROVISION_TREE_DEPTH
      ? asArray(r.children).map((child) => normalizeProvisionNode(child, depth + 1))
      : [];
  return {
    provisionId: str(r.provision_id),
    docId: str(r.doc_id),
    versionInsertDateMs: Math.max(0, Math.trunc(num(r.version_insert_date_ms, 0))),
    seq: Math.max(1, Math.trunc(num(r.seq, 1))),
    kind: str(r.kind),
    label: str(r.label),
    title: str(r.title),
    parentId: optStr(r.parent_id),
    categoryPath: strList(r.category_path),
    text: str(r.text),
    effectiveStartDate: str(r.effective_start_date),
    effectiveEndDate: str(r.effective_end_date),
    startSource: parseProvisionStartSource(r.start_source),
    endSource: parseProvisionEndSource(r.end_source),
    needsReview: r.needs_review === true,
    previousProvisionId: optStr(r.previous_provision_id),
    references: asArray(r.references).map(normalizeProvisionReference),
    children,
  };
}

function buildProvisionTreeFromFlat(flat: readonly ProvisionNodeInfo[]): ProvisionNodeInfo[] {
  const byId = new Map<string, ProvisionNodeInfo>();
  for (const node of flat) {
    byId.set(node.provisionId, cloneNodeWithEmptyChildren(node));
  }
  const roots: ProvisionNodeInfo[] = [];
  for (const node of flat) {
    const copy = byId.get(node.provisionId);
    if (!copy) continue;
    const parent = node.parentId ? byId.get(node.parentId) : undefined;
    if (parent && parent.provisionId !== copy.provisionId) {
      parent.children.push(copy);
    } else {
      roots.push(copy);
    }
  }
  return roots;
}

function flattenProvisionTree(tree: readonly ProvisionNodeInfo[]): ProvisionNodeInfo[] {
  const out: ProvisionNodeInfo[] = [];
  const visit = (nodes: readonly ProvisionNodeInfo[]) => {
    for (const node of nodes) {
      out.push(node);
      if (node.children.length > 0) visit(node.children);
    }
  };
  visit(tree);
  return out;
}

type RawRecord = Record<string, unknown>;

function asRecord(value: unknown): RawRecord {
  return typeof value === 'object' && value !== null ? (value as RawRecord) : {};
}

function asArray(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

/** Strings pass through, missing values get the fallback, anything else is shown as text. */
function str(value: unknown, fallback = ''): string {
  if (value === undefined || value === null) return fallback;
  return displayText(value, fallback);
}

function optStr(value: unknown): string | null {
  return typeof value === 'string' && value.length > 0 ? value : null;
}

function num(value: unknown, fallback = 0): number {
  if (typeof value === 'number' && Number.isFinite(value)) return value;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : fallback;
}

function optNum(value: unknown): number | null {
  if (value === null || value === undefined) return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

function strList(value: unknown): string[] {
  return asArray(value).map((item) => str(item)).filter((item) => item.length > 0);
}

function rawStrList(value: unknown): string[] {
  return asArray(value).map((item) => str(item));
}

function parseDocumentType(value: unknown): DocumentType | null {
  return value === 'general' || value === 'provision' ? value : null;
}

function normalizeDetection(raw: unknown): DocumentTypeDetectionInfo | null {
  if (typeof raw !== 'object' || raw === null || Array.isArray(raw)) return null;
  const r = raw as RawRecord;
  const docType = parseDocumentType(r.doc_type);
  if (!docType) return null;
  return {
    docType,
    articleCount: Math.max(0, Math.trunc(num(r.article_count, 0))),
    hasSupplement: r.has_supplement === true,
    hasEnforcementCue: r.has_enforcement_cue === true,
    articleRatio: Math.max(0, Math.min(1, num(r.article_ratio, 0))),
  };
}

function normalizeDocument(raw: unknown): IndexedDocumentInfo {
  const r = asRecord(raw);
  const detection = normalizeDetection(r.detection);
  return {
    docId: str(r.doc_id),
    sourcePath: str(r.source_path),
    format: str(r.format),
    sha256: str(r.sha256),
    title: str(r.title),
    pageCount: Math.max(1, num(r.page_count, 1)),
    sectionCount: Math.max(0, num(r.section_count, 0)),
    tableCount: Math.max(0, num(r.table_count, 0)),
    docType: parseDocumentType(r.doc_type) ?? detection?.docType ?? null,
    detection,
    detectedStartDate: optStr(r.detected_start_date),
    detectedEndDate: optStr(r.detected_end_date),
    needsReview: r.needs_review === true,
  };
}

function normalizeSection(raw: unknown): SectionNodeInfo {
  const r = asRecord(raw);
  return {
    sectionId: str(r.section_id),
    docId: str(r.doc_id),
    sourcePath: str(r.source_path),
    parentSectionId: optStr(r.parent_section_id),
    headingLevel: Math.max(0, num(r.heading_level, 0)),
    title: str(r.title),
    sectionPath: strList(r.section_path),
    pageStart: Math.max(1, num(r.page_start, 1)),
    pageEnd: Math.max(1, num(r.page_end, 1)),
    charCount: Math.max(0, num(r.char_count, 0)),
    tableIds: strList(r.table_ids),
  };
}

function normalizeTable(raw: unknown): IndexedTableInfo {
  const r = asRecord(raw);
  return {
    tableUid: str(r.table_uid),
    docId: str(r.doc_id),
    sourcePath: str(r.source_path),
    tableId: str(r.table_id),
    page: Math.max(1, num(r.page, 1)),
    caption: optStr(r.caption),
    rowCount: Math.max(0, num(r.row_count, 0)),
    colCount: Math.max(0, num(r.col_count, 0)),
    headers: rawStrList(r.headers),
  };
}

function normalizeHit(raw: unknown): EvidenceHitInfo {
  const r = asRecord(raw);
  return {
    sectionId: str(r.section_id),
    docId: str(r.doc_id),
    sourcePath: str(r.source_path),
    title: str(r.title),
    sectionPath: strList(r.section_path),
    pageStart: Math.max(1, num(r.page_start, 1)),
    pageEnd: Math.max(1, num(r.page_end, 1)),
    fullText: str(r.full_text),
    bm25Score: num(r.bm25_score, 0),
    outlineBoost: num(r.outline_boost, 0),
    rerankScore: optNum(r.rerank_score),
    finalScore: num(r.final_score, 0),
    matchedTerms: strList(r.matched_terms),
    tableIds: strList(r.table_ids),
  };
}

function badResponseError(detail: string): AppError {
  return new AppError({
    kind: 'server',
    ...searchErrorCopy.badResponse,
    detail,
  });
}

export function normalizeBuildResponse(raw: unknown): DocIndexBuildResult {
  const r = asRecord(raw);
  const indexId = optStr(r.index_id);
  if (!indexId) {
    throw badResponseError('missing index_id in /api/docindex/build response');
  }
  const summaryRaw = asRecord(r.summary);
  const documents = asArray(r.documents).map(normalizeDocument);
  const sections = asArray(r.sections).map(normalizeSection);
  const tables = asArray(r.tables).map(normalizeTable);
  return {
    indexId,
    downloadToken: optStr(r.download_token),
    elapsedSeconds: Math.max(0, num(r.elapsed_seconds, 0)),
    summary: {
      documentsIndexed: Math.max(0, num(summaryRaw.documents_indexed, documents.length)),
      documentsSkipped: Math.max(0, num(summaryRaw.documents_skipped, 0)),
      sectionsIndexed: Math.max(0, num(summaryRaw.sections_indexed, sections.length)),
      tablesIndexed: Math.max(0, num(summaryRaw.tables_indexed, tables.length)),
      elapsedSeconds: Math.max(0, num(summaryRaw.elapsed_seconds, 0)),
      warnings: strList(summaryRaw.warnings),
    },
    documents,
    sections,
    tables,
  };
}

export function normalizeQueryResponse(raw: unknown): SearchEvidencePack {
  const r = asRecord(raw);
  if (!Array.isArray(r.hits)) {
    throw badResponseError('missing hits list in /api/docindex/query response');
  }
  return {
    query: str(r.query),
    mode: str(r.mode, 'fts5_bm25'),
    rerankerModel: optStr(r.reranker_model),
    floorCalibrated: Boolean(r.floor_calibrated),
    elapsedMs: Math.max(0, num(r.elapsed_ms, 0)),
    totalCandidates: Math.max(0, num(r.total_candidates, r.hits.length)),
    hits: r.hits.map(normalizeHit),
    tableHits: asArray(r.table_hits).map(normalizeTable),
  };
}

export function normalizeSectionResponse(raw: unknown): DocSectionContent {
  const r = asRecord(raw);
  const section = normalizeSection(r.section);
  if (!section.sectionId) {
    throw badResponseError('missing section.section_id in /api/docindex/section response');
  }
  return {
    section,
    fullText: str(r.full_text),
    tables: asArray(r.tables).map(normalizeTable),
  };
}

export function normalizeTableSqlResponse(raw: unknown): DocTableQueryResult {
  const r = asRecord(raw);
  if (!Array.isArray(r.columns) || !Array.isArray(r.rows)) {
    throw badResponseError('missing columns/rows in /api/docindex/table-sql response');
  }
  return {
    tableUid: str(r.table_uid),
    sourcePath: str(r.source_path),
    tableId: str(r.table_id),
    page: Math.max(1, num(r.page, 1)),
    columns: rawStrList(r.columns),
    rows: r.rows.map((row) => rawStrList(row)),
    totalMatched: Math.max(0, num(r.total_matched, r.rows.length)),
    truncated: Boolean(r.truncated),
    sqlExecuted: str(r.sql_executed),
  };
}

export function normalizeProvisionsResponse(raw: unknown): DocProvisionsResult {
  const r = asRecord(raw);
  const docId = optStr(r.doc_id);
  if (!docId) {
    throw badResponseError('missing doc_id in /api/docindex/provisions response');
  }
  const hasFlat = Array.isArray(r.provisions);
  const hasTree = Array.isArray(r.tree);
  if (!hasFlat && !hasTree) {
    throw badResponseError('missing provisions/tree list in /api/docindex/provisions response');
  }
  const parsedTree = hasTree
    ? (r.tree as unknown[]).map((node) => normalizeProvisionNode(node))
    : [];
  const parsedFlat = hasFlat
    ? (r.provisions as unknown[]).map((node) => normalizeProvisionNode(node))
    : [];
  const tree = hasTree ? parsedTree : buildProvisionTreeFromFlat(parsedFlat);
  const provisions = hasFlat ? parsedFlat : flattenProvisionTree(parsedTree);
  return { docId, provisions, tree };
}

export function normalizeProvisionDateEditResponse(raw: unknown): ProvisionDateEditResponse {
  const r = asRecord(raw);
  const provision = normalizeProvisionNode(r.provision);
  if (!provision.provisionId) {
    throw badResponseError('missing provision.provision_id in /api/docindex/provision-dates response');
  }
  return {
    provision,
    downloadToken: optStr(r.download_token),
    downloadError: optStr(r.download_error),
    reviewChangedProvisionIds: strList(r.review_changed_provision_ids),
    startRestoreSource: parseStartRestoreSource(r.start_restore_source),
  };
}

export async function buildDocIndex(
  payload: DocIndexBuildRequest,
  options: RequestOptions = {},
): Promise<DocIndexBuildResult> {
  try {
    const raw = await postJson<unknown>('/api/docindex/build', payload, options);
    return normalizeBuildResponse(raw);
  } catch (error) {
    if (isAppError(error) && error.status === 503) {
      throw new AppError({
        kind: 'server',
        ...searchErrorCopy.indexCacheBusy,
        detail: error.detail,
        status: 503,
      });
    }
    throw error;
  }
}

async function postDocIndexQueryJson<T>(
  path: string,
  body: unknown,
  options: RequestOptions = {},
): Promise<T> {
  const fetchImpl = options.fetchImpl ?? globalThis.fetch.bind(globalThis);
  let response: Response;
  try {
    response = await fetchImpl(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify(body),
      signal: options.signal ?? null,
      credentials: 'same-origin',
    });
  } catch (error) {
    if (isAbortError(error) || options.signal?.aborted) throw abortedError(error);
    throw networkError(error);
  }

  let text: string;
  try {
    text = await response.text();
  } catch (error) {
    if (isAbortError(error) || options.signal?.aborted) throw abortedError(error);
    throw networkError(error);
  }

  if (!response.ok) {
    const serverMsg = serverMessageFrom(text);
    if (response.status === 422) {
      let errorCode: string | null = null;
      try {
        const parsed: unknown = JSON.parse(text);
        if (typeof parsed === 'object' && parsed !== null && 'error_code' in parsed) {
          const code = (parsed as { error_code: unknown }).error_code;
          if (typeof code === 'string') errorCode = code;
        }
      } catch {
        // Non-JSON 422 body: fall back to text matching below.
      }
      if (errorCode === 'missing_reranker_model') {
        throw new AppError({
          kind: 'request',
          ...searchErrorCopy.missingRerankerModel,
          detail: `HTTP ${response.status} · ${serverMsg}`,
          status: response.status,
        });
      }
      if (errorCode === 'reranker_error') {
        throw new AppError({
          kind: 'request',
          ...searchErrorCopy.rerankerError,
          detail: `HTTP ${response.status} · ${serverMsg}`,
          status: response.status,
        });
      }
      if (
        serverMsg.includes('ONNX') ||
        serverMsg.includes('리랭커') ||
        serverMsg.toLowerCase().includes('reranker') ||
        serverMsg.toLowerCase().includes('.onnx')
      ) {
        const isMissing =
          serverMsg.includes('경로') && (serverMsg.includes('필요하다') || serverMsg.includes('비어'));
        throw new AppError({
          kind: 'request',
          ...(isMissing ? searchErrorCopy.missingRerankerModel : searchErrorCopy.rerankerError),
          detail: `HTTP ${response.status} · ${serverMsg}`,
          status: response.status,
        });
      }
    }
    throw errorFromResponse(response.status, serverMsg);
  }

  try {
    return JSON.parse(text) as T;
  } catch {
    throw new AppError({
      kind: 'server',
      ...errorCopy.server,
      detail: `HTTP ${response.status} · ${text.slice(0, 500)}`,
      status: response.status,
    });
  }
}

export async function queryDocIndex(
  payload: DocIndexQueryRequest,
  options: RequestOptions = {},
): Promise<SearchEvidencePack> {
  const raw = await postDocIndexQueryJson<unknown>('/api/docindex/query', payload, options);
  return normalizeQueryResponse(raw);
}

export async function readDocSection(
  payload: DocIndexSectionRequest,
  options: RequestOptions = {},
): Promise<DocSectionContent> {
  const raw = await postJson<unknown>('/api/docindex/section', payload, options);
  return normalizeSectionResponse(raw);
}

export async function queryDocTableSql(
  payload: DocIndexTableSqlRequest,
  options: RequestOptions = {},
): Promise<DocTableQueryResult> {
  try {
    const raw = await postJson<unknown>('/api/docindex/table-sql', payload, options);
    return normalizeTableSqlResponse(raw);
  } catch (error) {
    if (isAppError(error) && error.kind === 'request' && error.status === 400) {
      const detail = error.detail ?? '';
      if (detail.includes('추출 표를 찾을 수 없다') || detail.includes('`table_uid`')) {
        throw new AppError({
          kind: 'request',
          ...searchErrorCopy.tableNotFound,
          detail: error.detail,
          status: error.status,
        });
      }
      if (/(sql|select|duckdb|구문|문법|파싱|binder|parser|읽기\s*전용)/i.test(detail)) {
        throw new AppError({
          kind: 'request',
          ...searchErrorCopy.sqlFailed,
          detail: error.detail,
          status: error.status,
        });
      }
      throw new AppError({
        kind: 'request',
        ...searchErrorCopy.tableLoadFailed,
        detail: error.detail,
        status: error.status,
      });
    }
    throw error;
  }
}

function mapDocIndexBusyOrThrow(error: unknown): never {
  if (isAppError(error) && error.status === 503) {
    throw new AppError({
      kind: 'server',
      ...searchErrorCopy.indexCacheBusy,
      detail: error.detail,
      status: 503,
    });
  }
  throw error;
}

export async function fetchDocProvisions(
  payload: DocIndexProvisionsRequest,
  options: RequestOptions = {},
): Promise<DocProvisionsResult> {
  try {
    const raw = await postJson<unknown>('/api/docindex/provisions', payload, options);
    return normalizeProvisionsResponse(raw);
  } catch (error) {
    if (isAppError(error) && error.status === 404 && error.kind !== 'expired') {
      throw new AppError({
        kind: 'request',
        ...searchErrorCopy.provisionsDocNotFound,
        detail: error.detail,
        status: 404,
      });
    }
    return mapDocIndexBusyOrThrow(error);
  }
}

export async function updateProvisionDates(
  payload: ProvisionDateEditRequest,
  options: RequestOptions = {},
): Promise<ProvisionDateEditResponse> {
  try {
    const raw = await postJson<unknown>('/api/docindex/provision-dates', payload, options);
    return normalizeProvisionDateEditResponse(raw);
  } catch (error) {
    if (isAppError(error) && error.status === 400) {
      throw new AppError({
        kind: 'request',
        ...searchErrorCopy.invalidProvisionDates,
        detail: error.detail,
        status: 400,
      });
    }
    if (isAppError(error) && error.status === 404 && error.kind !== 'expired') {
      throw new AppError({
        kind: 'request',
        ...searchErrorCopy.provisionNotFound,
        detail: error.detail,
        status: 404,
      });
    }
    return mapDocIndexBusyOrThrow(error);
  }
}
