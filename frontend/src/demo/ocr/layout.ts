/**
 * Puts recognised boxes back into reading order: rows from top to bottom,
 * boxes in a row from left to right.
 */
import type { Quad } from './geometry.ts';

/** A box with the text read from it. */
export interface ReadBox {
  corners: Quad;
  text: string;
}

/** Rows of boxes. A box joins the current row when its vertical centre falls inside that row's first box. */
export function groupRows<T extends ReadBox>(items: readonly T[]): T[][] {
  const withSpan = items.map((item) => {
    const ys = item.corners.map((p) => p[1]);
    return { item, top: Math.min(...ys), bottom: Math.max(...ys) };
  });
  withSpan.sort((a, b) => a.top + a.bottom - (b.top + b.bottom));
  const rows: { top: number; bottom: number; items: T[] }[] = [];
  for (const entry of withSpan) {
    const centre = (entry.top + entry.bottom) / 2;
    const row = rows[rows.length - 1];
    if (row && centre >= row.top && centre <= row.bottom) row.items.push(entry.item);
    else rows.push({ top: entry.top, bottom: entry.bottom, items: [entry.item] });
  }
  const left = (item: T) => Math.min(...item.corners.map((p) => p[0]));
  return rows.map((row) => row.items.sort((a, b) => left(a) - left(b)));
}

/**
 * The page text: one paragraph per row (a blank line between rows, so a
 * Markdown view keeps the page's lines apart), boxes in a row joined by a space.
 */
export function rowsToText(rows: readonly (readonly ReadBox[])[]): string {
  return rows
    .map((row) =>
      row
        .map((item) => item.text.trim())
        .filter(Boolean)
        .join(' '),
    )
    .filter(Boolean)
    .join('\n\n');
}
