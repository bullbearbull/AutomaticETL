import { useRef, useState, type DragEvent, type ReactNode } from 'react';
import { FileTrigger } from 'react-aria-components';
import { buttonCopy, dropZoneCopy } from '../../copy/common.ts';
import { Button } from '../Button/Button.tsx';
import styles from './FileDropZone.module.css';

export interface FileDropZoneProps {
  /** Called with the dropped or picked files. Check extensions and size here. */
  onFiles: (files: File[]) => void;
  /** Allow several files at once. Defaults to true. */
  allowsMultiple?: boolean;
  /**
   * `large`: the start screen's dashed box with a primary [파일 고르기].
   * `compact`: a [+ 파일 넣기] button for the list column.
   */
  variant?: 'large' | 'compact';
  /** Text above the button (large) — defaults to "여기에 파일을 끌어 놓거나". */
  prompt?: ReactNode;
  /** Supported formats and size, shown under the button. */
  hint?: ReactNode;
  /** Button text; defaults to "파일 고르기" (large) or "+ 파일 넣기" (compact). */
  buttonLabel?: string;
  isDisabled?: boolean;
}

function hasDraggedFiles(dataTransfer: DataTransfer | null): boolean {
  if (!dataTransfer) return false;
  return Array.from(dataTransfer.types).includes('Files');
}

function extractDroppedFiles(dataTransfer: DataTransfer | null): File[] {
  if (!dataTransfer) return [];
  const items = dataTransfer.items;
  if (items && items.length > 0) {
    const files: File[] = [];
    for (const item of Array.from(items)) {
      if (item.kind !== 'file') continue;
      const withEntry = item as DataTransferItem & { webkitGetAsEntry?: () => { isDirectory?: boolean } | null };
      const entry = typeof withEntry.webkitGetAsEntry === 'function' ? withEntry.webkitGetAsEntry() : null;
      if (entry?.isDirectory) continue;
      const file = item.getAsFile();
      if (file) files.push(file);
    }
    return files;
  }
  return Array.from(dataTransfer.files);
}

/**
 * Drag-and-drop plus a file picker button, so files can be added without a
 * mouse. The wrapper is a plain container rather than a second focusable
 * button stop, leaving the inner Button as the single keyboard stop.
 */
export function FileDropZone({
  onFiles,
  allowsMultiple = true,
  variant = 'large',
  prompt = dropZoneCopy.prompt,
  hint,
  buttonLabel,
  isDisabled = false,
}: Readonly<FileDropZoneProps>) {
  const [dragOver, setDragOver] = useState(false);
  const dragDepthRef = useRef(0);

  const handleDragEnter = (event: DragEvent<HTMLDivElement>) => {
    if (isDisabled || !hasDraggedFiles(event.dataTransfer)) return;
    event.preventDefault();
    event.stopPropagation();
    dragDepthRef.current += 1;
    setDragOver(true);
  };

  const handleDragOver = (event: DragEvent<HTMLDivElement>) => {
    if (isDisabled || !hasDraggedFiles(event.dataTransfer)) return;
    event.preventDefault();
    event.stopPropagation();
    event.dataTransfer.dropEffect = 'copy';
  };

  const handleDragLeave = (event: DragEvent<HTMLDivElement>) => {
    if (isDisabled || !hasDraggedFiles(event.dataTransfer)) return;
    event.stopPropagation();
    dragDepthRef.current = Math.max(0, dragDepthRef.current - 1);
    if (dragDepthRef.current === 0) setDragOver(false);
  };

  const handleDrop = (event: DragEvent<HTMLDivElement>) => {
    if (!hasDraggedFiles(event.dataTransfer)) return;
    event.preventDefault();
    event.stopPropagation();
    dragDepthRef.current = 0;
    setDragOver(false);
    if (isDisabled) return;
    const files = extractDroppedFiles(event.dataTransfer);
    const accepted = allowsMultiple ? files : files.slice(0, 1);
    if (accepted.length > 0) onFiles(accepted);
  };

  const handleSelect = (list: FileList | null) => {
    if (isDisabled) return;
    const files = list ? Array.from(list) : [];
    if (files.length > 0) onFiles(allowsMultiple ? files : files.slice(0, 1));
  };

  const compact = variant === 'compact';
  const label = buttonLabel ?? (compact ? buttonCopy.addFiles : buttonCopy.pickFiles);

  return (
    <div
      className={`${styles.zone} ${compact ? styles.compact : styles.large}`}
      data-drop-target={dragOver ? '' : undefined}
      data-disabled={isDisabled ? '' : undefined}
      onDragEnter={handleDragEnter}
      onDragOver={handleDragOver}
      onDragLeave={handleDragLeave}
      onDrop={handleDrop}
    >
      <span className={compact ? styles.srLabel : styles.prompt}>
        {compact ? dropZoneCopy.label : prompt}
      </span>
      <FileTrigger allowsMultiple={allowsMultiple} onSelect={handleSelect}>
        <Button variant={compact ? 'secondary' : 'primary'} isDisabled={isDisabled} className={styles.button}>
          {label}
        </Button>
      </FileTrigger>
      <div className={styles.hint}>{hint ?? (compact ? dropZoneCopy.compactHint : null)}</div>
    </div>
  );
}
