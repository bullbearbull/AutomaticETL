// Unit tests for the OCR test page's pure parts: node --test frontend/ocr-bench/tests/*.test.mjs
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readTar } from '../fetch_assets.mjs';
import { imagePdf } from '../make_sample.mjs';
import { boxesFromProbMap, detInputSize, detTensorData } from '../ocr/detect.mjs';
import { parseCharacterDict } from '../ocr/dict.mjs';
import { convexHull, meanInsideQuad, minAreaRect, orderCorners, rectCorners, unclipRect } from '../ocr/geometry.mjs';
import { groupRows, rowsToText } from '../ocr/layout.mjs';
import { jpegInfo } from '../ocr/jpeg.mjs';
import { batchWidth, cropPlan, cropTransform, ctcDecode, planBatches, recTensorData, scaledWidth } from '../ocr/recognize.mjs';
import { characterErrors } from '../ocr/score.mjs';

const near = (actual, expected, tolerance = 1e-6) =>
  assert.ok(Math.abs(actual - expected) <= tolerance, `${actual} is not within ${tolerance} of ${expected}`);

test('parseCharacterDict reads plain, single-quoted and backslash items up to the end of the list', () => {
  const yml = ['PostProcess:', '  name: CTCLabelDecode', '  character_dict:', '  - 가', "  - '#'", "  - ''''", '  - \\', "  - '0'", 'Other: 1'].join('\n');
  assert.deepEqual(parseCharacterDict(yml), ['가', '#', "'", '\\', '0']);
  assert.throws(() => parseCharacterDict('Global: {}'), /no character_dict/);
});

test('convexHull drops inner and repeated points', () => {
  const hull = convexHull([
    [0, 0],
    [4, 0],
    [4, 4],
    [0, 4],
    [2, 2],
    [0, 0],
  ]);
  assert.equal(hull.length, 4);
  assert.deepEqual(convexHull([[1, 1], [1, 1]]), [[1, 1]]);
});

test('minAreaRect finds an axis-aligned and a rotated rectangle', () => {
  const flat = minAreaRect([
    [10, 20],
    [50, 20],
    [50, 30],
    [10, 30],
  ]);
  near(Math.max(flat.width, flat.height), 40);
  near(Math.min(flat.width, flat.height), 10);
  near(flat.cx, 30);
  near(flat.cy, 25);

  const angle = Math.PI / 6;
  const corners = rectCorners({ cx: 100, cy: 50, ux: Math.cos(angle), uy: Math.sin(angle), width: 60, height: 12 });
  const rotated = minAreaRect(corners);
  near(rotated.width * rotated.height, 720, 1e-6);
  near(rotated.cx, 100);
  near(rotated.cy, 50);
});

test('orderCorners gives top-left, top-right, bottom-right, bottom-left', () => {
  const ordered = orderCorners([
    [10, 30],
    [50, 20],
    [10, 20],
    [50, 30],
  ]);
  assert.deepEqual(ordered, [
    [10, 20],
    [50, 20],
    [50, 30],
    [10, 30],
  ]);
});

test('unclipRect grows each side by area * ratio / perimeter', () => {
  const grown = unclipRect({ cx: 0, cy: 0, ux: 1, uy: 0, width: 40, height: 10 }, 1.5);
  near(grown.width, 40 + 2 * 6);
  near(grown.height, 10 + 2 * 6);
});

test('meanInsideQuad averages only the pixels inside the box', () => {
  const width = 10;
  const height = 10;
  const values = new Float32Array(width * height);
  for (let y = 2; y <= 4; y++) for (let x = 2; x <= 6; x++) values[y * width + x] = 1;
  near(
    meanInsideQuad(values, width, height, [
      [2, 2],
      [6, 2],
      [6, 4],
      [2, 4],
    ]),
    1,
  );
  near(
    meanInsideQuad(values, width, height, [
      [0, 0],
      [9, 0],
      [9, 9],
      [0, 9],
    ]),
    15 / 100,
  );
});

test('detInputSize scales the long side and rounds both sides to 32', () => {
  assert.deepEqual(detInputSize(1656, 2342, 960), { width: 672, height: 960 });
  assert.deepEqual(detInputSize(1656, 2342, 0), { width: 1664, height: 2336 });
  assert.deepEqual(detInputSize(10, 10, 0), { width: 32, height: 32 });
});

test('detTensorData normalises in BGR order', () => {
  const data = detTensorData(new Uint8ClampedArray([255, 0, 0, 255]), 1, 1);
  near(data[0], (0 - 0.485) / 0.229, 1e-5);
  near(data[2], (1 - 0.406) / 0.225, 1e-5);
});

test('boxesFromProbMap finds two text blocks, scales them to the page and skips weak or tiny ones', () => {
  const mapWidth = 100;
  const mapHeight = 60;
  const prob = new Float32Array(mapWidth * mapHeight);
  const fill = (x0, y0, x1, y1, value) => {
    for (let y = y0; y <= y1; y++) for (let x = x0; x <= x1; x++) prob[y * mapWidth + x] = value;
  };
  fill(10, 10, 49, 17, 0.95);
  fill(10, 30, 79, 37, 0.9);
  fill(85, 50, 95, 55, 0.4);
  fill(5, 50, 6, 50, 0.99);
  const boxes = boxesFromProbMap(prob, mapWidth, mapHeight, 200, 120);
  assert.equal(boxes.length, 2);
  const [first, second] = [...boxes].sort((a, b) => a.corners[0][1] - b.corners[0][1]);
  // 39 x 7 core, unclipped by 39*7*1.5/92 = 4.45 on each side, then doubled to the page.
  assert.deepEqual(first.corners, [
    [11, 11],
    [107, 11],
    [107, 43],
    [11, 43],
  ]);
  assert.ok(second.corners[1][0] > first.corners[1][0]);
  assert.ok(first.score > 0.9);
});

test('cropPlan keeps a wide box and turns a tall one a quarter turn', () => {
  const wide = cropPlan([
    [0, 0],
    [100, 0],
    [100, 20],
    [0, 20],
  ]);
  assert.deepEqual([wide.width, wide.height], [100, 20]);
  const tall = cropPlan([
    [0, 0],
    [20, 0],
    [20, 100],
    [0, 100],
  ]);
  assert.deepEqual([tall.width, tall.height], [100, 20]);
  assert.deepEqual(tall.corners[0], [20, 0]);
});

test('scaledWidth keeps the aspect ratio at height 48 and caps the width', () => {
  assert.equal(scaledWidth(100, 20), 240);
  assert.equal(scaledWidth(1000, 10, 3200), 3200);
  assert.equal(scaledWidth(0, 10), 1);
});

test('cropTransform maps the box corners to the canvas corners', () => {
  const corners = [
    [10, 20],
    [110, 30],
    [108, 50],
    [8, 40],
  ];
  const [a, b, c, d, e, f] = cropTransform(corners, 200, 48);
  const map = ([x, y]) => [a * x + c * y + e, b * x + d * y + f];
  const [tlX, tlY] = map(corners[0]);
  const [trX, trY] = map(corners[1]);
  const [blX, blY] = map(corners[3]);
  near(tlX, 0, 1e-9);
  near(tlY, 0, 1e-9);
  near(trX, 200, 1e-9);
  near(trY, 0, 1e-9);
  near(blX, 0, 1e-9);
  near(blY, 48, 1e-9);
  assert.equal(
    cropTransform(
      [
        [0, 0],
        [0, 0],
        [0, 0],
        [0, 0],
      ],
      10,
      48,
    ),
    null,
  );
});

test('planBatches groups by width and batchWidth never goes below 320', () => {
  assert.deepEqual(planBatches([300, 100, 200, 50], 2), [
    [3, 1],
    [2, 0],
  ]);
  assert.equal(batchWidth([100, 200]), 320);
  assert.equal(batchWidth([100, 900]), 900);
});

test('recTensorData normalises to [-1, 1] and pads with zeros', () => {
  const rgba = new Uint8ClampedArray(48 * 2 * 4).fill(255);
  const data = recTensorData([{ rgba, width: 2 }], 4);
  assert.equal(data.length, 3 * 48 * 4);
  assert.equal(data[0], 1);
  assert.equal(data[1], 1);
  assert.equal(data[2], 0);
  assert.equal(data[3], 0);
});

test('ctcDecode merges repeats, drops blanks and maps the last class to a space', () => {
  const dict = ['가', '나'];
  const classes = dict.length + 2;
  const steps = [1, 1, 0, 1, 3, 2];
  const probs = new Float32Array(steps.length * classes);
  steps.forEach((k, t) => {
    probs[t * classes + k] = 0.9;
  });
  const [result] = ctcDecode(probs, 1, steps.length, classes, dict);
  assert.equal(result.text, '가가 나');
  near(result.score, 0.9, 1e-6);
  assert.throws(() => ctcDecode(probs, 1, steps.length, 7, dict), /classes/);
});

test('groupRows puts boxes in reading order and rowsToText joins them', () => {
  const box = (x, y, text) => ({
    text,
    corners: [
      [x, y],
      [x + 40, y],
      [x + 40, y + 20],
      [x, y + 20],
    ],
  });
  const rows = groupRows([box(100, 52, '둘째'), box(0, 0, '제목'), box(0, 50, '첫째')]);
  assert.equal(rowsToText(rows), '제목\n첫째 둘째');
});

test('characterErrors counts errors without spaces, and with them in the second rate', () => {
  const errors = characterErrors('가나 다라\n마', '가너다라');
  assert.equal(errors.referenceLength, 5);
  assert.equal(errors.distance, 2);
  near(errors.cer, 2 / 5);
  assert.deepEqual(
    errors.confusions.map((c) => c.pair),
    ['나 → 너', '마 → (빠짐)'],
  );
  near(errors.cerWithSpaces, 4 / 7);
  assert.equal(characterErrors('', '').cer, 0);
});

test('jpegInfo reads a JPEG header and imagePdf wraps the JPEG in a one-page PDF', () => {
  const jpeg = Buffer.from([0xff, 0xd8, 0xff, 0xe0, 0x00, 0x04, 0x00, 0x00, 0xff, 0xc0, 0x00, 0x0b, 0x08, 0x00, 0x02, 0x00, 0x03, 0x01, 0x01, 0x11, 0x00, 0xff, 0xd9]);
  assert.deepEqual(jpegInfo(jpeg), { height: 2, width: 3, components: 1 });
  assert.equal(jpegInfo(Buffer.from('not a jpeg')), null);
  const pdf = imagePdf(jpeg, 595.92, 842.88);
  const text = pdf.toString('latin1');
  assert.ok(text.startsWith('%PDF-1.4'));
  assert.match(text, /\/Width 3 \/Height 2 \/ColorSpace \/DeviceGray \/BitsPerComponent 8 \/Filter \/DCTDecode \/Length 23/);
  assert.ok(pdf.includes(jpeg));
  const xref = Number(/startxref\n(\d+)/.exec(text)[1]);
  assert.equal(text.slice(xref, xref + 4), 'xref');
  for (const [, offset] of text.matchAll(/^(\d{10}) 00000 n $/gm)) {
    assert.match(text.slice(Number(offset)), /^\d+ 0 obj/);
  }
});

test('readTar returns the regular files of an archive', () => {
  const header = (name, size) => {
    const block = Buffer.alloc(512);
    block.write(name, 0, 'latin1');
    block.write(`${size.toString(8).padStart(11, '0')}\0`, 124, 'latin1');
    block.write('0', 156, 'latin1');
    return block;
  };
  const body = Buffer.from('hello');
  const tar = Buffer.concat([header('package/dist/a.txt', body.length), body, Buffer.alloc(512 - body.length), Buffer.alloc(1024)]);
  const files = readTar(tar);
  assert.equal(files.size, 1);
  assert.equal(files.get('package/dist/a.txt').toString(), 'hello');
});
