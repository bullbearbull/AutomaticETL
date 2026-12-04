/**
 * The demo's scan reading, model side (src/demo/ocr/): detector
 * post-processing, recognizer input and decoding, reading order, and the
 * engine that runs them with a fake ONNX Runtime and canvas.
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { boxesFromProbMap, detInputSize, detTensorData } from '../../src/demo/ocr/detect.ts';
import {
  OcrEngine,
  type Backend,
  type EngineDeps,
  type ModelFile,
  type OrtModule,
  type OrtSession,
  type OrtTensor,
  type PageImage,
} from '../../src/demo/ocr/engine.ts';
import {
  convexHull,
  findRegions,
  meanInsideQuad,
  minAreaRect,
  orderCorners,
  rectCorners,
  unclipRect,
  type Quad,
} from '../../src/demo/ocr/geometry.ts';
import { groupRows, rowsToText } from '../../src/demo/ocr/layout.ts';
import {
  batchWidth,
  cropPlan,
  cropTransform,
  ctcDecode,
  planBatches,
  recTensorData,
  scaledWidth,
} from '../../src/demo/ocr/recognize.ts';

const near = (actual: number, expected: number, tolerance = 1e-6) =>
  assert.ok(Math.abs(actual - expected) <= tolerance, `${actual} is not within ${tolerance} of ${expected}`);

const square = (x: number, y: number, w: number, h: number): Quad => [
  [x, y],
  [x + w, y],
  [x + w, y + h],
  [x, y + h],
];

test('findRegions keeps 8-connected pixels together and stops at the limit', () => {
  // Two diagonal pixels touch (8-connected); the third pixel stands alone.
  const mask = new Uint8Array([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 1]);
  const regions = findRegions(mask, 4, 3);
  assert.deepEqual(
    regions.map((region) => region.count),
    [2, 1],
  );
  assert.deepEqual(regions[0]?.points, [
    [0, 0],
    [1, 1],
  ]);
  assert.equal(findRegions(mask, 4, 3, 1).length, 1);
  const wide = findRegions(new Uint8Array([1, 1, 1]), 3, 1);
  assert.deepEqual(wide[0]?.points, [
    [0, 0],
    [2, 0],
  ]);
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
  assert.deepEqual(
    convexHull([
      [1, 1],
      [1, 1],
    ]),
    [[1, 1]],
  );
});

test('minAreaRect finds an axis-aligned and a rotated rectangle, and handles a point', () => {
  const flat = minAreaRect(square(10, 20, 40, 10));
  near(Math.max(flat.width, flat.height), 40);
  near(Math.min(flat.width, flat.height), 10);
  near(flat.cx, 30);
  near(flat.cy, 25);

  const angle = Math.PI / 6;
  const corners = rectCorners({ cx: 100, cy: 50, ux: Math.cos(angle), uy: Math.sin(angle), width: 60, height: 12 });
  const rotated = minAreaRect(corners);
  near(rotated.width * rotated.height, 720);
  near(rotated.cx, 100);
  near(rotated.cy, 50);

  assert.deepEqual(minAreaRect([[3, 4]]), { cx: 3, cy: 4, ux: 1, uy: 0, width: 0, height: 0 });
  assert.throws(() => minAreaRect([]), /at least one point/);
});

test('orderCorners gives top-left, top-right, bottom-right, bottom-left', () => {
  assert.deepEqual(
    orderCorners([
      [10, 30],
      [50, 20],
      [10, 20],
      [50, 30],
    ]),
    square(10, 20, 40, 10),
  );
});

test('unclipRect grows each side by area * ratio / perimeter', () => {
  const grown = unclipRect({ cx: 0, cy: 0, ux: 1, uy: 0, width: 40, height: 10 }, 1.5);
  near(grown.width, 40 + 2 * 6);
  near(grown.height, 10 + 2 * 6);
  assert.deepEqual(unclipRect({ cx: 1, cy: 1, ux: 1, uy: 0, width: 0, height: 0 }, 1.5).width, 0);
});

test('meanInsideQuad averages only the pixels inside the box, in either winding', () => {
  const width = 10;
  const height = 10;
  const values = new Float32Array(width * height);
  for (let y = 2; y <= 4; y++) for (let x = 2; x <= 6; x++) values[y * width + x] = 1;
  near(meanInsideQuad(values, width, height, square(2, 2, 4, 2)), 1);
  const reversed = [...square(2, 2, 4, 2)].reverse() as Quad;
  near(meanInsideQuad(values, width, height, reversed), 1);
  near(meanInsideQuad(values, width, height, square(0, 0, 9, 9)), 15 / 100);
});

test('detInputSize scales the long side and rounds both sides to 32', () => {
  assert.deepEqual(detInputSize(1656, 2342, 960), { width: 672, height: 960 });
  assert.deepEqual(detInputSize(1656, 2342, 0), { width: 1664, height: 2336 });
  assert.deepEqual(detInputSize(10, 10, 0), { width: 32, height: 32 });
});

test('detTensorData normalises in BGR order', () => {
  const data = detTensorData(new Uint8ClampedArray([255, 0, 0, 255]), 1, 1);
  near(data[0] as number, (0 - 0.485) / 0.229, 1e-5);
  near(data[1] as number, (0 - 0.456) / 0.224, 1e-5);
  near(data[2] as number, (1 - 0.406) / 0.225, 1e-5);
});

/** A 100 x 60 probability map with two text blocks, one weak block and one speck. */
function probMap(): Float32Array {
  const prob = new Float32Array(100 * 60);
  const fill = (x0: number, y0: number, x1: number, y1: number, value: number) => {
    for (let y = y0; y <= y1; y++) for (let x = x0; x <= x1; x++) prob[y * 100 + x] = value;
  };
  fill(10, 10, 49, 17, 0.95);
  fill(10, 30, 79, 37, 0.9);
  fill(85, 50, 95, 55, 0.4);
  fill(5, 50, 6, 50, 0.99);
  return prob;
}

test('boxesFromProbMap finds two text blocks, scales them to the page and skips weak or tiny ones', () => {
  const boxes = boxesFromProbMap(probMap(), 100, 60, 200, 120);
  assert.equal(boxes.length, 2);
  const [first, second] = [...boxes].sort((a, b) => a.corners[0][1] - b.corners[0][1]);
  // 39 x 7 core, unclipped by 39*7*1.5/92 = 4.45 on each side, then doubled to the page.
  assert.deepEqual(first?.corners, [
    [11, 11],
    [107, 11],
    [107, 43],
    [11, 43],
  ]);
  assert.ok((second?.corners[1][0] ?? 0) > (first?.corners[1][0] ?? 0));
  assert.ok((first?.score ?? 0) > 0.9);
});

test('cropPlan keeps a wide box and turns a tall one a quarter turn', () => {
  const wide = cropPlan(square(0, 0, 100, 20));
  assert.deepEqual([wide.width, wide.height], [100, 20]);
  const tall = cropPlan(square(0, 0, 20, 100));
  assert.deepEqual([tall.width, tall.height], [100, 20]);
  assert.deepEqual(tall.corners[0], [20, 0]);
});

test('scaledWidth keeps the aspect ratio at height 48 and caps the width', () => {
  assert.equal(scaledWidth(100, 20), 240);
  assert.equal(scaledWidth(1000, 10, 3200), 3200);
  assert.equal(scaledWidth(0, 10), 1);
});

test('cropTransform maps the box corners to the canvas corners', () => {
  const corners: Quad = [
    [10, 20],
    [110, 30],
    [108, 50],
    [8, 40],
  ];
  const transform = cropTransform(corners, 200, 48);
  assert.ok(transform);
  const [a, b, c, d, e, f] = transform;
  const map = ([x, y]: [number, number]) => [a * x + c * y + e, b * x + d * y + f];
  const [tlX = NaN, tlY = NaN] = map(corners[0]);
  const [trX = NaN, trY = NaN] = map(corners[1]);
  const [blX = NaN, blY = NaN] = map(corners[3]);
  near(tlX, 0, 1e-9);
  near(tlY, 0, 1e-9);
  near(trX, 200, 1e-9);
  near(trY, 0, 1e-9);
  near(blX, 0, 1e-9);
  near(blY, 48, 1e-9);
  assert.equal(cropTransform(square(0, 0, 0, 0), 10, 48), null);
});

test('planBatches groups by width and batchWidth never goes below 320', () => {
  assert.deepEqual(planBatches([300, 100, 200, 50], 2), [
    [3, 1],
    [2, 0],
  ]);
  assert.equal(batchWidth([100, 200]), 320);
  assert.equal(batchWidth([100, 900]), 900);
});

test('recTensorData normalises to [-1, 1] in BGR order and pads with zeros', () => {
  const rgba = new Uint8ClampedArray(48 * 2 * 4).fill(255);
  rgba[0] = 0; // red of the first pixel, which lands in the third (R) plane
  const data = recTensorData([{ rgba, width: 2 }], 4);
  assert.equal(data.length, 3 * 48 * 4);
  assert.deepEqual([data[0], data[1], data[2], data[3]], [1, 1, 0, 0]);
  assert.equal(data[2 * 48 * 4], -1);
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
  assert.equal(result?.text, '가가 나');
  near(result?.score ?? 0, 0.9, 1e-6);
  const [blank] = ctcDecode(new Float32Array(3), 1, 1, 3, dict);
  assert.deepEqual(blank, { text: '', score: 0 });
  assert.throws(() => ctcDecode(probs, 1, steps.length, 7, dict), /classes/);
});

test('groupRows puts boxes in reading order and rowsToText makes one paragraph per row', () => {
  const box = (x: number, y: number, text: string) => ({ text, corners: square(x, y, 40, 20) });
  const rows = groupRows([box(100, 52, '둘째'), box(0, 0, '제목'), box(0, 50, '첫째'), box(0, 90, '  ')]);
  assert.equal(rowsToText(rows), '제목\n\n첫째 둘째');
});

// ---------------------------------------------------------------------------
// The engine, with a fake ONNX Runtime and canvas
// ---------------------------------------------------------------------------

const DICT = ['가', '나', '다'];

class FakeTensor implements OrtTensor {
  static disposed = 0;
  readonly data: Float32Array;
  readonly dims: readonly number[];
  constructor(_type: string, data: Float32Array, dims: readonly number[]) {
    this.data = data;
    this.dims = dims;
  }
  async getData() {
    return this.data;
  }
  dispose() {
    FakeTensor.disposed += 1;
  }
}

/** The detector answers with probMap() (two text blocks); the recognizer reads "가나" on every line. */
function fakeOrt(log: { runs: { model: string; dims: readonly number[] }[]; options: unknown[] }): OrtModule {
  const session = (model: string): OrtSession => ({
    inputNames: [`${model}-in`],
    outputNames: [`${model}-out`],
    async run(feeds): Promise<Record<string, OrtTensor>> {
      const input = feeds[`${model}-in`] as FakeTensor;
      log.runs.push({ model, dims: input.dims });
      if (model === 'det') return { 'det-out': new FakeTensor('float32', probMap(), [1, 1, 60, 100]) };
      const lines = input.dims[0] ?? 0;
      const steps = [1, 0, 2];
      const classes = DICT.length + 1;
      const probs = new Float32Array(lines * steps.length * classes);
      for (let n = 0; n < lines; n++) {
        steps.forEach((k, t) => {
          probs[(n * steps.length + t) * classes + k] = 1;
        });
      }
      return { 'rec-out': new FakeTensor('float32', probs, [lines, steps.length, classes]) };
    },
  });
  return {
    InferenceSession: {
      async create(model, options) {
        log.options.push(options);
        return session(new TextDecoder().decode(model));
      },
    },
    Tensor: FakeTensor,
  };
}

interface FakeImage extends PageImage {
  id: string;
}

function fakeDeps(overrides: Partial<EngineDeps<FakeImage>> = {}) {
  const log = { runs: [] as { model: string; dims: readonly number[] }[], options: [] as unknown[], loads: [] as string[] };
  const files: Record<ModelFile, string> = {
    'det.onnx': 'det',
    'rec_korean.onnx': 'rec',
    'rec_korean_dict.json': JSON.stringify(DICT),
  };
  const deps: EngineDeps<FakeImage> = {
    async loadRuntime(backend: Backend) {
      log.loads.push(backend);
      return fakeOrt(log);
    },
    async loadModel(name) {
      return new TextEncoder().encode(files[name]);
    },
    raster: {
      scaled: (_image, width, height) => new Uint8ClampedArray(width * height * 4).fill(255),
      line: (_image, _transform, width, height) => new Uint8ClampedArray(width * height * 4),
    },
    ...overrides,
  };
  return { deps, log };
}

const PAGE: FakeImage = { id: 'page', width: 200, height: 120 };

test('the engine reads every line in reading order, one line per run on the CPU', async () => {
  const { deps, log } = fakeDeps();
  const engine = new OcrEngine(deps);
  assert.equal(engine.isReady('cpu'), false);
  FakeTensor.disposed = 0;

  assert.equal(await engine.read('cpu', PAGE), '가나\n\n가나');
  assert.equal(engine.isReady('cpu'), true);
  assert.deepEqual(log.options[0], { executionProviders: ['wasm'], graphOptimizationLevel: 'all', logSeverityLevel: 3 });
  // The detector saw the page at 960 on its long side; the recognizer one 48-pixel line at a time.
  assert.deepEqual(log.runs[0], { model: 'det', dims: [1, 3, 576, 960] });
  assert.deepEqual(
    log.runs.slice(1).map((run) => [run.model, run.dims[0], run.dims[2]]),
    [
      ['rec', 1, 48],
      ['rec', 1, 48],
    ],
  );
  // Every input and output tensor was freed.
  assert.equal(FakeTensor.disposed, 6);

  await engine.read('cpu', PAGE);
  assert.deepEqual(log.loads, ['cpu'], 'the runtime and models load once');
});

test('the engine batches lines on WebGPU', async () => {
  const { deps, log } = fakeDeps();
  const engine = new OcrEngine(deps);
  assert.equal(await engine.read('webgpu', PAGE), '가나\n\n가나');
  assert.deepEqual(log.options[0], { executionProviders: ['webgpu'], graphOptimizationLevel: 'all', logSeverityLevel: 3 });
  assert.deepEqual(
    log.runs.slice(1).map((run) => run.dims[0]),
    [2],
  );
});

test('the engine forgets a failed load, so the next read tries again', async () => {
  let failures = 1;
  const { deps } = fakeDeps();
  const engine = new OcrEngine({
    ...deps,
    loadRuntime: async (backend) => {
      if (failures-- > 0) throw new Error('offline');
      return deps.loadRuntime(backend);
    },
  });
  await assert.rejects(engine.read('cpu', PAGE), /offline/);
  assert.equal(engine.isReady('cpu'), false);
  assert.equal(await engine.read('cpu', PAGE), '가나\n\n가나');
});

test('the engine refuses a dictionary that is not a list of characters', async () => {
  const { deps } = fakeDeps({ loadModel: async (name) => new TextEncoder().encode(name.endsWith('.json') ? '{"a":1}' : 'det') });
  await assert.rejects(new OcrEngine(deps).read('cpu', PAGE), /not a list of characters/);
});

test('the engine stops between steps once the signal aborts', async () => {
  const { deps, log } = fakeDeps();
  const engine = new OcrEngine(deps);
  const controller = new AbortController();
  controller.abort(new Error('stopped'));
  await assert.rejects(engine.read('cpu', PAGE, controller.signal), /stopped/);
  assert.deepEqual(log.runs, []);
});

test('the engine gives empty text for a page without text', async () => {
  const { deps } = fakeDeps();
  const blank: OrtModule = {
    ...fakeOrt({ runs: [], options: [] }),
    InferenceSession: {
      async create() {
        return {
          inputNames: ['in'],
          outputNames: ['out'],
          async run() {
            return { out: new FakeTensor('float32', new Float32Array(100 * 60), [1, 1, 60, 100]) };
          },
        };
      },
    },
  };
  const engine = new OcrEngine({ ...deps, loadRuntime: async () => blank });
  assert.equal(await engine.read('cpu', PAGE), '');
});
