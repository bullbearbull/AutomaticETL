import { useCallback, useEffect, useRef, useState } from 'react';
import { isAbortError, toAppError, type AppError } from '../../lib/errors.ts';
import { fetchFolder, type FolderView } from './api.ts';

const EVERY_MS = 2000;

export interface FolderModel {
  /** Null until the first answer. */
  view: FolderView | null;
  /** The folder could not be read; the last view stays on the screen. */
  loadError: AppError | null;
  /** The last thing the user asked for could not be done. */
  actionError: AppError | null;
  /** True while something the user asked for runs. */
  acting: boolean;
  /**
   * Runs one request for the folder on the screen and shows the folder it
   * answers with. Resolves to whether it worked.
   */
  run: (action: (folder: string) => Promise<FolderView>) => Promise<boolean>;
  refresh: () => void;
}

/**
 * Keeps the folder on the screen up to date: asks the server every two
 * seconds while the tab is open. An answer that was asked for before the user
 * did something is dropped, so a list never jumps back.
 */
export function useFolder(isActive: boolean): FolderModel {
  const [view, setView] = useState<FolderView | null>(null);
  const [loadError, setLoadError] = useState<AppError | null>(null);
  const [actionError, setActionError] = useState<AppError | null>(null);
  const [acting, setActing] = useState(false);
  const [round, setRound] = useState(0);
  const changes = useRef(0);

  useEffect(() => {
    if (!isActive) return undefined;
    const controller = new AbortController();
    let timer: number | undefined;
    const ask = async () => {
      const before = changes.current;
      try {
        const next = await fetchFolder({ signal: controller.signal });
        if (before === changes.current) setView(next);
        setLoadError(null);
      } catch (error) {
        if (controller.signal.aborted || isAbortError(error)) return;
        setLoadError(toAppError(error));
      }
      if (!controller.signal.aborted) timer = window.setTimeout(() => void ask(), EVERY_MS);
    };
    void ask();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [isActive, round]);

  const shown = view?.folder ?? '';
  const run = useCallback(
    async (action: (folder: string) => Promise<FolderView>) => {
      changes.current += 1;
      setActing(true);
      setActionError(null);
      try {
        setView(await action(shown));
        return true;
      } catch (error) {
        setActionError(toAppError(error));
        return false;
      } finally {
        changes.current += 1;
        setActing(false);
      }
    },
    [shown],
  );

  const refresh = useCallback(() => setRound((current) => current + 1), []);

  return { view, loadError, actionError, acting, run, refresh };
}
