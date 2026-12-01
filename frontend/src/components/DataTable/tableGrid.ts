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

export interface BuiltTableGrid {
  width: number;
  headRows: GridCell[][];
  bodyRows: GridCell[][];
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
  const copyRows: TableRows = columns ? [columns, ...rows] : rows;
  return {
    width,
    headRows,
    bodyRows,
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

  const normalized = input.cells
    .map((cell) => ({
      row: Math.trunc(cell.row),
      col: Math.trunc(cell.col),
      rowSpan: Math.max(1, Math.trunc(cell.rowSpan)),
      colSpan: Math.max(1, Math.trunc(cell.colSpan)),
      text: cell.text,
      isHeader: cell.isHeader,
    }))
    .filter((cell) => cell.row >= 0 && cell.col >= 0);

  if (normalized.length === 0) {
    return fallbackGrid(input.columns, input.rows);
  }

  let totalRows = 0;
  let width = 0;
  for (const cell of normalized) {
    totalRows = Math.max(totalRows, cell.row + cell.rowSpan);
    width = Math.max(width, cell.col + cell.colSpan);
  }
  if (totalRows === 0 || width === 0) {
    return fallbackGrid(input.columns, input.rows);
  }

  const requestedHeader = Math.min(totalRows, Math.max(0, Math.trunc(input.headerRowCount ?? 0)));
  let headerRows = requestedHeader > 0 ? requestedHeader : contiguousLeadingHeaderRows(normalized, totalRows);
  for (const cell of normalized) {
    if (cell.isHeader && cell.row < headerRows) {
      headerRows = Math.max(headerRows, Math.min(totalRows, cell.row + cell.rowSpan));
    }
  }

  const occupied = Array.from({ length: totalRows }, () => Array<boolean>(width).fill(false));
  const matrix = Array.from({ length: totalRows }, () => Array<string>(width).fill(''));
  const placed = new Map<string, GridCell>();

  const sorted = [...normalized].sort((a, b) => a.row - b.row || a.col - b.col);
  for (const cell of sorted) {
    if (occupied[cell.row]?.[cell.col]) continue;
    const sectionEnd = cell.row < headerRows ? headerRows : totalRows;
    const rSpan = Math.min(cell.rowSpan, sectionEnd - cell.row);
    let cSpan = Math.min(cell.colSpan, width - cell.col);
    if (rSpan <= 0 || cSpan <= 0) continue;

    // Trim horizontal span if an earlier cell already claims part of this row slice.
    for (let dc = 0; dc < cSpan; dc += 1) {
      let conflict = false;
      for (let dr = 0; dr < rSpan; dr += 1) {
        if (occupied[cell.row + dr]?.[cell.col + dc]) {
          conflict = true;
          break;
        }
      }
      if (conflict) {
        cSpan = dc;
        break;
      }
    }
    if (cSpan <= 0) continue;

    for (let dr = 0; dr < rSpan; dr += 1) {
      for (let dc = 0; dc < cSpan; dc += 1) {
        occupied[cell.row + dr]![cell.col + dc] = true;
      }
    }
    matrix[cell.row]![cell.col] = cell.text;
    placed.set(`${cell.row}:${cell.col}`, {
      key: `c-${cell.row}-${cell.col}`,
      col: cell.col,
      rowSpan: rSpan,
      colSpan: cSpan,
      text: cell.text,
    });
  }

  const buildSectionRows = (startRow: number, endRow: number): GridCell[][] => {
    const out: GridCell[][] = [];
    for (let r = startRow; r < endRow; r += 1) {
      const rowCells: GridCell[] = [];
      for (let c = 0; c < width; c += 1) {
        const hit = placed.get(`${r}:${c}`);
        if (hit) {
          rowCells.push(hit);
        } else if (!occupied[r]![c]) {
          rowCells.push({ key: `g-${r}-${c}`, col: c, rowSpan: 1, colSpan: 1, text: '' });
        }
      }
      out.push(rowCells);
    }
    return out;
  };

  return {
    width,
    headRows: buildSectionRows(0, headerRows),
    bodyRows: buildSectionRows(headerRows, totalRows),
    copyRows: matrix,
    headerRows,
  };
}
