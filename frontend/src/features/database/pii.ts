import type { AnalyzeResult, ForeignKeyInfo, LoadDbResult, MaskingPolicy } from './api.ts';
import type { ColumnOverrideDraft } from './overrides.ts';
import { classifyTableMappings, getOverrideDraft } from './overrides.ts';

export interface PiiColumnInfo {
  table: string;
  displayName: string;
  targetTable: string;
  sourceColumn: string;
  targetColumn: string;
  level: 'L1' | 'L2' | 'L3' | null;
  types: string[];
  typeLabels: string[];
  recommendation: string;
  patternMask: string | null;
  effectiveMasking: MaskingPolicy;
  /** Set when the column is the table's own key or links to another table. */
  keyKind: KeyColumnKind | null;
  /** The PII columns whose values are inside this text column; empty for any other column. */
  textSources: string[];
  maskExample: string;
  hashExample: string;
}

/** `primary`: the table's own key. `link`: a column that points at another table's key. */
export type KeyColumnKind = 'primary' | 'link';

/**
 * Source columns the server keeps whole as keys, per source table: the
 * table's own key (unless a generated number replaces it) and the columns
 * that link to another table. The server cannot mask part of a key, since
 * masked values could collide, so `mask` leaves these unchanged; `hash` does
 * change them, and the same value on both sides of a link gets the same code.
 */
export function keyColumnsByTable(analysis: AnalyzeResult | null): Map<string, Map<string, KeyColumnKind>> {
  const keys = new Map<string, Map<string, KeyColumnKind>>();
  if (!analysis) return keys;
  const surrogateTables = new Set(
    analysis.loadPlan.tablePlans.filter((plan) => plan.usesSurrogateKey).map((plan) => plan.sourceTable),
  );
  const add = (table: string, column: string, kind: KeyColumnKind) => {
    let columns = keys.get(table);
    if (!columns) {
      columns = new Map();
      keys.set(table, columns);
    }
    if (columns.get(column) !== 'primary') columns.set(column, kind);
  };
  for (const [table, pk] of Object.entries(analysis.relations.primaryKeys)) {
    if (pk.recommendSurrogate || surrogateTables.has(table)) continue;
    for (const column of pk.columns) add(table, column, 'primary');
  }
  for (const fk of analysis.relations.foreignKeys) {
    // A link found inside a split string column is a separate derived column;
    // the source column itself stays an ordinary column.
    if (fk.childSlotName !== null || !pointsAtSavedKey(analysis, fk)) continue;
    for (const column of fk.childColumns) add(fk.childTable, column, 'link');
  }
  return keys;
}

/**
 * Whether the saved DB can hold this link: it points at the one column that is
 * another table's key. The server saves no other link, so the child column of
 * one stays an ordinary column it can mask.
 */
function pointsAtSavedKey(analysis: AnalyzeResult, fk: ForeignKeyInfo): boolean {
  const parentKey = analysis.relations.primaryKeys[fk.parentTable];
  return (
    parentKey !== undefined &&
    !parentKey.recommendSurrogate &&
    fk.childTable !== fk.parentTable &&
    fk.parentColumns.length === 1 &&
    parentKey.columns.length === 1 &&
    parentKey.columns[0] === fk.parentColumns[0]
  );
}

/** The policy the server really applies: `mask` on a key column leaves it unchanged. */
export function appliedMasking(policy: MaskingPolicy, keyKind: KeyColumnKind | null): MaskingPolicy {
  return keyKind !== null && policy === 'mask' ? 'none' : policy;
}

/** Says how a source column is really saved, given the choices on screen. */
export type MaskingResolver = (table: string, column: string) => MaskingPolicy;

/**
 * Builds the resolver for `analysis`. A column follows its own choice, or else
 * the server's policy. A text column that keeps no choice of its own is still
 * saved as a code while a column whose values it carries is protected.
 */
export function maskingResolver(
  analysis: AnalyzeResult | null,
  overrides: Readonly<Record<string, ColumnOverrideDraft>> = {},
): MaskingResolver {
  const plans = new Map((analysis?.loadPlan.tablePlans ?? []).map((plan) => [plan.sourceTable, plan]));
  const keysByTable = keyColumnsByTable(analysis);
  const resolve = (table: string, column: string, seen: readonly string[]): MaskingPolicy => {
    const plan = plans.get(table);
    const chosen = getOverrideDraft(overrides, table, column).masking ?? plan?.columnMasking[column];
    const own = appliedMasking(chosen ?? 'none', keysByTable.get(table)?.get(column) ?? null);
    const id = `${table}\0${column}`;
    if (own !== 'none' || !plan || seen.includes(id)) return own;
    const followsSource = plan.embeddedValues.some(
      (item) =>
        item.column === column &&
        resolve(item.sourceTable, item.sourceColumn, [...seen, id]) !== 'none',
    );
    return followsSource ? 'hash' : 'none';
  };
  return (table, column) => resolve(table, column, []);
}

/** The protected columns whose values are inside the text column `column` of `table`. */
export function protectedTextSources(
  analysis: AnalyzeResult | null,
  resolveMasking: MaskingResolver,
  table: string,
  column: string,
): string[] {
  const plan = analysis?.loadPlan.tablePlans.find((item) => item.sourceTable === table);
  const sources = (plan?.embeddedValues ?? []).filter(
    (item) =>
      item.column === column && resolveMasking(item.sourceTable, item.sourceColumn) !== 'none',
  );
  return [...new Set(sources.map((item) => item.sourceColumn))];
}

/**
 * Splits the links the analysis found into those the saved DB gets and those it
 * does not. A link found inside a text column needs that part of the text split
 * out, and the server does not split a text the user chose to protect.
 */
export function splitLinksBySave(
  analysis: AnalyzeResult,
  resolveMasking: MaskingResolver,
): { kept: ForeignKeyInfo[]; dropped: ForeignKeyInfo[] } {
  const splitTexts = new Set(
    analysis.loadPlan.tablePlans.flatMap((plan) =>
      classifyTableMappings(plan.columnMappings)
        .filter((item) => item.kind === 'decomposed')
        .map((item) => `${plan.sourceTable}\0${item.mapping.sourceColumn}`),
    ),
  );
  const kept: ForeignKeyInfo[] = [];
  const dropped: ForeignKeyInfo[] = [];
  for (const fk of analysis.relations.foreignKeys) {
    const text = fk.childSlotName === null ? undefined : fk.childColumns[0];
    const isDropped =
      text !== undefined &&
      !splitTexts.has(`${fk.childTable}\0${text}`) &&
      resolveMasking(fk.childTable, text) !== 'none';
    (isDropped ? dropped : kept).push(fk);
  }
  return { kept, dropped };
}

/**
 * Maps both internal `source.tableName` and `tablePlan.targetTable` (e.g. `table_1`)
 * to user-facing `source.displayName` (e.g. `고객.csv`).
 */
export function buildTableDisplayNameMap(analysis: AnalyzeResult | null): Map<string, string> {
  const map = new Map<string, string>();
  if (!analysis) return map;
  for (const t of analysis.tables) {
    map.set(t.source.tableName, t.source.displayName);
  }
  for (const tp of analysis.loadPlan.tablePlans) {
    const display = map.get(tp.sourceTable);
    if (display && tp.targetTable && !map.has(tp.targetTable)) {
      map.set(tp.targetTable, display);
    }
  }
  return map;
}

interface PiiNote {
  column: string;
  level: 'L1' | 'L2' | 'L3';
  types: string;
  recommendation: string;
}

/** Reads a column name up to its closing backtick; null without one. */
function piiNoteColumn(text: string, start: number): { column: string; next: number } | null {
  const end = text.indexOf('`', start);
  if (end < 0 || end === start) return null;
  return { column: text.slice(start, end), next: end + 1 };
}

/** `민감(PII)` and the `컬럼 \`` that opens the column name. */
const PII_NOTE_HEAD = /^민감\(PII\)\s*컬럼\s*`/;

/**
 * Reads `민감(PII) 컬럼 \`<column>\` [L<n> / <types>]: <recommendation>` from
 * the start of `text`, the way the server writes a note. The types run to the
 * first `]`, which must be followed by `:`, and the recommendation runs to the
 * end of the line; a line break in it means the note is not one.
 */
function parsePiiNote(text: string): PiiNote | null {
  const start = PII_NOTE_HEAD.exec(text);
  if (!start) return null;
  const column = piiNoteColumn(text, start[0].length);
  if (!column) return null;
  const rest = text.slice(column.next);
  const levelMatch = /^\s*\[L([123])\s*\//.exec(rest);
  if (!levelMatch) return null;
  // `([^\]]+)` may hold the spaces the `/` left; it is trimmed like before.
  const typesStart = levelMatch[0].length;
  const bracketEnd = rest.indexOf(']', typesStart);
  if (bracketEnd <= typesStart || rest[bracketEnd + 1] !== ':') return null;
  const spaces = /^\s*/.exec(rest.slice(bracketEnd + 2));
  const recommendation = rest.slice(bracketEnd + 2 + (spaces?.[0].length ?? 0));
  if (/[\n\r\u2028\u2029]/.test(recommendation)) return null;
  return {
    column: column.column,
    level: `L${levelMatch[1]}` as PiiNote['level'],
    types: rest.slice(typesStart, bracketEnd),
    recommendation,
  };
}

export const SENSITIVE_TYPE_LABELS: Record<string, string> = {
  name: '이름',
  phone_number: '전화번호',
  email: '이메일',
  resident_registration_number: '주민등록번호',
  foreigner_registration_number: '외국인등록번호',
  identity_number: '여권·면허번호',
  card_number: '카드번호',
  bank_account: '계좌번호',
  date_of_birth: '생년월일',
  address: '주소',
  business_registration_number: '사업자등록번호',
  ip_address: 'IP 주소',
};

const SENSITIVE_TYPE_PREVIEWS: Record<string, string> = {
  name: '김*수',
  phone_number: '010-****-5678',
  email: 'mi***@example.com',
  resident_registration_number: '900101-1******',
  foreigner_registration_number: '900101-5******',
  identity_number: 'M1*****78',
  card_number: '1234-****-****-3456',
  bank_account: '110-***-***789',
  date_of_birth: '1990-**-**',
  address: '서울시 강남구 ***',
  business_registration_number: '123-**-***90',
  ip_address: '192.168.1.***',
};

const HASH_PREVIEW_EXAMPLE = 'h_a1b2c3d4… (일방향 변환)';
/** The server keeps only the first and last letter of a text that carries a protected value. */
const TEXT_PREVIEW_EXAMPLE = '신********f';

function labelForSensitiveType(rawType: string): string {
  const key = rawType.trim();
  return SENSITIVE_TYPE_LABELS[key] ?? '개인정보';
}

function maskPreviewForTypes(types: readonly string[], columnName: string): string {
  for (const t of types) {
    const preview = SENSITIVE_TYPE_PREVIEWS[t.trim()];
    if (preview) return preview;
  }
  const lower = columnName.toLowerCase();
  if (lower.includes('phone') || lower.includes('tel') || lower.includes('연락') || lower.includes('전화')) {
    return SENSITIVE_TYPE_PREVIEWS.phone_number ?? '***-****-****';
  }
  if (lower.includes('email') || lower.includes('mail') || lower.includes('이메일')) {
    return SENSITIVE_TYPE_PREVIEWS.email ?? 'ab***@example.com';
  }
  if (lower.includes('name') || lower.includes('성명') || lower.includes('이름')) {
    return SENSITIVE_TYPE_PREVIEWS.name ?? '김*수';
  }
  return '일부 글자를 *로 가림';
}

function guessTypesFromColumnName(columnName: string): string[] {
  const lower = columnName.toLowerCase();
  if (lower.includes('phone') || lower.includes('tel') || lower.includes('mobile') || lower.includes('전화') || lower.includes('연락')) {
    return ['phone_number'];
  }
  if (lower.includes('email') || lower.includes('mail') || lower.includes('이메일')) {
    return ['email'];
  }
  if (lower.includes('name') || lower.includes('성명') || lower.includes('이름')) {
    return ['name'];
  }
  if (lower.includes('addr') || lower.includes('주소')) {
    return ['address'];
  }
  if (lower.includes('birth') || lower.includes('생년')) {
    return ['date_of_birth'];
  }
  if (lower.includes('card') || lower.includes('카드')) {
    return ['card_number'];
  }
  if (lower.includes('account') || lower.includes('계좌')) {
    return ['bank_account'];
  }
  return [];
}

/**
 * Extracts structured PII detections across all analyzed tables by combining
 * `loadPlan.tablePlans[].sensitiveColumns`, `notes`, `columnMasking`, `profiles`,
 * and any unsaved local `overrides`.
 */
export function extractPiiColumns(
  analysis: AnalyzeResult | null,
  overrides: Readonly<Record<string, ColumnOverrideDraft>> = {},
): PiiColumnInfo[] {
  if (!analysis) return [];
  const results: PiiColumnInfo[] = [];
  const profileByTable = new Map(analysis.tables.map((t) => [t.source.tableName, t.profiles]));
  const displayNameByTable = buildTableDisplayNameMap(analysis);
  const keysByTable = keyColumnsByTable(analysis);
  const resolveMasking = maskingResolver(analysis, overrides);
  const sensitiveByTable = new Map(
    analysis.loadPlan.tablePlans.map((plan) => [plan.sourceTable, new Set(plan.sensitiveColumns)]),
  );

  for (const plan of analysis.loadPlan.tablePlans) {
    const parsedNotes = new Map<string, { level: 'L1' | 'L2' | 'L3'; types: string[]; recommendation: string }>();
    for (const note of plan.notes) {
      const match = parsePiiNote(note.trim());
      if (!match) continue;
      const col = match.column.trim();
      const level = match.level;
      const rawTypes = match.types
        .split(',')
        .map((part) => part.trim())
        .filter(Boolean);
      const recommendation = match.recommendation.trim();
      if (col) parsedNotes.set(col, { level, types: rawTypes, recommendation });
    }

    const colSet = new Set<string>(plan.sensitiveColumns);
    for (const col of parsedNotes.keys()) colSet.add(col);

    const profiles = profileByTable.get(plan.sourceTable) ?? [];
    const profileMap = new Map(profiles.map((p) => [p.column, p]));
    const mappingMap = new Map(plan.columnMappings.map((m) => [m.sourceColumn, m]));

    for (const sourceColumn of colSet) {
      const noteInfo = parsedNotes.get(sourceColumn);
      const types = noteInfo && noteInfo.types.length > 0 ? noteInfo.types : guessTypesFromColumnName(sourceColumn);
      const typeLabels = types.length > 0 ? types.map(labelForSensitiveType) : ['개인정보'];
      const textSources = plan.embeddedValues
        .filter(
          (item) =>
            item.column === sourceColumn &&
            sensitiveByTable.get(item.sourceTable)?.has(item.sourceColumn),
        )
        .map((item) => item.sourceColumn);
      const profile = profileMap.get(sourceColumn);
      const mapping = mappingMap.get(sourceColumn);

      results.push({
        table: plan.sourceTable,
        displayName: displayNameByTable.get(plan.sourceTable) ?? plan.sourceTable,
        targetTable: plan.targetTable,
        sourceColumn,
        targetColumn: mapping?.targetColumn || sourceColumn,
        level: noteInfo?.level ?? null,
        types,
        typeLabels,
        recommendation: noteInfo?.recommendation ?? '',
        patternMask: profile?.topPatterns[0]?.mask ?? null,
        effectiveMasking: resolveMasking(plan.sourceTable, sourceColumn),
        keyKind: keysByTable.get(plan.sourceTable)?.get(sourceColumn) ?? null,
        textSources: [...new Set(textSources)],
        maskExample:
          textSources.length > 0 ? TEXT_PREVIEW_EXAMPLE : maskPreviewForTypes(types, sourceColumn),
        hashExample: HASH_PREVIEW_EXAMPLE,
      });
    }
  }

  return results;
}

/** Returns all detected PII columns whose effective policy is still `'none'` ("그대로"). */
export function unmaskedPiiColumns(
  analysis: AnalyzeResult | null,
  overrides: Readonly<Record<string, ColumnOverrideDraft>> = {},
): PiiColumnInfo[] {
  return extractPiiColumns(analysis, overrides).filter((item) => item.effectiveMasking === 'none');
}

/**
 * PII columns a finished save left with their original values. A table the
 * server reported on is judged by its `maskedColumns`; any other table falls
 * back to the policy chosen on screen.
 */
export function unmaskedAfterSave(
  items: readonly PiiColumnInfo[],
  outcome: LoadDbResult,
): PiiColumnInfo[] {
  const maskedByTable = new Map(
    outcome.loadResult.tables.map((table) => [table.targetTable, new Set(table.maskedColumns)]),
  );
  return items.filter((item) => {
    const masked = maskedByTable.get(item.targetTable);
    return masked ? !masked.has(item.sourceColumn) : item.effectiveMasking === 'none';
  });
}

/** Groups PII items by source table for display in modals and banners. */
export function groupPiiByTable(
  items: readonly PiiColumnInfo[],
): Array<{ table: string; displayName: string; columns: string[] }> {
  const map = new Map<string, { displayName: string; columns: string[] }>();
  for (const item of items) {
    const existing = map.get(item.table);
    if (existing) {
      existing.columns.push(item.sourceColumn);
    } else {
      map.set(item.table, { displayName: item.displayName, columns: [item.sourceColumn] });
    }
  }
  return Array.from(map.entries()).map(([table, entry]) => ({
    table,
    displayName: entry.displayName,
    columns: entry.columns,
  }));
}

/** True when any editable column currently uses `'hash'` masking. */
export function hasHashMaskingSelection(
  analysis: AnalyzeResult | null,
  overrides: Readonly<Record<string, ColumnOverrideDraft>> = {},
): boolean {
  if (!analysis) return false;
  const resolveMasking = maskingResolver(analysis, overrides);
  for (const plan of analysis.loadPlan.tablePlans) {
    const cols = new Set([
      ...plan.columnMappings.map((m) => m.sourceColumn),
      ...Object.keys(plan.columnMasking),
    ]);
    for (const col of cols) {
      if (col === '__surrogate__') continue;
      if (resolveMasking(plan.sourceTable, col) === 'hash') return true;
    }
  }
  return false;
}

/**
 * Builds up to 3 distinct synthetic masked examples (e.g. `김*수, 010-****-5678`).
 * Key columns and texts that carry other columns' values are left out: they are
 * not masked but changed into codes.
 */
export function formatPiiPreviewList(items: readonly PiiColumnInfo[], limit = 3): string {
  const seen = new Set<string>();
  const examples: string[] = [];
  for (const item of items) {
    if (item.keyKind !== null || item.textSources.length > 0) continue;
    if (seen.has(item.maskExample)) continue;
    seen.add(item.maskExample);
    examples.push(item.maskExample);
    if (examples.length >= limit) break;
  }
  return examples.join(', ');
}
