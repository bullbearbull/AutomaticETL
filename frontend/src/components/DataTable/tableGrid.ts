import type { TableCell, TableRows } from '../../lib/tableClipboard.ts';

export interface DataTableSpanCell {
  row: number;
  col: number;
  rowSpan: number;
  colSpan: number;
  text: string;
  isHeader: boolean;
}

export interface GridCell {
  key: string;
  col: number;
  rowSpan: number;
  colSpan: number;
  text: string;
}

export interface GridRow {
  key: string;
  cells: GridCell[];
}

export interface BuiltTableGrid {
  width: number;
  headRows: GridCell[][];
  bodyRows: GridCell[][];
  headRowEntries: GridRow[];
  bodyRowEntries: GridRow[];
  copyRows: TableRows;
  headerRows: number;
}

function padRow(row: readonly TableCell[], width: number): string[] {
  return Array.from({ length: width }, (_, index) => {
    const cell = row[index];
    return cell === null || cell === undefined ? '' : String(cell);
  });
}

function fallbackGrid(columns: readonly TableCell[] | undefined, rows: TableRows): BuiltTableGrid {
  const width = rows.reduce((widest, row) => Math.max(widest, row.length), columns?.length ?? 0);
  const headRows: GridCell[][] = columns
    ? [padRow(columns, width).map((text, col) => ({ key: `h-0-${col}`, col, rowSpan: 1, colSpan: 1, text }))]
    : [];
  const bodyRows: GridCell[][] = rows.map((row, rowIndex) =>
    padRow(row, width).map((text, col) => ({ key: `b-${rowIndex}-${col}`, col, rowSpan: 1, colSpan: 1, text })),
  );
  const headRowEntries: GridRow[] = headRows.map((cells, index) => ({ key: `h-row-${index}`, cells }));
  const bodyRowEntries: GridRow[] = bodyRows.map((cells, index) => ({ key: `b-row-${index}`, cells }));
  const copyRows: TableRows = columns ? [columns, ...rows] : rows;
  return {
    width,
    headRows,
    bodyRows,
    headRowEntries,
    bodyRowEntries,
    copyRows,
    headerRows: columns ? 1 : 0,
  };
}

function shouldUseSpanGrid(
  cells: readonly DataTableSpanCell[] | undefined,
  headerRowCount: number | undefined,
): cells is readonly DataTableSpanCell[] {
  if (!cells || cells.length === 0) return false;
  if ((headerRowCount ?? 0) > 1) return true;
  return cells.some((cell) => cell.rowSpan > 1 || cell.colSpan > 1);
}

function contiguousLeadingHeaderRows(cells: readonly DataTableSpanCell[], totalRows: number): number {
  const headerRows = new Set<number>();
  for (const cell of cells) {
    if (!cell.isHeader || cell.row < 0) continue;
    const end = Math.min(totalRows, cell.row + Math.max(1, cell.rowSpan));
    for (let r = cell.row; r < end; r += 1) headerRows.add(r);
  }
  let count = 0;
  while (count < totalRows && headerRows.has(count)) count += 1;
  return count;
}

function normalizeSpanCells(cells: readonly DataTableSpanCell[]): {
  normalized: DataTableSpanCell[];
  totalRows: number;
  width: number;
} {
  const normalized = cells
    .map((cell) => ({
      row: Math.trunc(cell.row),
      col: Math.trunc(cell.col),
      rowSpan: Math.max(1, Math.trunc(cell.rowSpan)),
      colSpan: Math.max(1, Math.trunc(cell.colSpan)),
      text: cell.text,
      isHeader: cell.isHeader,
    }))
    .filter((cell) => cell.row >= 0 && cell.col >= 0);

  let totalRows = 0;
  let width = 0;
  for (const cell of normalized) {
    totalRows = Math.max(totalRows, cell.row + cell.rowSpan);
    width = Math.max(width, cell.col + cell.colSpan);
  }
  return { normalized, totalRows, width };
}

function resolveHeaderRowCount(
  normalized: readonly DataTableSpanCell[],
  totalRows: number,
  requestedCount: number | undefined,
): number {
  const requested = Math.min(totalRows, Math.max(0, Math.trunc(requestedCount ?? 0)));
  let headerRows = requested > 0 ? requested : contiguousLeadingHeaderRows(normalized, totalRows);
  for (const cell of normalized) {
    if (cell.isHeader && cell.row < headerRows) {
      headerRows = Math.max(headerRows, Math.min(totalRows, cell.row + cell.rowSpan));
    }
  }
  return headerRows;
}

function hasColumnConflict(occupied: readonly boolean[][], row: number, col: number, rSpan: number): boolean {
  for (let dr = 0; dr < rSpan; dr += 1) {
    if (occupied[row + dr]?.[col]) return true;
  }
  return false;
}

function availableColSpan(
  occupied: readonly boolean[][],
  row: number,
  col: number,
  rSpan: number,
  maxColSpan: number,
): number {
  for (let dc = 0; dc < maxColSpan; dc += 1) {
    if (hasColumnConflict(occupied, row, col + dc, rSpan)) return dc;
  }
  return maxColSpan;
}

function markOccupied(occupied: boolean[][], row: number, col: number, rSpan: number, cSpan: number): void {
  for (let dr = 0; dr < rSpan; dr += 1) {
    for (let dc = 0; dc < cSpan; dc += 1) {
      occupied[row + dr]![col + dc] = true;
    }
  }
}

function placeSpanCells(
  normalized: readonly DataTableSpanCell[],
  totalRows: number,
  width: number,
  headerRows: number,
): { occupied: boolean[][]; matrix: string[][]; placed: Map<string, GridCell> } {
  const occupied = Array.from({ length: totalRows }, () => new Array<boolean>(width).fill(false));
  const matrix = Array.from({ length: totalRows }, () => new Array<string>(width).fill(''));
  const placed = new Map<string, GridCell>();

  const sorted = [...normalized].sort((a, b) => a.row - b.row || a.col - b.col);
  for (const cell of sorted) {
    if (occupied[cell.row]?.[cell.col]) continue;
    const sectionEnd = cell.row < headerRows ? headerRows : totalRows;
    const rSpan = Math.min(cell.rowSpan, sectionEnd - cell.row);
    const maxColSpan = Math.min(cell.colSpan, width - cell.col);
    if (rSpan <= 0 || maxColSpan <= 0) continue;

    // Trim horizontal span if an earlier cell already claims part of this row slice.
    const cSpan = availableColSpan(occupied, cell.row, cell.col, rSpan, maxColSpan);
    if (cSpan <= 0) continue;

    markOccupied(occupied, cell.row, cell.col, rSpan, cSpan);
    matrix[cell.row]![cell.col] = cell.text;
    placed.set(`${cell.row}:${cell.col}`, {
      key: `c-${cell.row}-${cell.col}`,
      col: cell.col,
      rowSpan: rSpan,
      colSpan: cSpan,
      text: cell.text,
    });
  }
  return { occupied, matrix, placed };
}

function buildSectionRows(
  prefix: 'h' | 'b',
  startRow: number,
  endRow: number,
  width: number,
  placed: ReadonlyMap<string, GridCell>,
  occupied: readonly boolean[][],
): GridRow[] {
  const out: GridRow[] = [];
  for (let r = startRow; r < endRow; r += 1) {
    const cells: GridCell[] = [];
    for (let c = 0; c < width; c += 1) {
      const hit = placed.get(`${r}:${c}`);
      if (hit) {
        cells.push(hit);
      } else if (!occupied[r]?.[c]) {
        cells.push({ key: `g-${r}-${c}`, col: c, rowSpan: 1, colSpan: 1, text: '' });
      }
    }
    out.push({ key: `${prefix}-row-${r}`, cells });
  }
  return out;
}

/**
 * Builds renderable `<thead>`/`<tbody>` cell rows (supporting multi-row and
 * col/row-merged headers) alongside a flat row matrix for clipboard export.
 */
export function buildTableGrid(input: {
  columns?: readonly TableCell[];
  rows: TableRows;
  cells?: readonly DataTableSpanCell[];
  headerRowCount?: number;
}): BuiltTableGrid {
  if (!shouldUseSpanGrid(input.cells, input.headerRowCount)) {
    return fallbackGrid(input.columns, input.rows);
  }

  const { normalized, totalRows, width } = normalizeSpanCells(input.cells);
  if (normalized.length === 0 || totalRows === 0 || width === 0) {
    return fallbackGrid(input.columns, input.rows);
  }

  const headerRows = resolveHeaderRowCount(normalized, totalRows, input.headerRowCount);
  const { occupied, matrix, placed } = placeSpanCells(normalized, totalRows, width, headerRows);
  const headRowEntries = buildSectionRows('h', 0, headerRows, width, placed, occupied);
  const bodyRowEntries = buildSectionRows('b', headerRows, totalRows, width, placed, occupied);

  return {
    width,
    headRows: headRowEntries.map((row) => row.cells),
    bodyRows: bodyRowEntries.map((row) => row.cells),
    headRowEntries,
    bodyRowEntries,
    copyRows: matrix,
    headerRows,
  };
}
