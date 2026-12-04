/**
 * Which parts of a parse result the demo reads with OCR: the areas the
 * engine itself marked as scanned pages or as images to OCR, with where to
 * find each one (its place on the PDF page, or the image the engine cut out).
 */

/** A box in page fractions (0 to 1), top-left origin, as the engine's `norm_*` values. */
export interface NormBox {
  x0: number;
  top: number;
  x1: number;
  bottom: number;
}

export interface ScanTarget {
  /** The engine's visual region id, such as `p001_v01`. */
  regionId: string;
  /** The page it is on, from 1. */
  page: number;
  /** Where it is on the page, when the engine says so. */
  box: NormBox | null;
  /** The image the engine cut out (`data:image/...;base64,...`), when it gave one. */
  imageDataUrl: string | null;
}

export interface ScanPlan {
  /** The areas to read, in the engine's order, at most MAX_SCAN_REGIONS. */
  targets: ScanTarget[];
  /** Areas left unread because of the limit. */
  skipped: number;
  /**
   * Areas to read that came with no image this browser can use: outside a
   * PDF, the image the engine cut out is needed, and it leaves out large ones.
   */
  unreadable: number;
  /** Whether the file is a PDF, whose pages can be drawn again at full resolution. */
  isPdf: boolean;
}

/** The demo reads at most this many areas of one file; the rest stay unread. */
export const MAX_SCAN_REGIONS = 20;

/** Region ids the engine accepts back in `options.vision_texts` (see src/autoetl/ui/server.py). */
const REGION_ID = /^[A-Za-z0-9_.:-]{1,64}$/;
const IMAGE_DATA_URL = /^data:image\/[\w.+-]+;base64,/;
const FULL_PAGE: NormBox = { x0: 0, top: 0, x1: 1, bottom: 1 };

const isObject = (value: unknown): value is Record<string, unknown> => typeof value === 'object' && value !== null;
const list = (value: unknown): unknown[] => (Array.isArray(value) ? value : []);
const fraction = (value: unknown): value is number => typeof value === 'number' && value >= 0 && value <= 1;

/** The `norm_*` box of a routing region, or null when it is missing or empty. */
function normBox(bbox: unknown): NormBox | null {
  if (!isObject(bbox)) return null;
  const { norm_x0: x0, norm_top: top, norm_x1: x1, norm_bottom: bottom } = bbox;
  if (!fraction(x0) || !fraction(top) || !fraction(x1) || !fraction(bottom) || x1 <= x0 || bottom <= top) return null;
  return { x0, top, x1, bottom };
}

/** Every routing region's box, by region id. */
function routingBoxes(plan: unknown): Map<string, NormBox> {
  const boxes = new Map<string, NormBox>();
  if (!isObject(plan)) return boxes;
  for (const page of list(plan.pages)) {
    if (!isObject(page)) continue;
    for (const region of list(page.regions)) {
      if (!isObject(region) || typeof region.region_id !== 'string') continue;
      const box = normBox(region.bbox);
      if (box) boxes.set(region.region_id, box);
    }
  }
  return boxes;
}

/**
 * The area of `visual` to read; `unreadable` when it needs reading but comes
 * with no image to read; null when it needs no reading.
 */
function scanTarget(
  visual: unknown,
  boxes: ReadonlyMap<string, NormBox>,
  isPdf: boolean,
): ScanTarget | 'unreadable' | null {
  if (!isObject(visual)) return null;
  const { region_id: regionId, page, element_kind: kind, recommended_strategy: strategy } = visual;
  if (kind !== 'scanned_page' && strategy !== 'embedded_image_ocr') return null;
  if (typeof regionId !== 'string' || !REGION_ID.test(regionId)) return null;
  if (typeof page !== 'number' || !Number.isInteger(page) || page < 1) return null;
  const box = boxes.get(regionId) ?? (kind === 'scanned_page' ? FULL_PAGE : null);
  const url = visual.image_data_url;
  const imageDataUrl = typeof url === 'string' && IMAGE_DATA_URL.test(url) ? url : null;
  // A PDF page can be drawn again; any other file needs the image the engine cut out.
  if ((isPdf && box) || imageDataUrl) return { regionId, page, box, imageDataUrl };
  return 'unreadable';
}

/** Reads `POST /api/parse`'s answer and picks the areas to read. */
export function scanTargets(result: unknown): ScanPlan {
  const isPdf = isObject(result) && isObject(result.document) && result.document.format === 'pdf';
  if (!isObject(result)) return { targets: [], skipped: 0, unreadable: 0, isPdf };
  const boxes = routingBoxes(result.routing_plan);
  const readable: ScanTarget[] = [];
  let unreadable = 0;
  for (const visual of list(result.visuals)) {
    const target = scanTarget(visual, boxes, isPdf);
    if (target === 'unreadable') unreadable++;
    else if (target) readable.push(target);
  }
  return {
    targets: readable.slice(0, MAX_SCAN_REGIONS),
    skipped: Math.max(0, readable.length - MAX_SCAN_REGIONS),
    unreadable,
    isPdf,
  };
}
