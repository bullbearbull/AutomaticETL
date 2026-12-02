/**
 * Reading a `Content-Disposition` file name for a download.
 *
 * The `filename*=` (RFC 6266 extended) part is read with plain scans rather
 * than a pattern, so a long header is read once. `filename*=` is tried first,
 * then the plain `filename=`, and a fallback name is returned when neither
 * gives one.
 */

/** The charset and value of one `charset'language'value` triplet. */
export interface ExtendedFileName {
  charset: string;
  value: string;
}

/**
 * The part after `filename*=` (`RFC 6266` extended value), or null when absent.
 * A malformed first occurrence is skipped and a later one is read, the way the
 * old pattern could start again at a following `;`.
 */
export function extendedFileName(header: string): ExtendedFileName | null {
  const marker = /(?:^|;)\s*filename\*\s*=\s*/gi;
  for (let found = marker.exec(header); found; found = marker.exec(header)) {
    const parsed = extendedValue(header.slice(found.index + found[0].length));
    if (parsed) return parsed;
    // Start again one character later, so a `;` inside the bad value can
    // anchor the next `filename*=` the way the old scan found it.
    marker.lastIndex = found.index + 1;
  }
  return null;
}

/**
 * `charset'language'value` read from the start of `rest`. A `;` inside the
 * charset or language ends the triplet early, and the value stops at the next
 * `;`. The quotes are looked for only before that `;`, so a header that
 * repeats `filename*=UTF-8;` costs one pass, not one per occurrence.
 */
function extendedValue(rest: string): ExtendedFileName | null {
  const end = rest.indexOf(';');
  const item = end < 0 ? rest : rest.slice(0, end);
  const firstQuote = item.indexOf("'");
  if (firstQuote < 0) return null;
  const secondQuote = item.indexOf("'", firstQuote + 1);
  if (secondQuote < 0) return null;
  const charset = item.slice(0, firstQuote);
  if (charset.includes(';')) return null;
  const language = item.slice(firstQuote + 1, secondQuote);
  if (language.includes(';')) return null;
  return { charset, value: end < 0 ? item.slice(secondQuote + 1) : rest.slice(secondQuote + 1, end) };
}

/** The last part of a path, so a name can never point into a folder. */
export function baseName(name: string): string {
  return (name.split(/[\\/]/).pop() ?? '').trim();
}

/**
 * The UTF-8 name in `filename*=UTF-8''…`, or null when the header has none or
 * the value is not usable (not UTF-8, broken `%`-escapes, or empty).
 */
export function utf8ExtendedName(header: string): string | null {
  const extended = extendedFileName(header);
  if (!extended || extended.charset.trim().toLowerCase() !== 'utf-8') return null;
  try {
    const name = baseName(decodeURIComponent(extended.value.trim()));
    return name || null;
  } catch {
    return null;
  }
}

/** The name in `filename="…"` or `filename=…`, or null when absent or empty. */
export function plainFileName(header: string): string | null {
  const plain = /(?:^|;)\s*filename\s*=\s*(?:"((?:[^"\\]|\\.)*)"|([^;\s]+))/i.exec(header);
  if (!plain) return null;
  const name = baseName((plain[1] ?? plain[2] ?? '').replace(/\\(.)/g, '$1'));
  return name || null;
}

/** `filename*=UTF-8''…` first, then `filename=…`, then `fallbackName`. */
export function resolveDownloadFileName(header: string, fallbackName: string): string {
  return utf8ExtendedName(header) ?? plainFileName(header) ?? fallbackName;
}
