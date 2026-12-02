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

export interface BodyInput {
  markdown: string;
  tables: readonly Pick<ExtractedTable, 'markdown' | 'caption'>[];
  visuals: readonly Pick<VisualRegion, 'id' | 'kind' | 'caption'>[];
  unit: PageUnit;
  /** A title line equal to the file name is left out of the view; the heading above shows it already. */
  fileName?: string;
}

const PAGE_COMMENT = /^<!--\s*Page\s+(\d+)\b.*-->\s*$/;
const PAGE_HEADING = /^##\s+Page\s+(\d+)\b.*$/;
const HTML_COMMENT = /^\s*<!--.*-->\s*$/;
/** A figure the vision step already described: `<!-- p002_v01: figure_image via … -->`. */
const VISION_COMMENT = /^<!--\s*([^\s:]+):\s*\S+\s+via\b.*-->\s*$/;
/** A figure note: `> **[FIGURE_IMAGE · p002_v01]** 권장 전략: …`, followed by more `>` lines. */
const VISUAL_NOTE = /^>\s*\*\*\[[^\]·]*·\s*([^\]\s]+)\s*\]\*\*/;
const SOURCE_LINE = /^>\s*출처:/;
const SUB_LINE = /^\s*<sub>.*<\/sub>\s*$/;
const EMPTY_PAGE = /^\*\(추출된 본문 블록이 없는 페이지\)\*\s*$/;
const CONTINUED_NOTE = /^\*\(이전 페이지 표 `[^`]*`에서 이어짐\)\*\s*$/;
const FENCE_OPEN = /^ {0,3}(`{3,}|~{3,})/;
const HEADING = /^( {0,3})(#{1,6})(?=[ \t]|$)/;
const TITLE = /^#[ \t]+(.*?)[ \t]*$/;

const ATX_HEADING = /^ {0,3}#{1,6}[ \t]+/;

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

function scanLinkDestination(text: string, start: number): number {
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

function stripMarkdownLinks(text: string): string {
  const lastCloseParen = text.lastIndexOf(')');
  if (lastCloseParen === -1) return text;
  let out = '';
  let i = 0;
  while (i < text.length) {
    const open = text.indexOf('[', i);
    if (open === -1 || open >= lastCloseParen) {
      out += text.slice(i);
      break;
    }
    const closeBracket = text.indexOf(']', open + 1);
    if (closeBracket === -1 || closeBracket >= lastCloseParen) {
      out += text.slice(i);
      break;
    }
    const nestedOpen = text.lastIndexOf('[', closeBracket - 1);
    if (nestedOpen > open) {
      out += text.slice(i, nestedOpen);
      i = nestedOpen;
      continue;
    }
    const labelLen = closeBracket - open - 1;
    if (labelLen <= 0 || labelLen > MAX_LINK_LABEL || text[closeBracket + 1] !== '(') {
      out += text.slice(i, closeBracket + 1);
      i = closeBracket + 1;
      continue;
    }
    const closeParen = scanLinkDestination(text, closeBracket + 2);
    if (closeParen === -1) {
      out += text.slice(i, closeBracket + 1);
      i = closeBracket + 1;
      continue;
    }
    const prefixEnd = open > i && text[open - 1] === '!' ? open - 1 : open;
    out += text.slice(i, prefixEnd) + text.slice(open + 1, closeBracket);
    i = closeParen + 1;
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

/** Strips markdown formatting across inline code spans while keeping code content verbatim. */
function stripInlineMarkdown(line: string): string {
  let marker = '\uE000';
  while (line.includes(marker)) marker += '\uE000';
  const codes: string[] = [];
  const masked = line.replace(/`([^`]+)`/g, (_match, code: string) => {
    const id = codes.length;
    codes.push(code);
    return `${marker}${id}${marker}`;
  });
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
  return marker !== undefined && marker[0] === fence.char && marker.length >= fence.size;
}

/** Whether the next non-blank line starts a new page (or there is none). */
function endsPage(lines: readonly string[], index: number): boolean {
  for (let next = index + 1; next < lines.length; next += 1) {
    const line = lines[next] as string;
    if (line.trim() === '') continue;
    return PAGE_COMMENT.test(line) || PAGE_HEADING.test(line);
  }
  return true;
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

    const pageComment = PAGE_COMMENT.exec(line);
    if (pageComment) {
      if (PAGE_HEADING.test(lines[index + 1] ?? '')) index += 1;
      pageBreak(Number(pageComment[1]));
      continue;
    }
    const pageHeading = PAGE_HEADING.exec(line);
    if (pageHeading) {
      pageBreak(Number(pageHeading[1]));
      continue;
    }
    if (!pageSeen && SOURCE_LINE.test(line)) continue;
    if (line.trim() === '---' && endsPage(lines, index)) continue;
    if (EMPTY_PAGE.test(line)) {
      text.push(`*${unitCopy[input.unit].noText}*`);
      continue;
    }

    const visionComment = VISION_COMMENT.exec(line);
    if (visionComment) {
      addVisual(visionComment[1] as string);
      continue;
    }
    if (HTML_COMMENT.test(line) || SUB_LINE.test(line)) continue;
    const visualNote = VISUAL_NOTE.exec(line);
    if (visualNote) {
      while (index + 1 < lines.length && (lines[index + 1] as string).startsWith('>')) index += 1;
      addVisual(visualNote[1] as string);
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
      index += tableText.length - 1;
      continue;
    }

    if (!pageSeen && input.fileName !== undefined && TITLE.exec(line)?.[1] === input.fileName) {
      continue;
    }
    text.push(shiftHeading(line));
    pushCopy(stripBlockMarkdown(line));
  }
  flush();

  return { segments, copyText: tidyPlain(copy, fence !== null) };
}
