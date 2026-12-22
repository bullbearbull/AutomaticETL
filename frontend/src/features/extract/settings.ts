/**
 * The seven reading options (세부 설정) as the form holds them, and how they
 * become the `options` of POST /api/parse. Text fields keep what the user
 * typed; the numbers and page list are cleaned up only when sent.
 */
import type { ParseOptions } from './api.ts';

export interface ExtractSettings {
  /** As typed, for example "1-3, 5". Empty reads every page. */
  pages: string;
  /** Find text, table and figure areas on scanned pages (layout_detector "heuristic"). */
  findLayout: boolean;
  includeComments: boolean;
  extractCrops: boolean;
  includeChunks: boolean;
  /** As typed; see CHUNK_MAX_CHARS. */
  chunkMaxChars: string;
  /** As typed; see CHUNK_OVERLAP. */
  chunkOverlap: string;
}

export interface CountRange {
  min: number;
  max: number;
  fallback: number;
}

/** The server clamps to the same ranges. */
export const CHUNK_MAX_CHARS: CountRange = { min: 200, max: 20000, fallback: 1500 };
export const CHUNK_OVERLAP: CountRange = { min: 0, max: 2000, fallback: 150 };

/** The highest page number the field accepts. */
export const MAX_PAGE_NUMBER = 99999;

export const DEFAULT_SETTINGS: ExtractSettings = {
  pages: '',
  findLayout: false,
  includeComments: true,
  extractCrops: true,
  includeChunks: true,
  chunkMaxChars: String(CHUNK_MAX_CHARS.fallback),
  chunkOverlap: String(CHUNK_OVERLAP.fallback),
};

export type PageSpecResult = { ok: true; spec: string | null } | { ok: false; token: string };

const DASHES = /[~～〜–—−‐-]/g;
const SEPARATORS = /[,，、;\s]+/;

/**
 * `text` with each `-` and the spaces around it collapsed into a bare `-`,
 * like the whitespace-stripping around ranges. Each character is read once.
 */
function joinRangeDashes(text: string): string {
  let out = '';
  let index = 0;
  while (index < text.length) {
    const dash = text.indexOf('-', index);
    if (dash < 0) return out + text.slice(index);
    let before = dash;
    while (before > index && /\s/.test(text[before - 1] as string)) before -= 1;
    let after = dash + 1;
    while (after < text.length && /\s/.test(text[after] as string)) after += 1;
    out += `${text.slice(index, before)}-`;
    index = after;
  }
  return out;
}

/**
 * Reads a page list the way people type it: "1-3, 5", "1~3 5", "2–4".
 * Returns the server's form ("1-3,5"), `null` for an empty field, or the
 * first part that is not a page number. A range typed backwards ("5-3") is
 * turned around.
 */
export function parsePageSpec(input: string): PageSpecResult {
  const dashed = input.replace(DASHES, '-');
  const normalized = joinRangeDashes(dashed).trim();
  if (normalized === '') return { ok: true, spec: null };
  const parts: string[] = [];
  for (const token of normalized.split(SEPARATORS)) {
    if (token === '') continue;
    const parsed = parsePageToken(token);
    if (parsed === null) return { ok: false, token };
    parts.push(parsed);
  }
  return { ok: true, spec: parts.length > 0 ? parts.join(',') : null };
}

/**
 * Whether a page list the field accepts names a page after `lastPage`. The
 * server refuses the whole read then. A file with no known page count (0)
 * is left to the server.
 */
export function pagesPastEnd(input: string, lastPage: number): boolean {
  const parsed = parsePageSpec(input);
  if (!parsed.ok || parsed.spec === null || lastPage <= 0) return false;
  return parsed.spec.split(/[-,]/).some((page) => Number(page) > lastPage);
}

/** `12` or the range `3-5` in the server's form; null for anything else. */
function parsePageToken(token: string): string | null {
  const dash = token.indexOf('-');
  if (dash < 0) {
    if (!isDigits(token)) return null;
    const page = Number(token);
    return page >= 1 && page <= MAX_PAGE_NUMBER ? String(page) : null;
  }
  const startText = token.slice(0, dash);
  const endText = token.slice(dash + 1);
  if (endText.includes('-') || !isDigits(startText) || !isDigits(endText)) return null;
  const first = Number(startText);
  const second = Number(endText);
  const start = Math.min(first, second);
  const end = Math.max(first, second);
  if (start < 1 || end > MAX_PAGE_NUMBER) return null;
  return start === end ? String(start) : `${start}-${end}`;
}

function isDigits(text: string): boolean {
  if (text === '') return false;
  for (const char of text) {
    if (char < '0' || char > '9') return false;
  }
  return true;
}

/**
 * A typed number, clamped to `range`. Spaces and thousands commas are
 * ignored; anything that is not a whole number gives the default.
 */
export function normalizeCount(input: string, range: CountRange): number {
  const cleaned = input.replace(/[\s,]/g, '');
  if (!/^-?\d+$/.test(cleaned)) return range.fallback;
  const value = Number(cleaned);
  return Math.min(range.max, Math.max(range.min, value));
}

export type ParseOptionsResult = { ok: true; options: ParseOptions } | { ok: false; token: string };

/** The settings as POST /api/parse options, or the page-list part it cannot read. */
export function toParseOptions(settings: ExtractSettings): ParseOptionsResult {
  const pages = parsePageSpec(settings.pages);
  if (!pages.ok) return pages;
  return {
    ok: true,
    options: {
      pages: pages.spec,
      layout_detector: settings.findLayout ? 'heuristic' : 'none',
      include_comments: settings.includeComments,
      extract_crops: settings.extractCrops,
      include_chunks: settings.includeChunks,
      chunk_max_chars: normalizeCount(settings.chunkMaxChars, CHUNK_MAX_CHARS),
      chunk_overlap: normalizeCount(settings.chunkOverlap, CHUNK_OVERLAP),
    },
  };
}

/** What a read with these settings sends, as one comparable string. */
function readKey(settings: ExtractSettings): string {
  const result = toParseOptions(settings);
  if (!result.ok) return `invalid:${settings.pages.trim()}`;
  const { options } = result;
  return JSON.stringify([
    options.pages,
    options.layout_detector,
    options.include_comments,
    options.extract_crops,
    options.include_chunks,
    // Chunk sizes matter only when chunks are made.
    options.include_chunks ? options.chunk_max_chars : null,
    options.include_chunks ? options.chunk_overlap : null,
  ]);
}

/** Whether two settings would read a file the same way. */
export function sameReadSettings(a: ExtractSettings, b: ExtractSettings): boolean {
  return readKey(a) === readKey(b);
}

/** How many options differ from the defaults (shown on the 세부 설정 toggle). */
export function changedSettingsCount(settings: ExtractSettings): number {
  const pages = parsePageSpec(settings.pages);
  let changed = 0;
  if (!pages.ok || pages.spec !== null) changed += 1;
  if (settings.findLayout !== DEFAULT_SETTINGS.findLayout) changed += 1;
  if (settings.includeComments !== DEFAULT_SETTINGS.includeComments) changed += 1;
  if (settings.extractCrops !== DEFAULT_SETTINGS.extractCrops) changed += 1;
  if (settings.includeChunks !== DEFAULT_SETTINGS.includeChunks) changed += 1;
  if (normalizeCount(settings.chunkMaxChars, CHUNK_MAX_CHARS) !== CHUNK_MAX_CHARS.fallback) changed += 1;
  if (normalizeCount(settings.chunkOverlap, CHUNK_OVERLAP) !== CHUNK_OVERLAP.fallback) changed += 1;
  return changed;
}
