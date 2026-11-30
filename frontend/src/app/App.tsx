import { useEffect, useRef, useState } from 'react';
import { appCopy, tabIds, tabLabels, type TabId } from '../copy/common.ts';
import { AppTabs, StatusBar, TrustBadge, type AppTabItem } from '../components/index.ts';
import styles from './App.module.css';
import { TabContent, type TabSource } from './TabContent.tsx';
import { hashForTab, tabFromHash, titleForTab } from './tabAddress.ts';

/**
 * Each tab is a lazy entry with a unique file name, so the build writes its
 * code to its own assets/<Name>Tab.js and .css. Shared code stays in index.
 * `file` is that name; TabContent uses it to ask for the files again.
 */
const tabSources: Record<TabId, TabSource> = {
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

export function App() {
  // The fragment names the tab. The server sends the old per-tab addresses
  // (/next/database) to /next/#<tab>; a missing or unknown fragment opens the
  // extract tab.
  const [selected, setSelected] = useState<TabId>(() => tabFromHash(window.location.hash));
  // The fragment this app last wrote or read, or null before the first load is
  // settled. The first run repairs a missing or unknown fragment in place;
  // later runs only add an entry when the address names another tab.
  const lastHash = useRef<string | null>(null);

  useEffect(() => {
    window.addEventListener('dragover', blockStrayFileDrop);
    window.addEventListener('drop', blockStrayFileDrop);
    return () => {
      window.removeEventListener('dragover', blockStrayFileDrop);
      window.removeEventListener('drop', blockStrayFileDrop);
    };
  }, []);

  // Keep the address and the window title in step with the tab. A first load
  // that arrived without a usable fragment adopts the extract tab's fragment
  // without adding a history entry; a tab picked later gets an entry of its own,
  // so the back button returns to the previous tab. Fragment changes that come
  // from back/forward or from the address bar only select the tab; they never
  // write the address again, or one back press could add a new entry.
  useEffect(() => {
    if (lastHash.current === null) {
      lastHash.current = window.location.hash;
      if (window.location.hash !== hashForTab(selected)) {
        history.replaceState(history.state, '', hashForTab(selected));
      }
    } else if (window.location.hash !== hashForTab(selected)) {
      history.pushState(null, '', hashForTab(selected));
    }
    lastHash.current = window.location.hash;
    document.title = titleForTab(selected);
  }, [selected]);

  useEffect(() => {
    const followAddress = () => {
      const id = tabFromHash(window.location.hash);
      // Set before the state change so the effect above leaves the address alone.
      lastHash.current = window.location.hash;
      setSelected(id);
      // A history change that points at the tab already open changes no state,
      // so set the title here too.
      document.title = titleForTab(id);
    };
    window.addEventListener('popstate', followAddress);
    window.addEventListener('hashchange', followAddress);
    return () => {
      window.removeEventListener('popstate', followAddress);
      window.removeEventListener('hashchange', followAddress);
    };
  }, []);

  const items: AppTabItem<TabId>[] = tabIds.map((id) => ({
    id,
    label: tabLabels[id],
    placement: id === 'settings' ? 'end' : 'start',
    panel: <TabContent source={tabSources[id]} fallback={<TabLoading />} />,
  }));

  return (
    <div className={styles.shell}>
      <header className={styles.topBar}>
        <h1 className={styles.appName}>{appCopy.name}</h1>
        <TrustBadge />
      </header>
      <main className={styles.main}>
        <AppTabs label={appCopy.tabListLabel} items={items} selectedId={selected} onSelectionChange={setSelected} />
      </main>
    </div>
  );
}
