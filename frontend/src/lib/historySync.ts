/**
 * Keeps the open tabs in step with the one file history on this PC. The DB,
 * search and extract tabs stay mounted together and read the same stored
 * versions, so a change one of them makes (a file stored, a Set pressed) and a
 * delete in the settings tab are announced, and the other tabs read the list
 * again.
 *
 * Everything here runs without a DOM: the tab passes in how it reads the list
 * and what it does with the answer (`useHistorySync` connects the browser
 * event).
 */
import { nameKey } from './fileHistory.ts';
import type { HistoryListing } from './historyApi.ts';
import { HISTORY_CHANGED_EVENT } from './historyPolicy.ts';
import type { FileTabId } from './tabFormats.ts';

type EventTargetLike = { dispatchEvent: (event: Event) => boolean };

/**
 * Tells the open tabs that the stored history changed. `source` is the tab
 * that changed it and already shows the change, so that tab skips the event;
 * the settings tab passes none, and every tab reads the list. A page without
 * `window` (a unit test without a target) does nothing.
 */
export function announceHistoryChanged(
  options: { source?: FileTabId; target?: EventTargetLike | null } = {},
): void {
  const target = options.target === undefined ? globalThis.window : options.target;
  if (!target) return;
  const detail = options.source === undefined ? null : { source: options.source };
  try {
    target.dispatchEvent(new CustomEvent(HISTORY_CHANGED_EVENT, { detail }));
  } catch {
    // No listener is fine: a tab that opens later reads the history itself.
  }
}

/** True when `event` says `tab` itself made the change. */
export function changeCameFrom(event: Event, tab: FileTabId): boolean {
  if (!(event instanceof CustomEvent)) return false;
  const detail: unknown = event.detail;
  return typeof detail === 'object' && detail !== null && 'source' in detail && detail.source === tab;
}

/** How one tab reads the stored list and shows it. */
export interface HistorySyncWork<T> {
  /** Reads the stored list, with whatever `apply` needs from the moment it was asked for. */
  ask: () => Promise<T>;
  /** Shows the answer. */
  apply: (answer: T) => void;
  /** True while the tab runs something a new list would throw away; the read then waits. */
  isBusy: () => boolean;
}

export interface HistorySync {
  /** Reads the list now, or once the tab is free. Only the last read is shown. */
  reread: () => void;
  /** Starts the read that waited, if the tab is free now. */
  resume: () => void;
  /**
   * Runs one save of the tab's own files. `run` reports each version the
   * server stored. Until the run ends, a list may already hold a version whose
   * file on screen does not know its stored id yet, so reads wait for the end;
   * then the other tabs hear about the new versions.
   */
  whileSaving: (run: (stored: (versionId: string) => void) => Promise<void>) => Promise<void>;
  /** The server answered a Set press of this tab: the other tabs hear about it. */
  pinAnswered: (name: string, versionId: string | null) => void;
  /** This tab read the pins back after a press that was not applied as sent. */
  pinsRead: (listing: HistoryListing) => void;
  /**
   * Notes versions the user has met here: on screen, or left out with a
   * notice. Once off the screen they stay off (`forScreen`).
   */
  met: (versionIds: Iterable<string>) => void;
  /**
   * The part of a stored list this screen takes. A version the user took off
   * the screen does not come back because another tab changed something,
   * unless that tab pinned it meanwhile: then the name's baseline is that
   * version everywhere.
   */
  forScreen: (listing: HistoryListing, onScreen: ReadonlySet<string>) => HistoryListing;
}

export function createHistorySync<T>(
  source: FileTabId,
  work: HistorySyncWork<T>,
  announce: (options: { source: FileTabId }) => void = announceHistoryChanged,
): HistorySync {
  let turn = 0;
  let asking = false;
  let waiting = false;
  let saves = 0;
  const metIds = new Set<string>();
  /** Name key → the version the server last reported as pinned. */
  const serverPins = new Map<string, string>();

  const start = () => {
    waiting = false;
    asking = true;
    turn += 1;
    const mine = turn;
    void work.ask().then(
      (answer) => {
        if (mine !== turn) return;
        asking = false;
        if (work.isBusy()) waiting = true;
        else work.apply(answer);
      },
      () => {
        // The screen keeps what it shows; the next change or reopen reads the list.
        if (mine === turn) asking = false;
      },
    );
  };
  const resume = () => {
    if (waiting && saves === 0 && !work.isBusy()) start();
  };
  const reread = () => {
    waiting = true;
    resume();
  };
  const notePin = (name: string, versionId: string | null) => {
    if (versionId === null) serverPins.delete(nameKey(name));
    else serverPins.set(nameKey(name), versionId);
  };

  return {
    reread,
    resume,
    whileSaving: async (run) => {
      saves += 1;
      if (asking) {
        // The answer on its way may or may not hold the file being stored.
        turn += 1;
        asking = false;
        waiting = true;
      }
      let changed = false;
      try {
        await run((versionId) => {
          changed = true;
          metIds.add(versionId);
        });
      } finally {
        saves -= 1;
        if (changed) announce({ source });
        resume();
      }
    },
    pinAnswered: (name, versionId) => {
      notePin(name, versionId);
      announce({ source });
    },
    pinsRead: (listing) => {
      for (const group of listing.names) notePin(group.name, group.pinned);
      announce({ source });
    },
    met: (versionIds) => {
      for (const id of versionIds) metIds.add(id);
    },
    forScreen: (listing, onScreen) => ({
      ...listing,
      names: listing.names.flatMap((group) => {
        const pinnedNow = group.pinned !== null && serverPins.get(nameKey(group.name)) !== group.pinned;
        notePin(group.name, group.pinned);
        const versions = group.versions.filter(
          ({ versionId }) =>
            onScreen.has(versionId) ||
            !metIds.has(versionId) ||
            (pinnedNow && versionId === group.pinned),
        );
        if (versions.length === 0) return [];
        const pinTaken = versions.some(({ versionId }) => versionId === group.pinned);
        return [{ ...group, versions, pinned: pinTaken ? group.pinned : null }];
      }),
    }),
  };
}
