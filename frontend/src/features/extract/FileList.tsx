import { useId, useRef, type ReactNode } from 'react';
import { useDrop } from 'react-aria-components';
import { Button, FileDropZone, FileHistoryList, type FileHistoryListCopy } from '../../components/index.ts';
import { fileHistoryCopy } from '../../copy/fileHistory.ts';
import { filesFromItems } from '../../lib/dropFiles.ts';
import type { HistoryRow } from '../../lib/historyList.ts';
import { listCopy, rereadCopy } from './copy.ts';
import styles from './FileList.module.css';

export interface FileListProps {
  /** One row per name, built from the shared file history list model. */
  rows: readonly HistoryRow[];
  onToggleSet: (press: { name: string; versionId: string; next: boolean }) => void;
  expandedKeys: ReadonlySet<string>;
  onToggleExpanded: (key: string) => void;
  onRemoveVersion: (fileId: string) => void;
  liveMessage: string | null;
  /** Why a file could not be read, by its on-screen id. */
  problems: ReadonlyMap<string, string>;
  /** Names whose baseline result can be shown; more than one adds the picker. */
  nameChoices: readonly { key: string; name: string }[];
  activeNameKey: string | null;
  onSelectName: (key: string) => void;
  onFiles: (files: File[]) => void;
  /** The 세부 설정 panel, shared with the start screen. */
  settings: ReactNode;
  /** Set when the shown file was read with other settings than the current ones; `message` says so. */
  reread: { message: string; onReread: () => void; disabled?: boolean } | null;
}

const listCopyForHistory: FileHistoryListCopy = {
  setUnavailableText: fileHistoryCopy.setUnavailable,
  expandLabel: fileHistoryCopy.expandLabel,
  collapseLabel: fileHistoryCopy.collapseLabel,
  versionsLabel: fileHistoryCopy.versionsTitle,
  latestTag: fileHistoryCopy.latestTag,
  baselineTag: fileHistoryCopy.baselineTag,
  insertDate: fileHistoryCopy.insertDate,
  setLabel: fileHistoryCopy.setLabel,
  setButton: fileHistoryCopy.setButton,
  unsetButton: fileHistoryCopy.unsetButton,
};

/**
 * The 목록 column: one row per file name with its folded version history,
 * the result picker when several names have results, [+ 파일 넣기], and
 * 세부 설정. Files dropped anywhere on the list are added too.
 */
export function FileList({
  rows,
  onToggleSet,
  expandedKeys,
  onToggleExpanded,
  onRemoveVersion,
  liveMessage,
  problems,
  nameChoices,
  activeNameKey,
  onSelectName,
  onFiles,
  settings,
  reread,
}: Readonly<FileListProps>) {
  const pickerId = useId();
  const dropRef = useRef<HTMLDivElement>(null);
  const { dropProps, isDropTarget } = useDrop({
    ref: dropRef,
    getDropOperation: () => 'copy',
    onDrop: (event) => {
      void filesFromItems(event.items).then((files) => {
        if (files.length > 0) onFiles(files);
      });
    },
  });

  return (
    <div className={styles.root}>
      <div {...dropProps} ref={dropRef} className={styles.drop} data-drop-target={isDropTarget || undefined}>
        {nameChoices.length > 1 ? (
          <div className={styles.picker}>
            <label htmlFor={pickerId} className={styles.pickerLabel}>
              {listCopy.viewingFileLabel}
            </label>
            <select
              id={pickerId}
              className={styles.pickerSelect}
              value={activeNameKey ?? nameChoices[0]?.key ?? ''}
              onChange={(event) => onSelectName(event.target.value)}
            >
              {nameChoices.map((choice) => (
                <option key={choice.key} value={choice.key}>
                  {choice.name}
                </option>
              ))}
            </select>
          </div>
        ) : null}
        <FileHistoryList
          heading={listCopy.heading(rows.length)}
          meta={null}
          rows={rows}
          onToggleSet={onToggleSet}
          expandedKeys={expandedKeys}
          onToggleExpanded={onToggleExpanded}
          onRemoveVersion={onRemoveVersion}
          removeButton={listCopy.removeButton}
          liveMessage={liveMessage}
          problems={problems}
          copy={listCopyForHistory}
        />
        <FileDropZone variant="compact" onFiles={onFiles} />
      </div>

      <div className={styles.settings}>{settings}</div>

      <div className={styles.reread}>
        {/* Always mounted, so a new message is read out. */}
        <output className={styles.rereadText}>
          {reread ? reread.message : null}
        </output>
        {reread ? (
          <Button onPress={reread.onReread} isDisabled={reread.disabled ?? false}>
            {rereadCopy.button}
          </Button>
        ) : null}
      </div>
    </div>
  );
}
