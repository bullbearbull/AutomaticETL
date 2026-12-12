/**
 * The browser side of the demo's scan reading: ONNX Runtime Web and pdf.js
 * loaded from the demo site's ocr/ folder (tools/build_demo_ocr.py puts them
 * there), canvas drawing, and the images of a file's areas. Nothing here
 * runs until a file needs OCR.
 *
 * Both libraries load as modules from this site, so they run under the demo
 * page's policy: no eval, no other site, and workers only from blobs. The
 * runtime's JSEP build needs no eval (its newer WebGPU build does, so it is
 * not used). pdf.js parses on this thread: with its worker module loaded
 * here first, it never starts a worker from a file, which the policy blocks.
 */
import { OcrEngine, type Backend, type ModelFile, type OrtModule, type Raster } from './engine.ts';
import {
  MODEL_FOLDER,
  OCR_FOLDER,
  OCR_MANIFEST,
  PDFJS_MODULE,
  PDFJS_WORKER,
  RUNTIME_MODULE,
  downloadMegabytes,
} from './files.ts';
import { createScanReader, type ScanReader, type ScanSource } from './reader.ts';
import type { OcrStatusStore } from './status.ts';
import type { NormBox, ScanTarget } from './targets.ts';

/** Pages are drawn at the resolution scanners usually use for documents. */
const RENDER_DPI = 200;
/** A page is never drawn larger than this many pixels on its long side. */
const MAX_PAGE_PIXELS = 5000;
/** Smaller areas have no readable text. */
const MIN_AREA_PIXELS = 8;

interface OrtEnv {
  env: { wasm: { wasmPaths?: string; numThreads?: number }; logLevel?: string };
}

interface PdfViewport {
  width: number;
  height: number;
}

interface PdfPage {
  getViewport(options: { scale: number }): PdfViewport;
  render(options: { canvas: HTMLCanvasElement; viewport: PdfViewport; background: string }): { promise: Promise<void> };
  cleanup(): void;
}

interface PdfDocument {
  numPages: number;
  getPage(pageNumber: number): Promise<PdfPage>;
}

interface PdfLoadingTask {
  promise: Promise<PdfDocument>;
  destroy(): Promise<void>;
}

interface PdfJs {
  GlobalWorkerOptions: { workerSrc: string };
  getDocument(options: Record<string, unknown>): PdfLoadingTask;
}

const ocrUrl = (path: string) => new URL(`${OCR_FOLDER}${path}`, document.baseURI).href;

/** Imports a module of the demo site by its address (Vite leaves these alone). */
const importModule = (path: string): Promise<unknown> => import(/* @vite-ignore */ ocrUrl(path));

async function loadRuntime(backend: Backend): Promise<OrtModule> {
  const ort = (await importModule(RUNTIME_MODULE[backend])) as OrtModule & OrtEnv;
  ort.env.wasm.wasmPaths = ocrUrl('ort/');
  // GitHub Pages cannot send the headers that allow threads, so this is one thread there.
  ort.env.wasm.numThreads = globalThis.crossOriginIsolated ? Math.min(4, navigator.hardwareConcurrency || 1) : 1;
  ort.env.logLevel = 'error';
  return ort;
}

let pdfjs: Promise<PdfJs> | null = null;

function loadPdfjs(): Promise<PdfJs> {
  pdfjs ??= (async () => {
    await importModule(PDFJS_WORKER);
    const lib = (await importModule(PDFJS_MODULE)) as PdfJs;
    lib.GlobalWorkerOptions.workerSrc = ocrUrl(PDFJS_WORKER);
    return lib;
  })();
  pdfjs.catch(() => {
    pdfjs = null;
  });
  return pdfjs;
}

function context(canvas: OffscreenCanvas): OffscreenCanvasRenderingContext2D {
  const ctx = canvas.getContext('2d', { willReadFrequently: true });
  if (ctx === null) throw new Error('this browser gave no 2D canvas');
  ctx.imageSmoothingEnabled = true;
  ctx.imageSmoothingQuality = 'high';
  return ctx;
}

/** Both drawings start from white: the models ignore alpha, so a transparent background would read as black. */
const raster: Raster<ImageBitmap> = {
  scaled(image, width, height) {
    const ctx = context(new OffscreenCanvas(width, height));
    ctx.fillStyle = '#fff';
    ctx.fillRect(0, 0, width, height);
    ctx.drawImage(image, 0, 0, width, height);
    return ctx.getImageData(0, 0, width, height).data;
  },
  line(image, transform, width, height) {
    const ctx = context(new OffscreenCanvas(width, height));
    ctx.fillStyle = '#fff';
    ctx.fillRect(0, 0, width, height);
    ctx.setTransform(...transform);
    ctx.drawImage(image, 0, 0);
    return ctx.getImageData(0, 0, width, height).data;
  },
};

interface GpuAdapter {
  info?: { isFallbackAdapter?: boolean };
}

/**
 * Whether the browser offers a graphics chip. A fallback adapter is WebGPU
 * drawn in software (SwiftShader): it reads a page many times slower than
 * the CPU build, so it counts as none.
 */
async function webgpuAvailable(): Promise<boolean> {
  const gpu = (navigator as Navigator & { gpu?: { requestAdapter(): Promise<GpuAdapter | null> } }).gpu;
  if (!gpu) return false;
  try {
    const adapter = await gpu.requestAdapter();
    return adapter !== null && adapter.info?.isFallbackAdapter !== true;
  } catch {
    return false;
  }
}

/** The image of a `data:image/...;base64,...` address, or null when the browser cannot draw it. */
async function dataUrlImage(url: string): Promise<ImageBitmap | null> {
  const comma = url.indexOf(',');
  const type = url.slice('data:'.length, url.indexOf(';'));
  try {
    const bytes = Uint8Array.from(atob(url.slice(comma + 1)), (c) => c.codePointAt(0) ?? 0);
    return await createImageBitmap(new Blob([bytes], { type }));
  } catch {
    return null;
  }
}

/** `box` of `canvas` as its own image, or null when it is too small to hold text. */
async function cropCanvas(canvas: HTMLCanvasElement, box: NormBox): Promise<ImageBitmap | null> {
  const x = Math.floor(box.x0 * canvas.width);
  const y = Math.floor(box.top * canvas.height);
  const width = Math.min(canvas.width, Math.ceil(box.x1 * canvas.width)) - x;
  const height = Math.min(canvas.height, Math.ceil(box.bottom * canvas.height)) - y;
  if (width < MIN_AREA_PIXELS || height < MIN_AREA_PIXELS) return null;
  return createImageBitmap(canvas, x, y, width, height);
}

async function drawPage(doc: PdfDocument, pageNumber: number): Promise<HTMLCanvasElement> {
  const page = await doc.getPage(pageNumber);
  try {
    const plain = page.getViewport({ scale: 1 });
    const scale = Math.min(RENDER_DPI / 72, MAX_PAGE_PIXELS / Math.max(plain.width, plain.height));
    const viewport = page.getViewport({ scale });
    const canvas = document.createElement('canvas');
    canvas.width = Math.max(1, Math.round(viewport.width));
    canvas.height = Math.max(1, Math.round(viewport.height));
    await page.render({ canvas, viewport, background: 'rgb(255,255,255)' }).promise;
    return canvas;
  } finally {
    page.cleanup();
  }
}

/**
 * A PDF's areas are cut from its pages drawn again by pdf.js (any PDF, whatever
 * its scans are encoded with); the last page drawn is kept for the next area.
 * Other files' areas are the images the engine cut out.
 */
function openSource({ bytes, isPdf }: { bytes: Uint8Array; isPdf: boolean }): ScanSource<ImageBitmap> {
  let task: PdfLoadingTask | null = null;
  let drawn: { page: number; canvas: HTMLCanvasElement } | null = null;

  async function pdfArea(target: ScanTarget, box: NormBox): Promise<ImageBitmap | null> {
    if (drawn?.page !== target.page) {
      const lib = await loadPdfjs();
      task ??= lib.getDocument({
        // pdf.js takes over the buffer it is given, so it gets a copy.
        data: bytes.slice(),
        wasmUrl: ocrUrl('pdfjs/wasm/'),
        cMapUrl: ocrUrl('pdfjs/cmaps/'),
        cMapPacked: true,
        enableXfa: false,
      });
      const doc = await task.promise;
      if (target.page > doc.numPages) return null;
      drawn = { page: target.page, canvas: await drawPage(doc, target.page) };
    }
    return cropCanvas(drawn.canvas, box);
  }

  return {
    async image(target) {
      if (isPdf && target.box) return pdfArea(target, target.box);
      return target.imageDataUrl ? dataUrlImage(target.imageDataUrl) : null;
    },
    close() {
      drawn = null;
      void task?.destroy();
    },
  };
}

/** Scan reading for the demo page: files load on first use and stay loaded. */
export function createBrowserScanReader(realFetch: typeof fetch, status: OcrStatusStore): ScanReader {
  async function fetchBytes(path: string): Promise<Uint8Array> {
    const response = await realFetch(ocrUrl(path));
    if (!response.ok) throw new Error(`${path}: HTTP ${response.status}`);
    return new Uint8Array(await response.arrayBuffer());
  }
  let manifest: Promise<unknown> | null = null;
  const engine = new OcrEngine<ImageBitmap>({
    loadRuntime,
    loadModel: (name: ModelFile) => fetchBytes(`${MODEL_FOLDER}${name}`),
    raster,
  });
  return createScanReader<ImageBitmap>({
    engine,
    webgpuAvailable,
    openSource,
    async downloadMegabytes(backend, isPdf) {
      manifest ??= fetchBytes(OCR_MANIFEST).then((bytes) => JSON.parse(new TextDecoder().decode(bytes)) as unknown);
      try {
        return downloadMegabytes(await manifest, backend, isPdf);
      } catch {
        manifest = null;
        return null;
      }
    },
    status,
  });
}
