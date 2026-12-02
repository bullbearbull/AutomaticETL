import { useEffect, useLayoutEffect, useMemo, useReducer, useRef, useState } from 'react';
import type { TabProps } from '../../app/TabContent.tsx';
import { StatusBar, StepIndicator, tabStatusHeight, Workspace, type AppTabStatus } from '../../components/index.ts';
import { AppError, errorFromResponse, networkError } from '../../lib/errors.ts';
import { extractHolds } from '../../lib/leaveGuard.ts';
import { suggestTabForFile, type FileTabId } from '../../lib/tabFormats.ts';
import { fetchZip } from './api.ts';
import { buildBody } from './body.ts';
import { exportCopy } from './copy.ts';
import { EvidencePanel, hasEvidence } from './EvidencePanel.tsx';
import { ExportBar, saveBlob, type ZipNotice } from './ExportBar.tsx';
import { FileList } from './FileList.tsx';
import { checkExtractFile, formatFromName, unitForFormat } from './formats.ts';
import { readEntry } from './reader.ts';
import { ResultView, type ResultViewId } from './ResultView.tsx';
import { DEFAULT_SETTINGS, parsePageSpec, sameReadSettings, type ExtractSettings } from './settings.ts';
import { SettingsPanel } from './SettingsPanel.tsx';
import { StartScreen } from './StartScreen.tsx';
import {
  extractReducer,
  initialState,
  isZipExpired,
  nextQueued,
  selectedEntry,
  statusFor,
  stepFor,
} from './state.ts';
import styles from './ExtractTab.module.css';

type FocusTarget = 'result' | 'start';

export type ExtractTabProps = Pick<
  TabProps,
  'onHoldsChange' | 'onActivityChange' | 'onHandoffFiles' | 'incomingHandoff' | 'onConsumeHandoff'
>;

/**
 * Entry of the "문서 글·표 추출" tab (App.tsx loads it lazily, so this folder
 * builds into assets/ExtractTab.js and .css).
 *
 * Files are read as soon as they are dropped or picked, one at a time, one
 * POST /api/parse each. [다시 읽기] after a settings change reads only the
 * shown file again; files added later use the settings of the moment they
 * start.
 */
export default function ExtractTab({
  onHoldsChange,
  onActivityChange,
  onHandoffFiles,
  incomingHandoff = null,
  onConsumeHandoff,
}: Readonly<ExtractTabProps> = {}) {
  const [state, dispatch] = useReducer(extractReducer, initialState);
  const [settings, setSettings] = useState<ExtractSettings>(DEFAULT_SETTINGS);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [view, setView] = useState<ResultViewId>('body');
  const [zipSavingIds, setZipSavingIds] = useState<Record<string, boolean>>({});
  const [zipErrorsById, setZipErrorsById] = useState<Record<string, AppError>>({});
  const [zipNoticesById, setZipNoticesById] = useState<Record<string, ZipNotice>>({});

  // App asks for the leave confirmation while this tab holds a file or a result.
  useEffect(() => {
    onHoldsChange?.(extractHolds(state));
  }, [onHoldsChange, state.entries.length]);

  const nextId = useRef(0);
  const running = useRef<{ id: string; controller: AbortController } | null>(null);
  const zipRequests = useRef<Map<string, AbortController>>(new Map());
  const rootRef = useRef<HTMLDivElement>(null);
  const statusRef = useRef<HTMLDivElement | null>(null);
  const resultHeading = useRef<HTMLHeadingElement>(null);
  const startHeading = useRef<HTMLHeadingElement>(null);
  const pendingFocus = useRef<FocusTarget | null>(null);
  const lastFocused = useRef<Element | null>(null);

  const selected = selectedEntry(state);
  const status = statusFor(state);
  const selectedZipError = selected ? (zipErrorsById[selected.id] ?? null) : null;
  const effectiveStatus = selectedZipError
    ? { message: exportCopy.zipFailedStatus, tone: 'error' as const, startedAt: null, endedAt: null }
    : status;

  useEffect(() => {
    const anyBusy = state.entries.some((e) => e.status === 'reading' || e.status === 'queued');
    const anyDone = state.entries.some((e) => e.status === 'done');
    const anyError = state.entries.some((e) => e.status === 'error');
    const hasFailure = (anyError && !anyDone) || selectedZipError !== null;
    const activity: AppTabStatus = anyBusy ? 'busy' : hasFailure ? 'error' : anyDone ? 'done' : 'idle';
    onActivityChange?.(activity);
  }, [onActivityChange, state.entries, selectedZipError]);

  // Read the next waiting file once nothing else is being read.
  useEffect(() => {
    if (running.current) return;
    const next = nextQueued(state);
    if (!next) return;
    const controller = new AbortController();
    running.current = { id: next.id, controller };
    const used = settings;
    dispatch({ type: 'start', id: next.id, settings: used, now: Date.now() });
    void readEntry(next, used, controller.signal).then((outcome) => {
      // Free the slot before the state change, so the next file starts right after it.
      if (running.current?.controller === controller) running.current = null;
      if (outcome.type === 'succeed') {
        dispatch({ type: 'succeed', id: next.id, result: outcome.result, now: Date.now() });
      } else if (outcome.type === 'fail') {
        dispatch({ type: 'fail', id: next.id, error: outcome.error, now: Date.now() });
      }
    });
  }, [state, settings]);

  // Stop a read or ZIP download in progress when the tab goes away.
  useEffect(
    () => () => {
      running.current?.controller.abort();
      for (const controller of zipRequests.current.values()) controller.abort();
      zipRequests.current.clear();
    },
    [],
  );

  // A control scrolled into view by focus stays clear of the sticky status
  // line, whose height changes as its text wraps (see ExtractTab.module.css).
  // The same value moves the workspace's sticky bottom row up
  // (Workspace.module.css reads --tab-status-height).
  useLayoutEffect(() => {
    const root = rootRef.current;
    const status = statusRef.current;
    if (!root || !status) return undefined;
    const measure = () => {
      const height = `${status.offsetHeight}px`;
      root.style.setProperty('--extract-status-height', height);
      root.style.setProperty(tabStatusHeight, height);
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(status);
    return () => observer.disconnect();
  }, [selected]);

  // Move focus where the user expects it after a change that removed the
  // focused control; and never leave focus on <body>.
  useLayoutEffect(() => {
    const target = pendingFocus.current;
    if (target !== null) {
      pendingFocus.current = null;
      (target === 'result' ? resultHeading.current : startHeading.current)?.focus();
      return;
    }
    const last = lastFocused.current;
    const active = document.activeElement;
    if (last && !last.isConnected && (active === null || active === document.body)) {
      (resultHeading.current ?? startHeading.current)?.focus();
    }
  });

  const omitEntryKey = <T,>(map: Record<string, T>, id: string): Record<string, T> => {
    if (!(id in map)) return map;
    const next = { ...map };
    delete next[id];
    return next;
  };

  const clearZipError = (id: string) => setZipErrorsById((prev) => omitEntryKey(prev, id));
  const clearZipNotice = (id: string) => setZipNoticesById((prev) => omitEntryKey(prev, id));

  const abortZipSave = (id: string) => {
    const controller = zipRequests.current.get(id);
    if (controller) {
      controller.abort();
      zipRequests.current.delete(id);
    }
    setZipSavingIds((prev) => omitEntryKey(prev, id));
    clearZipError(id);
    clearZipNotice(id);
  };

  const consumedHandoffId = useRef<number | null>(null);
  const addFiles = (files: File[], focus?: FocusTarget, replaceId?: string) => {
    if (files.length === 0) return;
    if (replaceId !== undefined) abortZipSave(replaceId);
    if (focus) pendingFocus.current = focus;
    dispatch({
      type: 'add',
      files: files.map((file) => {
        nextId.current += 1;
        return { id: `file-${nextId.current}`, file, name: file.name, size: file.size, error: checkExtractFile(file) };
      }),
      ...(replaceId !== undefined ? { replaceId } : {}),
    });
  };

  useEffect(() => {
    if (!incomingHandoff || incomingHandoff.id === consumedHandoffId.current) return;
    consumedHandoffId.current = incomingHandoff.id;
    onConsumeHandoff?.(incomingHandoff.id);
    addFiles(incomingHandoff.files, 'result');
  }, [incomingHandoff, onConsumeHandoff]);

  const saveZipForEntry = async (entryId: string, bundleId: string) => {
    if (zipRequests.current.has(entryId)) return;
    const controller = new AbortController();
    zipRequests.current.set(entryId, controller);
    clearZipNotice(entryId);
    clearZipError(entryId);
    setZipSavingIds((prev) => ({ ...prev, [entryId]: true }));
    const outcome = await fetchZip(bundleId, controller.signal);
    if (zipRequests.current.get(entryId) === controller) {
      zipRequests.current.delete(entryId);
    }
    setZipSavingIds((prev) => omitEntryKey(prev, entryId));
    if (outcome.type === 'aborted') return;
    switch (outcome.type) {
      case 'ok':
        saveBlob(outcome.blob, outcome.fileName);
        dispatch({ type: 'zipFetched', id: entryId });
        dispatch({ type: 'exported', id: entryId });
        setZipNoticesById((prev) => ({
          ...prev,
          [entryId]: { text: exportCopy.saveStarted(outcome.fileName), ok: true },
        }));
        return;
      case 'missing':
        dispatch({ type: 'zipMissing', id: entryId });
        setZipNoticesById((prev) => ({
          ...prev,
          [entryId]: { text: exportCopy.zipMissing, ok: false },
        }));
        return;
      case 'failed': {
        const mapped = outcome.status === null ? networkError() : errorFromResponse(outcome.status, '');
        setZipErrorsById((prev) => ({ ...prev, [entryId]: mapped }));
      }
    }
  };

  const removeEntry = (id: string) => {
    if (running.current?.id === id) {
      running.current.controller.abort();
      running.current = null;
    }
    abortZipSave(id);
    pendingFocus.current = state.entries.length > 1 ? 'result' : 'start';
    dispatch({ type: 'remove', id });
  };

  const pagesValid = parsePageSpec(settings.pages).ok;

  const handleHandoffToTab = (targetTab: FileTabId) => {
    const matching = state.entries.filter(
      (entry) =>
        entry.status === 'error' &&
        entry.error?.kind === 'unsupportedFile' &&
        suggestTabForFile(entry, 'extract') === targetTab,
    );
    if (matching.length === 0 || !onHandoffFiles) return;
    const filesToSend = matching.map((entry) =>
      entry.file instanceof File ? entry.file : new File([entry.file], entry.name),
    );
    for (const entry of matching) {
      abortZipSave(entry.id);
      dispatch({ type: 'remove', id: entry.id });
    }
    pendingFocus.current = state.entries.length > matching.length ? 'result' : 'start';
    onHandoffFiles(targetTab, filesToSend);
  };

  const rereadEntry = (id: string) => {
    const target = state.entries.find((entry) => entry.id === id);
    if (!pagesValid && target?.status === 'done') return;
    abortZipSave(id);
    pendingFocus.current = 'result';
    dispatch({ type: 'retry', id });
  };

  const result = selected?.result ?? null;
  const selectedName = selected?.name;
  const body = useMemo(() => {
    if (!result) return null;
    return buildBody({
      markdown: result.markdown,
      tables: result.tables,
      visuals: result.visuals,
      unit: unitForFormat(result.document.format || formatFromName(selectedName ?? '')),
      ...(selectedName !== undefined ? { fileName: selectedName } : {}),
    });
  }, [result, selectedName]);

  const settingsPanel = (
    <SettingsPanel
      settings={settings}
      onChange={setSettings}
      isExpanded={settingsOpen}
      onExpandedChange={setSettingsOpen}
    />
  );

  const rereadOffer =
    selected?.status === 'done' && selected.settings && !sameReadSettings(selected.settings, settings)
      ? { name: selected.name, onReread: () => rereadEntry(selected.id), disabled: !pagesValid }
      : null;

  return (
    <div
      ref={rootRef}
      className={styles.root}
      onFocus={(event) => {
        lastFocused.current = event.target;
      }}
    >
      <StepIndicator current={stepFor(state)} />

      {selected ? (
        <Workspace
          list={
            <FileList
              entries={state.entries}
              selectedId={state.selectedId}
              onSelect={(id) => dispatch({ type: 'select', id })}
              onFiles={(files) => addFiles(files)}
              settings={settingsPanel}
              reread={rereadOffer}
            />
          }
          result={
            <ResultView
              entry={selected}
              body={body}
              view={view}
              onViewChange={setView}
              headingRef={resultHeading}
              onPickOther={(files) => addFiles(files, 'result', selected.id)}
              onHandoff={onHandoffFiles ? handleHandoffToTab : undefined}
              onRemove={() => removeEntry(selected.id)}
              onRetry={() => rereadEntry(selected.id)}
              onExported={() => dispatch({ type: 'exported', id: selected.id })}
            />
          }
          evidence={hasEvidence(selected) ? <EvidencePanel entry={selected} /> : null}
          exportBar={
            selected.status === 'done' && selected.result && body ? (
              <ExportBar
                key={selected.id}
                result={selected.result}
                extractCrops={selected.settings?.extractCrops ?? true}
                includeChunks={selected.settings?.includeChunks ?? true}
                copyText={body.copyText}
                expired={isZipExpired(state, selected)}
                zipSaving={Boolean(zipSavingIds[selected.id])}
                zipError={selectedZipError}
                zipNotice={zipNoticesById[selected.id] ?? null}
                onExported={() => dispatch({ type: 'exported', id: selected.id })}
                onSaveZip={() => void saveZipForEntry(selected.id, selected.result!.bundleId)}
                onClearZipNotice={() => clearZipNotice(selected.id)}
                rereadDisabled={!pagesValid}
                onReread={() => rereadEntry(selected.id)}
              />
            ) : undefined
          }
          status={null}
        />
      ) : (
        <StartScreen headingRef={startHeading} onFiles={(files) => addFiles(files, 'result')} settings={settingsPanel} />
      )}

      {/* One status line for both screens, so its live region stays in place and every change is read out. */}
      <div ref={(node) => { statusRef.current = node; }} className={styles.status} data-tab-status>
        <StatusBar
          message={effectiveStatus.message}
          tone={effectiveStatus.tone}
          startedAt={effectiveStatus.startedAt}
          endedAt={effectiveStatus.endedAt}
        />
      </div>
    </div>
  );
}
