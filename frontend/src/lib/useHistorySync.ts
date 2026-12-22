import { useEffect, useRef, useState } from 'react';
import { storedVersionIds } from './historyApi.ts';
import { HISTORY_CHANGED_EVENT } from './historyPolicy.ts';
import {
  changeCameFrom,
  createHistorySync,
  type HistorySync,
  type HistorySyncWork,
} from './historySync.ts';
import type { FileTabId } from './tabFormats.ts';

/**
 * Connects a tab to the shared file history (`historySync.ts`): a change
 * another tab announced reads the list again, and every stored version shown
 * in `files` is remembered, so one the user takes off stays off. `work` is
 * read from the latest render.
 */
export function useHistorySync<T>(
  tab: FileTabId,
  files: ReadonlyArray<{ serverVersionId?: string }>,
  work: HistorySyncWork<T>,
): HistorySync {
  const latest = useRef(work);
  latest.current = work;
  const [sync] = useState(() =>
    createHistorySync<T>(tab, {
      ask: () => latest.current.ask(),
      apply: (answer) => latest.current.apply(answer),
      isBusy: () => latest.current.isBusy(),
    }),
  );
  useEffect(() => {
    sync.met(storedVersionIds(files));
  }, [sync, files]);
  useEffect(() => {
    const onChanged = (event: Event) => {
      if (!changeCameFrom(event, tab)) sync.reread();
    };
    window.addEventListener(HISTORY_CHANGED_EVENT, onChanged);
    return () => window.removeEventListener(HISTORY_CHANGED_EVENT, onChanged);
  }, [sync, tab]);
  return sync;
}
