/**
 * Plane geometry for the text detector's output: connected regions of a mask,
 * their convex hull, the smallest rotated rectangle around them, and the
 * rectangle "unclip" the DB detector uses. These stand in for the OpenCV and
 * pyclipper calls in PaddleOCR's DBPostProcess.
 *
 * A point is [x, y] in pixel coordinates (pixel centres on whole numbers, as
 * cv2.findContours reports them).
 */

export type Point = [number, number];

/** Four corners: top-left, top-right, bottom-right, bottom-left once ordered. */
export type Quad = [Point, Point, Point, Point];

/**
 * A rotated rectangle: centre, unit vector along `width`, and its two side
 * lengths; the `height` side runs along (-uy, ux).
 */
export interface Rect {
  cx: number;
  cy: number;
  ux: number;
  uy: number;
  width: number;
  height: number;
}

/** A connected region: the left-most and right-most pixel of every row it covers, and its pixel count. */
export interface Region {
  points: Point[];
  count: number;
}

/** The 8-connected regions of `mask` (non-zero = on), at most `maxRegions`. */
export function findRegions(mask: Uint8Array, width: number, height: number, maxRegions = 1000): Region[] {
  const flood: Flood = {
    mask,
    width,
    height,
    seen: new Uint8Array(width * height),
    stack: new Int32Array(width * height),
  };
  const regions: Region[] = [];
  for (let start = 0; start < mask.length && regions.length < maxRegions; start++) {
    if (!mask[start] || flood.seen[start]) continue;
    regions.push(floodRegion(flood, start));
  }
  return regions;
}

/** What one flood fill works on: the mask, which pixels it has reached, and its work stack. */
interface Flood {
  mask: Uint8Array;
  width: number;
  height: number;
  seen: Uint8Array;
  stack: Int32Array;
}

/** The leftmost and rightmost pixel of each row a region touches. */
class RowEnds {
  readonly #left = new Map<number, number>();
  readonly #right = new Map<number, number>();

  add(x: number, y: number) {
    const left = this.#left.get(y);
    if (left === undefined || x < left) this.#left.set(y, x);
    const right = this.#right.get(y);
    if (right === undefined || x > right) this.#right.set(y, x);
  }

  /** Both ends of each row, or one point where they are the same pixel. */
  points(): Point[] {
    const points: Point[] = [];
    for (const [y, left] of this.#left) {
      points.push([left, y]);
      const right = this.#right.get(y) as number;
      if (right !== left) points.push([right, y]);
    }
    return points;
  }
}

/** Marks and stacks the unreached on-pixels around (x, y); returns the new stack height. */
function pushNeighbours({ mask, width, height, seen, stack }: Flood, x: number, y: number, top: number): number {
  let size = top;
  for (let ny = Math.max(0, y - 1); ny <= Math.min(height - 1, y + 1); ny++) {
    for (let nx = Math.max(0, x - 1); nx <= Math.min(width - 1, x + 1); nx++) {
      const next = ny * width + nx;
      if (mask[next] && !seen[next]) {
        seen[next] = 1;
        stack[size++] = next;
      }
    }
  }
  return size;
}

/** The region of on-pixels that `start` belongs to. */
function floodRegion(flood: Flood, start: number): Region {
  const { width, seen, stack } = flood;
  const ends = new RowEnds();
  let top = 0;
  let count = 0;
  stack[top++] = start;
  seen[start] = 1;
  while (top > 0) {
    const index = stack[--top] as number;
    const x = index % width;
    const y = (index - x) / width;
    count++;
    ends.add(x, y);
    top = pushNeighbours(flood, x, y, top);
  }
  return { points: ends.points(), count };
}

const cross = (o: Point, a: Point, b: Point) => (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0]);

/** Convex hull (Andrew's monotone chain), counter-clockwise in y-down screen terms. */
export function convexHull(points: readonly Point[]): Point[] {
  const sorted = [...points]
    .sort((a, b) => a[0] - b[0] || a[1] - b[1])
    .filter((p, i, all) => i === 0 || p[0] !== (all[i - 1] as Point)[0] || p[1] !== (all[i - 1] as Point)[1]);
  if (sorted.length <= 2) return sorted;
  const half = (ordered: readonly Point[]) => {
    const chain: Point[] = [];
    for (const p of ordered) {
      while (chain.length >= 2 && cross(chain.at(-2) as Point, chain.at(-1) as Point, p) <= 0) {
        chain.pop();
      }
      chain.push(p);
    }
    chain.pop();
    return chain;
  };
  return half(sorted).concat(half([...sorted].reverse()));
}

/** The box around `hull` that has the edge a→b as one side: its direction and extent along and across it. */
interface Side {
  area: number;
  ux: number;
  uy: number;
  minU: number;
  maxU: number;
  minV: number;
  maxV: number;
}

function sideBox(hull: readonly Point[], a: Point, b: Point): Side | null {
  const length = Math.hypot(b[0] - a[0], b[1] - a[1]);
  if (length === 0) return null;
  const ux = (b[0] - a[0]) / length;
  const uy = (b[1] - a[1]) / length;
  let minU = Infinity;
  let maxU = -Infinity;
  let minV = Infinity;
  let maxV = -Infinity;
  for (const p of hull) {
    const u = p[0] * ux + p[1] * uy;
    const v = -p[0] * uy + p[1] * ux;
    minU = Math.min(minU, u);
    maxU = Math.max(maxU, u);
    minV = Math.min(minV, v);
    maxV = Math.max(maxV, v);
  }
  return { area: (maxU - minU) * (maxV - minV), ux, uy, minU, maxU, minV, maxV };
}

/** The smallest-area rotated rectangle around `points` (rotating calipers over the hull). */
export function minAreaRect(points: readonly Point[]): Rect {
  const hull = convexHull(points);
  const first = hull[0];
  if (first === undefined) throw new Error('minAreaRect needs at least one point');
  if (hull.length === 1) return { cx: first[0], cy: first[1], ux: 1, uy: 0, width: 0, height: 0 };
  let best: Side | null = null;
  for (const [i, a] of hull.entries()) {
    const side = sideBox(hull, a, hull[(i + 1) % hull.length] as Point);
    if (side !== null && (best === null || side.area < best.area - 1e-9)) best = side;
  }
  if (best === null) return { cx: first[0], cy: first[1], ux: 1, uy: 0, width: 0, height: 0 };
  const { ux, uy, minU, maxU, minV, maxV } = best;
  const cu = (minU + maxU) / 2;
  const cv = (minV + maxV) / 2;
  return { cx: cu * ux - cv * uy, cy: cu * uy + cv * ux, ux, uy, width: maxU - minU, height: maxV - minV };
}

/** The four corners of `rect`, in no particular order. */
export function rectCorners(rect: Rect): Quad {
  const { cx, cy, ux, uy } = rect;
  const hw = rect.width / 2;
  const hh = rect.height / 2;
  const vx = -uy;
  const vy = ux;
  return [
    [cx - ux * hw - vx * hh, cy - uy * hw - vy * hh],
    [cx + ux * hw - vx * hh, cy + uy * hw - vy * hh],
    [cx + ux * hw + vx * hh, cy + uy * hw + vy * hh],
    [cx - ux * hw + vx * hh, cy - uy * hw + vy * hh],
  ];
}

/**
 * Orders four corners as top-left, top-right, bottom-right, bottom-left the
 * way PaddleOCR's get_mini_boxes does: the two left-most points form the left
 * side, and within each side the upper one comes first.
 */
export function orderCorners(corners: Quad): Quad {
  const [a, b, c, d] = [...corners].sort((p, q) => p[0] - q[0]) as Quad;
  const [topLeft, bottomLeft] = b[1] > a[1] ? [a, b] : [b, a];
  const [topRight, bottomRight] = d[1] > c[1] ? [c, d] : [d, c];
  return [topLeft, topRight, bottomRight, bottomLeft];
}

/**
 * Grows `rect` the way DB's unclip does: pyclipper offsets the polygon by
 * area * ratio / perimeter with round joins, and the smallest rectangle
 * around a rounded-offset rectangle is the rectangle grown by that distance
 * on every side.
 */
export function unclipRect(rect: Rect, ratio: number): Rect {
  const perimeter = 2 * (rect.width + rect.height);
  if (perimeter === 0) return { ...rect };
  const distance = (rect.width * rect.height * ratio) / perimeter;
  return { ...rect, width: rect.width + 2 * distance, height: rect.height + 2 * distance };
}

/**
 * Mean of `values` (a width x height map) over the pixels inside the convex
 * quadrilateral `corners`, like PaddleOCR's box_score_fast.
 */
export function meanInsideQuad(values: ArrayLike<number>, width: number, height: number, corners: Quad): number {
  const xs = corners.map((p) => p[0]);
  const ys = corners.map((p) => p[1]);
  const clamp = (v: number, hi: number) => Math.min(Math.max(v, 0), hi);
  const x0 = clamp(Math.floor(Math.min(...xs)), width - 1);
  const x1 = clamp(Math.ceil(Math.max(...xs)), width - 1);
  const y0 = clamp(Math.floor(Math.min(...ys)), height - 1);
  const y1 = clamp(Math.ceil(Math.max(...ys)), height - 1);
  const quad: readonly Point[] = cross(corners[0], corners[1], corners[2]) < 0 ? [...corners].reverse() : corners;
  let sum = 0;
  let count = 0;
  for (let y = y0; y <= y1; y++) {
    for (let x = x0; x <= x1; x++) {
      if (insideConvex(quad, [x, y])) {
        sum += values[y * width + x] as number;
        count++;
      }
    }
  }
  return count === 0 ? 0 : sum / count;
}

/** Whether `p` is inside or on the convex polygon `poly` (counter-clockwise). */
function insideConvex(poly: readonly Point[], p: Point): boolean {
  return poly.every((corner, i) => cross(corner, poly[(i + 1) % poly.length] as Point, p) >= -1e-6);
}
