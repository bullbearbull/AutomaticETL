import type { EvidenceHitInfo } from './api.ts';

/** Score ratio vs. the top hit below which partial matches are folded behind `<Details>`. */
export const RELATIVE_SCORE_RATIO = 0.55;

const QUERY_WORD_RE = /[0-9A-Za-z가-힣]+(?:[-_./][0-9A-Za-z가-힣]+)*/g;

/** Common interrogative / helper tokens stripped when at least one content word remains. */
const QUERY_FILLER_TOKENS = new Set([
  '얼마인가요',
  '얼마예요',
  '얼마나',
  '얼마',
  '무엇인가요',
  '무엇이에요',
  '무엇',
  '뭐예요',
  '뭔가요',
  '어떻게',
  '어떤',
  '어디에서',
  '어디에',
  '어디서',
  '어디',
  '언제',
  '누구',
  '누가',
  '알려주세요',
  '알려줘',
  '궁금해요',
  '있나요',
  '있는지',
  '인가요',
  '인지',
  '되나요',
  '하나요',
  '합니까',
  '습니까',
  '해',
  '해요',
  '돼',
  '돼요',
]);

/**
 * Endings that turn a noun into a question or a verb ("보관해", "승인하나요"),
 * sorted longest-first. They are cut before particles when the stem keeps two
 * characters, so the noun is what gets looked for in the document.
 */
const KOREAN_VERB_ENDINGS = [
  '해야하나요',
  '해야되나요',
  '해야해요',
  '해야해',
  '하는지',
  '되는지',
  '하나요',
  '되나요',
  '한가요',
  '합니까',
  '됩니까',
  '할까요',
  '될까요',
  '해야',
  '해도',
  '해요',
  '돼요',
  '하는',
  '되는',
  '해',
  '돼',
] as const;

/**
 * Compounds whose last noun ends in "해" itself ("산업재해"): that "해" is not
 * an ending. Shorter tokens such as "보상해" are read as "보상" + "해".
 */
const NOUN_ENDING_IN_HAE = /^지난해$|..[재피손장방침공상유저분이오]해$/;

/** Trailing Korean particles / endings sorted longest-first for safe stemming when stem >= 2 chars. */
const KOREAN_PARTICLES = [
  '에서는',
  '으로도',
  '으로는',
  '까지는',
  '부터는',
  '이라도',
  '인가요',
  '에서',
  '에게',
  '으로',
  '까지',
  '부터',
  '처럼',
  '만큼',
  '보다',
  '마다',
  '은',
  '는',
  '이',
  '가',
  '을',
  '를',
  '의',
  '에',
  '로',
  '과',
  '와',
  '도',
  '만',
] as const;

export interface QueryWordSpec {
  raw: string;
  stem: string;
}

export type HitMatchKind = 'all_words' | 'partial_words' | 'synonym' | 'fragment' | 'semantic';

export interface HitMatchInfo {
  kind: HitMatchKind;
  matchedWordCount: number;
  queryWordCount: number;
  titleMatchedWordCount: number;
  bodyMatchedWordCount: number;
  /** Matched terms that are not in the query: the synonyms set for the search. */
  synonymCount: number;
  displayTerms: string[];
}

export interface HighlightSegment {
  text: string;
  match: boolean;
}

function escapeRegExp(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\]/g, String.raw`\$&`);
}

/**
 * Builds the ordered list of unique search terms to highlight (`matchedTerms`
 * plus query tokens and full trimmed phrase), sorted longest-first so compound
 * terms take precedence over short substrings.
 */
export function collectHighlightTerms(query: string, matchedTerms: readonly string[]): string[] {
  const seen = new Map<string, string>();
  const add = (term: string) => {
    const trimmed = term.trim();
    if (!trimmed) return;
    const lower = trimmed.toLowerCase();
    if (!seen.has(lower)) seen.set(lower, trimmed);
  };

  const trimmedQuery = query.trim();
  if (trimmedQuery) add(trimmedQuery);
  for (const t of matchedTerms) add(t);

  const tokens = trimmedQuery.split(/\s+/).filter(Boolean);
  const longTokens = tokens.filter((t) => t.length >= 2);
  for (const t of longTokens.length > 0 ? longTokens : tokens) {
    add(t);
  }
  for (const word of extractQueryWords(trimmedQuery)) {
    if (word.length >= 2) add(word);
  }

  return [...seen.values()].sort((a, b) => b.length - a.length);
}

/** One table-border cell: `---`, `:---`, `---:` or `:---:` between spaces. */
const TABLE_SEPARATOR_CELL = /^\s*:?-{2,}:?\s*$/;

/**
 * Whether `line` is a markdown table border (`| --- | --- |`, `--- | ---`).
 * With a leading `|` one cell is enough; without it the old pattern needed a
 * cell that ends in `|` and one more cell after it.
 */
function isTableSeparator(line: string): boolean {
  let body = line.trim();
  const hasLeadingPipe = body.startsWith('|');
  if (hasLeadingPipe) body = body.slice(1);
  if (!body.includes('|')) return false;
  const cells = body.split('|');
  const last = cells.at(-1) as string;
  if (TABLE_SEPARATOR_CELL.test(last)) {
    // No trailing `|`: every part is a cell.
    return cells.every((cell) => TABLE_SEPARATOR_CELL.test(cell));
  }
  if (last !== '') return false;
  const beforePipe = cells.slice(0, -1);
  if (!beforePipe.every((cell) => TABLE_SEPARATOR_CELL.test(cell))) return false;
  return hasLeadingPipe ? beforePipe.length >= 1 : beforePipe.length >= 2;
}

function isPipeTableRow(line: string): boolean {
  const trimmed = line.trim();
  return trimmed.startsWith('|') && trimmed.endsWith('|') && trimmed.length >= 2;
}

/** Formats plain preview text by removing markdown table borders (`| --- |`). */
export function cleanPreviewText(text: string): string {
  const lines = text.split('\n');
  const isSeparator = lines.map((line) => isTableSeparator(line));
  const inTableBlock = new Array<boolean>(lines.length).fill(false);

  let runStart = 0;
  while (runStart < lines.length) {
    if (!isSeparator[runStart] && !isPipeTableRow(lines[runStart]!)) {
      runStart += 1;
      continue;
    }
    let runEnd = runStart;
    let hasSep = false;
    while (
      runEnd < lines.length &&
      (isSeparator[runEnd] || isPipeTableRow(lines[runEnd]!))
    ) {
      if (isSeparator[runEnd]) hasSep = true;
      runEnd += 1;
    }
    if (hasSep && runEnd - runStart >= 2) {
      for (let j = runStart; j < runEnd; j += 1) {
        inTableBlock[j] = true;
      }
    }
    runStart = runEnd;
  }

  const out: string[] = [];
  for (let i = 0; i < lines.length; i += 1) {
    if (inTableBlock[i] && isSeparator[i]) continue;
    const line = lines[i]!;
    if (inTableBlock[i]) {
      const trimmed = line.trim();
      out.push(
        trimmed
          .slice(1, -1)
          .split('|')
          .map((cell) => cell.trim() || '-')
          .join(' · '),
      );
    } else {
      out.push(line);
    }
  }
  return out.join('\n');
}

/**
 * Splits `text` into matched and unmatched segments for accessible
 * bold+underline highlighting without color or HTML injection.
 */
export function splitTextWithHighlights(text: string, terms: readonly string[]): HighlightSegment[] {
  if (!text) return [];
  const cleanTerms = [...new Set(terms.map((t) => t.trim()).filter((t) => t.length > 0))];
  if (cleanTerms.length === 0) return [{ text, match: false }];

  const sorted = [...cleanTerms].sort((a, b) => b.length - a.length);
  const regex = new RegExp(`(${sorted.map(escapeRegExp).join('|')})`, 'gi');
  const segments: HighlightSegment[] = [];
  let cursor = 0;

  for (const match of text.matchAll(regex)) {
    const idx = match.index ?? 0;
    const value = match[0] ?? '';
    if (!value) continue;
    if (idx > cursor) {
      segments.push({ text: text.slice(cursor, idx), match: false });
    }
    segments.push({ text: value, match: true });
    cursor = idx + value.length;
  }

  if (cursor < text.length) {
    segments.push({ text: text.slice(cursor), match: false });
  }
  return segments.length > 0 ? segments : [{ text, match: false }];
}

function splitSentenceUnits(text: string): string[] {
  const units: string[] = [];
  for (const line of text.split(/\n+/)) {
    const cleanLine = line.trim();
    if (!cleanLine) continue;
    // Split on sentence-ending punctuation followed by whitespace while keeping delimiters.
    const sentences = cleanLine.split(/(?<=[.!?。])\s+/);
    for (const s of sentences) {
      const trimmed = s.trim();
      if (trimmed) units.push(trimmed);
    }
  }
  return units;
}

export interface SurroundingPassage {
  passage: string;
  truncatedBefore: boolean;
  truncatedAfter: boolean;
}

/**
 * Extracts a passage containing the first match along with surrounding sentences
 * before and after it, bounded to `maxChars`. Falls back to a word-boundary window
 * on long single-sentence texts or to the opening text if matches were only in headings.
 */
export function extractSurroundingPassage(
  fullText: string,
  terms: readonly string[],
  options: { maxChars?: number; contextSentences?: number } = {},
): SurroundingPassage {
  const maxChars = options.maxChars ?? 300;
  const contextSentences = options.contextSentences ?? 1;
  const normalized = fullText.trim();
  if (!normalized) {
    return { passage: '', truncatedBefore: false, truncatedAfter: false };
  }

  const lowerTerms = terms.map((t) => t.trim().toLowerCase()).filter(Boolean);
  const units = splitSentenceUnits(normalized);
  if (units.length <= 1 && normalized.length <= maxChars) {
    return { passage: normalized, truncatedBefore: false, truncatedAfter: false };
  }

  let matchIndex = -1;
  if (lowerTerms.length > 0) {
    matchIndex = units.findIndex((unit) => {
      const lowerUnit = unit.toLowerCase();
      return lowerTerms.some((term) => lowerUnit.includes(term));
    });
  }

  if (matchIndex < 0) {
    // No term inside body (e.g. matched heading or synonym): return opening window cleanly.
    if (normalized.length <= maxChars) {
      return { passage: normalized, truncatedBefore: false, truncatedAfter: false };
    }
    const slice = normalized.slice(0, maxChars).trimEnd();
    return { passage: `${slice}…`, truncatedBefore: false, truncatedAfter: true };
  }

  // If the matched single unit itself exceeds maxChars, window cleanly around the first match offset.
  const matchedUnit = units[matchIndex]!;
  if (matchedUnit.length > maxChars) {
    const lowerUnit = matchedUnit.toLowerCase();
    let hitOffset = matchedUnit.length;
    let hitEnd = matchedUnit.length;
    for (const term of lowerTerms) {
      const idx = lowerUnit.indexOf(term);
      if (idx >= 0 && (idx < hitOffset || (idx === hitOffset && idx + term.length > hitEnd))) {
        hitOffset = idx;
        hitEnd = idx + term.length;
      }
    }
    const half = Math.floor(maxChars / 2);
    let start = Math.max(0, hitOffset - half);
    let end = Math.min(matchedUnit.length, Math.max(start + maxChars, hitEnd));
    if (end - start < maxChars && start > 0) {
      start = Math.min(hitOffset, Math.max(0, end - maxChars));
    }
    if (start > 0) {
      const nextSpace = matchedUnit.indexOf(' ', start);
      if (nextSpace >= 0 && nextSpace < hitOffset && end - nextSpace > 60) {
        start = nextSpace + 1;
      }
    }
    if (end < matchedUnit.length) {
      const prevSpace = matchedUnit.lastIndexOf(' ', end);
      if (prevSpace >= hitEnd) {
        end = prevSpace;
      }
    }
    const before = start > 0 || matchIndex > 0;
    const after = end < matchedUnit.length || matchIndex < units.length - 1;
    const body = matchedUnit.slice(start, end).trim();
    return {
      passage: `${before ? '…' : ''}${body}${after ? '…' : ''}`,
      truncatedBefore: before,
      truncatedAfter: after,
    };
  }

  let startIdx = Math.max(0, matchIndex - contextSentences);
  let endIdx = Math.min(units.length - 1, matchIndex + contextSentences);

  // Trim outer context sentences if total exceeds maxChars, always keeping matchIndex.
  while (units.slice(startIdx, endIdx + 1).join(' ').length > maxChars && (startIdx < matchIndex || endIdx > matchIndex)) {
    if (endIdx - matchIndex > matchIndex - startIdx || startIdx === matchIndex) {
      endIdx -= 1;
    } else {
      startIdx += 1;
    }
  }

  const truncatedBefore = startIdx > 0;
  const truncatedAfter = endIdx < units.length - 1;
  const body = units.slice(startIdx, endIdx + 1).join(' ');
  return {
    passage: `${truncatedBefore ? '… ' : ''}${body}${truncatedAfter ? ' …' : ''}`,
    truncatedBefore,
    truncatedAfter,
  };
}

/** The noun before a verb ending, or null when the token has no such ending. */
function stemBeforeVerbEnding(token: string): string | null {
  const suffix = KOREAN_VERB_ENDINGS.find((ending) => token.endsWith(ending));
  if (suffix === undefined) return null;
  const stem = token.slice(0, token.length - suffix.length);
  if (stem.length < 2) return null;
  return suffix === '해' && NOUN_ENDING_IN_HAE.test(token) ? null : stem;
}

function stripTrailingParticle(token: string): string {
  if (!/[가-힣]/.test(token)) return token;
  const verbStem = stemBeforeVerbEnding(token);
  if (verbStem !== null) return verbStem;
  for (const suffix of KOREAN_PARTICLES) {
    if (token.endsWith(suffix)) {
      const stem = token.slice(0, token.length - suffix.length);
      if (stem.length >= 2) return stem;
    }
  }
  return token;
}

function analyzeQueryTokens(query: string): { specs: QueryWordSpec[]; fillerTokens: string[] } {
  const matches = query.toLowerCase().match(QUERY_WORD_RE);
  if (!matches) return { specs: [], fillerTokens: [] };
  const rawList: string[] = [];
  const seenRaw = new Set<string>();
  for (const m of matches) {
    if (!seenRaw.has(m)) {
      seenRaw.add(m);
      rawList.push(m);
    }
  }
  const contentRaw = rawList.filter((w) => !QUERY_FILLER_TOKENS.has(w));
  const selected = contentRaw.length > 0 ? contentRaw : rawList;
  const fillerTokens = contentRaw.length > 0 ? rawList.filter((w) => QUERY_FILLER_TOKENS.has(w)) : [];

  const seenStem = new Set<string>();
  const specs: QueryWordSpec[] = [];
  for (const raw of selected) {
    const stem = stripTrailingParticle(raw);
    if (!seenStem.has(stem)) {
      seenStem.add(stem);
      specs.push({ raw, stem });
    }
  }
  return { specs, fillerTokens };
}

/** Extracts normalized query words paired with raw tokens, stripping Korean particles & filler questions. */
export function extractQueryWordSpecs(query: string): QueryWordSpec[] {
  return analyzeQueryTokens(query).specs;
}

/** Extracts unique normalized lowercase query words matching backend FTS5 token boundaries. */
export function extractQueryWords(query: string): string[] {
  return extractQueryWordSpecs(query).map((spec) => spec.stem);
}

function matchesSpec(spec: QueryWordSpec, haystack: string, compactHaystack: string): boolean {
  return (
    haystack.includes(spec.raw) ||
    compactHaystack.includes(spec.raw) ||
    haystack.includes(spec.stem) ||
    compactHaystack.includes(spec.stem)
  );
}

/**
 * Drops redundant internal 2-gram fragments from backend `matchedTerms` when
 * a longer containing matched term (e.g. `비밀번호` vs `비밀`, `밀번`, `번호`) is present.
 */
export function filterDisplayMatchedTerms(_query: string, matchedTerms: readonly string[]): string[] {
  const seen = new Set<string>();
  const unique: string[] = [];
  for (const raw of matchedTerms) {
    const trimmed = raw.trim();
    if (!trimmed) continue;
    const lower = trimmed.toLowerCase();
    if (!seen.has(lower)) {
      seen.add(lower);
      unique.push(trimmed);
    }
  }
  return unique.filter((term, idx) => {
    const low = term.toLowerCase();
    return !unique.some(
      (other, otherIdx) =>
        otherIdx !== idx && other.length > term.length && other.toLowerCase().includes(low),
    );
  });
}

/**
 * Classifies how well a hit matches the user's query using actual word coverage
 * and cleaned matched terms instead of mapping raw BM25 blends to percentages.
 */
export function analyzeHitMatch(
  hit: Pick<EvidenceHitInfo, 'title' | 'sectionPath' | 'fullText' | 'matchedTerms' | 'rerankScore'>,
  query: string,
): HitMatchInfo {
  const { specs, fillerTokens } = analyzeQueryTokens(query);
  const queryWords = specs.map((s) => s.stem);
  const titleText = `${hit.title} ${hit.sectionPath.join(' ')}`.toLowerCase();
  const titleCompact = [hit.title, ...hit.sectionPath]
    .map((part) => part.toLowerCase().replace(/\s+/g, ''))
    .join('\0');
  const bodyText = hit.fullText.toLowerCase();
  const bodyCompact = hit.fullText.toLowerCase().replace(/\s+/g, '');

  const haystack = `${titleText} ${bodyText}`;
  const compactHaystack = `${titleCompact}\0${bodyCompact}`;
  const matchedWordCount = specs.filter((s) => matchesSpec(s, haystack, compactHaystack)).length;
  const titleMatchedWordCount = specs.filter((s) => matchesSpec(s, titleText, titleCompact)).length;
  const bodyMatchedWordCount = specs.filter((s) => matchesSpec(s, bodyText, bodyCompact)).length;
  const displayTerms = filterDisplayMatchedTerms(query, hit.matchedTerms);

  const isFillerToken = (term: string): boolean => {
    const low = term.toLowerCase();
    return fillerTokens.some((f) => f === low || (f.length > low.length && f.includes(low)));
  };
  const isSubOrFiller = (term: string): boolean => {
    const low = term.toLowerCase();
    return (
      specs.some(
        (s) =>
          (s.raw.length > low.length && s.raw.includes(low)) ||
          (s.stem.length > low.length && s.stem.includes(low)),
      ) || isFillerToken(term)
    );
  };
  const queryWordSet = new Set(specs.flatMap((s) => [s.raw, s.stem]));
  const synonymCount = displayTerms.filter(
    (term) => !queryWordSet.has(term.toLowerCase()) && !isSubOrFiller(term),
  ).length;
  const fillerOnlyMatch =
    matchedWordCount === 0 &&
    synonymCount === 0 &&
    displayTerms.length > 0 &&
    displayTerms.every((term) => isFillerToken(term));

  let kind: HitMatchKind;
  if (queryWords.length > 0 && matchedWordCount === queryWords.length) {
    kind = 'all_words';
  } else if (matchedWordCount > 0) {
    kind = 'partial_words';
  } else if (synonymCount > 0) {
    kind = 'synonym';
  } else if (fillerOnlyMatch) {
    kind = 'fragment';
  } else if (hit.rerankScore !== null) {
    kind = 'semantic';
  } else if (displayTerms.length > 0) {
    kind = 'fragment';
  } else {
    kind = 'semantic';
  }

  return {
    kind,
    matchedWordCount,
    queryWordCount: queryWords.length,
    titleMatchedWordCount,
    bodyMatchedWordCount,
    synonymCount,
    displayTerms,
  };
}

/**
 * Half of the query words or fewer, with no reranker score to say otherwise.
 * A matched synonym may stand for a missing word, so such a hit is not weak.
 */
function isWeakPartialMatch(info: HitMatchInfo | null, rerankScore: number | null): boolean {
  return (
    info?.kind === 'partial_words' &&
    rerankScore === null &&
    info.synonymCount === 0 &&
    info.matchedWordCount * 2 <= info.queryWordCount
  );
}

/**
 * Splits hits into high-relevance results shown right away and low-relevance
 * results folded behind `<Details>`. Fragment-only hits (including the top hit)
 * are always folded when no exact/partial/synonym word match exists. Once some
 * hit holds every query word, hits with half of the words or fewer fold too.
 */
export function partitionHitsByRelevance<
  T extends Pick<EvidenceHitInfo, 'finalScore'> &
    Partial<Pick<EvidenceHitInfo, 'title' | 'sectionPath' | 'fullText' | 'matchedTerms' | 'rerankScore'>>,
>(hits: readonly T[], query = ''): { primary: T[]; lowRelevance: T[] } {
  if (hits.length === 0) {
    return { primary: [], lowRelevance: [] };
  }
  const queryWords = extractQueryWords(query);
  const primary: T[] = [];
  const lowRelevance: T[] = [];
  let anchorScore: number | null = null;
  const matches = hits.map((hit) =>
    queryWords.length > 0 && typeof hit.fullText === 'string'
      ? analyzeHitMatch(
          {
            title: hit.title ?? '',
            sectionPath: hit.sectionPath ?? [],
            fullText: hit.fullText,
            matchedTerms: hit.matchedTerms ?? [],
            rerankScore: hit.rerankScore ?? null,
          },
          query,
        )
      : null,
  );
  const hasFullMatch = matches.some((info) => info?.kind === 'all_words');

  hits.forEach((hit, index) => {
    const info = matches[index] ?? null;
    if (
      info?.kind === 'fragment' ||
      (hasFullMatch && isWeakPartialMatch(info, hit.rerankScore ?? null))
    ) {
      lowRelevance.push(hit);
      return;
    }

    if (anchorScore === null) {
      anchorScore = hit.finalScore;
      primary.push(hit);
      return;
    }

    if (info?.kind === 'all_words') {
      primary.push(hit);
      return;
    }

    if (anchorScore <= 0 || hit.finalScore >= anchorScore * RELATIVE_SCORE_RATIO) {
      primary.push(hit);
    } else {
      lowRelevance.push(hit);
    }
  });
  return { primary, lowRelevance };
}

/** Formats copied evidence text with document name, page location, section heading, and passage. */
export function formatCitationCopyText(input: {
  fileName: string;
  pageLabel: string;
  sectionTitle: string;
  passage: string;
}): string {
  const header = `[${input.fileName} · ${input.pageLabel} · ${input.sectionTitle}]`;
  return `${header}\n${input.passage.trim()}`;
}
