import type { ReactNode } from 'react';
import { Input, Label, TextField } from 'react-aria-components';
import { correctTable, type FolderTable, type FolderView } from './api.ts';
import { labelCopy } from './copy.ts';
import { ByAi, FixableItem, Tags, useWritten } from './FixForm.tsx';
import styles from './FolderTab.module.css';
import type { FolderModel } from './useFolder.ts';
import { columnsLine, tableFixes, tableLabels, tableLines } from './view.ts';

/** A table with the readable names of its columns, which the user can correct. */
export function TableItem({ table, folder }: Readonly<{ table: FolderTable; folder: FolderModel }>) {
  const columns = columnsLine(table);
  const lines = (
    <>
      <Tags tags={[table.label]} />
      {tableLines(table).map((line) => (
        <span key={line} className={`${styles.note} tabular-nums`}>
          {line}
        </span>
      ))}
      {columns ? (
        <span className={styles.note}>
          {labelCopy.columns(columns.names)}
          {columns.byAi ? <ByAi /> : null}
        </span>
      ) : null}
    </>
  );
  if (table.label === null && table.columns.length === 0) {
    return (
      <li className={styles.item}>
        <span className={styles.name}>{table.name}</span>
        {lines}
      </li>
    );
  }
  return (
    <LabelledTable table={table} folder={folder}>
      {lines}
    </LabelledTable>
  );
}

function LabelledTable({
  table,
  folder,
  children,
}: Readonly<{ table: FolderTable; folder: FolderModel; children: ReactNode }>) {
  const { acting, run } = folder;
  const { opened, written, write, open } = useWritten(tableLabels(table));
  const save = async () => {
    const fixes = tableFixes(table, opened, written);
    if (fixes.length === 0) return true;
    return run(async (place) => {
      let view: FolderView | null = null;
      for (const fix of fixes) view = await correctTable(place, fix);
      return view as FolderView;
    });
  };
  const columns = table.columns.filter((column) => column.name in opened.columns);
  const columnOf = (column: string) => written.columns[column] ?? { name: '', isHidden: false };
  const writeColumn = (column: string, change: Partial<ReturnType<typeof columnOf>>) =>
    write({
      ...written,
      columns: { ...written.columns, [column]: { ...columnOf(column), ...change } },
    });
  return (
    <FixableItem
      name={table.name}
      hint={labelCopy.tableHint}
      isPending={acting}
      onSave={save}
      onOpen={open}
      fields={
        <>
          <TextField
            value={written.name}
            onChange={(name) => write({ ...written, name })}
            className={styles.field}
          >
            <Label className={styles.label}>{labelCopy.tableName}</Label>
            <Input className={`${styles.input} ${styles.nameInput}`} autoComplete="off" spellCheck={false} />
          </TextField>
          {columns.map((column) => (
            <div key={column.name} className={styles.columnFix}>
              <TextField
                value={columnOf(column.name).name}
                onChange={(name) => writeColumn(column.name, { name })}
                className={styles.field}
              >
                <Label className={styles.label}>{labelCopy.columnName(column.name)}</Label>
                <Input className={`${styles.input} ${styles.nameInput}`} autoComplete="off" spellCheck={false} />
              </TextField>
              {/* A column that a rule hides stays hidden. */}
              {column.is_hidden && column.hidden_by === null ? null : (
                <label className={styles.check}>
                  <input
                    type="checkbox"
                    checked={columnOf(column.name).isHidden}
                    onChange={(event) => writeColumn(column.name, { isHidden: event.target.checked })}
                  />
                  {labelCopy.hide(column.name)}
                </label>
              )}
            </div>
          ))}
        </>
      }
    >
      {children}
    </FixableItem>
  );
}
