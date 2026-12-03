import { useEffect, useRef, useState } from 'react';
import { Button, Details, ErrorNotice, Icon } from '../../components/index.ts';
import type { AppError } from '../../lib/errors.ts';
import type { ParseResult } from './api.ts';
import { exportCopy, rereadCopy } from './copy.ts';
import { zipContents, zipFileItems } from './routing.ts';
import styles from './ExportBar.module.css';

const MESSAGE_MS = 6000;

/** How long the temporary link to a saved ZIP stays valid; the browser starts saving at once. */
const REVOKE_MS = 10_000;

export interface ZipNotice {
  text: string;
  ok: boolean;
}

/** Saves a blob under `fileName` through a temporary object URL and link. */
export function saveBlob(blob: Blob, fileName: string): void {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = fileName;
  link.hidden = true;
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), REVOKE_MS);
}

export interface ExportBarProps {
  result: ParseResult;
  /** The settings the read used, for what the ZIP holds. */
  extractCrops: boolean;
  includeChunks: boolean;
  /** Plain text for [본문 복사하기]. */
  copyText: string;
  /** The server has surely dropped this ZIP; offer [다시 읽기] instead. */
  expired: boolean;
  /** Called after a copy (step 3). */
  onExported: () => void;
  /** Controlled ZIP save state owned per entry by the parent tab. */
  zipSaving: boolean;
  zipError: AppError | null;
  zipNotice: ZipNotice | null;
  onSaveZip: () => void;
  onClearZipNotice: () => void;
  /** Disables expired [다시 읽기] when the current page specification is invalid. */
  rereadDisabled?: boolean;
  onReread: () => void;
}

/**
 * The 내보내기 bar: what the ZIP holds, [본문 복사하기] and the one primary
 * action, [ZIP으로 저장하기]. Fetching the ZIP is owned by the parent tab so
 * auto-switching to another completed file never aborts a started save.
 */
export function ExportBar({
  result,
  extractCrops,
  includeChunks,
  copyText,
  expired,
  onExported,
  zipSaving,
  zipError,
  zipNotice,
  onSaveZip,
  onClearZipNotice,
  rereadDisabled = false,
  onReread,
}: Readonly<ExportBarProps>) {
  const [copyMessage, setCopyMessage] = useState<ZipNotice | null>(null);
  const timer = useRef<number | undefined>(undefined);
  const messageLine = useRef<HTMLParagraphElement>(null);
  const message = copyMessage ?? zipNotice;

  useEffect(() => () => window.clearTimeout(timer.current), []);

  // A new message (and the expired line above it) can land under the sticky
  // status line; bring it into view. The tab's scroll margin keeps it clear.
  useEffect(() => {
    if (message) messageLine.current?.scrollIntoView({ block: 'nearest' });
  }, [message]);

  const showCopy = (text: string, ok: boolean) => {
    window.clearTimeout(timer.current);
    setCopyMessage({ text, ok });
    timer.current = window.setTimeout(() => setCopyMessage(null), MESSAGE_MS);
  };

  const copyBody = async () => {
    // Clear the last message, so the same message after this copy is read out again.
    window.clearTimeout(timer.current);
    setCopyMessage(null);
    onClearZipNotice();
    try {
      if (!navigator.clipboard) throw new Error('clipboard unavailable');
      await navigator.clipboard.writeText(copyText);
      showCopy(exportCopy.copied, true);
      onExported();
    } catch {
      showCopy(exportCopy.copyFailed, false);
    }
  };

  const triggerSaveZip = () => {
    window.clearTimeout(timer.current);
    setCopyMessage(null);
    onSaveZip();
  };

  return (
    <div className={styles.bar}>
      <div className={styles.info}>
        <p className={styles.contents}>{exportCopy.contents(zipContents(result, { extractCrops, includeChunks }))}</p>
        <Details summary={exportCopy.zipFilesSummary}>
          <ul className={styles.zipList}>
            {zipFileItems(result, { extractCrops, includeChunks }).map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </Details>
      </div>
      <div className={styles.actions}>
        <Button onPress={() => void copyBody()}>{exportCopy.copyBody}</Button>
        {/* One primary button in both states, so a missing ZIP keeps focus on it. */}
        {expired ? (
          <Button variant="primary" isDisabled={rereadDisabled} onPress={onReread}>
            {rereadCopy.button}
          </Button>
        ) : (
          <Button variant="primary" isPending={zipSaving} onPress={triggerSaveZip} className={styles.zip}>
            {zipSaving ? <Icon name="spinner" /> : null}
            {exportCopy.saveZip}
          </Button>
        )}
      </div>
      {expired ? <p className={styles.expired}>{exportCopy.expired}</p> : null}
      {zipError ? (
        <ErrorNotice
          error={zipError}
          className={styles.errorNotice}
          actions={
            <Button variant="primary" isDisabled={zipSaving} onPress={triggerSaveZip}>
              {exportCopy.zipFailedRetry}
            </Button>
          }
        />
      ) : null}
      {/* Always mounted, so each new message is read out. */}
      <p ref={messageLine} role="status" className={styles.message}>
        {message ? (
          <>
            <Icon name={message.ok ? 'check' : 'warning'} className={message.ok ? styles.ok : styles.warn} />
            {message.text}
          </>
        ) : null}
      </p>
    </div>
  );
}
