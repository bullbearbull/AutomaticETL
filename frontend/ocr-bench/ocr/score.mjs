/**
 * Character error rate (CER) of recognised text against the right text.
 * The main rate leaves spaces and line breaks out on both sides, so it counts
 * wrong, missing and extra characters only. A second rate keeps the spaces
 * (any run of whitespace, line breaks included, counts as one space), so it
 * also counts lost or extra word spacing.
 */

/** Text as compared: Unicode NFC, all whitespace removed, split into characters. */
export function comparableChars(text) {
  return Array.from(text.normalize('NFC').replaceAll(/\s+/gu, ''));
}

/** Text with each run of whitespace as one space, split into characters. */
export function spacedChars(text) {
  return Array.from(text.normalize('NFC').replaceAll(/\s+/gu, ' ').trim());
}

const rate = (distance, n, m) => (n === 0 ? (m === 0 ? 0 : 1) : distance / n);

/** Above this many cells the alignment keeps two rows only and lists no confusions. */
const FULL_TABLE_LIMIT = 16_000_000;

/**
 * Edit distance between `reference` and `hypothesis` (strings), the CER, and
 * the most common substitutions, deletions and insertions found on one
 * cheapest alignment.
 */
export function characterErrors(reference, hypothesis, topN = 15) {
  const ref = comparableChars(reference);
  const hyp = comparableChars(hypothesis);
  const n = ref.length;
  const m = hyp.length;
  const spacedRef = spacedChars(reference);
  const spacedHyp = spacedChars(hypothesis);
  const cerWithSpaces = rate(distanceTwoRows(spacedRef, spacedHyp), spacedRef.length, spacedHyp.length);
  const result = (distance, confusions) => ({
    referenceLength: n,
    hypothesisLength: m,
    distance,
    cer: rate(distance, n, m),
    cerWithSpaces,
    confusions,
  });
  if ((n + 1) * (m + 1) > FULL_TABLE_LIMIT) return result(distanceTwoRows(ref, hyp), []);

  const width = m + 1;
  const table = new Uint32Array((n + 1) * width);
  for (let j = 0; j <= m; j++) table[j] = j;
  for (let i = 1; i <= n; i++) {
    table[i * width] = i;
    for (let j = 1; j <= m; j++) {
      const cost = ref[i - 1] === hyp[j - 1] ? 0 : 1;
      table[i * width + j] = Math.min(
        table[(i - 1) * width + j - 1] + cost,
        table[(i - 1) * width + j] + 1,
        table[i * width + j - 1] + 1,
      );
    }
  }

  const counts = new Map();
  const count = (key) => counts.set(key, (counts.get(key) ?? 0) + 1);
  let i = n;
  let j = m;
  while (i > 0 || j > 0) {
    const here = table[i * width + j];
    if (i > 0 && j > 0 && here === table[(i - 1) * width + j - 1] + (ref[i - 1] === hyp[j - 1] ? 0 : 1)) {
      if (ref[i - 1] !== hyp[j - 1]) count(`${ref[i - 1]} → ${hyp[j - 1]}`);
      i--;
      j--;
    } else if (i > 0 && here === table[(i - 1) * width + j] + 1) {
      count(`${ref[i - 1]} → (빠짐)`);
      i--;
    } else {
      count(`(더함) → ${hyp[j - 1]}`);
      j--;
    }
  }
  const confusions = [...counts.entries()]
    .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
    .slice(0, topN)
    .map(([pair, times]) => ({ pair, times }));
  return result(table[n * width + m], confusions);
}

function distanceTwoRows(ref, hyp) {
  let previous = Array.from({ length: hyp.length + 1 }, (_, j) => j);
  for (let i = 1; i <= ref.length; i++) {
    const current = [i];
    for (let j = 1; j <= hyp.length; j++) {
      current[j] = Math.min(previous[j - 1] + (ref[i - 1] === hyp[j - 1] ? 0 : 1), previous[j] + 1, current[j - 1] + 1);
    }
    previous = current;
  }
  return previous[hyp.length];
}
