/**
 * What the demo's engine worker does, apart from loading Pyodide itself
 * (worker.ts): install the engine, then answer requests one at a time with
 * the same request handler `autoetl ui` uses (autoetl.ui.inprocess).
 */
import type {
  EngineResponse,
  FromWorkerMessage,
  InitMessage,
  RequestMessage,
  ToWorkerMessage,
} from './protocol.ts';

/** The parts of a Pyodide proxy for a Python object that the worker uses. */
export interface PyProxyLike {
  toJs(options?: { depth?: number }): unknown;
  destroy(): void;
}

/** A proxy for a Python `bytes`. */
export interface PyBytesLike extends PyProxyLike {
  getBuffer(type?: string): { data: Uint8Array; release(): void };
}

/** A proxy for a Python function. */
export type PyFunctionLike = ((...args: unknown[]) => PyProxyLike) & PyProxyLike;

/** The parts of the Pyodide API that the worker uses. */
export interface PyodideLike {
  loadPackage(
    names: string[],
    options?: { messageCallback?: (message: string) => void; errorCallback?: (message: string) => void },
  ): Promise<unknown>;
  runPython(code: string): unknown;
  globals: { get(name: string): unknown };
}

export type LoadPyodide = (indexUrl: string) => Promise<PyodideLike>;
export type Post = (message: FromWorkerMessage, transfer?: Transferable[]) => void;

/** Run once the wheels are installed: one engine for this page, kept until it closes. */
export const ENGINE_BOOT_PY = `
from autoetl.ui.inprocess import InProcessUiApp

_engine = InProcessUiApp()


def handle(method, path, body, content_type):
    response = _engine.handle(method, path, body.to_bytes(), content_type)
    return response.status, [[name, value] for name, value in response.headers], response.body
`;

/** Longest error text passed on; Python tracebacks end with the useful line. */
const MAX_MESSAGE_LENGTH = 2000;

/** Returns the worker's message handler. */
export function createWorkerCore(loadPyodide: LoadPyodide, post: Post): (message: ToWorkerMessage) => void {
  let handle: PyFunctionLike | null = null;
  let failure: string | null = null;
  let started = false;
  let settle: (() => void) | null = null;
  const ready = new Promise<void>((resolve) => {
    settle = resolve;
  });
  // Requests run one after another, in the order they arrived.
  let queue: Promise<void> = Promise.resolve();

  const fail = (message: string) => {
    if (failure !== null) return;
    failure = message;
    post({ type: 'failed', message });
    settle?.();
  };

  const start = async (init: InitMessage) => {
    try {
      post({ type: 'progress', phase: 'runtime' });
      const pyodide = await loadPyodide(init.indexUrl);
      post({ type: 'progress', phase: 'packages' });
      // Without a callback Pyodide prints every package it loads to the console.
      // A package that fails to download or install does not reject the promise:
      // Pyodide only reports it to errorCallback, so collect those and stop here.
      const loadErrors: string[] = [];
      await pyodide.loadPackage([...init.packages, ...init.wheelUrls], {
        messageCallback: () => undefined,
        errorCallback: (message) => loadErrors.push(message),
      });
      if (loadErrors.length > 0) throw new Error(loadErrors.join('\n'));
      post({ type: 'progress', phase: 'engine' });
      pyodide.runPython(ENGINE_BOOT_PY);
      handle = pyodide.globals.get('handle') as PyFunctionLike;
      post({ type: 'ready' });
      settle?.();
    } catch (error) {
      fail(describe(error));
    }
  };

  const serve = async (request: RequestMessage) => {
    await ready;
    if (handle === null) {
      post({ type: 'requestFailed', id: request.id, message: failure ?? '' });
      return;
    }
    let result: PyProxyLike | null = null;
    try {
      result = handle(request.method, request.path, new Uint8Array(request.body), request.contentType);
      const response = readEngineResult(result);
      const buffer = response.body.buffer;
      post({ type: 'response', id: request.id, status: response.status, headers: response.headers, body: buffer }, [
        buffer,
      ]);
    } catch (error) {
      const message = describe(error);
      post({ type: 'requestFailed', id: request.id, message });
      // The handler answers errors in the engine itself with a 500. Anything
      // else that is not a Python error means Python itself stopped.
      if (!isPythonError(error)) {
        handle = null;
        fail(message);
      }
    } finally {
      result?.destroy();
    }
  };

  return (message: ToWorkerMessage) => {
    if (message.type === 'init') {
      if (!started) {
        started = true;
        void start(message);
      }
      return;
    }
    queue = queue.then(() => serve(message));
  };
}

/** Reads `(status, [[name, value], ...], body)` from the Python `handle` function. */
export function readEngineResult(result: PyProxyLike): EngineResponse {
  const [status, headersProxy, bodyProxy] = result.toJs({ depth: 1 }) as [number, PyProxyLike, PyBytesLike];
  try {
    const headers = headersProxy.toJs() as Array<[string, string]>;
    const view = bodyProxy.getBuffer('u8');
    try {
      // A copy: the view points into Python's memory, which is freed below.
      return { status, headers, body: view.data.slice() };
    } finally {
      view.release();
    }
  } finally {
    headersProxy.destroy();
    bodyProxy.destroy();
  }
}

function isPythonError(error: unknown): boolean {
  return error instanceof Error && error.name === 'PythonError';
}

function describe(error: unknown): string {
  const text = error instanceof Error ? error.message : String(error);
  return text.length > MAX_MESSAGE_LENGTH ? `…${text.slice(-MAX_MESSAGE_LENGTH)}` : text;
}
