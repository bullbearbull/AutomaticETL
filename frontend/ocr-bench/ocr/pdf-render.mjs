/**
 * Draws one PDF page into a bitmap with pdf.js, whatever the PDF holds:
 * a scan in any image encoding (JPEG, Flate, CCITT, JBIG2, JPEG 2000) or
 * ordinary text. Also returns the page's own text layer, when it has one.
 * Needs a browser (document, canvas).
 */
const asset = (path) => new URL(`../assets/${path}`, import.meta.url).href;

/** Pages are drawn at the resolution scanners usually use for documents. */
export const RENDER_DPI = 200;

let pdfjs = null;

/**
 * pdf.js, set to parse on this thread: with its worker module already loaded
 * here it never starts a worker from a file, which the demo's policy
 * (worker-src blob:) would block.
 */
function loadPdfjs() {
  pdfjs ??= (async () => {
    await import(asset('pdfjs/pdf.worker.min.mjs'));
    const lib = await import(asset('pdfjs/pdf.min.mjs'));
    lib.GlobalWorkerOptions.workerSrc = asset('pdfjs/pdf.worker.min.mjs');
    return lib;
  })();
  pdfjs.catch(() => {
    pdfjs = null;
  });
  return pdfjs;
}

/** Whether `bytes` start like a PDF file. */
export function looksLikePdf(bytes) {
  return bytes[0] === 0x25 && bytes[1] === 0x50 && bytes[2] === 0x44 && bytes[3] === 0x46;
}

/**
 * Page `pageNumber` (from 1; kept inside the document) of the PDF `bytes`,
 * drawn on white at `dpi`. Returns { bitmap, width, height, pageNumber,
 * pageCount, textLayer }.
 */
export async function renderPdfPage(bytes, pageNumber = 1, dpi = RENDER_DPI) {
  const lib = await loadPdfjs();
  const task = lib.getDocument({
    data: bytes,
    wasmUrl: asset('pdfjs/wasm/'),
    cMapUrl: asset('pdfjs/cmaps/'),
    cMapPacked: true,
    enableXfa: false,
  });
  const doc = await task.promise;
  try {
    const number = Math.min(Math.max(1, Math.trunc(pageNumber) || 1), doc.numPages);
    const page = await doc.getPage(number);
    const viewport = page.getViewport({ scale: dpi / 72 });
    const canvas = document.createElement('canvas');
    canvas.width = Math.round(viewport.width);
    canvas.height = Math.round(viewport.height);
    const ctx = canvas.getContext('2d');
    ctx.fillStyle = '#fff';
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    await page.render({ canvas, viewport, background: 'rgb(255,255,255)' }).promise;
    const content = await page.getTextContent();
    const textLayer = content.items.map((item) => ('str' in item ? item.str + (item.hasEOL ? '\n' : '') : '')).join('');
    const bitmap = await createImageBitmap(canvas);
    return { bitmap, width: bitmap.width, height: bitmap.height, pageNumber: number, pageCount: doc.numPages, textLayer };
  } finally {
    await task.destroy();
  }
}
