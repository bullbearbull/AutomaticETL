import { useEffect, useRef, useState } from 'react';
import { Button, Details, ErrorNotice, Icon } from '../../components/index.ts';
import { AppError, errorFromResponse, networkError } from '../../lib/errors.ts';
import { fetchZip, type ParseResult } from './api.ts';
import { exportCopy, rereadCopy } from './copy.ts';
import { zipContents, zipFileItems } from './routing.ts';
import styles from './ExportBar.module.css';

const MESSAGE_MS = 6000;

/** How long the temporary link to a saved ZIP stays valid; the browser starts saving at once. */
const REVOKE_MS = 10_000;

/** Saves a blob under `fileName` through a temporary object URL and link. */
function saveBlob(blob: Blob, fileName: string): void {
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
  /** Markdown for [본문 복사하기]. */
  copyText: string;
  /** The server has surely dropped this ZIP; offer [다시 읽기] instead. */
  expired: boolean;
  /** Called after a copy or a save started (step 3). */
  onExported: () => void;
  /** Called when the ZIP was fetched (the server keeps that ZIP longer). */
  onZipFetched: () => void;
  /** Called when the server answered that it no longer has the ZIP. */
  onZipMissing: () => void;
  /** Controlled ZIP failure error owned per entry by the parent tab. */
  zipError?: AppError | null;
  onZipErrorChange?: (error: AppError | null) => void;
  /** Disables expired [다시 읽기] when the current page specification is invalid. */
  rereadDisabled?: boolean;
  onReread: () => void;
}

/**
 * The 내보내기 bar: what the ZIP holds, [본문 복사하기] and the one primary
 * action, [ZIP으로 저장하기]. The button fetches the ZIP before saving it,
 * so a ZIP the server no longer has turns the button into [다시 읽기]
 * instead of a failed download. The same button element stays, so focus
 * stays.
 */
export function ExportBar({
  result,
  extractCrops,
  includeChunks,
  copyText,
  expired,
  onExported,
  onZipFetched,
  onZipMissing,
  zipError: controlledZipError,
  onZipErrorChange,
  rereadDisabled = false,
  onReread,
}: ExportBarProps) {
  const [message, setMessage] = useState<{ text: string; ok: boolean } | null>(null);
  const [localZipError, setLocalZipError] = useState<AppError | null>(null);
  const [saving, setSaving] = useState(false);
  const zipError = controlledZipError !== undefined ? controlledZipError : localZipError;
  const setZipError = (error: AppError | null) => {
    if (controlledZipError === undefined) setLocalZipError(error);
    onZipErrorChange?.(error);
  };
  const timer = useRef<number | undefined>(undefined);
  const request = useRef<AbortController | null>(null);
  const messageLine = useRef<HTMLParagraphElement>(null);

  useEffect(
    () => () => {
      window.clearTimeout(timer.current);
      request.current?.abort();
    },
    [],
  );

  // A new message (and the expired line above it) can land under the sticky
  // status line; bring it into view. The tab's scroll margin keeps it clear.
  useEffect(() => {
    if (message) messageLine.current?.scrollIntoView({ block: 'nearest' });
  }, [message]);

  const show = (text: string, ok: boolean, options?: { persist?: boolean }) => {
    window.clearTimeout(timer.current);
    setMessage({ text, ok });
    if (!options?.persist) {
      timer.current = window.setTimeout(() => setMessage(null), MESSAGE_MS);
    }
  };

  const copyBody = async () => {
    // Clear the last message, so the same message after this copy is read out again.
    window.clearTimeout(timer.current);
    setMessage(null);
    try {
      if (!navigator.clipboard) throw new Error('clipboard unavailable');
      await navigator.clipboard.writeText(copyText);
      show(exportCopy.copied, true);
      onExported();
    } catch {
      show(exportCopy.copyFailed, false);
    }
  };

  const saveZip = async () => {
    if (request.current) return;
    const controller = new AbortController();
    request.current = controller;
    // Clear the last message, so the same message after this try is read out again.
    window.clearTimeout(timer.current);
    setMessage(null);
    setZipError(null);
    setSaving(true);
    const outcome = await fetchZip(result.bundleId, controller.signal);
    request.current = null;
    setSaving(false);
    switch (outcome.type) {
      case 'ok':
        saveBlob(outcome.blob, outcome.fileName);
        onZipFetched();
        onExported();
        show(exportCopy.saveStarted(outcome.fileName), true, { persist: true });
        return;
      case 'missing':
        onZipMissing();
        show(exportCopy.zipMissing, false);
        return;
      case 'failed': {
        const mapped = outcome.status === null ? networkError() : errorFromResponse(outcome.status, '');
        setZipError(mapped);
        return;
      }
      default:
        // Aborted: the bar is gone, nothing to show.
        return;
    }
  };

  return (
    <div className={styles.bar}>
      <p className={styles.contents}>{exportCopy.contents(zipContents(result, { extractCrops, includeChunks }))}</p>
      <div className={styles.actions}>
        <Button onPress={() => void copyBody()}>{exportCopy.copyBody}</Button>
        {/* One primary button in both states, so a missing ZIP keeps focus on it. */}
        {expired ? (
          <Button variant="primary" isDisabled={rereadDisabled} onPress={onReread}>
            {rereadCopy.button}
          </Button>
        ) : (
          <Button variant="primary" isPending={saving} onPress={() => void saveZip()} className={styles.zip}>
            {saving ? <Icon name="spinner" /> : null}
            {exportCopy.saveZip}
          </Button>
        )}
      </div>
      <Details summary={exportCopy.zipFilesSummary} className={styles.zipDetails}>
        <ul className={styles.zipList}>
          {zipFileItems(result, { extractCrops, includeChunks }).map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ul>
      </Details>
      {expired ? <p className={styles.expired}>{exportCopy.expired}</p> : null}
      {zipError ? (
        <ErrorNotice
          error={zipError}
          className={styles.errorNotice}
          actions={
            <Button variant="primary" isDisabled={saving} onPress={() => void saveZip()}>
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
