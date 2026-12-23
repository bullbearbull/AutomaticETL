/**
 * Turns the server's document markdown into what the 본문 view shows.
 *
 * - Processing notes come out: page comments, "## Page N (표 중심 · …)"
 *   headings, the "> 출처:" line and figure notes. A small page marker
 *   ("2쪽") replaces each page break, and the 근거 column explains how each
 *   page was read.
 * - Each table and figure becomes its own part, so the screen shows a real
 *   table with a copy button and the figure's image.
 * - Headings start at h3 (# and ## → h3, ### → h4, …), so the document sits
 *   under the file name heading (h2).
 *
 * Lines inside fenced code blocks are never touched.
 */
import { buildTableGrid } from '../../components/DataTable/tableGrid.ts';
import { rowToTsvLine } from '../../lib/tableClipboard.ts';
import type { ExtractedTable, VisualRegion } from './api.ts';
import { unitCopy, visualCopy } from './copy.ts';
import type { PageUnit } from './formats.ts';
import { visualKindLabel } from './visuals.ts';

export type BodySegment =
  | { kind: 'text'; markdown: string }
  | { kind: 'page'; page: number }
  | { kind: 'table'; index: number; caption: string | null; continued: boolean }
  | { kind: 'visual'; index: number };

export interface BodyModel {
  segments: BodySegment[];
  /**
   * Plain text for [본문 복사하기]: the document without processing notes or
   * markdown syntax, tables as tab-separated rows, figures as "[그림: caption]",
   * and fenced code inner lines without the fence markers.
   */
  copyText: string;
}

export type BodyTableInput = Pick<ExtractedTable, 'markdown' | 'caption'> &
  Partial<Pick<ExtractedTable, 'headers' | 'rows' | 'cells' | 'headerRowCount'>>;

export interface BodyInput {
  markdown: string;
  tables: readonly BodyTableInput[];
  visuals: readonly Pick<VisualRegion, 'id' | 'kind' | 'caption'>[];
  unit: PageUnit;
  /** A title line equal to the file name is left out of the view; the heading above shows it already. */
  fileName?: string;
}

const PAGE_COMMENT = /^<!--\s*Page\s+(\d+)\b.*-->\s*$/;
const PAGE_HEADING_START = /^##\s+Page\s+/;
const COMMENT_OPEN = '<!--';
const COMMENT_CLOSE = '-->';
/** Whether the document holds one plain (unnamed) page comment. */
const PAGE_COMMENT_LINE = /^<!--\s*Page\s+\d+\s*-->\s*$/;
/** A figure the vision step already described: `<!-- p002_v01: figure_image via … -->`. */
const VISION_COMMENT_START = /^<!--\s*([^\s:]+):\s*\S+\s+via\b/;
/** A figure note: `> **[FIGURE_IMAGE · p002_v01]** 권장 전략: …`, followed by more `>` lines. */
const VISUAL_NOTE_START = /^>\s*\*\*\[/;
const VISUAL_NOTE_FULL = /^>\s*\*\*\[[^\]·]*·\s*([^\]\s]+)\s*\]\*\*/;
const VISUAL_NOTE_MARK = '·';
const VISUAL_NOTE_CLOSE = ']**';
const SOURCE_LINE = /^>\s*출처:/;
const SUB_LINE_START = /^\s*<sub>/;
const SUB_LINE_END = '</sub>';
const EMPTY_PAGE = /^\*\(추출된 본문 블록이 없는 페이지\)\*\s*$/;
const CONTINUED_NOTE = /^\*\(이전 페이지 표 `[^`]*`에서 이어짐\)\*\s*$/;
const FENCE_OPEN = /^ {0,3}(`{3,}|~{3,})/;
const HEADING = /^( {0,3})(#{1,6})(?=[ \t]|$)/;
const TITLE_PREFIX = /^#[ \t]+/;

const ATX_HEADING = /^ {0,3}#{1,6}[ \t]+/;

/**
 * The line breaks JavaScript's `.` does not match. The old patterns could not
 * read past them, so every scan that took a `.` span stops at one too.
 */
function isLineSeparator(char: string | undefined): boolean {
  return char === '\n' || char === '\r' || char === '\u2028' || char === '\u2029';
}

/** Whether `char` is `[A-Za-z0-9_]`, the characters that stop a `\b`. */
function isWordChar(char: string | undefined): boolean {
  if (char === undefined) return false;
  if (char >= '0' && char <= '9') return true;
  if (char >= 'a' && char <= 'z') return true;
  if (char >= 'A' && char <= 'Z') return true;
  return char === '_';
}

/**
 * Whether the text from `start` holds only JS whitespace up to the end of the
 * string, the way the old trailing `\s*$` read it. `trim` drops the same
 * characters as `\s` (NBSP, U+2028 and U+2029 included), so a line separator
 * in the rest does not end the check early: the text after it still has to be
 * whitespace, and a non-blank text there keeps the line.
 */
function isWhitespaceToEnd(line: string, start: number): boolean {
  return line.slice(start).trim() === '';
}

/** `\d+` read at `start`: the number's text and the index after it, or null. */
function digitsAt(text: string, start: number): { digits: string; next: number } | null {
  let end = start;
  while (end < text.length) {
    const code = text.codePointAt(end) as number;
    if (code < 48 || code > 57) break;
    end += 1;
  }
  return end === start ? null : { digits: text.slice(start, end), next: end };
}

/** The text of a `# Title` line, without its trailing spaces and tabs. */
function titleText(line: string): string | null {
  const prefix = TITLE_PREFIX.exec(line);
  if (!prefix) return null;
  let end = line.length;
  while (end > prefix[0].length) {
    const char = line[end - 1];
    if (char !== ' ' && char !== '\t') break;
    end -= 1;
  }
  const text = line.slice(prefix[0].length, end);
  // The old `(.*?)` could not cross a `\n`, `\r`, U+2028 or U+2029.
  return isLineSeparator(line[end]) || /[\n\r\u2028\u2029]/.test(text) ? null : text;
}

/** The page number of `<!-- Page N … -->`, or null when the line is not one. */
function pageCommentNumber(line: string): number | null {
  const start = PAGE_COMMENT.exec(line);
  return start ? Number(start[1]) : null;
}

/**
 * The document's markdown without the `<!-- Page N … -->` lines the server
 * writes for its own use. Every other line stays as it is.
 */
export function markdownForView(markdown: string): string {
  return markdown
    .split('\n')
    .filter((line) => pageCommentNumber(line) === null)
    .join('\n');
}

/** The page number of `## Page N …`, or null when the line is not one. */
function pageHeadingNumber(line: string): number | null {
  const start = PAGE_HEADING_START.exec(line);
  if (!start) return null;
  const digits = digitsAt(line, start[0].length);
  // The old `(\d+)\b` needs a non-word character (or the end) after the digits.
  if (!digits || isWordChar(line[digits.next])) return null;
  // The old trailing `.*$` could not cross a `\n`, `\r`, U+2028 or U+2029.
  let rest = digits.next;
  while (rest < line.length && !isLineSeparator(line[rest])) rest += 1;
  return rest === line.length ? Number(digits.digits) : null;
}

/**
 * The figure id of a vision comment (`<!-- p002_v01: … via … -->`), or null.
 * The text between `via` and the closing `-->` must stay on one line.
 */
function visionCommentId(line: string): string | null {
  const start = VISION_COMMENT_START.exec(line);
  if (!start) return null;
  const close = line.lastIndexOf('-->');
  if (close < start[0].length) return null;
  const middle = line.slice(start[0].length, close);
  if (/[\n\r\u2028\u2029]/.test(middle)) return null;
  return isWhitespaceToEnd(line, close + 3) ? (start[1] as string) : null;
}

/** Whether `line` is `> **[<label> · <id>]** …`; returns the id when it is. */
function visualNoteId(line: string): string | null {
  const start = VISUAL_NOTE_START.exec(line);
  if (!start) return null;
  // A U+2028/U+2029 can move where a `\s` run ends, so the plain pattern
  // (which only reads one line) decides such a line.
  if (line.includes('\u2028') || line.includes('\u2029')) return VISUAL_NOTE_FULL.exec(line)?.[1] ?? null;
  const mark = line.indexOf(VISUAL_NOTE_MARK, start[0].length);
  if (mark < 0) return null;
  // The label before `·` cannot hold `]` (`[^\]·]*` in the old pattern).
  if (line.slice(start[0].length, mark).includes(']')) return null;
  let idStart = mark + VISUAL_NOTE_MARK.length;
  while (idStart < line.length && /\s/.test(line[idStart] as string)) idStart += 1;
  let idEnd = idStart;
  while (idEnd < line.length) {
    const char = line[idEnd] as string;
    if (/\s/.test(char) || char === ']') break;
    idEnd += 1;
  }
  if (idEnd === idStart) return null;
  let close = idEnd;
  while (close < line.length && /\s/.test(line[close] as string)) close += 1;
  return line.startsWith(VISUAL_NOTE_CLOSE, close) ? line.slice(idStart, idEnd) : null;
}

/** A line with U+2028 and U+2029 (and any `\n`/`\r`) removed. */
function withoutLineBreaks(line: string): string {
  return line.replace(/[\n\r\u2028\u2029]/g, '');
}

/** Whether `line` is the plain `<!-- Page N -->` comment the server writes. */
function isPlainPageComment(line: string): boolean {
  return PAGE_COMMENT_LINE.test(line);
}

/**
 * Whether `text` is one whole `<!-- … -->` line: whitespace, `<!--`, a body
 * without a `\n`, `\r`, U+2028 or U+2029, the last `-->`, then only
 * whitespace. This is what the old `/^\s*<!--.*-->\s*$/` matched; `trimStart`
 * and `trim` drop the same characters as its `\s`. It only picks the
 * processing notes the body view leaves out. It is not an HTML filter:
 * MarkdownView shows any HTML left in the body as plain text.
 */
function isCommentLine(text: string): boolean {
  const open = text.length - text.trimStart().length;
  if (!text.startsWith(COMMENT_OPEN, open)) return false;
  const bodyStart = open + COMMENT_OPEN.length;
  // Only text after the last `-->` can be all whitespace, so the old `.*`
  // could only end there.
  const close = text.lastIndexOf(COMMENT_CLOSE);
  if (close < bodyStart) return false;
  if (/[\n\r\u2028\u2029]/.test(text.slice(bodyStart, close))) return false;
  return isWhitespaceToEnd(text, close + COMMENT_CLOSE.length);
}

/**
 * Whether the comment pattern matched `line` only because of a line break.
 *
 * A line break after the last `-->` sits in the trailing `\s*` of the old
 * pattern, which read it as whitespace, so such a line was a comment there.
 * Only a line break before that `-->` (inside the comment or before `<!--`)
 * sits where the old `.` would not go. The tail is therefore not compared
 * when it is whitespace on its own.
 */
function commentLineBreakDecided(line: string, flat: string): boolean {
  if (!isCommentLine(flat)) return false;
  const close = line.lastIndexOf('-->');
  if (close < 0) return true;
  const end = close + '-->'.length;
  if (isWhitespaceToEnd(line, end)) return false;
  return !isCommentLine(line.slice(0, end));
}

/**
 * Whether a processing-note scan matched only because of a U+2028/U+2029,
 * which the old patterns' `.` did not cross. Such a line is kept as text.
 *
 * The scans here already stop where the old pattern's `.` span started
 * (comments, figure notes, `<sub>` lines, `> 출처:` and `---`), and each one
 * rejects a match whose text crosses a line break. `\s` still matches those
 * two characters, so a line break can separate what the old pattern read as
 * one piece, for example `<!--` from `Page`, or a `via` from its `-->`.
 * The comment, figure comment and `<sub>` shapes are checked again with the
 * line breaks removed: wherever that gives a match the line did not have, the
 * line break was what made the difference. The other shapes take the start
 * from `\s` that ends in a `\u2028`/`\u2029` only when the pattern then still
 * matches the rest of the line, and their extra checks leave those as text.
 */
function onlyLineBreakLetItMatch(line: string): boolean {
  if (!line.includes('\u2028') && !line.includes('\u2029')) return false;
  if (isPlainPageComment(line)) return false;
  const flat = withoutLineBreaks(line);
  if (commentLineBreakDecided(line, flat)) return true;
  if (VISION_COMMENT_START.test(flat) && visionCommentId(line) === null) return true;
  return SUB_LINE_START.test(flat) && !isSubLine(line) && isSubLine(flat);
}

/** Keeps `line` in the view as if the scans had not matched it. */
function holdLine(text: string[], line: string, pushCopy: (line: string, literal?: boolean) => void): void {
  text.push(line);
  pushCopy(stripBlockMarkdown(line));
}

/** Whether `line` is `\s*<sub>…</sub>\s*`; the last closing tag ends it. */
function isSubLine(line: string): boolean {
  const start = SUB_LINE_START.exec(line);
  if (!start) return false;
  const end = line.lastIndexOf(SUB_LINE_END);
  if (end < start[0].length) return false;
  const inner = line.slice(start[0].length, end);
  // The old `.*` could not cross a `\n`, `\r`, U+2028 or U+2029.
  if (/[\n\r\u2028\u2029]/.test(inner)) return false;
  return isWhitespaceToEnd(line, end + SUB_LINE_END.length);
}

function stripClosingHashes(body: string): string {
  const trimmed = body.trimEnd();
  let end = trimmed.length;
  while (end > 0 && trimmed[end - 1] === '#') end -= 1;
  if (end < trimmed.length && (end === 0 || trimmed[end - 1] === ' ' || trimmed[end - 1] === '\t')) {
    return trimmed.slice(0, end).trimEnd();
  }
  return body;
}

const MAX_LINK_LABEL = 999;
const MAX_LINK_DEST = 2048;
const MAX_LINK_TITLE = 2048;
const MAX_PAREN_DEPTH = 32;
const MAX_BRACKET_DEPTH = 16;

function scanLinkTitle(text: string, start: number): number {
  const limit = Math.min(text.length, start + MAX_LINK_TITLE);
  let pos = start;
  while (pos < limit && (text[pos] === ' ' || text[pos] === '\t')) pos += 1;
  if (pos === start || pos >= limit || text[pos] !== '"') return -1;
  pos += 1;
  while (pos < limit) {
    const ch = text[pos];
    if (ch === '\\') {
      pos += 2;
      continue;
    }
    if (ch === '"') return pos + 1 < text.length && text[pos + 1] === ')' ? pos + 1 : -1;
    if (ch === '\n' || ch === '\r') return -1;
    pos += 1;
  }
  return -1;
}

function finishLinkDestination(text: string, start: number, pos: number, parenDepth: number): number {
  if (pos === start || parenDepth !== 0) return -1;
  return text[pos] === ')' ? pos : scanLinkTitle(text, pos);
}

function scanAngleLinkDestination(text: string, start: number): number {
  const limit = Math.min(text.length, start + MAX_LINK_DEST);
  let pos = start + 1;
  while (pos < limit) {
    const ch = text[pos];
    if (ch === '\\') {
      pos += 2;
      continue;
    }
    if (ch === '<' || ch === '\n' || ch === '\r') return -1;
    if (ch === '>') {
      if (pos + 1 < text.length && text[pos + 1] === ')') return pos + 1;
      return scanLinkTitle(text, pos + 1);
    }
    pos += 1;
  }
  return -1;
}

function scanLinkDestination(text: string, start: number): number {
  if (text[start] === '<') return scanAngleLinkDestination(text, start);
  const limit = Math.min(text.length, start + MAX_LINK_DEST);
  let pos = start;
  let parenDepth = 0;
  while (pos < limit) {
    switch (text[pos]) {
      case '\\':
        pos += 2;
        break;
      case '(':
        parenDepth += 1;
        if (parenDepth > MAX_PAREN_DEPTH) return -1;
        pos += 1;
        break;
      case ')':
        if (parenDepth === 0) return finishLinkDestination(text, start, pos, parenDepth);
        parenDepth -= 1;
        pos += 1;
        break;
      case ' ':
      case '\t':
        return finishLinkDestination(text, start, pos, parenDepth);
      case '\n':
      case '\r':
        return -1;
      default:
        pos += 1;
        break;
    }
  }
  return -1;
}

function findBalancedLinkClose(
  text: string,
  open: number,
  lastCloseParen: number,
): { close: number; hasNested: boolean } {
  const limit = Math.min(lastCloseParen, open + 1 + MAX_LINK_LABEL);
  let depth = 1;
  let hasNested = false;
  let pos = open + 1;
  while (pos < limit) {
    const ch = text[pos];
    if (ch === '\\') {
      pos += 2;
      continue;
    }
    if (ch === '\n' || ch === '\r') return { close: -1, hasNested };
    if (ch === '[') {
      hasNested = true;
      depth += 1;
      if (depth > MAX_BRACKET_DEPTH) return { close: -1, hasNested };
    } else if (ch === ']') {
      depth -= 1;
      if (depth === 0) return { close: pos, hasNested };
    }
    pos += 1;
  }
  return { close: -1, hasNested };
}

function resolveLinkCandidate(
  text: string,
  start: number,
  open: number,
  lastCloseParen: number,
  depth: number,
): { chunk: string; nextIndex: number } {
  const { close, hasNested } = findBalancedLinkClose(text, open, lastCloseParen);
  const closeParen =
    close > open && text[close + 1] === '(' ? scanLinkDestination(text, close + 2) : -1;
  if (closeParen !== -1) {
    const prefixEnd = open > start && text[open - 1] === '!' ? open - 1 : open;
    const rawLabel = text.slice(open + 1, close);
    const label =
      hasNested && depth < MAX_BRACKET_DEPTH ? stripMarkdownLinks(rawLabel, depth + 1) : rawLabel;
    return {
      chunk: text.slice(start, prefixEnd) + label,
      nextIndex: closeParen + 1,
    };
  }
  const advanceTo = close === -1 || hasNested ? open + 1 : close + 1;
  return { chunk: text.slice(start, advanceTo), nextIndex: advanceTo };
}

function stripMarkdownLinks(text: string, depth = 0): string {
  const lastCloseParen = text.lastIndexOf(')');
  if (lastCloseParen === -1) return text;
  let out = '';
  let i = 0;
  while (i < text.length) {
    const open = text.indexOf('[', i);
    const nextClose = open === -1 || open >= lastCloseParen ? -1 : text.indexOf(']', open + 1);
    if (nextClose === -1 || nextClose >= lastCloseParen) {
      out += text.slice(i);
      break;
    }
    if (nextClose - open - 1 > MAX_LINK_LABEL) {
      const jump = nextClose - MAX_LINK_LABEL - 1;
      out += text.slice(i, jump);
      i = jump;
      continue;
    }
    const resolved = resolveLinkCandidate(text, i, open, lastCloseParen, depth);
    out += resolved.chunk;
    i = resolved.nextIndex;
  }
  return out;
}

function stripInlineFormatting(text: string): string {
  return stripMarkdownLinks(text)
    .replace(/\*\*\*(?!\s)([^*\n]+?)(?<!\s)\*\*\*/g, '$1')
    .replace(/\*\*(?!\s)([^*\n]+?)(?<!\s)\*\*/g, '$1')
    .replace(/__(?!\s)([^_\n]+?)(?<!\s)__/g, '$1')
    .replace(/~~(?!\s)([^~\n]+?)(?<!\s)~~/g, '$1')
    .replace(/\*(?!\s)([^*\n]+?)(?<!\s)\*/g, '$1')
    .replace(/(^|[^\p{L}\p{N}])_(?!\s)([^_\n]+?)(?<!\s)_(?=[^\p{L}\p{N}]|$)/gu, '$1$2');
}

function countLeadingTicks(line: string, start: number): number {
  let pos = start;
  while (pos < line.length && line[pos] === '`') pos += 1;
  return pos - start;
}

function findClosingBackticks(line: string, from: number, ticks: number): number {
  let pos = from;
  while (pos < line.length) {
    const tick = line.indexOf('`', pos);
    if (tick === -1) return -1;
    const len = countLeadingTicks(line, tick);
    if (len === ticks) return tick;
    pos = tick + len;
  }
  return -1;
}

function normalizeCodeSpan(raw: string): string {
  if (raw.length >= 2 && raw.startsWith(' ') && raw.endsWith(' ') && /[^ ]/.test(raw)) {
    return raw.slice(1, -1);
  }
  return raw;
}

function maskInlineCodeSpans(line: string, marker: string): { masked: string; codes: string[] } {
  const codes: string[] = [];
  const noCloseForLen = new Set<number>();
  let out = '';
  let pos = 0;
  while (pos < line.length) {
    const open = line.indexOf('`', pos);
    if (open === -1) {
      out += line.slice(pos);
      break;
    }
    out += line.slice(pos, open);
    const ticks = countLeadingTicks(line, open);
    const openEnd = open + ticks;
    const closeStart = noCloseForLen.has(ticks) ? -1 : findClosingBackticks(line, openEnd, ticks);
    if (closeStart === -1) {
      noCloseForLen.add(ticks);
      out += line.slice(open, openEnd);
      pos = openEnd;
      continue;
    }
    const id = codes.length;
    codes.push(normalizeCodeSpan(line.slice(openEnd, closeStart)));
    out += `${marker}${id}${marker}`;
    pos = closeStart + ticks;
  }
  return { masked: out, codes };
}

/** Strips markdown formatting across inline code spans while keeping code content verbatim. */
function stripInlineMarkdown(line: string): string {
  let marker = '\uE000';
  while (line.includes(marker)) marker += '\uE000';
  const { masked, codes } = maskInlineCodeSpans(line, marker);
  const stripped = stripInlineFormatting(masked);
  if (codes.length === 0) return stripped;
  const restorePattern = new RegExp(String.raw`${marker}(\d+)${marker}`, 'g');
  return stripped.replace(restorePattern, (_match, idText: string) => codes[Number(idText)] ?? '');
}

function stripBlockMarkdown(line: string): string {
  let out = line.replace(/^(?: {0,3}>\s?)+/, '');
  if (ATX_HEADING.test(out)) {
    out = stripClosingHashes(out.replace(ATX_HEADING, ''));
  }
  out = out.replace(/^([ \t]*)[-*+][ \t]+/, '$1');
  if (/^\s*([-*_])(?:\s*\1){2,}\s*$/.test(out)) return '';
  return stripInlineMarkdown(out);
}

function splitPipeRow(line: string): string[] | null {
  const trimmed = line.trim();
  if (!trimmed.startsWith('|')) return null;
  const inner = trimmed.endsWith('|') ? trimmed.slice(1, -1) : trimmed.slice(1);
  const cells: string[] = [];
  let current = '';
  for (let i = 0; i < inner.length; i += 1) {
    const ch = inner[i];
    if (ch === '\\' && inner[i + 1] === '|') {
      current += '|';
      i += 1;
      continue;
    }
    if (ch === '|') {
      cells.push(current.trim());
      current = '';
      continue;
    }
    current += ch;
  }
  cells.push(current.trim());
  return cells;
}

interface CopyLine {
  line: string;
  /** Fenced code and table data rows keep blank lines and trailing tabs verbatim. */
  literal: boolean;
}

function collapseBlanks(blanks: readonly CopyLine[]): CopyLine {
  return blanks.length > 1 ? { line: '', literal: false } : (blanks[0] as CopyLine);
}

function trimTrailingPlainLines(kept: CopyLine[]): void {
  while (kept.length > 0) {
    const last = kept.at(-1);
    if (!last || last.literal || !BLANK.test(last.line)) break;
    kept.pop();
  }
  const tail = kept.at(-1);
  if (tail && !tail.literal) {
    kept.pop();
    kept.push({ line: tail.line.trimEnd(), literal: false });
  }
}

function tidyPlain(entries: readonly CopyLine[], openFenceAtEnd: boolean): string {
  const kept: CopyLine[] = [];
  let blanks: CopyLine[] = [];
  for (const entry of entries) {
    if (!entry.literal && BLANK.test(entry.line)) {
      blanks.push(entry);
      continue;
    }
    if (blanks.length > 0 && kept.length > 0) {
      kept.push(collapseBlanks(blanks));
    }
    blanks = [];
    kept.push(entry);
  }
  if (!openFenceAtEnd) {
    trimTrailingPlainLines(kept);
  }
  return kept.map((entry) => entry.line).join('\n');
}

function splitLines(text: string): string[] {
  return text.replace(/\r\n?/g, '\n').split('\n');
}

const BLANK = /^[ \t]*$/;

/**
 * Joins lines, drops blank lines at both ends and squeezes runs of blank
 * lines into one. Lines inside a code fence are kept exactly as they are,
 * also when the fence is left open and runs to the end.
 */
function tidy(lines: readonly string[]): string {
  const kept: string[] = [];
  let blanks: string[] = [];
  let fence: { char: string; size: number } | null = null;
  for (const line of lines) {
    if (fence === null && BLANK.test(line)) {
      blanks.push(line);
      continue;
    }
    if (blanks.length > 0 && kept.length > 0) kept.push(blanks.length > 1 ? '' : (blanks[0] as string));
    blanks = [];
    kept.push(line);
    if (fence !== null) {
      if (closesFence(line, fence)) fence = null;
      continue;
    }
    const open = FENCE_OPEN.exec(line);
    if (open) {
      const marker = open[1] as string;
      fence = { char: marker[0] as string, size: marker.length };
    }
  }
  const text = kept.join('\n');
  return fence === null ? text.trimEnd() : text;
}

/** Whether a table's markdown starts with the "이전 페이지 표에서 이어짐" note. */
export function isContinuedTable(markdown: string): boolean {
  return CONTINUED_NOTE.test(splitLines(markdown)[0] ?? '');
}

/** # → ###, ## → ###, ### → ####, … up to ######. */
export function shiftHeading(line: string): string {
  const match = HEADING.exec(line);
  if (!match) return line;
  const level = (match[2] as string).length;
  const next = Math.min(6, Math.max(3, level + 1));
  return `${match[1]}${'#'.repeat(next)}${line.slice(match[0].length)}`;
}

function closesFence(line: string, fence: { char: string; size: number }): boolean {
  const match = /^ {0,3}(`{3,}|~{3,})\s*$/.exec(line);
  const marker = match?.[1];
  return marker?.startsWith(fence.char) === true && marker.length >= fence.size;
}

/** Whether the next non-blank line starts a new page (or there is none). */
function endsPage(lines: readonly string[], index: number): boolean {
  for (let next = index + 1; next < lines.length; next += 1) {
    const line = lines[next] as string;
    if (line.trim() === '') continue;
    return pageCommentNumber(line) !== null || pageHeadingNumber(line) !== null;
  }
  return true;
}

function structuredTableCopyRows(tableData: BodyTableInput | undefined): string[][] | null {
  if (!tableData) return null;
  const hasHeaders = (tableData.headers?.length ?? 0) > 0;
  const hasRows = (tableData.rows?.length ?? 0) > 0;
  const hasCells = (tableData.cells?.length ?? 0) > 0;
  if (!hasHeaders && !hasRows && !hasCells) return null;
  const grid = buildTableGrid({
    rows: tableData.rows ?? [],
    ...(hasHeaders ? { columns: tableData.headers } : {}),
    ...(hasCells
      ? {
          cells: tableData.cells,
          ...(tableData.headerRowCount !== undefined
            ? { headerRowCount: tableData.headerRowCount }
            : {}),
        }
      : {}),
  });
  if (grid.copyRows.length === 0) return null;
  return grid.copyRows.map((row) =>
    row.map((cell) => (cell === null || cell === undefined ? '' : String(cell))),
  );
}

function appendStructuredTableLines(
  tableText: readonly string[],
  structuredRows: readonly (readonly string[])[],
  pushCopy: (line: string, literal?: boolean) => void,
): void {
  const firstPipe = tableText.findIndex((line) => splitPipeRow(line) !== null);
  if (firstPipe === -1) {
    for (const tableLine of tableText) pushCopy(stripBlockMarkdown(tableLine));
    return;
  }
  let lastPipe = firstPipe;
  for (let i = firstPipe + 1; i < tableText.length; i += 1) {
    if (splitPipeRow(tableText[i] as string) !== null) lastPipe = i;
  }
  for (let i = 0; i < firstPipe; i += 1) pushCopy(stripBlockMarkdown(tableText[i] as string));
  for (const row of structuredRows) pushCopy(rowToTsvLine(row), true);
  for (let i = lastPipe + 1; i < tableText.length; i += 1) {
    pushCopy(stripBlockMarkdown(tableText[i] as string));
  }
}

function appendTableCopyLines(
  tableText: readonly string[],
  tableData: BodyTableInput | undefined,
  pushCopy: (line: string, literal?: boolean) => void,
): void {
  const structuredRows = structuredTableCopyRows(tableData);
  if (structuredRows) {
    appendStructuredTableLines(tableText, structuredRows, pushCopy);
    return;
  }
  let sawHeaderRow = false;
  let sawDelimiter = false;
  for (const tableLine of tableText) {
    const cells = splitPipeRow(tableLine);
    if (!cells) {
      pushCopy(stripBlockMarkdown(tableLine));
      continue;
    }
    if (
      sawHeaderRow &&
      !sawDelimiter &&
      cells.length > 0 &&
      cells.every((cell) => /^:?-+:?$/.test(cell))
    ) {
      sawDelimiter = true;
      continue;
    }
    sawHeaderRow = true;
    pushCopy(rowToTsvLine(cells.map((cell) => stripInlineMarkdown(cell))), true);
  }
}

export function buildBody(input: BodyInput): BodyModel {
  const lines = splitLines(input.markdown);
  const tableLines = input.tables.map((table) => splitLines(table.markdown));
  const tablesByFirstLine = new Map<string, number[]>();
  tableLines.forEach((tableText, index) => {
    const first = tableText[0];
    if (first === undefined || first.trim() === '') return;
    const known = tablesByFirstLine.get(first);
    if (known) known.push(index);
    else tablesByFirstLine.set(first, [index]);
  });
  const visualIndex = new Map<string, number>();
  input.visuals.forEach((visual, index) => {
    if (!visualIndex.has(visual.id)) visualIndex.set(visual.id, index);
  });
  const usedTables = new Set<number>();
  const usedVisuals = new Set<number>();

  const segments: BodySegment[] = [];
  const copy: CopyLine[] = [];
  const pushCopy = (line: string, literal = false) => copy.push({ line, literal });
  let text: string[] = [];
  let fence: { char: string; size: number } | null = null;
  let pageSeen = false;

  const flush = () => {
    const markdown = tidy(text);
    if (markdown !== '') segments.push({ kind: 'text', markdown });
    text = [];
  };

  const pageBreak = (page: number) => {
    // No marker before the first page: the document starts there.
    if (pageSeen) {
      flush();
      segments.push({ kind: 'page', page });
    } else {
      text.push('');
    }
    pageSeen = true;
    pushCopy('');
  };

  const addVisual = (id: string) => {
    const index = visualIndex.get(id);
    if (index === undefined || usedVisuals.has(index)) return;
    usedVisuals.add(index);
    flush();
    segments.push({ kind: 'visual', index });
    const visual = input.visuals[index];
    if (visual) {
      pushCopy('');
      pushCopy(visualCopy.placeholder(visualKindLabel(visual.kind), visual.caption));
      pushCopy('');
    }
  };

  /** The table whose markdown starts at `index` as a block of its own, if any. */
  const matchTable = (index: number): number | null => {
    const candidates = tablesByFirstLine.get(lines[index] as string);
    if (!candidates) return null;
    if (index > 0 && (lines[index - 1] as string).trim() !== '') return null;
    for (const candidate of candidates) {
      if (usedTables.has(candidate)) continue;
      const tableText = tableLines[candidate] as string[];
      if (index + tableText.length > lines.length) continue;
      if (!tableText.every((tableLine, offset) => lines[index + offset] === tableLine)) continue;
      const after = lines[index + tableText.length];
      if (after !== undefined && after.trim() !== '') continue;
      return candidate;
    }
    return null;
  };

  for (let index = 0; index < lines.length; index += 1) {
    const line = lines[index] as string;

    if (fence) {
      text.push(line);
      if (closesFence(line, fence)) {
        fence = null;
      } else {
        pushCopy(line, true);
      }
      continue;
    }
    const open = FENCE_OPEN.exec(line);
    if (open) {
      const marker = open[1] as string;
      fence = { char: marker[0] as string, size: marker.length };
      text.push(line);
      continue;
    }

    const pageComment = pageCommentNumber(line);
    if (pageComment !== null) {
      const headingAfter = pageHeadingNumber(lines[index + 1] ?? '');
      if (headingAfter !== null) index += 1;
      pageBreak(pageComment);
      continue;
    }
    const pageHeading = pageHeadingNumber(line);
    if (pageHeading !== null) {
      pageBreak(pageHeading);
      continue;
    }
    if (onlyLineBreakLetItMatch(line)) {
      holdLine(text, line, pushCopy);
      continue;
    }
    if (!pageSeen && SOURCE_LINE.test(line)) continue;
    if (line.trim() === '---' && endsPage(lines, index)) continue;
    if (EMPTY_PAGE.test(line)) {
      text.push(`*${unitCopy[input.unit].noText}*`);
      continue;
    }

    const visionComment = visionCommentId(line);
    if (visionComment !== null) {
      addVisual(visionComment);
      continue;
    }
    if (isCommentLine(line) || isSubLine(line)) continue;
    const visualNote = visualNoteId(line);
    if (visualNote !== null) {
      while (index + 1 < lines.length && (lines[index + 1] as string).startsWith('>')) index += 1;
      addVisual(visualNote);
      continue;
    }

    const table = matchTable(index);
    if (table !== null) {
      const tableText = tableLines[table] as string[];
      usedTables.add(table);
      flush();
      segments.push({
        kind: 'table',
        index: table,
        caption: input.tables[table]?.caption ?? null,
        continued: isContinuedTable(input.tables[table]?.markdown ?? ''),
      });
      appendTableCopyLines(tableText, input.tables[table], pushCopy);
      index += tableText.length - 1;
      continue;
    }

    if (!pageSeen && input.fileName !== undefined && titleText(line) === input.fileName) {
      continue;
    }
    text.push(shiftHeading(line));
    pushCopy(stripBlockMarkdown(line));
  }
  flush();

  return { segments, copyText: tidyPlain(copy, fence !== null) };
}
