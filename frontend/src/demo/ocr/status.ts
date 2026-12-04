/** What the demo's scan reading is doing, for the demo strip to show. */
import type { Backend } from './engine.ts';

export type OcrStatus =
  | { state: 'idle' }
  /** Loading the runtime and models; `megabytes` is the first-time download, when known. */
  | { state: 'preparing'; backend: Backend; megabytes: number | null }
  /** Reading area `done + 1` of `total`. */
  | { state: 'reading'; backend: Backend; done: number; total: number };

export interface OcrStatusStore {
  get(): OcrStatus;
  set(status: OcrStatus): void;
  /** Calls `listener` on every change; returns the call that stops it. */
  subscribe(listener: (status: OcrStatus) => void): () => void;
}

export function createOcrStatus(): OcrStatusStore {
  let current: OcrStatus = { state: 'idle' };
  const listeners = new Set<(status: OcrStatus) => void>();
  return {
    get: () => current,
    set(status) {
      current = status;
      for (const listener of listeners) listener(status);
    },
    subscribe(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
  };
}
