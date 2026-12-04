/**
 * The demo's engine worker. It loads Pyodide from the demo site's own
 * py/pyodide/ folder (see manifest.ts) and hands every message to
 * workerCore.ts. main.tsx builds it in (`?worker&inline`) and starts it from
 * a blob, so it runs under the page's Content-Security-Policy and cannot
 * connect to any other site.
 */
import type { FromWorkerMessage, ToWorkerMessage } from './protocol.ts';
import { createWorkerCore, type PyodideLike } from './workerCore.ts';

interface WorkerScope {
  postMessage(message: FromWorkerMessage, transfer: Transferable[]): void;
  addEventListener(type: 'message', listener: (event: MessageEvent<ToWorkerMessage>) => void): void;
}

interface PyodideModule {
  loadPyodide(options: { indexURL: string }): Promise<PyodideLike>;
}

const scope = self as unknown as WorkerScope;

async function loadPyodide(indexUrl: string): Promise<PyodideLike> {
  const module = (await import(/* @vite-ignore */ `${indexUrl}pyodide.mjs`)) as PyodideModule;
  return module.loadPyodide({ indexURL: indexUrl });
}

const onMessage = createWorkerCore(loadPyodide, (message, transfer = []) => scope.postMessage(message, transfer));
scope.addEventListener('message', (event) => onMessage(event.data));
