/**
 * Korean particle helpers, so shared messages read naturally after any
 * name: `withParticle('표 2', '을/를')` → '표 2를'.
 */

export type ParticlePair = '을/를' | '은/는' | '이/가' | '과/와' | '으로/로';

const HANGUL_FIRST = 0xac00;
const HANGUL_LAST = 0xd7a3;

/** Digits read in Sino-Korean: 영 일 이 삼 사 오 육 칠 팔 구. */
const DIGIT_HAS_FINAL = [true, true, false, true, false, false, true, true, true, false];

/** Latin letters whose English name ends in a consonant sound (L, M, N, R). */
const LATIN_HAS_FINAL = new Set(['l', 'm', 'n', 'r']);

/**
 * Common English tokens/file extensions read by Korean speakers with a known
 * final sound (`zip` → "집", `doc` → "독", `pdf` → "피디에프", `csv` → "브이").
 */
const ENGLISH_WORD_HAS_FINAL: Readonly<Record<string, boolean>> = {
  zip: true,
  doc: true,
  pdf: false,
  csv: false,
  tsv: false,
  xls: false,
  xlsx: false,
  docx: false,
  hwp: false,
  hwpx: false,
  ppt: false,
  pptx: false,
  db: false,
  sqlite: false,
  duckdb: false,
  json: false,
  md: false,
  sql: false,
};

const TRAILING_CLOSING = new Set(['"', "'", '”', '’', ')', ']', '}', '>', '»', '」', '』']);

function trimTrailingClosing(word: string): string {
  let end = word.length;
  while (end > 0) {
    const ch = word[end - 1]!;
    if (ch.trim() !== '' && !TRAILING_CLOSING.has(ch)) break;
    end -= 1;
  }
  return word.slice(0, end);
}

/**
 * Whether the last readable character of `word` ends in a final consonant
 * (받침). Trailing spaces, quotes and closing brackets are skipped.
 */
export function endsWithFinalConsonant(word: string): boolean {
  const trimmed = trimTrailingClosing(word);
  const last = trimmed.at(-1);
  if (last === undefined) return false;
  const code = last.codePointAt(0) ?? 0;
  if (code >= HANGUL_FIRST && code <= HANGUL_LAST) {
    return (code - HANGUL_FIRST) % 28 !== 0;
  }
  if (last >= '0' && last <= '9') {
    return DIGIT_HAS_FINAL[Number(last)] ?? false;
  }
  const trailingWord = trailingAsciiWord(trimmed);
  if (trailingWord !== null && Object.hasOwn(ENGLISH_WORD_HAS_FINAL, trailingWord)) {
    return ENGLISH_WORD_HAS_FINAL[trailingWord]!;
  }
  return LATIN_HAS_FINAL.has(last.toLowerCase());
}

/** The ASCII letters at the end of `text`, lowercased; null when it ends otherwise. */
function trailingAsciiWord(text: string): string | null {
  let start = text.length;
  while (start > 0 && isAsciiLetter(text[start - 1] as string)) start -= 1;
  return start === text.length ? null : text.slice(start).toLowerCase();
}

function isAsciiLetter(char: string): boolean {
  return (char >= 'a' && char <= 'z') || (char >= 'A' && char <= 'Z');
}

const HANGUL_RIEUL = 8;

function endsWithRieul(word: string): boolean {
  const trimmed = trimTrailingClosing(word);
  const last = trimmed.at(-1);
  if (last === undefined) return false;
  const code = last.codePointAt(0) ?? 0;
  if (code >= HANGUL_FIRST && code <= HANGUL_LAST) {
    return (code - HANGUL_FIRST) % 28 === HANGUL_RIEUL;
  }
  return last.toLowerCase() === 'l';
}

/** Appends the particle form that fits `word`. */
export function withParticle(word: string, pair: ParticlePair): string {
  if (pair === '으로/로') {
    const useEuro = endsWithFinalConsonant(word) && !endsWithRieul(word);
    return word + (useEuro ? '으로' : '로');
  }
  const [afterConsonant, afterVowel] = pair.split('/') as [string, string];
  return word + (endsWithFinalConsonant(word) ? afterConsonant : afterVowel);
}
