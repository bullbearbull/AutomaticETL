/**
 * Text recognition with PP-OCRv5's Korean model: crop geometry, the input
 * tensor and CTC decoding. Settings follow the model's inference.yml
 * (RecResizeImg 3x48x320, CTCLabelDecode) and PaddleOCR's predict_rec.
 */
import type { Point, Quad } from './geometry.ts';

export const REC_HEIGHT = 48;
/** inference.yml image_shape width: narrower lines are padded up to it. */
export const REC_MIN_WIDTH = 320;

/** The arguments of a canvas `setTransform(a, b, c, d, e, f)`. */
export type Transform = [number, number, number, number, number, number];

/** One line image, REC_HEIGHT pixels high, as RGBA. */
export interface LineImage {
  rgba: ArrayLike<number>;
  width: number;
}

/** Text the recognizer read and its mean confidence. */
export interface Reading {
  text: string;
  score: number;
}

const dist = (a: Point, b: Point) => Math.hypot(a[0] - b[0], a[1] - b[1]);

/**
 * How a box is cut out of the page, like PaddleOCR's get_rotate_crop_image:
 * the crop's size, and the corners to read it from in the order
 * top-left, top-right, bottom-right, bottom-left. A crop at least 1.5 times
 * taller than wide is turned a quarter turn counter-clockwise (np.rot90).
 */
export function cropPlan(corners: Quad): { width: number; height: number; corners: Quad } {
  const [tl, tr, br, bl] = corners;
  const width = Math.trunc(Math.max(dist(tl, tr), dist(br, bl)));
  const height = Math.trunc(Math.max(dist(tl, bl), dist(tr, br)));
  if (width > 0 && height / width >= 1.5) return { width: height, height: width, corners: [tr, br, bl, tl] };
  return { width, height, corners };
}

/** Width of a crop once scaled to the model's height (resize_norm_img). */
export function scaledWidth(cropWidth: number, cropHeight: number, maxWidth = Infinity): number {
  if (cropWidth <= 0 || cropHeight <= 0) return 1;
  return Math.max(1, Math.min(Math.ceil((REC_HEIGHT * cropWidth) / cropHeight), maxWidth));
}

/**
 * The canvas transform that draws the page so the quadrilateral `corners`
 * fills an outWidth x outHeight canvas, or null when the corners have no area.
 */
export function cropTransform(corners: Quad, outWidth: number, outHeight: number): Transform | null {
  const [tl, tr, , bl] = corners;
  const ax = (tr[0] - tl[0]) / outWidth;
  const ay = (tr[1] - tl[1]) / outWidth;
  const bx = (bl[0] - tl[0]) / outHeight;
  const by = (bl[1] - tl[1]) / outHeight;
  const det = ax * by - bx * ay;
  if (det === 0) return null;
  const a = by / det;
  const b = -ay / det;
  const c = -bx / det;
  const d = ax / det;
  return [a, b, c, d, -(a * tl[0] + c * tl[1]), -(b * tl[0] + d * tl[1])];
}

/**
 * Groups line images into batches of up to `size`, sorted by width so each
 * batch pads little. Returns lists of indexes into `widths`.
 */
export function planBatches(widths: readonly number[], size: number): number[][] {
  const order = widths.map((_, i) => i).sort((a, b) => (widths[a] as number) - (widths[b] as number));
  const batches: number[][] = [];
  for (let i = 0; i < order.length; i += size) batches.push(order.slice(i, i + size));
  return batches;
}

/**
 * The recognizer's Nx3x48xW tensor data for `lines`, every line normalised
 * to [-1, 1] in BGR order and padded with zeros on the right up to `batchWidth`.
 */
export function recTensorData(lines: readonly LineImage[], batchWidth: number): Float32Array {
  const plane = REC_HEIGHT * batchWidth;
  const data = new Float32Array(lines.length * 3 * plane);
  lines.forEach((line, n) => {
    const base = n * 3 * plane;
    for (let y = 0; y < REC_HEIGHT; y++) {
      for (let x = 0; x < line.width; x++) {
        const src = (y * line.width + x) * 4;
        const dst = y * batchWidth + x;
        data[base + dst] = (line.rgba[src + 2] as number) / 127.5 - 1;
        data[base + plane + dst] = (line.rgba[src + 1] as number) / 127.5 - 1;
        data[base + 2 * plane + dst] = (line.rgba[src] as number) / 127.5 - 1;
      }
    }
  });
  return data;
}

/** Width of a batch: wide enough for its widest line and never below 320. */
export function batchWidth(widths: readonly number[]): number {
  return Math.max(REC_MIN_WIDTH, ...widths);
}

/**
 * Greedy CTC decoding of the recognizer's N x T x C probabilities: the best
 * class per step, repeats merged, blanks (class 0) dropped. Class k >= 1 is
 * dict[k - 1]; when C is dict.length + 2 the last class is a space.
 */
export function ctcDecode(
  probs: ArrayLike<number>,
  n: number,
  steps: number,
  classes: number,
  dict: readonly string[],
): Reading[] {
  if (classes !== dict.length + 1 && classes !== dict.length + 2) {
    throw new Error(`recognizer has ${classes} classes but the dictionary has ${dict.length} characters`);
  }
  const results: Reading[] = [];
  for (let s = 0; s < n; s++) results.push(decodeLine(probs, s * steps * classes, steps, classes, dict));
  return results;
}

/** The best class at `offset` and its probability. */
function bestClass(probs: ArrayLike<number>, offset: number, classes: number): { best: number; prob: number } {
  let best = 0;
  let bestProb = probs[offset] as number;
  for (let k = 1; k < classes; k++) {
    const prob = probs[offset + k] as number;
    if (prob > bestProb) {
      best = k;
      bestProb = prob;
    }
  }
  return { best, prob: bestProb };
}

/** One line's text, from its `steps` x `classes` probabilities starting at `start`. */
function decodeLine(
  probs: ArrayLike<number>,
  start: number,
  steps: number,
  classes: number,
  dict: readonly string[],
): Reading {
  let previous = -1;
  let text = '';
  let confidence = 0;
  let kept = 0;
  for (let t = 0; t < steps; t++) {
    const { best, prob } = bestClass(probs, start + t * classes, classes);
    if (best !== 0 && best !== previous) {
      text += best <= dict.length ? dict[best - 1] : ' ';
      confidence += prob;
      kept++;
    }
    previous = best;
  }
  return { text, score: kept === 0 ? 0 : confidence / kept };
}
