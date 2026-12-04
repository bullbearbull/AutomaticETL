/**
 * Puts recognised boxes back into reading order: rows from top to bottom,
 * boxes in a row from left to right. A box joins the current row when its
 * vertical centre falls inside that row's first box.
 */
export function groupRows(items) {
  const span = (item) => {
    const ys = item.corners.map((p) => p[1]);
    return { top: Math.min(...ys), bottom: Math.max(...ys) };
  };
  const left = (item) => Math.min(...item.corners.map((p) => p[0]));
  const withSpan = items.map((item) => ({ item, ...span(item) }));
  withSpan.sort((a, b) => (a.top + a.bottom) / 2 - (b.top + b.bottom) / 2);
  const rows = [];
  for (const entry of withSpan) {
    const centre = (entry.top + entry.bottom) / 2;
    const row = rows.at(-1);
    if (row && centre >= row.top && centre <= row.bottom) row.items.push(entry.item);
    else rows.push({ top: entry.top, bottom: entry.bottom, items: [entry.item] });
  }
  return rows.map((row) => row.items.sort((a, b) => left(a) - left(b)));
}

/** The page text: one line per row, boxes in a row joined by a space. */
export function rowsToText(rows) {
  return rows.map((row) => row.map((item) => item.text.trim()).filter(Boolean).join(' ')).filter(Boolean).join('\n');
}
