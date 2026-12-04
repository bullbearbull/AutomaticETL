/**
 * The OCR files on the demo site, as tools/build_demo_ocr.py lays them out
 * under ocr/ next to demo.html, and what each backend downloads.
 */
import type { Backend } from './engine.ts';

/** The OCR folder, relative to demo.html. */
export const OCR_FOLDER = 'ocr/';

/** `{"files": {path: bytes}}`, written last by the tool. */
export const OCR_MANIFEST = 'manifest.json';

/** The ONNX Runtime module for each backend: the JSEP build runs WebGPU, the smaller wasm build runs only the CPU. */
export const RUNTIME_MODULE: Record<Backend, string> = { webgpu: 'ort/ort.min.mjs', cpu: 'ort/ort.wasm.min.mjs' };

const RUNTIME_FILES: Record<Backend, readonly string[]> = {
  webgpu: [RUNTIME_MODULE.webgpu, 'ort/ort-wasm-simd-threaded.jsep.mjs', 'ort/ort-wasm-simd-threaded.jsep.wasm'],
  cpu: [RUNTIME_MODULE.cpu, 'ort/ort-wasm-simd-threaded.mjs', 'ort/ort-wasm-simd-threaded.wasm'],
};

export const MODEL_FOLDER = 'models/';
const MODEL_FILES = ['models/det.onnx', 'models/rec_korean.onnx', 'models/rec_korean_dict.json'] as const;

export const PDFJS_MODULE = 'pdfjs/pdf.min.mjs';
export const PDFJS_WORKER = 'pdfjs/pdf.worker.min.mjs';
const PDFJS_FILES = [PDFJS_MODULE, PDFJS_WORKER] as const;

/**
 * How many megabytes (rounded up) reading needs to download the first time
 * with `backend`, pdf.js included for a PDF, from the manifest's sizes. Null
 * when the manifest does not list one of the files.
 */
export function downloadMegabytes(manifest: unknown, backend: Backend, isPdf: boolean): number | null {
  const files = typeof manifest === 'object' && manifest !== null ? (manifest as { files?: unknown }).files : null;
  if (typeof files !== 'object' || files === null) return null;
  const sizes = files as Record<string, unknown>;
  const needed = [...RUNTIME_FILES[backend], ...MODEL_FILES, ...(isPdf ? PDFJS_FILES : [])];
  let total = 0;
  for (const path of needed) {
    const size = sizes[path];
    if (typeof size !== 'number' || !Number.isFinite(size) || size < 0) return null;
    total += size;
  }
  return Math.ceil(total / 1_000_000);
}
