import assert from 'node:assert/strict';
import { test } from 'node:test';
import { adjustForDemo, apiPathOf, createDemoFetch, toResponse, type Engine } from '../../src/demo/bridge.ts';
import { demoCopy } from '../../src/demo/copy.ts';
import type { EngineRequest, EngineResponse } from '../../src/demo/protocol.ts';

const ORIGIN = 'https://example.github.io';

function jsonAnswer(status: number, body: unknown): EngineResponse {
  return {
    status,
    headers: [['Content-Type', 'application/json; charset=utf-8']],
    body: new TextEncoder().encode(JSON.stringify(body)),
  };
}

function recordingEngine(answer: EngineResponse) {
  const seen: EngineRequest[] = [];
  const engine: Engine = async (request) => {
    seen.push(request);
    return answer;
  };
  return { engine, seen };
}

const unusedFetch = (async () => {
  throw new Error('the network must not be used');
}) as typeof fetch;

test('apiPathOf picks only this page’s /api/ requests', () => {
  assert.equal(apiPathOf('/api/doctor', ORIGIN), '/api/doctor');
  assert.equal(apiPathOf('/api/download/abc?x=1', ORIGIN), '/api/download/abc?x=1');
  assert.equal(apiPathOf('samples/a.pdf', ORIGIN), null);
  assert.equal(apiPathOf('/apix', ORIGIN), null);
  assert.equal(apiPathOf(new URL('/api/parse?a=b', ORIGIN), ORIGIN), '/api/parse?a=b');
  assert.equal(apiPathOf(new URL('/api/parse', 'https://other.example'), ORIGIN), null);
  assert.equal(apiPathOf(new Request(`${ORIGIN}/api/doctor`), ORIGIN), '/api/doctor');
  assert.equal(apiPathOf(new Request(`${ORIGIN}/assets/a.js`), ORIGIN), null);
});

test('other requests go to the real fetch unchanged', async () => {
  let seen: unknown;
  const realFetch = (async (input: RequestInfo | URL) => {
    seen = input;
    return new Response('ok');
  }) as typeof fetch;
  const demoFetch = createDemoFetch(recordingEngine(jsonAnswer(200, {})).engine, realFetch, ORIGIN);
  const response = await demoFetch('py/manifest.json');
  assert.equal(await response.text(), 'ok');
  assert.equal(seen, 'py/manifest.json');
});

test('a JSON POST reaches the engine with its bytes and content type', async () => {
  const { engine, seen } = recordingEngine(jsonAnswer(200, { bundle_id: 'b1' }));
  const demoFetch = createDemoFetch(engine, unusedFetch, ORIGIN);
  const response = await demoFetch('/api/parse', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ filename: '예시.pdf' }),
  });
  assert.equal(response.status, 200);
  assert.deepEqual(await response.json(), { bundle_id: 'b1' });
  assert.equal(seen.length, 1);
  assert.equal(seen[0]?.method, 'POST');
  assert.equal(seen[0]?.path, '/api/parse');
  assert.equal(seen[0]?.contentType, 'application/json');
  assert.deepEqual(JSON.parse(new TextDecoder().decode(seen[0]?.body)), { filename: '예시.pdf' });
});

test('a GET has an empty body, and a string body without a type is text/plain as fetch sends it', async () => {
  const { engine, seen } = recordingEngine(jsonAnswer(200, {}));
  const demoFetch = createDemoFetch(engine, unusedFetch, ORIGIN);
  await demoFetch('/api/doctor');
  await demoFetch('/api/parse', { method: 'POST', body: 'x' });
  assert.equal(seen[0]?.method, 'GET');
  assert.equal(seen[0]?.body.byteLength, 0);
  assert.equal(seen[1]?.contentType, 'text/plain;charset=UTF-8');
});

test('binary answers keep their bytes and headers', async () => {
  const zip = new Uint8Array([0x50, 0x4b, 3, 4, 0, 255]);
  const { engine } = recordingEngine({
    status: 200,
    headers: [
      ['Content-Type', 'application/zip'],
      ['Content-Disposition', 'attachment; filename="autoetl_bundle.zip"'],
    ],
    body: zip,
  });
  const response = await createDemoFetch(engine, unusedFetch, ORIGIN)('/api/download/b1');
  assert.equal(response.headers.get('content-type'), 'application/zip');
  assert.match(response.headers.get('content-disposition') ?? '', /autoetl_bundle\.zip/);
  assert.deepEqual(new Uint8Array(await response.arrayBuffer()), zip);
});

test('an engine that cannot answer becomes a 503 with the reason', async () => {
  const engine: Engine = async () => {
    throw new Error('Pyodide failed');
  };
  const response = await createDemoFetch(engine, unusedFetch, ORIGIN)('/api/doctor');
  assert.equal(response.status, 503);
  assert.deepEqual(await response.json(), { error: demoCopy.engineUnavailable('Pyodide failed') });
});

test('an aborted request rejects with AbortError, before or while the engine works', async () => {
  const { engine, seen } = recordingEngine(jsonAnswer(200, {}));
  const demoFetch = createDemoFetch(engine, unusedFetch, ORIGIN);
  const early = new AbortController();
  early.abort();
  await assert.rejects(demoFetch('/api/doctor', { signal: early.signal }), { name: 'AbortError' });
  assert.equal(seen.length, 0);

  let release: (() => void) | undefined;
  const slow: Engine = () =>
    new Promise((resolve) => {
      release = () => resolve(jsonAnswer(200, {}));
    });
  const late = new AbortController();
  const pending = createDemoFetch(slow, unusedFetch, ORIGIN)('/api/doctor', { signal: late.signal });
  await new Promise((resolve) => setTimeout(resolve, 0));
  late.abort();
  await assert.rejects(pending, { name: 'AbortError' });
  release?.();
});

test('a failure after the caller aborted still rejects with the abort reason', async () => {
  const controller = new AbortController();
  const engine: Engine = async () => {
    controller.abort();
    throw new Error('gone');
  };
  await assert.rejects(createDemoFetch(engine, unusedFetch, ORIGIN)('/api/doctor', { signal: controller.signal }), {
    name: 'AbortError',
  });
});

test('the HWP reader error becomes the demo explanation', () => {
  const hwp = adjustForDemo(jsonAnswer(422, { error: 'rhwp 네이티브 런타임을 로드할 수 없다: No module named rhwp' }));
  assert.equal(hwp.status, 422);
  assert.deepEqual(JSON.parse(new TextDecoder().decode(hwp.body)), { error: demoCopy.hwpUnsupported });

  const other = jsonAnswer(422, { error: '유효한 OLE2(MS-CFB) 바이너리 문서가 아니다: a.doc' });
  assert.equal(adjustForDemo(other), other);
  const ok = jsonAnswer(200, { error: 'rhwp' });
  assert.equal(adjustForDemo(ok), ok);
  const notJson = { status: 500, headers: [], body: new TextEncoder().encode('rhwp crash') } satisfies EngineResponse;
  assert.equal(adjustForDemo(notJson), notJson);
  const notString = jsonAnswer(500, { error: { rhwp: true } });
  assert.equal(adjustForDemo(notString), notString);
});

test('toResponse drops the body where HTTP allows none and refuses impossible statuses', async () => {
  const empty = toResponse({ status: 204, headers: [], body: new Uint8Array([1]) });
  assert.equal(empty.status, 204);
  assert.equal(await empty.text(), '');
  const odd = toResponse({ status: 99, headers: [], body: new Uint8Array() });
  assert.equal(odd.status, 502);
});
