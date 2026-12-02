import { useEffect, useRef, useState } from 'react';
import { Button, Details, Icon } from '../../components/index.ts';
import { fetchDownloadFile, saveBlobAsFile, type AnalyzeResult, type DbEngine } from './api.ts';
import { exportCopy } from './copy.ts';
import type { InvalidTargetColumnInfo } from './overrides.ts';
import styles from './ExportBar.module.css';

const MESSAGE_MS = 6000;

export interface ExportBarProps {
  analysis: AnalyzeResult;
  dbEngine: DbEngine;
  unmaskedCount: number;
  invalidColumns: readonly InvalidTargetColumnInfo[];
  canSave: boolean;
  isStale: boolean;
  revalidationFailed: boolean;
  isAnalyzing: boolean;
  savingDb: boolean;
  pendingMemoryReset?: boolean;
  bundleExpired: boolean;
  fileRevision: number;
  editRevision: number;
  dbSaveFeedback: { text: string; ok: boolean; seq: number } | null;
  onSaveDb: () => void;
  onZipExported: (fileRevision: number, editRevision: number) => void;
  onBundleMissing: () => void;
  onReanalyze: () => void;
  onJumpToInvalidColumn: (table: string, sourceColumn: string) => void;
  onZipDownloadingChange?: (downloading: boolean) => void;
}

function exportSummaryText(options: {
  isStale: boolean;
  isAnalyzing: boolean;
  firstInvalid?: InvalidTargetColumnInfo;
  invalidCount: number;
  invalidTables: number;
  revalidationFailed: boolean;
  pendingMemoryReset: boolean;
  dbEngine: DbEngine;
  tableCount: number;
  unmaskedCount: number;
}): string {
  if (options.isStale) {
    return options.isAnalyzing ? exportCopy.reanalyzingNotice : exportCopy.staleNotice;
  }
  if (options.firstInvalid) {
    return exportCopy.invalidColumnsNotice(
      options.firstInvalid.displayName,
      options.invalidCount,
      options.invalidTables,
    );
  }
  if (options.revalidationFailed && !options.isAnalyzing) {
    return exportCopy.revalidationFailedNotice;
  }
  if (options.pendingMemoryReset) {
    return exportCopy.pendingMemoryResetNotice;
  }
  return exportCopy.summary(options.dbEngine, options.tableCount, options.unmaskedCount);
}

/**
 * Bottom export bar for the DB tab:
 * - Engine + unmasked PII summary (or stale notice when files changed)
 * - Secondary [설계안 ZIP으로 저장하기] (from `analysis.bundleId`)
 * - Single primary [DB 파일로 저장하기]
 */
export function ExportBar({
  analysis,
  dbEngine,
  unmaskedCount,
  invalidColumns,
  canSave,
  isStale,
  revalidationFailed,
  isAnalyzing,
  savingDb,
  pendingMemoryReset = false,
  bundleExpired,
  fileRevision,
  editRevision,
  dbSaveFeedback,
  onSaveDb,
  onZipExported,
  onBundleMissing,
  onReanalyze,
  onJumpToInvalidColumn,
  onZipDownloadingChange,
}: Readonly<ExportBarProps>) {
  const [message, setMessage] = useState<{ text: string; ok: boolean } | null>(null);
  const [savingZip, setSavingZip] = useState(false);
  const timer = useRef<number | undefined>(undefined);
  const request = useRef<AbortController | null>(null);
  const messageLine = useRef<HTMLParagraphElement>(null);
  const latestRevRef = useRef({ fileRevision, editRevision });
  latestRevRef.current = { fileRevision, editRevision };
  const onZipDownloadingChangeRef = useRef(onZipDownloadingChange);
  onZipDownloadingChangeRef.current = onZipDownloadingChange;

  useEffect(
    () => () => {
      window.clearTimeout(timer.current);
      request.current?.abort();
      onZipDownloadingChangeRef.current?.(false);
    },
    [],
  );

  useEffect(() => {
    onZipDownloadingChangeRef.current?.(savingZip);
  }, [savingZip]);

  // Cancel any in-flight ZIP download whenever files or edits change.
  useEffect(() => {
    request.current?.abort();
    request.current = null;
    setSavingZip(false);
    onZipDownloadingChangeRef.current?.(false);
  }, [fileRevision, editRevision]);

  useEffect(() => {
    if (!dbSaveFeedback) return;
    window.clearTimeout(timer.current);
    setMessage({ text: dbSaveFeedback.text, ok: dbSaveFeedback.ok });
    timer.current = window.setTimeout(() => setMessage(null), MESSAGE_MS);
  }, [dbSaveFeedback]);

  useEffect(() => {
    if (message) messageLine.current?.scrollIntoView({ block: 'nearest' });
  }, [message]);

  const show = (text: string, ok: boolean) => {
    window.clearTimeout(timer.current);
    setMessage({ text, ok });
    timer.current = window.setTimeout(() => setMessage(null), MESSAGE_MS);
  };

  const savePlanZip = async () => {
    if (request.current || !analysis.bundleId || !canSave) return;
    const startFileRev = fileRevision;
    const startEditRev = editRevision;
    const controller = new AbortController();
    request.current = controller;
    window.clearTimeout(timer.current);
    setMessage(null);
    setSavingZip(true);
    onZipDownloadingChangeRef.current?.(true);
    let outcome: Awaited<ReturnType<typeof fetchDownloadFile>>;
    try {
      outcome = await fetchDownloadFile(
        analysis.bundleId,
        'autoetl_plan_bundle.zip',
        controller.signal,
      );
    } finally {
      if (request.current === controller) request.current = null;
      setSavingZip(false);
      onZipDownloadingChangeRef.current?.(false);
    }
    if (
      latestRevRef.current.fileRevision !== startFileRev ||
      latestRevRef.current.editRevision !== startEditRev
    ) {
      return;
    }
    switch (outcome.type) {
      case 'ok':
        saveBlobAsFile(outcome.blob, outcome.fileName);
        onZipExported(startFileRev, startEditRev);
        show(exportCopy.savedZip(outcome.fileName), true);
        return;
      case 'missing':
        onBundleMissing();
        show(exportCopy.zipMissing, false);
        return;
      case 'failed':
        show(exportCopy.zipFailed, false);
        return;
      default:
        return;
    }
  };

  const invalidTables = new Set(invalidColumns.map((col) => col.table)).size;
  const firstInvalid = invalidColumns[0];

  const summaryText = exportSummaryText({
    isStale,
    isAnalyzing,
    firstInvalid,
    invalidCount: invalidColumns.length,
    invalidTables,
    revalidationFailed,
    pendingMemoryReset,
    dbEngine,
    tableCount: analysis.tables.length,
    unmaskedCount,
  });

  return (
    <div className={styles.bar}>
      <p className={firstInvalid || revalidationFailed ? styles.contentsWarn : styles.contents}>
        {summaryText}
      </p>
      <div className={styles.actions}>
        {firstInvalid && !isStale ? (
          <Button
            isDisabled={savingDb}
            onPress={() => onJumpToInvalidColumn(firstInvalid.table, firstInvalid.sourceColumn)}
          >
            {exportCopy.jumpToInvalidColumn}
          </Button>
        ) : null}
        {analysis.bundleId ? (
          bundleExpired || ((isStale || revalidationFailed) && !isAnalyzing) ? (
            <Button isDisabled={savingDb} onPress={onReanalyze}>
              {exportCopy.reanalyze}
            </Button>
          ) : (
            <Button
              isPending={savingZip}
              isDisabled={!canSave || savingDb}
              onPress={() => void savePlanZip()}
            >
              {savingZip ? <Icon name="spinner" /> : null}
              {exportCopy.saveZip}
            </Button>
          )
        ) : null}

        <Button
          variant="primary"
          isPending={savingDb}
          isDisabled={!canSave}
          onPress={onSaveDb}
          className={styles.primarySave}
        >
          {savingDb ? <Icon name="spinner" /> : null}
          {savingDb ? exportCopy.savingDb : exportCopy.saveDb}
        </Button>
      </div>
      <p ref={messageLine} role="status" className={styles.message}>
        {message ? (
          <>
            <Icon
              name={message.ok ? 'check' : 'warning'}
              className={message.ok ? styles.ok : styles.warn}
            />
            {message.text}
          </>
        ) : null}
      </p>
      {analysis.bundleId ? (
        <Details summary={exportCopy.zipContentsSummary} className={styles.zipDetails}>
          <ul className={styles.zipList}>
            {exportCopy.zipContentsItems.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </Details>
      ) : null}
    </div>
  );
}
