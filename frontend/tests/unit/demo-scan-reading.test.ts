/**
 * The demo's scan reading, page side: which areas of a parse result are read
 * (src/demo/ocr/targets.ts), the download size shown (files.ts), the reader
 * that picks WebGPU or the CPU (reader.ts) and the engine wrapper that asks
 * the engine again with the text (src/demo/scanReading.ts).
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import type { Engine } from '../../src/demo/bridge.ts';
import { demoCopy } from '../../src/demo/copy.ts';
import type { Backend, PageImage } from '../../src/demo/ocr/engine.ts';
import { downloadMegabytes } from '../../src/demo/ocr/files.ts';
import { createScanReader, type ScanReader, type TextReader } from '../../src/demo/ocr/reader.ts';
import { createOcrStatus, type OcrStatus } from '../../src/demo/ocr/status.ts';
import { MAX_SCAN_REGIONS, scanTargets, type ScanTarget } from '../../src/demo/ocr/targets.ts';
import type { EngineRequest, EngineResponse } from '../../src/demo/protocol.ts';
import { SCAN_TEXT_SOURCE, withScanReading } from '../../src/demo/scanReading.ts';

const PNG_URL = 'data:image/png;base64,iVBORw0KGgo=';

function visual(regionId: string, page: number, kind: string, strategy: string, image: string | null = null) {
  return {
    region_id: regionId,
    page,
    element_kind: kind,
    recommended_strategy: strategy,
    image_data_url: image,
  };
}

function region(regionId: string, box: [number, number, number, number]) {
  const [x0, top, x1, bottom] = box;
  return { region_id: regionId, bbox: { norm_x0: x0, norm_top: top, norm_x1: x1, norm_bottom: bottom } };
}

function parseResult(format: string, visuals: unknown[], regions: unknown[] = []) {
  return {
    document: { format },
    routing_plan: { pages: [{ page: 1, regions }] },
    visuals,
    markdown: '# 결과',
    warnings: ['원래 경고'],
  };
}

// ---------------------------------------------------------------------------
// targets.ts
// ---------------------------------------------------------------------------

test('scanTargets picks scanned pages and OCR images, with where to find each', () => {
  const plan = scanTargets(
    parseResult(
      'pdf',
      [
        visual('p001_v01', 1, 'scanned_page', 'embedded_image_ocr'),
        visual('p002_v01', 2, 'figure_image', 'vlm_region', PNG_URL),
        visual('p002_v02', 2, 'figure_image', 'embedded_image_ocr', PNG_URL),
        visual('p003_v01', 3, 'scanned_page', 'vlm_full_page'),
        visual('p004_v01', 4, 'figure_image', 'embedded_image_ocr'),
      ],
      [region('p002_v02', [0.1, 0.2, 0.5, 0.6]), region('p003_v01', [0.5, 0.5, 0.4, 0.9])],
    ),
  );
  assert.equal(plan.isPdf, true);
  assert.equal(plan.skipped, 0);
  assert.equal(plan.unreadable, 1, 'p004_v01 needs reading but has nothing to read from');
  assert.deepEqual(plan.targets, [
    // A scanned page without a routing box is the whole page.
    { regionId: 'p001_v01', page: 1, box: { x0: 0, top: 0, x1: 1, bottom: 1 }, imageDataUrl: null },
    { regionId: 'p002_v02', page: 2, box: { x0: 0.1, top: 0.2, x1: 0.5, bottom: 0.6 }, imageDataUrl: PNG_URL },
    // An empty routing box falls back to the whole scanned page.
    { regionId: 'p003_v01', page: 3, box: { x0: 0, top: 0, x1: 1, bottom: 1 }, imageDataUrl: null },
    // p004_v01 has neither a box nor an image, so it cannot be read; the chart (vlm_region) is not OCR.
  ]);
});

test('scanTargets needs the cut-out image outside PDFs and skips odd entries', () => {
  const plan = scanTargets(
    parseResult('docx', [
      visual('img_1', 1, 'figure_image', 'embedded_image_ocr', PNG_URL),
      visual('img_2', 1, 'figure_image', 'embedded_image_ocr'),
      visual('img 3', 1, 'figure_image', 'embedded_image_ocr', PNG_URL),
      visual('img_4', 0, 'figure_image', 'embedded_image_ocr', PNG_URL),
      visual('img_5', 1.5, 'figure_image', 'embedded_image_ocr', PNG_URL),
      visual('img_6', 1, 'figure_image', 'embedded_image_ocr', 'data:text/html;base64,PGI+'),
      'not an object',
    ]),
  );
  assert.equal(plan.isPdf, false);
  assert.deepEqual(
    plan.targets.map((target) => target.regionId),
    ['img_1'],
  );
  // img_2 came without an image (the engine leaves out large ones) and img_6 is not an image.
  assert.equal(plan.unreadable, 2);
});

test('scanTargets reads at most MAX_SCAN_REGIONS areas and counts the rest', () => {
  const many = Array.from({ length: MAX_SCAN_REGIONS + 3 }, (_, i) =>
    visual(`p${String(i + 1).padStart(3, '0')}_v01`, i + 1, 'scanned_page', 'embedded_image_ocr'),
  );
  const plan = scanTargets(parseResult('pdf', many));
  assert.equal(plan.targets.length, MAX_SCAN_REGIONS);
  assert.equal(plan.skipped, 3);
  assert.equal(plan.unreadable, 0);
  assert.deepEqual(scanTargets(null), { targets: [], skipped: 0, unreadable: 0, isPdf: false });
  assert.deepEqual(scanTargets({ visuals: 'x', routing_plan: { pages: [null, { regions: [null] }] } }).targets, []);
});

// ---------------------------------------------------------------------------
// files.ts
// ---------------------------------------------------------------------------

test('downloadMegabytes adds up what a backend downloads the first time', () => {
  const files = {
    'ort/ort.min.mjs': 400_000,
    'ort/ort-wasm-simd-threaded.jsep.mjs': 50_000,
    'ort/ort-wasm-simd-threaded.jsep.wasm': 29_500_000,
    'ort/ort.wasm.min.mjs': 50_000,
    'ort/ort-wasm-simd-threaded.mjs': 25_000,
    'ort/ort-wasm-simd-threaded.wasm': 14_800_000,
    'models/det.onnx': 4_800_000,
    'models/rec_korean.onnx': 13_400_000,
    'models/rec_korean_dict.json': 80_000,
    'pdfjs/pdf.min.mjs': 470_000,
    'pdfjs/pdf.worker.min.mjs': 1_270_000,
  };
  assert.equal(downloadMegabytes({ files }, 'webgpu', false), 49);
  assert.equal(downloadMegabytes({ files }, 'cpu', false), 34);
  assert.equal(downloadMegabytes({ files }, 'cpu', true), 35);
  assert.equal(downloadMegabytes({ files: { ...files, 'models/det.onnx': 'big' } }, 'cpu', false), null);
  assert.equal(downloadMegabytes({}, 'cpu', false), null);
  assert.equal(downloadMegabytes(null, 'cpu', false), null);
});

// ---------------------------------------------------------------------------
// status.ts and reader.ts
// ---------------------------------------------------------------------------

test('the status store tells its listeners until they stop listening', () => {
  const store = createOcrStatus();
  const seen: OcrStatus[] = [];
  const stop = store.subscribe((status) => seen.push(status));
  store.set({ state: 'reading', backend: 'cpu', done: 0, total: 2 });
  stop();
  store.set({ state: 'idle' });
  assert.deepEqual(seen, [{ state: 'reading', backend: 'cpu', done: 0, total: 2 }]);
  assert.deepEqual(store.get(), { state: 'idle' });
});

interface FakeImage extends PageImage {
  id: string;
}

function target(regionId: string): ScanTarget {
  return { regionId, page: 1, box: null, imageDataUrl: PNG_URL };
}

/** An engine whose WebGPU fails at `failAt` ('prepare' or 'read'); it reads `<backend>:<image id>`. */
function fakeEngine(failAt: 'prepare' | 'read' | 'none' = 'none') {
  const ready = new Set<Backend>();
  const calls: string[] = [];
  const engine: TextReader<FakeImage> = {
    isReady: (backend) => ready.has(backend),
    async prepare(backend) {
      calls.push(`prepare ${backend}`);
      if (backend === 'webgpu' && failAt === 'prepare') throw new Error('no WebGPU device');
      ready.add(backend);
    },
    async read(backend, image) {
      calls.push(`read ${backend} ${image.id}`);
      if (backend === 'webgpu' && failAt === 'read') throw new Error('WebGPU run failed');
      return `${backend}:${image.id}`;
    },
  };
  return { engine, calls };
}

function reader(options: { webgpu: boolean; failAt?: 'prepare' | 'read' | 'none'; missing?: string[] }) {
  const { engine, calls } = fakeEngine(options.failAt);
  const status = createOcrStatus();
  const statuses: OcrStatus[] = [];
  status.subscribe((s) => statuses.push(s));
  const closed: string[] = [];
  let sourcesClosed = 0;
  const read = createScanReader<FakeImage>({
    engine,
    webgpuAvailable: async () => options.webgpu,
    openSource: () => ({
      async image(t) {
        if (options.missing?.includes(t.regionId)) return null;
        return { id: t.regionId, width: 10, height: 10, close: () => closed.push(t.regionId) };
      },
      close: () => {
        sourcesClosed += 1;
      },
    }),
    downloadMegabytes: async (backend) => (backend === 'webgpu' ? 49 : 34),
    status,
  });
  return { read, calls, statuses, closed, sourcesClosed: () => sourcesClosed };
}

const FILE = { bytes: new Uint8Array([1]), isPdf: true };

test('the reader uses WebGPU when the browser has it and reports its progress', async () => {
  const r = reader({ webgpu: true });
  const texts = await r.read([target('a'), target('b')], FILE);
  assert.deepEqual(texts, { a: 'webgpu:a', b: 'webgpu:b' });
  assert.deepEqual(r.statuses, [
    { state: 'preparing', backend: 'webgpu', megabytes: 49 },
    { state: 'reading', backend: 'webgpu', done: 0, total: 2 },
    { state: 'reading', backend: 'webgpu', done: 1, total: 2 },
    { state: 'idle' },
  ]);
  assert.deepEqual(r.closed, ['a', 'b']);
  assert.equal(r.sourcesClosed(), 1);
});

test('the reader uses the CPU when the browser has no WebGPU', async () => {
  const r = reader({ webgpu: false, missing: ['b'] });
  assert.deepEqual(await r.read([target('a'), target('b')], FILE), { a: 'cpu:a' });
  assert.deepEqual(r.calls, ['prepare cpu', 'read cpu a']);
});

test('the reader moves to the CPU for good when WebGPU fails to load', async () => {
  const r = reader({ webgpu: true, failAt: 'prepare' });
  assert.deepEqual(await r.read([target('a')], FILE), { a: 'cpu:a' });
  assert.deepEqual(await r.read([target('b')], FILE), { b: 'cpu:b' });
  assert.deepEqual(r.calls, ['prepare webgpu', 'prepare cpu', 'read cpu a', 'read cpu b']);
  assert.deepEqual(r.statuses.slice(0, 2), [
    { state: 'preparing', backend: 'webgpu', megabytes: 49 },
    { state: 'preparing', backend: 'cpu', megabytes: 34 },
  ]);
});

test('the reader moves to the CPU when a WebGPU run fails', async () => {
  const r = reader({ webgpu: true, failAt: 'read' });
  assert.deepEqual(await r.read([target('a'), target('b')], FILE), { a: 'cpu:a', b: 'cpu:b' });
  assert.deepEqual(r.calls, ['prepare webgpu', 'read webgpu a', 'prepare cpu', 'read cpu a', 'read cpu b']);
});

test('the reader passes a CPU failure on, still freeing what it holds', async () => {
  const { engine } = fakeEngine();
  const status = createOcrStatus();
  let closed = false;
  const read = createScanReader<FakeImage>({
    engine: { ...engine, read: async () => Promise.reject(new Error('out of memory')) },
    webgpuAvailable: async () => false,
    openSource: () => ({ image: async (t) => ({ id: t.regionId, width: 1, height: 1 }), close: () => (closed = true) }),
    downloadMegabytes: async () => null,
    status,
  });
  await assert.rejects(read([target('a')], FILE), /out of memory/);
  assert.equal(closed, true);
  assert.deepEqual(status.get(), { state: 'idle' });
});

test('the reader stops on abort and does not fall back to the CPU', async () => {
  const r = reader({ webgpu: true, failAt: 'read' });
  const controller = new AbortController();
  controller.abort(new Error('cancelled'));
  await assert.rejects(r.read([target('a')], FILE, controller.signal), /cancelled/);
  assert.deepEqual(r.calls, []);
});

test('the reader reads one file at a time, in the order they came', async () => {
  const order: string[] = [];
  let release: () => void = () => undefined;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  const read = createScanReader<FakeImage>({
    engine: {
      isReady: () => true,
      prepare: async () => undefined,
      async read(_backend, image) {
        order.push(`start ${image.id}`);
        if (image.id === 'first') await gate;
        order.push(`end ${image.id}`);
        return image.id;
      },
    },
    webgpuAvailable: async () => false,
    openSource: () => ({ image: async (t) => ({ id: t.regionId, width: 1, height: 1 }), close: () => undefined }),
    downloadMegabytes: async () => null,
    status: createOcrStatus(),
  });
  const first = read([target('first')], FILE);
  const second = read([target('second')], FILE);
  await new Promise((resolve) => setTimeout(resolve, 10));
  release();
  assert.deepEqual(await Promise.all([first, second]), [{ first: 'first' }, { second: 'second' }]);
  assert.deepEqual(order, ['start first', 'end first', 'start second', 'end second']);
});

// ---------------------------------------------------------------------------
// scanReading.ts
// ---------------------------------------------------------------------------

const encode = (value: unknown) => new TextEncoder().encode(JSON.stringify(value));
const decode = (bytes: Uint8Array): Record<string, unknown> => JSON.parse(new TextDecoder().decode(bytes));

function answer(status: number, body: unknown): EngineResponse {
  return { status, headers: [['Content-Type', 'application/json; charset=utf-8']], body: encode(body) };
}

const SCAN_RESULT = parseResult('pdf', [visual('p001_v01', 1, 'scanned_page', 'embedded_image_ocr')]);
const FILE_BYTES = new Uint8Array([37, 80, 68, 70, 0, 255]);

function parseRequest(options: Record<string, unknown> = { pages: null }): EngineRequest {
  return {
    method: 'POST',
    path: '/api/parse',
    contentType: 'application/json',
    body: encode({ filename: '스캔.pdf', content_base64: Buffer.from(FILE_BYTES).toString('base64'), options }),
  };
}

/** An engine that answers `answers` in turn and keeps what it was asked. */
function scriptedEngine(...answers: EngineResponse[]) {
  const asked: { request: EngineRequest; signal: AbortSignal | undefined }[] = [];
  const engine: Engine = async (request, signal) => {
    asked.push({ request, signal });
    const next = answers[Math.min(asked.length - 1, answers.length - 1)];
    if (!next) throw new Error('no answer');
    return next;
  };
  return { engine, asked };
}

test('withScanReading reads the scanned areas and asks the engine again with their text', async () => {
  const second = answer(200, { ...SCAN_RESULT, markdown: '스캔 글자' });
  const bundleId = 'ab'.repeat(12);
  const { engine, asked } = scriptedEngine(answer(200, { ...SCAN_RESULT, bundle_id: bundleId }), second);
  const seen: { targets: readonly ScanTarget[]; bytes: number[]; isPdf: boolean }[] = [];
  const readScans: ScanReader = async (targets, file) => {
    seen.push({ targets, bytes: [...file.bytes], isPdf: file.isPdf });
    return { p001_v01: '읽은 글자' };
  };
  const signal = new AbortController().signal;

  const result = await withScanReading(engine, readScans)(parseRequest(), signal);

  assert.equal(result, second);
  assert.deepEqual(seen, [
    {
      targets: [{ regionId: 'p001_v01', page: 1, box: { x0: 0, top: 0, x1: 1, bottom: 1 }, imageDataUrl: null }],
      bytes: [...FILE_BYTES],
      isPdf: true,
    },
  ]);
  assert.equal(asked.length, 2);
  assert.equal(asked[1]?.signal, signal);
  const again = decode(asked[1]?.request.body ?? new Uint8Array());
  // The second answer replaces the first, so the engine may drop the first one's ZIP.
  assert.deepEqual(again.options, {
    pages: null,
    vision_texts: { p001_v01: '읽은 글자' },
    vision_source: SCAN_TEXT_SOURCE,
    replaces_bundle_id: bundleId,
  });
  assert.equal(again.filename, '스캔.pdf');
});

test('withScanReading answers once when there is nothing to read', async () => {
  const notRead: ScanReader = async () => {
    throw new Error('must not read');
  };
  const plain = answer(200, parseResult('pdf', []));
  for (const [request, first] of [
    [{ ...parseRequest(), path: '/api/tables/analyze' }, answer(200, SCAN_RESULT)],
    [{ ...parseRequest(), method: 'GET' }, answer(200, SCAN_RESULT)],
    [parseRequest(), answer(422, { error: '못 읽음' })],
    [parseRequest(), plain],
    [parseRequest(), { ...plain, body: new TextEncoder().encode('not json') }],
    [{ ...parseRequest(), body: encode({ filename: 'a.pdf' }) }, answer(200, SCAN_RESULT)],
  ] as const) {
    const { engine, asked } = scriptedEngine(first);
    assert.equal(await withScanReading(engine, notRead)(request), first);
    assert.equal(asked.length, 1);
  }

  const { engine, asked } = scriptedEngine(answer(200, SCAN_RESULT));
  const first = await withScanReading(engine, async () => ({}))(parseRequest());
  assert.equal(asked.length, 1, 'no text read, so no second request');
  assert.equal(first.status, 200);
  assert.deepEqual(decode(first.body).warnings, ['원래 경고', demoCopy.ocr.unread(1)]);
});

test('withScanReading shows the first answer with a note when reading fails', async () => {
  const { engine } = scriptedEngine(answer(200, SCAN_RESULT));
  const failing: ScanReader = async () => {
    throw new Error('model download failed');
  };
  const originalWarn = console.warn;
  console.warn = () => undefined;
  try {
    const result = await withScanReading(engine, failing)(parseRequest());
    assert.equal(result.status, 200);
    assert.deepEqual(decode(result.body).warnings, ['원래 경고', demoCopy.ocr.failed]);
  } finally {
    console.warn = originalWarn;
  }

  const { engine: refusing } = scriptedEngine(answer(200, SCAN_RESULT), answer(422, { error: 'vision_texts' }));
  const refused = await withScanReading(refusing, async () => ({ p001_v01: '글자' }))(parseRequest());
  assert.equal(refused.status, 200);
  assert.equal(decode(refused.body).markdown, '# 결과');
  assert.deepEqual(decode(refused.body).warnings, ['원래 경고', demoCopy.ocr.failed]);
});

test('withScanReading passes an abort on instead of a note', async () => {
  const { engine } = scriptedEngine(answer(200, SCAN_RESULT));
  const controller = new AbortController();
  const cancelled: ScanReader = async () => {
    controller.abort(new Error('cancelled'));
    throw new Error('cancelled');
  };
  await assert.rejects(withScanReading(engine, cancelled)(parseRequest(), controller.signal), /cancelled/);
});

test('withScanReading notes how many areas were left unread', async () => {
  const many = Array.from({ length: MAX_SCAN_REGIONS + 2 }, (_, i) =>
    visual(`p${String(i + 1).padStart(3, '0')}_v01`, i + 1, 'scanned_page', 'embedded_image_ocr'),
  );
  const { engine } = scriptedEngine(answer(200, parseResult('pdf', many)), answer(200, { markdown: '글자' }));
  const result = await withScanReading(engine, async (targets) => {
    assert.equal(targets.length, MAX_SCAN_REGIONS);
    return Object.fromEntries(targets.map((target) => [target.regionId, '글자']));
  })(parseRequest());
  assert.deepEqual(decode(result.body), {
    markdown: '글자',
    warnings: [demoCopy.ocr.tooMany(MAX_SCAN_REGIONS, 2)],
  });
});

test('withScanReading notes the areas whose image could not be had or opened', async () => {
  const docx = parseResult('docx', [
    visual('img_1', 1, 'figure_image', 'embedded_image_ocr', PNG_URL),
    visual('img_2', 1, 'figure_image', 'embedded_image_ocr', PNG_URL),
    visual('img_3', 1, 'figure_image', 'embedded_image_ocr'),
  ]);
  const { engine, asked } = scriptedEngine(answer(200, docx), answer(200, { markdown: '글자' }));
  // img_2's image does not open in this browser; img_3 came without one.
  const result = await withScanReading(engine, async () => ({ img_1: '글자' }))(parseRequest());
  assert.equal(asked.length, 2);
  assert.deepEqual(decode(result.body), { markdown: '글자', warnings: [demoCopy.ocr.unread(2)] });

  const onlyMissing = parseResult('docx', [visual('img_3', 1, 'figure_image', 'embedded_image_ocr')]);
  const { engine: once, asked: askedOnce } = scriptedEngine(answer(200, onlyMissing));
  const notRead: ScanReader = async () => {
    throw new Error('must not read');
  };
  const plain = await withScanReading(once, notRead)(parseRequest());
  assert.equal(askedOnce.length, 1);
  assert.deepEqual(decode(plain.body).warnings, ['원래 경고', demoCopy.ocr.unread(1)]);
});
