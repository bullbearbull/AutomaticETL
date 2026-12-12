import { useId, useRef, type ReactNode } from 'react';
import { ListBox, ListBoxItem, useDrop } from 'react-aria-components';
import { FileDropZone, Icon } from '../../components/index.ts';
import { filesFromItems } from '../../lib/dropFiles.ts';
import type { AnalyzeResult, Purpose } from './api.ts';
import { listCopy } from './copy.ts';
import type { ColumnOverrideDraft } from './overrides.ts';
import { extractPiiColumns } from './pii.ts';
import { PurposeSelector } from './PurposeSelector.tsx';
import styles from './TableList.module.css';

export interface TableListProps {
  onFiles: (files: File[]) => void;
  /**
   * The "넣은 파일" section, built by the tab from the shared file history
   * (`FileHistoryList`). The tab owns the history, so it passes the whole
   * section rather than just names.
   */
  fileList: ReactNode;
  analysis: AnalyzeResult | null;
  selectedTable: string | null;
  onSelectTable: (tableName: string) => void;
  overrides: Readonly<Record<string, ColumnOverrideDraft>>;
  purpose: Purpose;
  onPurposeChange: (purpose: Purpose) => void;
  settings: ReactNode;
  disabled?: boolean;
}

/** Unmasked PII wins over fully protected PII; a table with neither has no badge. */
function piiBadge(item: {
  unmaskedCount: number;
  totalPii: number;
}): { tone: 'warn' | 'safe'; text: string } | null {
  if (item.unmaskedCount > 0) {
    return { tone: 'warn', text: listCopy.tableUnmaskedPii(item.unmaskedCount) };
  }
  if (item.totalPii > 0) {
    return { tone: 'safe', text: listCopy.tableAllProtected(item.totalPii) };
  }
  return null;
}

function PiiBadge({ tone, text }: Readonly<{ tone: 'warn' | 'safe'; text: string }>) {
  return (
    <>
      {' '}
      <span className={tone === 'safe' ? styles.piiSafe : styles.piiWarn}>
        <Icon name={tone === 'safe' ? 'lock' : 'warning'} />
        {text}
      </span>
    </>
  );
}

/**
 * Left column (`목록`) for the DB tab:
 * - The "넣은 파일" section, built by the tab from the file history, with drop support
 * - Analyzed tables ListBox with row×col metadata and PII status badges
 * - DB purpose selector (with immediate `원본 보관용` notice) + 세부 설정
 */
export function TableList({
  onFiles,
  fileList,
  analysis,
  selectedTable,
  onSelectTable,
  overrides,
  purpose,
  onPurposeChange,
  settings,
  disabled = false,
}: Readonly<TableListProps>) {
  const tablesHeadingId = useId();
  const dropRef = useRef<HTMLDivElement>(null);
  const { dropProps, isDropTarget } = useDrop({
    ref: dropRef,
    getDropOperation: () => 'copy',
    onDrop: (event) => {
      void filesFromItems(event.items).then((dropped) => {
        if (dropped.length > 0) onFiles(dropped);
      });
    },
  });

  const allPii = extractPiiColumns(analysis, overrides);

  const tableItems = (analysis?.tables ?? []).map((table) => {
    const tablePii = allPii.filter((item) => item.table === table.source.tableName);
    const unmaskedCount = tablePii.filter((item) => item.effectiveMasking === 'none').length;
    return {
      id: table.source.tableName,
      displayName: table.source.displayName,
      rows: table.source.rowCount,
      cols: table.source.columnCount,
      totalPii: tablePii.length,
      unmaskedCount,
    };
  });

  return (
    <div className={styles.root}>
      <div {...dropProps} ref={dropRef} className={styles.drop} data-drop-target={isDropTarget || undefined}>
        {fileList}

        <FileDropZone variant="compact" onFiles={onFiles} isDisabled={disabled} />
      </div>

      {tableItems.length > 0 ? (
        <div className={styles.tablesSection}>
          <h2 id={tablesHeadingId} className={styles.heading}>
            {listCopy.tablesHeading(tableItems.length)}
          </h2>
          <ListBox
            aria-labelledby={tablesHeadingId}
            items={tableItems}
            selectionMode="single"
            selectionBehavior="replace"
            disallowEmptySelection
            selectedKeys={selectedTable ? [selectedTable] : []}
            onSelectionChange={(keys) => {
              if (keys === 'all') return;
              const [first] = keys;
              if (first !== undefined) onSelectTable(String(first));
            }}
            className={styles.tableList}
          >
            {(item) => {
              const meta = listCopy.tableMeta(item.rows, item.cols);
              const badge = piiBadge(item);
              const label = badge ? `${meta}, ${badge.text}` : meta;
              return (
                <ListBoxItem
                  id={item.id}
                  textValue={item.displayName}
                  aria-label={listCopy.tableOption(item.displayName, label)}
                  className={styles.tableItem}
                >
                  <span className={styles.tableName}>{item.displayName}</span>{' '}
                  <span className={`${styles.tableMeta} tabular-nums`}>{meta}</span>
                  {badge ? <PiiBadge tone={badge.tone} text={badge.text} /> : null}
                </ListBoxItem>
              );
            }}
          </ListBox>
        </div>
      ) : null}

      <PurposeSelector value={purpose} onChange={onPurposeChange} compact disabled={disabled} />
      <div className={styles.settings}>{settings}</div>
    </div>
  );
}
