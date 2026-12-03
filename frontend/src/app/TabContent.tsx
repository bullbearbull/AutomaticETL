import { Component, lazy, Suspense, useEffect, useRef, useState, type ComponentType, type ReactNode } from 'react';
import { tabErrorCopy } from '../copy/common.ts';
import { Button, ErrorNotice, type AppTabStatus } from '../components/index.ts';
import type { FileTabId, TabHandoff, UploadFileMeta } from '../lib/tabFormats.ts';

type TabModule = { default: ComponentType<TabProps> };

export interface TabProps {
  /** Shared by every tab module; only the three tabs with results report. */
  onHoldsChange?: (holds: boolean) => void;
  /** Activity indicator reported to the tab bar when this tab sits in the background. */
  onActivityChange?: (activity: AppTabStatus) => void;
  /** Sends files that belong to another tab and switches to that tab; returns false when blocked. */
  onHandoffFiles?: (targetTab: FileTabId, files: File[]) => boolean;
  /** Files queued for this tab after clicking a handoff button on another tab. */
  incomingHandoff?: TabHandoff | null;
  /** Marks `handoffId` as received so the tab does not re-ingest it on re-render. */
  onConsumeHandoff?: (handoffId: number) => void;
  /** Incremented whenever remembered tab settings are cleared in Settings. */
  memoryResetVersion?: number;
  /** Clears remembered tab settings across tabs (passed to the Settings tab). */
  onClearTabMemory?: () => boolean;
  /** True when this tab is the currently selected active tab. */
  isActive?: boolean;
  /** Reports currently loaded file names/sizes for capacity pre-checks before handoff. */
  onUploadFilesChange?: (files: ReadonlyArray<UploadFileMeta>) => void;
}

/** One tab's entry module and the name of its files in the build. */
export interface TabSource {
  /** For example `() => import('…/ExtractTab.tsx')`. */
  load: () => Promise<TabModule>;
  /** The build writes the tab to assets/<file>.js and assets/<file>.css, for example `ExtractTab`. */
  file: string;
}

interface TabErrorBoundaryProps {
  onRetry: () => void;
  /**
   * Called when this boundary swaps the tab for the error notice. The tab
   * then unmounts, so whatever it last reported no longer describes the
   * screen and its leave confirmation must go.
   */
  onError: () => void;
  children: ReactNode;
}

interface TabErrorBoundaryState {
  error: Error | null;
}

/**
 * Catches a tab's failed load or render error, so only that panel shows a
 * notice. Without it React would unmount the whole app, and the other tabs
 * would lose their results.
 */
class TabErrorBoundary extends Component<TabErrorBoundaryProps, TabErrorBoundaryState> {
  override state: TabErrorBoundaryState = { error: null };

  static getDerivedStateFromError(error: unknown): TabErrorBoundaryState {
    return { error: error instanceof Error ? error : new Error(String(error)) };
  }

  override componentDidCatch(): void {
    this.props.onError();
  }

  override render() {
    const { error } = this.state;
    if (error === null) return this.props.children;
    return (
      <ErrorNotice
        error={{ ...tabErrorCopy.notice, detail: error.message }}
        actions={
          <Button variant="primary" onPress={this.props.onRetry}>
            {tabErrorCopy.retry}
          </Button>
        }
      />
    );
  }
}

/**
 * Asks for a tab's files again after a failure. Browsers without retriable
 * module loading (Safari, Chrome before 156, Firefox before 155) answer a
 * module URL that failed with the same failure for as long as the page is
 * open, and Vite's loader does not ask for a stylesheet a second time. So
 * both files are asked for under a new URL (`?retry=<n>`; the server ignores
 * the query). In development the files have other names, so the loader just
 * runs again.
 */
function loadAgain({ load, file }: TabSource, attempt: number): Promise<TabModule> {
  if (import.meta.env.DEV) return load();
  const query = `?retry=${attempt}`;
  // In the build this code is in assets/index.js, next to the tab files.
  const assets = import.meta.url;
  return reloadFailedStylesheet(new URL(`${file}.css`, assets).href, query).then(
    () => import(/* @vite-ignore */ new URL(`${file}.js${query}`, assets).href) as Promise<TabModule>,
  );
}

/**
 * Whether a stylesheet link did not load. After a failed load Chrome keeps a
 * sheet whose rules cannot be read (reading them throws), and other browsers
 * may keep no sheet. An empty sheet counts too, because Vite writes a tab
 * stylesheet only when the tab has styles.
 */
function didNotLoad(link: HTMLLinkElement): boolean {
  try {
    return (link.sheet?.cssRules.length ?? 0) === 0;
  } catch {
    return true;
  }
}

/** If the stylesheet at `href` did not load, adds it again under a new URL and waits for it. */
function reloadFailedStylesheet(href: string, query: string): Promise<void> {
  const failed = Array.from(document.querySelectorAll<HTMLLinkElement>('link[rel="stylesheet"]')).filter(
    (link) => link.href === href && didNotLoad(link),
  );
  if (failed.length === 0) return Promise.resolve();
  return new Promise((resolve, reject) => {
    const link = document.createElement('link');
    link.rel = 'stylesheet';
    link.href = `${href}${query}`;
    link.addEventListener(
      'load',
      () => {
        for (const old of failed) old.remove();
        resolve();
      },
      { once: true },
    );
    link.addEventListener(
      'error',
      () => {
        link.remove();
        reject(new Error(`Unable to load CSS from ${link.href}`));
      },
      { once: true },
    );
    document.head.append(link);
  });
}

export interface TabContentProps {
  source: TabSource;
  /** Shown while the tab's file is loading. */
  fallback: ReactNode;
  /** Told whether the tab holds a result or a file the user would lose by leaving. */
  onHoldsChange?: (holds: boolean) => void;
  /** Told the tab's current activity (`idle` | `busy` | `done` | `error`). */
  onActivityChange?: (activity: AppTabStatus) => void;
  /** Sends unsupported files to another file tab; returns false when blocked. */
  onHandoffFiles?: (targetTab: FileTabId, files: File[]) => boolean;
  /** Files sent to this tab by a handoff action. */
  incomingHandoff?: TabHandoff | null;
  /** Clears an incoming handoff once consumed. */
  onConsumeHandoff?: (handoffId: number) => void;
  /** Incremented whenever remembered tab settings are cleared in Settings. */
  memoryResetVersion?: number;
  /** Clears remembered tab settings across tabs (passed to Settings tab). */
  onClearTabMemory?: () => boolean;
  /** True when this tab is currently selected. */
  isActive?: boolean;
  /** Reports currently held upload file metadata for capacity pre-checks before handoff. */
  onUploadFilesChange?: (files: ReadonlyArray<UploadFileMeta>) => void;
}

/**
 * The tab's screen, numbered by `generation`. A tab stays mounted while
 * another tab is selected, so when it unmounts, it failed or [다시 불러오기]
 * replaced it, and its last report no longer describes the screen. Then it
 * reports that it holds nothing. That cleanup runs exactly once, only on a
 * real unmount: a screen that suspends before committing never runs an
 * effect, and the tab above it reports again once it renders.
 *
 * The callback is read through a ref, so the cleanup effect depends on
 * nothing. `App` passes a new function every render, and a cleanup that
 * re-ran for it would send `false` on each render, which makes `App` render
 * again: an endless loop. A fresh callback identity must not send `false`.
 */
function ReportingScreen({
  Screen,
  onHoldsChange,
  onActivityChange,
  onHandoffFiles,
  incomingHandoff,
  onConsumeHandoff,
  memoryResetVersion,
  onClearTabMemory,
  isActive,
  onUploadFilesChange,
}: Readonly<{
  Screen: ComponentType<TabProps>;
  onHoldsChange: TabContentProps['onHoldsChange'];
  onActivityChange: TabContentProps['onActivityChange'];
  onHandoffFiles: TabContentProps['onHandoffFiles'];
  incomingHandoff: TabContentProps['incomingHandoff'];
  onConsumeHandoff: TabContentProps['onConsumeHandoff'];
  memoryResetVersion: TabContentProps['memoryResetVersion'];
  onClearTabMemory: TabContentProps['onClearTabMemory'];
  isActive: TabContentProps['isActive'];
  onUploadFilesChange: TabContentProps['onUploadFilesChange'];
}>) {
  const latest = useRef(onHoldsChange);
  useEffect(() => {
    latest.current = onHoldsChange;
  });
  useEffect(() => () => latest.current?.(false), []);

  const latestActivity = useRef(onActivityChange);
  useEffect(() => {
    latestActivity.current = onActivityChange;
  });
  useEffect(() => () => latestActivity.current?.('idle'), []);

  const latestUploadFiles = useRef(onUploadFilesChange);
  useEffect(() => {
    latestUploadFiles.current = onUploadFilesChange;
  });
  useEffect(() => () => latestUploadFiles.current?.([]), []);

  return (
    <Screen
      onHoldsChange={onHoldsChange}
      onActivityChange={onActivityChange}
      onHandoffFiles={onHandoffFiles}
      incomingHandoff={incomingHandoff}
      onConsumeHandoff={onConsumeHandoff}
      memoryResetVersion={memoryResetVersion}
      onClearTabMemory={onClearTabMemory}
      isActive={isActive}
      onUploadFilesChange={onUploadFilesChange}
    />
  );
}

/**
 * One tab's screen, loaded the first time the tab opens. A lazy component
 * that failed stays failed in React, so [다시 불러오기] makes a new one, which
 * asks for the files again, inside a new boundary.
 */
export function TabContent({
  source,
  fallback,
  onHoldsChange,
  onActivityChange,
  onHandoffFiles,
  incomingHandoff,
  onConsumeHandoff,
  memoryResetVersion,
  onClearTabMemory,
  isActive,
  onUploadFilesChange,
}: Readonly<TabContentProps>) {
  const [attempt, setAttempt] = useState(0);
  const [Screen, setScreen] = useState(() => lazy(source.load));
  // Numbers the tab components. A tab stays mounted while the tab moves to
  // the background, so a screen that unmounts does so because it failed or
  // because [다시 불러오기] replaced it: either way its report is stale.
  const [generation, setGeneration] = useState(0);
  // The tab reported what it holds, and a screen that unmounts clears it.
  const reportNoHolds = () => onHoldsChange?.(false);
  const reportReset = () => {
    reportNoHolds();
    onActivityChange?.('idle');
    onUploadFilesChange?.([]);
  };

  const retry = () => {
    const next = attempt + 1;
    setScreen(() => lazy(() => loadAgain(source, next)));
    setAttempt(next);
    setGeneration((current) => current + 1);
  };

  return (
    <TabErrorBoundary key={attempt} onRetry={retry} onError={reportReset}>
      <Suspense fallback={fallback}>
        <ReportingScreen
          key={generation}
          Screen={Screen}
          onHoldsChange={onHoldsChange}
          onActivityChange={onActivityChange}
          onHandoffFiles={onHandoffFiles}
          incomingHandoff={incomingHandoff}
          onConsumeHandoff={onConsumeHandoff}
          memoryResetVersion={memoryResetVersion}
          onClearTabMemory={onClearTabMemory}
          isActive={isActive}
          onUploadFilesChange={onUploadFilesChange}
        />
      </Suspense>
    </TabErrorBoundary>
  );
}
