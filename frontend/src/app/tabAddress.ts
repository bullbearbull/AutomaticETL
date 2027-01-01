import { appCopy, tabIds, tabLabels, type TabId } from '../copy/common.ts';

/**
 * The server sends the old per-tab addresses (/next/database and the like) to
 * /next/#<tab>, so the first tab comes from that fragment. Anything else opens
 * the first of `tabs`, the tabs this page shows.
 */
export function tabFromHash(hash: string, tabs: readonly TabId[] = tabIds): TabId {
  const slug = hash.replace(/^#/, '');
  return tabs.find((id) => id === slug) ?? tabs[0] ?? 'extract';
}

/** The fragment that names a tab, for example "#database". */
export function hashForTab(id: TabId): string {
  return `#${id}`;
}

/** The window title for a tab, for example "설정 · AutoETL". */
export function titleForTab(id: TabId): string {
  return appCopy.tabTitle(tabLabels[id]);
}
