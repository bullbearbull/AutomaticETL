/**
 * Plane geometry for the text detector's output: connected regions of a mask,
 * their convex hull, the smallest rotated rectangle around them, and the
 * rectangle "unclip" the DB detector uses. These stand in for the OpenCV and
 * pyclipper calls in PaddleOCR's DBPostProcess.
 *
 * A point is [x, y] in pixel coordinates (pixel centres on whole numbers, as
 * cv2.findContours reports them). A rectangle is
 * { cx, cy, ux, uy, width, height }: centre, unit vector along `width`, and
 * its two side lengths; the `height` side runs along (-uy, ux).
 */

/**
 * The 8-connected regions of `mask` (non-zero = on), at most `maxRegions`.
 * Each region gives the left-most and right-most pixel of every row it
 * covers, which is all its convex hull needs, and its pixel count.
 */
export function findRegions(mask, width, height, maxRegions = 1000) {
  const seen = new Uint8Array(width * height);
  const stack = new Int32Array(width * height);
  const regions = [];
  for (let start = 0; start < mask.length && regions.length < maxRegions; start++) {
    if (!mask[start] || seen[start]) continue;
    regions.push(floodRegion(mask, width, height, start, seen, stack));
  }
  return regions;
}

function floodRegion(mask, width, height, start, seen, stack) {
  const rowMin = new Map();
  const rowMax = new Map();
  let top = 0;
  let count = 0;
  stack[top++] = start;
  seen[start] = 1;
  while (top > 0) {
    const index = stack[--top];
    const x = index % width;
    const y = (index - x) / width;
    count++;
    if (!(rowMin.get(y) <= x)) rowMin.set(y, x);
    if (!(rowMax.get(y) >= x)) rowMax.set(y, x);
    for (let dy = -1; dy <= 1; dy++) {
      const ny = y + dy;
      if (ny < 0 || ny >= height) continue;
      for (let dx = -1; dx <= 1; dx++) {
        const nx = x + dx;
        if (nx < 0 || nx >= width) continue;
        const next = ny * width + nx;
        if (mask[next] && !seen[next]) {
          seen[next] = 1;
          stack[top++] = next;
        }
      }
    }
  }
  const points = [];
  for (const [y, x] of rowMin) {
    points.push([x, y]);
    const right = rowMax.get(y);
    if (right !== x) points.push([right, y]);
  }
  return { points, count };
}

const cross = (o, a, b) => (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0]);

/** Convex hull (Andrew's monotone chain), counter-clockwise in y-down screen terms. */
export function convexHull(points) {
  const sorted = [...points]
    .sort((a, b) => a[0] - b[0] || a[1] - b[1])
    .filter((p, i, all) => i === 0 || p[0] !== all[i - 1][0] || p[1] !== all[i - 1][1]);
  if (sorted.length <= 2) return sorted;
  const lower = [];
  for (const p of sorted) {
    while (lower.length >= 2 && cross(lower.at(-2), lower.at(-1), p) <= 0) lower.pop();
    lower.push(p);
  }
  const upper = [];
  for (let i = sorted.length - 1; i >= 0; i--) {
    const p = sorted[i];
    while (upper.length >= 2 && cross(upper.at(-2), upper.at(-1), p) <= 0) upper.pop();
    upper.push(p);
  }
  lower.pop();
  upper.pop();
  return lower.concat(upper);
}

/** The smallest-area rotated rectangle around `points` (rotating calipers over the hull). */
export function minAreaRect(points) {
  const hull = convexHull(points);
  if (hull.length === 0) throw new Error('minAreaRect needs at least one point');
  if (hull.length === 1) return { cx: hull[0][0], cy: hull[0][1], ux: 1, uy: 0, width: 0, height: 0 };
  let best = null;
  for (let i = 0; i < hull.length; i++) {
    const a = hull[i];
    const b = hull[(i + 1) % hull.length];
    const length = Math.hypot(b[0] - a[0], b[1] - a[1]);
    if (length === 0) continue;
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
    const area = (maxU - minU) * (maxV - minV);
    if (best === null || area < best.area - 1e-9) best = { area, ux, uy, minU, maxU, minV, maxV };
  }
  const { ux, uy, minU, maxU, minV, maxV } = best;
  const cu = (minU + maxU) / 2;
  const cv = (minV + maxV) / 2;
  return { cx: cu * ux - cv * uy, cy: cu * uy + cv * ux, ux, uy, width: maxU - minU, height: maxV - minV };
}

/** The four corners of `rect`, in no particular order. */
export function rectCorners(rect) {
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
export function orderCorners(corners) {
  const points = [...corners].sort((a, b) => a[0] - b[0]);
  const [topLeft, bottomLeft] = points[1][1] > points[0][1] ? [points[0], points[1]] : [points[1], points[0]];
  const [topRight, bottomRight] = points[3][1] > points[2][1] ? [points[2], points[3]] : [points[3], points[2]];
  return [topLeft, topRight, bottomRight, bottomLeft];
}

/**
 * Grows `rect` the way DB's unclip does: pyclipper offsets the polygon by
 * area * ratio / perimeter with round joins, and the smallest rectangle
 * around a rounded-offset rectangle is the rectangle grown by that distance
 * on every side.
 */
export function unclipRect(rect, ratio) {
  const perimeter = 2 * (rect.width + rect.height);
  if (perimeter === 0) return { ...rect };
  const distance = (rect.width * rect.height * ratio) / perimeter;
  return { ...rect, width: rect.width + 2 * distance, height: rect.height + 2 * distance };
}

/**
 * Mean of `values` (a width x height map) over the pixels inside the convex
 * quadrilateral `corners`, like PaddleOCR's box_score_fast.
 */
export function meanInsideQuad(values, width, height, corners) {
  const xs = corners.map((p) => p[0]);
  const ys = corners.map((p) => p[1]);
  const clamp = (v, hi) => Math.min(Math.max(v, 0), hi);
  const x0 = clamp(Math.floor(Math.min(...xs)), width - 1);
  const x1 = clamp(Math.ceil(Math.max(...xs)), width - 1);
  const y0 = clamp(Math.floor(Math.min(...ys)), height - 1);
  const y1 = clamp(Math.ceil(Math.max(...ys)), height - 1);
  const quad = cross(corners[0], corners[1], corners[2]) < 0 ? [...corners].reverse() : corners;
  let sum = 0;
  let count = 0;
  for (let y = y0; y <= y1; y++) {
    for (let x = x0; x <= x1; x++) {
      if (insideConvex(quad, [x, y])) {
        sum += values[y * width + x];
        count++;
      }
    }
  }
  return count === 0 ? 0 : sum / count;
}

/** Whether `p` is inside or on the convex polygon `poly` (counter-clockwise). */
function insideConvex(poly, p) {
  for (let i = 0; i < poly.length; i++) {
    if (cross(poly[i], poly[(i + 1) % poly.length], p) < -1e-6) return false;
  }
  return true;
}
