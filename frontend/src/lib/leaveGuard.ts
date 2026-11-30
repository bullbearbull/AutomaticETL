/**
 * The browser's leave confirmation. A tab reports what it holds that a
 * refresh or a closed tab would discard: results and loaded files. App then
 * attaches `confirmLeaving` to the window's `beforeunload` while any tab
 * holds something, so a reload or close asks first, and removes it when
 * nothing is held.
 */
import type { ExtractState } from '../features/extract/state.ts';
import type { DatabaseState } from '../features/database/state.ts';
import type { SearchState } from '../features/search/state.ts';

/** The page's own leave confirmation: no text of ours, whatever `returnValue` becomes. */
export function confirmLeaving(event: BeforeUnloadEvent): void {
  event.preventDefault();
  // Older browsers show the confirmation only when this is set; the browser
  // writes its own text, whatever the page puts here.
  event.returnValue = '';
}

/** True when the extract tab has a file in its list or a result on screen. */
export function extractHolds(state: ExtractState): boolean {
  return state.entries.length > 0;
}

/** True when the database tab has a file or an analysis result. */
export function databaseHolds(state: DatabaseState): boolean {
  return state.files.length > 0 || state.analysis !== null;
}

/** True when the search tab has a document or a built index. */
export function searchHolds(state: SearchState): boolean {
  return state.files.length > 0 || state.index !== null;
}
