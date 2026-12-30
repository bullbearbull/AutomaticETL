import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createEngineClient, type EngineStatus, type WorkerLike } from '../../src/demo/engineClient.ts';
import { readManifest } from '../../src/demo/manifest.ts';
import type { FromWorkerMessage, InitMessage, ToWorkerMessage } from '../../src/demo/protocol.ts';
import { loadSampleFiles, samplesBySet, sampleSets, sampleTabOf } from '../../src/demo/samples.ts';

class FakeWorker implements WorkerLike {
  readonly sent: Array<{ message: ToWorkerMessage; transfer: Transferable[] }> = [];
  terminated = 0;
  private readonly messageListeners: Array<(event: MessageEvent<FromWorkerMessage>) => void> = [];
  private readonly errorListeners: Array<(event: ErrorEvent) => void> = [];

  postMessage(message: ToWorkerMessage, transfer: Transferable[]): void {
    this.sent.push({ message, transfer });
  }

  addEventListener(type: 'message', listener: (event: MessageEvent<FromWorkerMessage>) => void): void;
  addEventListener(type: 'error', listener: (event: ErrorEvent) => void): void;
  addEventListener(
    type: 'message' | 'error',
    listener: ((event: MessageEvent<FromWorkerMessage>) => void) | ((event: ErrorEvent) => void),
  ): void {
    if (type === 'message') this.messageListeners.push(listener as (event: MessageEvent<FromWorkerMessage>) => void);
    else this.errorListeners.push(listener as (event: ErrorEvent) => void);
  }

  reply(message: FromWorkerMessage): void {
    for (const listener of this.messageListeners) listener({ data: message } as MessageEvent<FromWorkerMessage>);
  }

  crash(message: string): void {
    for (const listener of this.errorListeners) listener({ message } as ErrorEvent);
  }

  terminate(): void {
    this.terminated += 1;
  }
}

const INIT: InitMessage = {
  type: 'init',
  indexUrl: 'https://site.example/py/pyodide/',
  packages: ['duckdb'],
  wheelUrls: ['https://site.example/py/autoetl.whl'],
};

function request(path = '/api/doctor') {
  return { method: 'GET', path, body: new Uint8Array([1, 2, 3]).subarray(1), contentType: '' };
}

test('the client starts the worker once and follows its progress to ready', () => {
  const worker = new FakeWorker();
  const client = createEngineClient(worker);
  const seen: EngineStatus[] = [];
  const unsubscribe = client.subscribe((status) => seen.push(status));
  assert.deepEqual(client.status(), { state: 'loading', phase: 'start' });

  client.start(INIT);
  client.start(INIT);
  assert.equal(worker.sent.length, 1);
  assert.deepEqual(worker.sent[0]?.message, INIT);

  worker.reply({ type: 'progress', phase: 'packages' });
  worker.reply({ type: 'ready' });
  worker.reply({ type: 'progress', phase: 'engine' });
  assert.deepEqual(seen, [{ state: 'loading', phase: 'packages' }, { state: 'ready' }]);
  unsubscribe();
  worker.reply({ type: 'failed', message: 'later' });
  assert.equal(seen.length, 2);
});

test('requests carry their own buffer and get their matching answers', async () => {
  const worker = new FakeWorker();
  const client = createEngineClient(worker);
  const first = client.request(request('/api/a'));
  const second = client.request(request('/api/b'));
  const [sentA, sentB] = worker.sent.map((entry) => entry.message);
  assert.equal(sentA?.type, 'request');
  assert.equal(sentB?.type, 'request');
  if (sentA?.type !== 'request' || sentB?.type !== 'request') return;
  assert.deepEqual(new Uint8Array(sentA.body), new Uint8Array([2, 3]));
  assert.equal(worker.sent[0]?.transfer[0], sentA.body);

  worker.reply({ type: 'response', id: sentB.id, status: 404, headers: [], body: new ArrayBuffer(0) });
  worker.reply({ type: 'requestFailed', id: sentA.id, message: 'broken' });
  worker.reply({ type: 'response', id: 999, status: 200, headers: [], body: new ArrayBuffer(0) });
  assert.equal((await second).status, 404);
  await assert.rejects(first, { message: 'broken' });
});

test('a failed engine rejects waiting and new requests and ignores a later start', async () => {
  const worker = new FakeWorker();
  const client = createEngineClient(worker);
  const waiting = client.request(request());
  worker.reply({ type: 'failed', message: 'no network' });
  await assert.rejects(waiting, { message: 'no network' });
  await assert.rejects(client.request(request()), { message: 'no network' });
  assert.deepEqual(client.status(), { state: 'failed', message: 'no network' });
  assert.equal(worker.terminated, 1);

  client.start(INIT);
  worker.reply({ type: 'ready' });
  assert.equal(client.status().state, 'failed');
  assert.equal(worker.sent.filter((entry) => entry.message.type === 'init').length, 0);
});

test('a worker error and an early fail() both mark the engine failed and stop the worker, once', async () => {
  const crashed = new FakeWorker();
  const client = createEngineClient(crashed);
  crashed.crash('');
  assert.deepEqual(client.status(), { state: 'failed', message: 'worker error' });
  crashed.crash('second');
  assert.deepEqual(client.status(), { state: 'failed', message: 'worker error' });
  assert.equal(crashed.terminated, 1);

  // A request sent before the manifest failed: the worker holds it until it is stopped.
  const unstarted = new FakeWorker();
  const other = createEngineClient(unstarted);
  const waiting = other.request(request('/api/upload'));
  other.fail('manifest missing');
  await assert.rejects(waiting, { message: 'manifest missing' });
  assert.deepEqual(other.status(), { state: 'failed', message: 'manifest missing' });
  assert.equal(unstarted.terminated, 1);
});

test('readManifest resolves the wheels and Pyodide next to the manifest', () => {
  const files = readManifest(
    {
      wheels: ['automaticetl-0.2.0-py3-none-any.whl', 'pypdf-7.1.1-py3-none-any.whl'],
      packages: ['duckdb', 'charset-normalizer'],
    },
    'https://example.github.io/AutomaticETL/py/manifest.json',
  );
  assert.deepEqual(files, {
    indexUrl: 'https://example.github.io/AutomaticETL/py/pyodide/',
    packages: ['duckdb', 'charset-normalizer'],
    wheelUrls: [
      'https://example.github.io/AutomaticETL/py/automaticetl-0.2.0-py3-none-any.whl',
      'https://example.github.io/AutomaticETL/py/pypdf-7.1.1-py3-none-any.whl',
    ],
  });
});

test('readManifest refuses missing lists and names that are not plain', () => {
  const base = 'https://example.github.io/py/manifest.json';
  const packages = ['duckdb'];
  const wheels = ['a-1-py3-none-any.whl'];
  assert.throws(() => readManifest({ wheels: [], packages }, base), /no wheel list/);
  assert.throws(() => readManifest(null, base), /no package list/);
  assert.throws(() => readManifest({ wheels }, base), /no package list/);
  assert.throws(() => readManifest({ wheels: ['../evil.whl'], packages }, base), /bad wheel name/);
  assert.throws(() => readManifest({ wheels: ['https://evil.example/x.whl'], packages }, base), /bad wheel name/);
  assert.throws(() => readManifest({ wheels: [3], packages }, base), /bad wheel name/);
  assert.throws(() => readManifest({ wheels, packages: ['https://evil.example/x'] }, base), /bad package name/);
  assert.throws(() => readManifest({ wheels, packages: ['-x'] }, base), /bad package name/);
});

test('every sample button has files and a tab, and loadSampleFiles names them for the tab', async () => {
  for (const set of sampleSets) assert.ok(samplesBySet[set].length > 0);
  assert.deepEqual(
    sampleSets.map((set) => sampleTabOf[set]),
    ['extract', 'extract', 'database', 'search'],
  );
  assert.deepEqual(
    samplesBySet.scan.map((sample) => [sample.path, sample.type]),
    [['support-report-scan.pdf', 'application/pdf']],
  );
  const asked: string[] = [];
  const fetchImpl = (async (input: RequestInfo | URL) => {
    asked.push(String(input));
    return new Response('a,b\n1,2\n');
  }) as typeof fetch;
  const files = await loadSampleFiles(samplesBySet.database, 'https://example.github.io/AutomaticETL/', fetchImpl);
  assert.deepEqual(
    files.map((file) => file.name),
    ['지점.csv', '고객.csv', '주문.csv'],
  );
  assert.equal(files[0]?.type, 'text/csv');
  assert.equal(asked[0], 'https://example.github.io/AutomaticETL/samples/branches.csv');

  const missing = (async () => new Response('', { status: 404 })) as typeof fetch;
  await assert.rejects(loadSampleFiles(samplesBySet.extract, 'https://example.github.io/', missing), {
    status: 404,
    detail: 'HTTP 404 · support-report.pdf',
  });

  const practice = await loadSampleFiles(samplesBySet.database, 'http://127.0.0.1:8765/next/', fetchImpl, '예제_');
  assert.deepEqual(
    practice.map((file) => file.name),
    ['예제_지점.csv', '예제_고객.csv', '예제_주문.csv'],
  );
  assert.equal(asked.at(-1), 'http://127.0.0.1:8765/next/samples/orders.csv');
});
