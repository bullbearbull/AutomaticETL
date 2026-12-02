import { useEffect, useRef, useState } from 'react';
import { buttonCopy, tableCopy } from '../../copy/common.ts';
import { copyTable, type TableCell, type TableRows } from '../../lib/tableClipboard.ts';
import { Button } from '../Button/Button.tsx';
import { Icon } from '../Icon/Icon.tsx';
import { buildTableGrid, type DataTableSpanCell } from './tableGrid.ts';
import styles from './DataTable.module.css';

export type { DataTableSpanCell };

export interface DataTableProps {
  /** Visible name, also used in messages: "표 1". */
  name: string;
  /** Header cells. They are copied as the first row. */
  columns?: readonly TableCell[];
  /** Body rows. A missing cell renders empty. */
  rows: TableRows;
  /** Optional cell span geometry for merged or multi-row headers. */
  cells?: readonly DataTableSpanCell[];
  /** Number of leading header rows when `cells` is provided. */
  headerRowCount?: number;
  /** Show [엑셀용으로 복사하기]. Defaults to true. */
  copyable?: boolean;
  /** Called after a copy, with which clipboard path worked. */
  onCopied?: (result: 'rich' | 'plain') => void;
}

const MESSAGE_MS = 6000;

/**
 * A table with an [엑셀용으로 복사하기] button. Copy writes TSV plus an HTML
 * table, so Excel keeps the cells; the result is announced politely. Wide
 * tables scroll inside their own focusable box, never the whole page.
 */
export function DataTable({
  name,
  columns,
  rows,
  cells,
  headerRowCount,
  copyable = true,
  onCopied,
}: Readonly<DataTableProps>) {
  const [message, setMessage] = useState<{ text: string; ok: boolean } | null>(null);
  const timer = useRef<number | undefined>(undefined);

  useEffect(() => () => window.clearTimeout(timer.current), []);

  const grid = buildTableGrid({
    rows,
    ...(columns ? { columns } : {}),
    ...(cells ? { cells } : {}),
    ...(headerRowCount !== undefined ? { headerRowCount } : {}),
  });

  const handleCopy = async () => {
    // Clear the last message, so the same message after this copy is read out again.
    window.clearTimeout(timer.current);
    setMessage(null);
    try {
      const result = await copyTable(grid.copyRows, { headerRows: grid.headerRows });
      setMessage({ text: tableCopy.copied(name), ok: true });
      onCopied?.(result);
    } catch {
      setMessage({ text: tableCopy.copyFailed(name), ok: false });
    }
    timer.current = window.setTimeout(() => setMessage(null), MESSAGE_MS);
  };

  return (
    <figure className={styles.figure}>
      {/* A figcaption is a direct child of figure and leads it; the copy
          button sits inside so the row looks as it did. */}
      <figcaption className={styles.header}>
        <span className={styles.name}>{name}</span>
        {copyable ? (
          <Button onPress={() => void handleCopy()} className={styles.copy}>
            {buttonCopy.copyForExcel}
          </Button>
        ) : null}
      </figcaption>
      <p role="status" className={styles.message}>
        {message ? (
          <>
            <Icon name={message.ok ? 'check' : 'warning'} className={message.ok ? styles.ok : styles.warn} />
            {message.text}
          </>
        ) : null}
      </p>
      {grid.width === 0 ? (
        <p className={styles.empty}>{tableCopy.empty}</p>
      ) : (
        <div className={styles.scroll} role="region" aria-label={tableCopy.scrollRegion(name)} tabIndex={0}>
          <table className={`${styles.table} tabular-nums`}>
            {grid.headRowEntries.length > 0 ? (
              <thead>
                {grid.headRowEntries.map((row) => (
                  <tr key={row.key}>
                    {row.cells.map((cell) => (
                      <th
                        key={cell.key}
                        scope={cell.colSpan > 1 ? 'colgroup' : 'col'}
                        colSpan={cell.colSpan > 1 ? cell.colSpan : undefined}
                        rowSpan={cell.rowSpan > 1 ? cell.rowSpan : undefined}
                        className={cell.col > 0 ? styles.innerCol : undefined}
                      >
                        {cell.text}
                      </th>
                    ))}
                  </tr>
                ))}
              </thead>
            ) : null}
            <tbody>
              {grid.bodyRowEntries.map((row) => (
                <tr key={row.key}>
                  {row.cells.map((cell) => (
                    <td
                      key={cell.key}
                      colSpan={cell.colSpan > 1 ? cell.colSpan : undefined}
                      rowSpan={cell.rowSpan > 1 ? cell.rowSpan : undefined}
                      className={cell.col > 0 ? styles.innerCol : undefined}
                    >
                      {cell.text}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </figure>
  );
}
