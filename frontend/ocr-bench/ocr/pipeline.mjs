/**
 * The whole OCR run in the browser: load ONNX Runtime and the two models,
 * find text boxes on the page, read every box, and time each step.
 * Needs a DOM-like environment (OffscreenCanvas or document, fetch).
 */
import { boxesFromProbMap, detInputSize, detTensorData } from './detect.mjs';
import { groupRows, rowsToText } from './layout.mjs';
import { looksLikePdf, renderPdfPage } from './pdf-render.mjs';
import {
  REC_HEIGHT,
  batchWidth,
  cropPlan,
  cropTransform,
  ctcDecode,
  planBatches,
  recTensorData,
  scaledWidth,
} from './recognize.mjs';

const asset = (path) => new URL(`../assets/${path}`, import.meta.url).href;

/** The widest line image the recognizer is given (its export allows 3200). */
const MAX_LINE_WIDTH = 3200;

export const BACKENDS = Object.freeze({
  webgpu: { module: 'ort/ort.min.mjs', provider: 'webgpu', label: 'WebGPU' },
  cpu: { module: 'ort/ort.wasm.min.mjs', provider: 'wasm', label: 'CPU (WebAssembly)' },
});

const MODEL_FILES = Object.freeze({
  det: 'models/det.onnx',
  rec: 'models/rec_korean.onnx',
  dict: 'models/rec_korean_dict.json',
});

const now = () => performance.now();
const round = (ms) => Math.round(ms * 10) / 10;
const nextFrame = () => new Promise((resolve) => setTimeout(resolve, 0));

function canvas(width, height) {
  if (typeof OffscreenCanvas === 'function') return new OffscreenCanvas(width, height);
  const element = document.createElement('canvas');
  element.width = width;
  element.height = height;
  return element;
}

function context2d(target) {
  const ctx = target.getContext('2d', { willReadFrequently: true });
  ctx.imageSmoothingEnabled = true;
  ctx.imageSmoothingQuality = 'high';
  return ctx;
}

/** Downloads `url`, reporting bytes as they arrive. */
async function fetchBytes(url, onBytes) {
  const response = await fetch(url);
  if (!response.ok) throw new Error(`${url}: HTTP ${response.status}`);
  if (!response.body) return new Uint8Array(await response.arrayBuffer());
  const reader = response.body.getReader();
  const chunks = [];
  let received = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    chunks.push(value);
    received += value.length;
    onBytes?.(value.length);
  }
  const bytes = new Uint8Array(received);
  let at = 0;
  for (const chunk of chunks) {
    bytes.set(chunk, at);
    at += chunk.length;
  }
  return bytes;
}

/**
 * The page to read: page `pageNumber` of a PDF drawn by pdf.js (any PDF, with
 * its own text layer when it has one), or an image file as it is. Also how
 * long getting the picture took (ms).
 */
export async function loadPage(file, pageNumber = 1) {
  const bytes = new Uint8Array(await file.arrayBuffer());
  const start = now();
  if (looksLikePdf(bytes)) {
    const page = await renderPdfPage(bytes, pageNumber);
    return { ...page, renderMs: round(now() - start) };
  }
  const bitmap = await createImageBitmap(file);
  return { bitmap, width: bitmap.width, height: bitmap.height, pageNumber: 1, pageCount: 1, textLayer: '', renderMs: round(now() - start) };
}

/** WebGPU as this browser offers it, or why it is not there. */
export async function webgpuStatus() {
  if (!globalThis.navigator?.gpu) return { available: false, reason: '이 브라우저에는 WebGPU가 없어요' };
  try {
    const adapter = await navigator.gpu.requestAdapter();
    if (!adapter) return { available: false, reason: 'WebGPU 장치를 받지 못했어요' };
    const info = adapter.info ?? {};
    return { available: true, vendor: info.vendor ?? '', architecture: info.architecture ?? '', description: info.description ?? '' };
  } catch (error) {
    return { available: false, reason: String(error?.message ?? error) };
  }
}

/** Loads runtimes, model bytes and sessions once and reuses them. */
export class OcrEngine {
  #runtimes = new Map();
  #bytes = new Map();
  #sessions = new Map();
  #dict = null;

  /** Bytes downloaded so far, for progress. */
  downloaded = 0;

  async #runtime(backend) {
    if (!this.#runtimes.has(backend)) {
      this.#runtimes.set(
        backend,
        import(asset(BACKENDS[backend].module)).then((ort) => {
          ort.env.wasm.wasmPaths = asset('ort/');
          ort.env.wasm.numThreads = globalThis.crossOriginIsolated ? Math.min(4, navigator.hardwareConcurrency || 1) : 1;
          ort.env.logLevel = 'error';
          return ort;
        }),
      );
      // A failed load is not kept, so pressing the button again tries again.
      this.#runtimes.get(backend).catch(() => this.#runtimes.delete(backend));
    }
    return this.#runtimes.get(backend);
  }

  async #file(name) {
    if (!this.#bytes.has(name)) {
      this.#bytes.set(
        name,
        fetchBytes(asset(MODEL_FILES[name]), (n) => {
          this.downloaded += n;
        }),
      );
      this.#bytes.get(name).catch(() => this.#bytes.delete(name));
    }
    return this.#bytes.get(name);
  }

  /** Everything `backend` needs, with how long each part took (ms). */
  async prepare(backend) {
    const key = backend;
    if (this.#sessions.has(key)) return { ...(await this.#sessions.get(key)), cached: true };
    const pending = (async () => {
      const times = {};
      let start = now();
      const [det, rec, dict] = await Promise.all([this.#file('det'), this.#file('rec'), this.#file('dict')]);
      times.downloadMs = round(now() - start);
      start = now();
      const ort = await this.#runtime(backend);
      times.runtimeMs = round(now() - start);
      // logSeverityLevel 3: the exported models make the runtime warn about unused initializers.
      const options = { executionProviders: [BACKENDS[backend].provider], graphOptimizationLevel: 'all', logSeverityLevel: 3 };
      start = now();
      const detSession = await ort.InferenceSession.create(det, options);
      times.detSessionMs = round(now() - start);
      start = now();
      const recSession = await ort.InferenceSession.create(rec, options);
      times.recSessionMs = round(now() - start);
      this.#dict ??= JSON.parse(new TextDecoder().decode(dict));
      return { ort, detSession, recSession, times };
    })();
    this.#sessions.set(key, pending);
    try {
      return { ...(await pending), cached: false };
    } catch (error) {
      this.#sessions.delete(key);
      throw error;
    }
  }

  /**
   * Reads `page` once with `backend`. Returns the boxes with their text, the
   * page text in reading order and the time of each step (ms).
   */
  async read(backend, page, { detLongSide = 960, batchSize = 8, onStep } = {}) {
    const { ort, detSession, recSession } = await this.prepare(backend);
    const times = {};
    const total = now();

    onStep?.('글자 위치 찾는 중');
    let start = now();
    const size = detInputSize(page.width, page.height, detLongSide);
    const detCanvas = canvas(size.width, size.height);
    const detCtx = context2d(detCanvas);
    detCtx.drawImage(page.bitmap, 0, 0, size.width, size.height);
    const detPixels = detCtx.getImageData(0, 0, size.width, size.height).data;
    const detInput = new ort.Tensor('float32', detTensorData(detPixels, size.width, size.height), [1, 3, size.height, size.width]);
    times.detPrepMs = now() - start;

    start = now();
    const detOutputs = await detSession.run({ [detSession.inputNames[0]]: detInput });
    const probTensor = detOutputs[detSession.outputNames[0]];
    const prob = await probTensor.getData();
    times.detInferMs = now() - start;
    const [, , mapHeight, mapWidth] = probTensor.dims;

    start = now();
    const boxes = boxesFromProbMap(prob, mapWidth, mapHeight, page.width, page.height);
    probTensor.dispose();
    detInput.dispose();
    times.detPostMs = now() - start;
    await nextFrame();

    onStep?.(`글자 ${boxes.length}줄 읽는 중`);
    start = now();
    const lines = [];
    for (const box of boxes) {
      const plan = cropPlan(box.corners);
      if (plan.width < 1 || plan.height < 1) continue;
      const width = scaledWidth(plan.width, plan.height, MAX_LINE_WIDTH);
      const transform = cropTransform(plan.corners, width, REC_HEIGHT);
      if (!transform) continue;
      const lineCanvas = canvas(width, REC_HEIGHT);
      const ctx = context2d(lineCanvas);
      ctx.fillStyle = '#fff';
      ctx.fillRect(0, 0, width, REC_HEIGHT);
      ctx.setTransform(...transform);
      ctx.drawImage(page.bitmap, 0, 0);
      lines.push({ box, width, rgba: ctx.getImageData(0, 0, width, REC_HEIGHT).data });
    }
    times.recCropMs = now() - start;

    times.recTensorMs = 0;
    times.recInferMs = 0;
    times.recDecodeMs = 0;
    const batches = planBatches(
      lines.map((line) => line.width),
      batchSize,
    );
    const items = [];
    for (const batch of batches) {
      const members = batch.map((i) => lines[i]);
      const widthOfBatch = batchWidth(members.map((line) => line.width));
      start = now();
      const input = new ort.Tensor('float32', recTensorData(members, widthOfBatch), [members.length, 3, REC_HEIGHT, widthOfBatch]);
      times.recTensorMs += now() - start;
      start = now();
      const outputs = await recSession.run({ [recSession.inputNames[0]]: input });
      const output = outputs[recSession.outputNames[0]];
      const probs = await output.getData();
      times.recInferMs += now() - start;
      start = now();
      const [n, steps, classes] = output.dims;
      const decoded = ctcDecode(probs, n, steps, classes, this.#dict);
      decoded.forEach((result, k) => items.push({ corners: members[k].box.corners, boxScore: members[k].box.score, ...result }));
      output.dispose();
      input.dispose();
      times.recDecodeMs += now() - start;
    }
    times.totalMs = now() - total;
    for (const key of Object.keys(times)) times[key] = round(times[key]);

    const rows = groupRows(items);
    return {
      detInput: size,
      boxes: boxes.length,
      batches: batches.length,
      items: rows.flat(),
      text: rowsToText(rows),
      times,
    };
  }
}
