/**
 * The page's side of the engine worker: sends requests, matches the answers
 * to them, and tracks whether the engine is loading, ready or failed.
 */
import type {
  EngineRequest,
  EngineResponse,
  FromWorkerMessage,
  InitMessage,
  LoadPhase,
  ToWorkerMessage,
} from './protocol.ts';

export type EngineStatus =
  | { state: 'loading'; phase: LoadPhase | 'start' }
  | { state: 'ready' }
  | { state: 'failed'; message: string };

/** The parts of a `Worker` the client uses. */
export interface WorkerLike {
  postMessage(message: ToWorkerMessage, transfer: Transferable[]): void;
  addEventListener(type: 'message', listener: (event: MessageEvent<FromWorkerMessage>) => void): void;
  addEventListener(type: 'error', listener: (event: ErrorEvent) => void): void;
  terminate(): void;
}

export interface EngineClient {
  /** Sends the worker what to load. Only the first call counts. */
  start(init: InitMessage): void;
  /** Marks the engine failed, for a problem found before the worker could start. Stops the worker. */
  fail(message: string): void;
  /** Answers one request; rejects once the engine has failed. */
  request(request: EngineRequest): Promise<EngineResponse>;
  status(): EngineStatus;
  /** Calls `listener` on every status change; returns the unsubscribe function. */
  subscribe(listener: (status: EngineStatus) => void): () => void;
}

interface Pending {
  resolve: (response: EngineResponse) => void;
  reject: (error: Error) => void;
}

export function createEngineClient(worker: WorkerLike): EngineClient {
  let current: EngineStatus = { state: 'loading', phase: 'start' };
  let started = false;
  let nextId = 1;
  const pending = new Map<number, Pending>();
  const listeners = new Set<(status: EngineStatus) => void>();

  const setStatus = (status: EngineStatus) => {
    current = status;
    for (const listener of listeners) listener(status);
  };

  const fail = (message: string) => {
    if (current.state === 'failed') return;
    setStatus({ state: 'failed', message });
    for (const entry of pending.values()) entry.reject(new Error(message));
    pending.clear();
    // A failed engine is never used again. Stopping the worker drops the requests,
    // and the file bytes in them, that it may still hold.
    worker.terminate();
  };

  worker.addEventListener('message', (event) => {
    const message = event.data;
    switch (message.type) {
      case 'progress':
        if (current.state === 'loading') setStatus({ state: 'loading', phase: message.phase });
        return;
      case 'ready':
        if (current.state === 'loading') setStatus({ state: 'ready' });
        return;
      case 'failed':
        fail(message.message);
        return;
      case 'response': {
        const entry = pending.get(message.id);
        pending.delete(message.id);
        entry?.resolve({ status: message.status, headers: message.headers, body: new Uint8Array(message.body) });
        return;
      }
      case 'requestFailed': {
        const entry = pending.get(message.id);
        pending.delete(message.id);
        entry?.reject(new Error(message.message));
        return;
      }
    }
  });
  worker.addEventListener('error', (event) => {
    fail(event.message || 'worker error');
  });

  return {
    start(init) {
      if (started || current.state === 'failed') return;
      started = true;
      worker.postMessage(init, []);
    },
    fail,
    request(request) {
      if (current.state === 'failed') return Promise.reject(new Error(current.message));
      const id = nextId;
      nextId += 1;
      // A copy that owns its whole buffer, so the buffer can be handed to the worker.
      const body = request.body.slice();
      return new Promise<EngineResponse>((resolve, reject) => {
        pending.set(id, { resolve, reject });
        worker.postMessage(
          {
            type: 'request',
            id,
            method: request.method,
            path: request.path,
            body: body.buffer,
            contentType: request.contentType,
          },
          [body.buffer],
        );
      });
    },
    status: () => current,
    subscribe(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
  };
}
