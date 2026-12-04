/**
 * Text detection with PP-OCRv5's DB model: the input tensor and the
 * post-processing that turns its probability map into text boxes. Settings
 * follow the model's inference.yml (DetResizeForTest, NormalizeImage,
 * DBPostProcess).
 */
import { findRegions, meanInsideQuad, minAreaRect, orderCorners, rectCorners, unclipRect } from './geometry.mjs';

export const DB_SETTINGS = Object.freeze({
  thresh: 0.3,
  boxThresh: 0.6,
  unclipRatio: 1.5,
  maxCandidates: 1000,
  minSize: 3,
});

/** inference.yml NormalizeImage, in the model's BGR channel order. */
const MEAN = [0.485, 0.456, 0.406];
const STD = [0.229, 0.224, 0.225];

/**
 * The detector's input size: the page scaled so its long side is `longSide`
 * (or kept as is when `longSide` is 0), each side rounded to a multiple of 32
 * as the network needs.
 */
export function detInputSize(width, height, longSide) {
  const scale = longSide > 0 ? longSide / Math.max(width, height) : 1;
  const round32 = (v) => Math.max(32, Math.round((v * scale) / 32) * 32);
  return { width: round32(width), height: round32(height) };
}

/** RGBA pixels (width x height) to the detector's 1x3xHxW float tensor data. */
export function detTensorData(rgba, width, height) {
  const plane = width * height;
  const data = new Float32Array(3 * plane);
  for (let i = 0; i < plane; i++) {
    const r = rgba[i * 4];
    const g = rgba[i * 4 + 1];
    const b = rgba[i * 4 + 2];
    data[i] = (b / 255 - MEAN[0]) / STD[0];
    data[plane + i] = (g / 255 - MEAN[1]) / STD[1];
    data[2 * plane + i] = (r / 255 - MEAN[2]) / STD[2];
  }
  return data;
}

/**
 * Text boxes from the detector's probability map (mapWidth x mapHeight),
 * scaled to the page (pageWidth x pageHeight). Each box is
 * { corners: [topLeft, topRight, bottomRight, bottomLeft], score }.
 */
export function boxesFromProbMap(prob, mapWidth, mapHeight, pageWidth, pageHeight, settings = DB_SETTINGS) {
  const mask = new Uint8Array(prob.length);
  for (let i = 0; i < prob.length; i++) mask[i] = prob[i] > settings.thresh ? 1 : 0;
  const boxes = [];
  for (const region of findRegions(mask, mapWidth, mapHeight, settings.maxCandidates)) {
    const rect = minAreaRect(region.points);
    if (Math.min(rect.width, rect.height) < settings.minSize) continue;
    const score = meanInsideQuad(prob, mapWidth, mapHeight, rectCorners(rect));
    if (score < settings.boxThresh) continue;
    const grown = unclipRect(rect, settings.unclipRatio);
    if (Math.min(grown.width, grown.height) < settings.minSize + 2) continue;
    const corners = orderCorners(rectCorners(grown)).map(([x, y]) => [
      Math.min(Math.max(Math.round((x / mapWidth) * pageWidth), 0), pageWidth),
      Math.min(Math.max(Math.round((y / mapHeight) * pageHeight), 0), pageHeight),
    ]);
    boxes.push({ corners, score });
  }
  return boxes;
}
