import { useCallback, useEffect, useRef, useState } from 'react';
import { appCopy, buttonCopy, tabIds, tabLabels, type TabId } from '../copy/common.ts';
import type { AppError } from '../lib/errors.ts';
import { confirmLeaving } from '../lib/leaveGuard.ts';
import {
  checkHandoffCapacity,
  combineHandoffFiles,
  consumePendingHandoff,
  enqueueHandoff,
  hasPendingTabHandoffs,
  isFileTabId,
  isValidSingleFileForTab,
  type FileTabId,
  type TabHandoff,
  type UploadFileMeta,
} from '../lib/tabFormats.ts';
import { clearTabMemory } from '../lib/tabMemory.ts';
import {
  AppTabs,
  Button,
  ErrorNotice,
  StatusBar,
  TrustBadge,
  type AppTabItem,
  type AppTabStatus,
} from '../components/index.ts';
import styles from './App.module.css';
import { TabContent, type TabSource } from './TabContent.tsx';
import { hashForTab, tabFromHash, titleForTab } from './tabAddress.ts';

/**
 * Each tab is a lazy entry with a unique file name, so the build writes its
 * code to its own assets/<Name>Tab.js and .css. Shared code stays in index.
 * `file` is that name; TabContent uses it to ask for the files again.
 */
const tabSources: Record<TabId, TabSource> = {
  folder: { file: 'FolderTab', load: () => import('../features/folder/FolderTab.tsx') },
  extract: { file: 'ExtractTab', load: () => import('../features/extract/ExtractTab.tsx') },
  database: { file: 'DatabaseTab', load: () => import('../features/database/DatabaseTab.tsx') },
  search: { file: 'SearchTab', load: () => import('../features/search/SearchTab.tsx') },
  settings: { file: 'SettingsTab', load: () => import('../features/settings/SettingsTab.tsx') },
};

function TabLoading() {
  return <StatusBar message={appCopy.loadingTab} tone="busy" />;
}

/**
 * A file dropped outside a drop zone would make the browser open it in
 * place of the app, and every result would be lost. Drop zones handle
 * their own events first (React listens on the root element) and cancel
 * them, so only drops nobody took reach the window.
 */
function blockStrayFileDrop(event: DragEvent) {
  if (event.defaultPrevented || !event.dataTransfer) return;
  if (!Array.from(event.dataTransfer.types).includes('Files')) return;
  event.preventDefault();
  if (event.type === 'dragover') event.dataTransfer.dropEffect = 'none';
}

export interface AppProps {
  /** The tabs this page shows, in order. The in-browser demo has no folder to look at. */
  tabs?: readonly TabId[];
}

export function App({ tabs = tabIds }: Readonly<AppProps>) {
  // The fragment names the tab. The server sends the old per-tab addresses
  // (/next/database) to /next/#<tab>; a missing or unknown fragment opens the
  // first tab.
  const [selected, setSelected] = useState<TabId>(() => tabFromHash(window.location.hash, tabs));
  // Set while the tab is about to change because the address did (back, forward
  // or the address bar). The effect then leaves the address alone: that address
  // already brought the user here, so writing a new entry would make one back
  // press land on the same tab again.
  const fromAddress = useRef(false);
  // The tabs that hold a result or a file. While any does, a reload or close
  // asks the browser's own leave confirmation first.
  const [holding, setHolding] = useState<ReadonlySet<TabId>>(() => new Set());
  const [activities, setActivities] = useState<Record<TabId, AppTabStatus>>({
    folder: 'idle',
    extract: 'idle',
    database: 'idle',
    search: 'idle',
    settings: 'idle',
  });
  const reportHolds = useCallback((id: TabId, holds: boolean) => {
    setHolding((current) => {
      if (current.has(id) === holds) return current;
      const next = new Set(current);
      if (holds) next.add(id);
      else next.delete(id);
      return next;
    });
  }, []);
  const reportActivity = useCallback((id: TabId, activity: AppTabStatus) => {
    setActivities((current) => (current[id] === activity ? current : { ...current, [id]: activity }));
  }, []);
  const handoffSeq = useRef(0);
  const [pendingHandoffs, setPendingHandoffs] = useState<Partial<Record<FileTabId, TabHandoff>>>({});
  const pendingHandoffsRef = useRef<Partial<Record<FileTabId, TabHandoff>>>({});
  const uploadFilesRef = useRef<Partial<Record<FileTabId, ReadonlyArray<UploadFileMeta>>>>({});
  const [handoffBlockedNotice, setHandoffBlockedNotice] = useState<AppError | null>(null);
  const reportUploadFiles = useCallback((id: FileTabId, files: ReadonlyArray<UploadFileMeta>) => {
    uploadFilesRef.current = { ...uploadFilesRef.current, [id]: files };
  }, []);
  const handleHandoffFiles = useCallback((targetTab: FileTabId, files: File[]): boolean => {
    if (files.length === 0) return false;
    const existing = uploadFilesRef.current[targetTab] ?? [];
    const queued = (pendingHandoffsRef.current[targetTab]?.files ?? []).filter((file) =>
      isValidSingleFileForTab(file, targetTab),
    );
    const existingAndPending = combineHandoffFiles(targetTab, existing, queued);
    const capacityError = checkHandoffCapacity(targetTab, existingAndPending, files);
    if (capacityError) {
      setHandoffBlockedNotice(capacityError);
      return false;
    }
    setHandoffBlockedNotice(null);
    handoffSeq.current += 1;
    const id = handoffSeq.current;
    const nextPending = enqueueHandoff(pendingHandoffsRef.current, targetTab, files, id);
    pendingHandoffsRef.current = nextPending;
    setPendingHandoffs(nextPending);
    fromAddress.current = false;
    setSelected(targetTab);
    return true;
  }, []);
  const handleConsumeHandoff = useCallback((tabId: FileTabId, handoffId: number) => {
    const next = consumePendingHandoff(pendingHandoffsRef.current, tabId, handoffId);
    if (next === pendingHandoffsRef.current) return;
    pendingHandoffsRef.current = next;
    setPendingHandoffs(next);
  }, []);
  const [memoryResetVersion, setMemoryResetVersion] = useState(0);
  const handleClearTabMemory = useCallback((): boolean => {
    const cleared = clearTabMemory();
    setMemoryResetVersion((version) => version + 1);
    return cleared;
  }, []);

  const hasPendingHandoffs = hasPendingTabHandoffs(pendingHandoffs);

  useEffect(() => {
    if (holding.size === 0 && !hasPendingHandoffs) return undefined;
    window.addEventListener('beforeunload', confirmLeaving);
    return () => window.removeEventListener('beforeunload', confirmLeaving);
  }, [holding, hasPendingHandoffs]);

  useEffect(() => {
    window.addEventListener('dragover', blockStrayFileDrop);
    window.addEventListener('drop', blockStrayFileDrop);
    return () => {
      window.removeEventListener('dragover', blockStrayFileDrop);
      window.removeEventListener('drop', blockStrayFileDrop);
    };
  }, []);

  // Keep the address and the window title in step with the tab, once the first
  // load has settled the address to the tab it opens.
  const addressSettled = useRef(false);
  useEffect(() => {
    document.title = titleForTab(selected);
    setHandoffBlockedNotice(null);
  }, [selected]);

  // A click on a tab adds one history entry, so the back button returns to the
  // previous tab. An address change that already selected the tab only needs
  // the address repaired: it must not add an entry on top of the one the
  // browser is restoring.
  useEffect(() => {
    const wanted = hashForTab(selected);
    if (!addressSettled.current) {
      addressSettled.current = true;
      if (window.location.hash !== wanted) history.replaceState(history.state, '', wanted);
      return;
    }
    if (fromAddress.current) {
      fromAddress.current = false;
      if (window.location.hash !== wanted) history.replaceState(history.state, '', wanted);
      return;
    }
    if (window.location.hash !== wanted) history.pushState(null, '', wanted);
  }, [selected]);

  const selectTab = (id: TabId) => {
    // A click is not an address change, even if an earlier one left the flag on.
    fromAddress.current = false;
    setSelected(id);
  };

  useEffect(() => {
    const followAddress = () => {
      const id = tabFromHash(window.location.hash, tabs);
      setSelected((current) => {
        if (current === id) {
          // The address names the tab already open, so the effect does not run;
          // repair the address here and leave no flag for the next click.
          const wanted = hashForTab(id);
          if (window.location.hash !== wanted) history.replaceState(history.state, '', wanted);
          return current;
        }
        fromAddress.current = true;
        return id;
      });
    };
    window.addEventListener('popstate', followAddress);
    window.addEventListener('hashchange', followAddress);
    return () => {
      window.removeEventListener('popstate', followAddress);
      window.removeEventListener('hashchange', followAddress);
    };
  }, [tabs]);

  const items: AppTabItem<TabId>[] = tabs.map((id) => ({
    id,
    label: tabLabels[id],
    placement: id === 'settings' ? 'end' : 'start',
    ...(id !== 'settings' ? { status: activities[id] } : {}),
    panel: (
      <TabContent
        source={tabSources[id]}
        fallback={<TabLoading />}
        onHoldsChange={(holds) => reportHolds(id, holds)}
        onActivityChange={(activity) => reportActivity(id, activity)}
        onHandoffFiles={handleHandoffFiles}
        incomingHandoff={isFileTabId(id) ? (pendingHandoffs[id] ?? null) : null}
        onConsumeHandoff={
          isFileTabId(id) ? (handoffId) => handleConsumeHandoff(id, handoffId) : undefined
        }
        memoryResetVersion={memoryResetVersion}
        onClearTabMemory={id === 'settings' ? handleClearTabMemory : undefined}
        isActive={selected === id}
        onUploadFilesChange={
          isFileTabId(id) ? (files) => reportUploadFiles(id, files) : undefined
        }
      />
    ),
  }));

  return (
    <div className={styles.shell}>
      <header className={styles.topBar}>
        <h1 className={styles.appName}>{appCopy.name}</h1>
        <TrustBadge />
      </header>
      <main className={styles.main}>
        {handoffBlockedNotice ? (
          <div className={styles.handoffNotice}>
            <ErrorNotice
              error={handoffBlockedNotice}
              actions={
                <Button onPress={() => setHandoffBlockedNotice(null)}>{buttonCopy.close}</Button>
              }
            />
          </div>
        ) : null}
        <AppTabs label={appCopy.tabListLabel} items={items} selectedId={selected} onSelectionChange={selectTab} />
      </main>
    </div>
  );
}
