import assert from 'node:assert/strict';
import { test } from 'node:test';
import type { FromWorkerMessage, InitMessage, RequestMessage } from '../../src/demo/protocol.ts';
import {
  ENGINE_BOOT_PY,
  createWorkerCore,
  readEngineResult,
  type PyBytesLike,
  type PyFunctionLike,
  type PyProxyLike,
  type PyodideLike,
} from '../../src/demo/workerCore.ts';

const INIT: InitMessage = {
  type: 'init',
  indexUrl: 'https://site.example/py/pyodide/',
  packages: ['duckdb', 'pydantic'],
  wheelUrls: ['https://site.example/py/autoetl.whl'],
};

function proxy(value: unknown): PyProxyLike & { destroyed: boolean } {
  return {
    destroyed: false,
    toJs() {
      return value;
    },
    destroy() {
      this.destroyed = true;
    },
  };
}

function bytesProxy(bytes: number[]): PyBytesLike & { destroyed: boolean; released: boolean } {
  return {
    destroyed: false,
    released: false,
    toJs() {
      return bytes;
    },
    getBuffer() {
      const owner = this;
      return {
        data: new Uint8Array(bytes),
        release() {
          owner.released = true;
        },
      };
    },
    destroy() {
      this.destroyed = true;
    },
  };
}

/** The tuple `handle` returns: (status, headers, body). */
function engineResult(status: number, headers: Array<[string, string]>, body: number[]) {
  const headersProxy = proxy(headers);
  const body_ = bytesProxy(body);
  const result = proxy([status, headersProxy, body_]);
  return { result, headersProxy, body: body_ };
}

interface FakeRuntime {
  pyodide: PyodideLike;
  loaded: string[][];
  ran: string[];
  calls: unknown[][];
}

function fakeRuntime(handle: (...args: unknown[]) => PyProxyLike): FakeRuntime {
  const runtime: FakeRuntime = {
    loaded: [],
    ran: [],
    calls: [],
    pyodide: {
      async loadPackage(names) {
        runtime.loaded.push(names);
      },
      runPython(code) {
        runtime.ran.push(code);
      },
      globals: {
        get(name) {
          assert.equal(name, 'handle');
          const fn = ((...args: unknown[]) => {
            runtime.calls.push(args);
            return handle(...args);
          }) as PyFunctionLike;
          fn.toJs = () => fn;
          fn.destroy = () => undefined;
          return fn;
        },
      },
    },
  };
  return runtime;
}

function requestMessage(id: number, body = new Uint8Array([7, 8])): RequestMessage {
  return { type: 'request', id, method: 'POST', path: '/api/parse', body: body.slice().buffer, contentType: 'application/json' };
}

async function settle() {
  for (let i = 0; i < 5; i += 1) await new Promise((resolve) => setTimeout(resolve, 0));
}

test('the worker loads Pyodide, the packages and wheels, starts the engine and answers in order', async () => {
  const answers = [engineResult(200, [['Content-Type', 'application/json']], [123, 125]), engineResult(404, [], [])];
  let next = 0;
  const runtime = fakeRuntime(() => answers[next++]!.result);
  const posted: Array<{ message: FromWorkerMessage; transfer?: Transferable[] }> = [];
  let askedFor = '';
  const onMessage = createWorkerCore(
    async (indexUrl) => {
      askedFor = indexUrl;
      return runtime.pyodide;
    },
    (message, transfer) => posted.push({ message, transfer }),
  );

  // Requests sent before the engine is ready wait for it.
  onMessage(requestMessage(1));
  onMessage(INIT);
  onMessage(INIT);
  onMessage(requestMessage(2));
  await settle();

  assert.equal(askedFor, INIT.indexUrl);
  assert.deepEqual(runtime.loaded, [[...INIT.packages, ...INIT.wheelUrls]]);
  assert.deepEqual(runtime.ran, [ENGINE_BOOT_PY]);
  assert.deepEqual(
    posted.slice(0, 4).map((entry) => entry.message.type),
    ['progress', 'progress', 'progress', 'ready'],
  );
  const responses = posted.filter((entry) => entry.message.type === 'response');
  assert.equal(responses.length, 2);
  const first = responses[0]!.message;
  assert.ok(first.type === 'response');
  assert.equal(first.id, 1);
  assert.equal(first.status, 200);
  assert.deepEqual(new Uint8Array(first.body), new Uint8Array([123, 125]));
  assert.equal(responses[0]!.transfer?.[0], first.body);
  assert.equal(responses[1]!.message.type === 'response' && responses[1]!.message.id, 2);

  assert.deepEqual(runtime.calls[0]?.slice(0, 2), ['POST', '/api/parse']);
  assert.deepEqual(runtime.calls[0]?.[2], new Uint8Array([7, 8]));
  assert.ok(answers.every((answer) => answer.result.destroyed && answer.body.destroyed && answer.body.released));
});

test('a load failure is reported once and every request fails with it', async () => {
  const posted: FromWorkerMessage[] = [];
  const onMessage = createWorkerCore(
    async () => {
      throw new Error('x'.repeat(5000));
    },
    (message) => posted.push(message),
  );
  onMessage(INIT);
  onMessage(requestMessage(3));
  await settle();
  const failed = posted.find((message) => message.type === 'failed');
  assert.ok(failed?.type === 'failed');
  assert.ok(failed.message.startsWith('…'));
  assert.equal(failed.message.length, 2001);
  const requestFailed = posted.find((message) => message.type === 'requestFailed');
  assert.deepEqual(requestFailed, { type: 'requestFailed', id: 3, message: failed.message });
});

test('a package Pyodide reports as not loaded stops the engine before it boots', async () => {
  const runtime = fakeRuntime(() => engineResult(200, [], []).result);
  runtime.pyodide.loadPackage = async (names, options) => {
    runtime.loaded.push(names);
    options?.messageCallback?.('Loading duckdb');
    options?.errorCallback?.('The following error occurred while loading duckdb:');
    options?.errorCallback?.('HTTP 503');
  };
  const posted: FromWorkerMessage[] = [];
  const onMessage = createWorkerCore(async () => runtime.pyodide, (message) => posted.push(message));
  onMessage(INIT);
  onMessage(requestMessage(4));
  await settle();
  assert.deepEqual(runtime.ran, []);
  assert.equal(posted.filter((message) => message.type === 'ready').length, 0);
  const message = 'The following error occurred while loading duckdb:\nHTTP 503';
  assert.deepEqual(
    posted.filter((entry) => entry.type === 'failed'),
    [{ type: 'failed', message }],
  );
  assert.deepEqual(posted.at(-1), { type: 'requestFailed', id: 4, message });
});

test('a Python error fails only its request; any other error stops the engine', async () => {
  let mode: 'python' | 'fatal' = 'python';
  const runtime = fakeRuntime(() => {
    const error = new Error(mode === 'python' ? 'Traceback: ValueError' : 'memory access out of bounds');
    if (mode === 'python') error.name = 'PythonError';
    throw error;
  });
  const posted: FromWorkerMessage[] = [];
  const onMessage = createWorkerCore(async () => runtime.pyodide, (message) => posted.push(message));
  onMessage(INIT);
  onMessage(requestMessage(1));
  await settle();
  assert.deepEqual(posted.at(-1), { type: 'requestFailed', id: 1, message: 'Traceback: ValueError' });
  assert.equal(posted.filter((message) => message.type === 'failed').length, 0);

  mode = 'fatal';
  onMessage(requestMessage(2));
  onMessage(requestMessage(3));
  await settle();
  assert.deepEqual(
    posted.slice(-3).map((message) => message.type),
    ['requestFailed', 'failed', 'requestFailed'],
  );
  assert.equal(runtime.calls.length, 2);
});

test('readEngineResult copies the body and frees every proxy', () => {
  const { result, headersProxy, body } = engineResult(201, [['X-Test', '1']], [1, 2, 3]);
  const response = readEngineResult(result);
  assert.deepEqual(response, { status: 201, headers: [['X-Test', '1']], body: new Uint8Array([1, 2, 3]) });
  assert.ok(headersProxy.destroyed && body.destroyed && body.released);
});

test('the boot code runs the in-process engine from autoetl.ui.inprocess', () => {
  assert.match(ENGINE_BOOT_PY, /from autoetl\.ui\.inprocess import InProcessUiApp/);
  assert.match(ENGINE_BOOT_PY, /def handle\(method, path, body, content_type\):/);
});
