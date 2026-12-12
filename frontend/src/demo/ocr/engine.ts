/**
 * Reads the text of one image with PP-OCRv5: find the text boxes with the
 * detection model, read each box with the Korean recognition model, and put
 * the lines back in reading order. ONNX Runtime, the model files and the
 * drawing (canvas) come from the caller, so this file runs anywhere; the
 * browser's versions are in browser.ts.
 */
import { boxesFromProbMap, detInputSize, detTensorData } from './detect.ts';
import { groupRows, rowsToText, type ReadBox } from './layout.ts';
import {
  REC_HEIGHT,
  batchWidth,
  cropPlan,
  cropTransform,
  ctcDecode,
  planBatches,
  recTensorData,
  scaledWidth,
  type LineImage,
  type Transform,
} from './recognize.ts';

/** Where the models run: the graphics chip (WebGPU) or the processor (WebAssembly). */
export type Backend = 'webgpu' | 'cpu';

/** The parts of an ONNX Runtime Web tensor the engine uses. */
export interface OrtTensor {
  readonly dims: readonly number[];
  getData(): Promise<ArrayLike<number>>;
  dispose(): void;
}

/** The parts of an ONNX Runtime Web session the engine uses. */
export interface OrtSession {
  readonly inputNames: readonly string[];
  readonly outputNames: readonly string[];
  run(feeds: Record<string, OrtTensor>): Promise<Record<string, OrtTensor>>;
}

/** The parts of the ONNX Runtime Web module the engine uses. */
export interface OrtModule {
  InferenceSession: {
    create(model: Uint8Array, options: Record<string, unknown>): Promise<OrtSession>;
  };
  Tensor: new (type: 'float32', data: Float32Array, dims: readonly number[]) => OrtTensor;
}

/** An image to read; what it holds is up to the `Raster` that draws it. */
export interface PageImage {
  readonly width: number;
  readonly height: number;
  /** Frees the image (ImageBitmap has it). */
  close?(): void;
}

/** Drawing an image into RGBA pixels. */
export interface Raster<Image extends PageImage> {
  /** The whole image scaled to width x height. */
  scaled(image: Image, width: number, height: number): ArrayLike<number>;
  /** The image drawn with `transform` onto a white width x height canvas. */
  line(image: Image, transform: Transform, width: number, height: number): ArrayLike<number>;
}

/** The model files, by the names tools/build_demo_ocr.py gives them. */
export type ModelFile = 'det.onnx' | 'rec_korean.onnx' | 'rec_korean_dict.json';

export interface EngineDeps<Image extends PageImage> {
  /** ONNX Runtime set up for `backend`. */
  loadRuntime(backend: Backend): Promise<OrtModule>;
  loadModel(name: ModelFile): Promise<Uint8Array>;
  raster: Raster<Image>;
}

/** What one backend needs, once loaded. */
interface Prepared {
  ort: OrtModule;
  det: OrtSession;
  rec: OrtSession;
  dict: string[];
}

/** The detector's input long side: the model's default, enough for a page at 200 dpi. */
export const DET_LONG_SIDE = 960;
/** The widest line image the recognizer is given (its export allows 3200). */
export const MAX_LINE_WIDTH = 3200;
/** Lines per recognizer run: WebGPU gains from batches; on the CPU one line at a time (no padding) is fastest. */
export const BATCH_SIZE: Record<Backend, number> = { webgpu: 8, cpu: 1 };

const PROVIDER: Record<Backend, string> = { webgpu: 'webgpu', cpu: 'wasm' };

/**
 * Lets the page draw a frame. On the CPU a model run blocks this thread and
 * its promise settles in a microtask, so without this the page would not
 * move until the whole image is read.
 */
const nextTask = () => new Promise<void>((resolve) => setTimeout(resolve, 0));

/** Loads each backend's runtime and sessions once and reuses them. */
export class OcrEngine<Image extends PageImage> {
  readonly #deps: EngineDeps<Image>;
  readonly #prepared = new Map<Backend, Promise<Prepared>>();
  readonly #ready = new Set<Backend>();

  constructor(deps: EngineDeps<Image>) {
    this.#deps = deps;
  }

  /** Whether `backend` is loaded, so reading starts at once. */
  isReady(backend: Backend): boolean {
    return this.#ready.has(backend);
  }

  /** Loads what `backend` needs. A failed load is forgotten, so the next call tries again. */
  prepare(backend: Backend): Promise<Prepared> {
    let pending = this.#prepared.get(backend);
    if (pending === undefined) {
      pending = this.#load(backend);
      this.#prepared.set(backend, pending);
      pending.then(
        () => this.#ready.add(backend),
        () => this.#prepared.delete(backend),
      );
    }
    return pending;
  }

  async #load(backend: Backend): Promise<Prepared> {
    const [ort, detModel, recModel, dictBytes] = await Promise.all([
      this.#deps.loadRuntime(backend),
      this.#deps.loadModel('det.onnx'),
      this.#deps.loadModel('rec_korean.onnx'),
      this.#deps.loadModel('rec_korean_dict.json'),
    ]);
    const dict: unknown = JSON.parse(new TextDecoder().decode(dictBytes));
    if (!Array.isArray(dict) || !dict.every((c) => typeof c === 'string')) {
      throw new Error('rec_korean_dict.json is not a list of characters');
    }
    // logSeverityLevel 3: the exported models make the runtime warn about unused initializers.
    const options = { executionProviders: [PROVIDER[backend]], graphOptimizationLevel: 'all', logSeverityLevel: 3 };
    const det = await ort.InferenceSession.create(detModel, options);
    const rec = await ort.InferenceSession.create(recModel, options);
    return { ort, det, rec, dict: dict as string[] };
  }

  /** The text of `image`: one paragraph per printed line, in reading order. */
  async read(backend: Backend, image: Image, signal?: AbortSignal): Promise<string> {
    const { ort, det, rec, dict } = await this.prepare(backend);
    await nextTask();
    signal?.throwIfAborted();

    const size = detInputSize(image.width, image.height, DET_LONG_SIDE);
    const pixels = this.#deps.raster.scaled(image, size.width, size.height);
    const detInput = new ort.Tensor('float32', detTensorData(pixels, size.width, size.height), [
      1,
      3,
      size.height,
      size.width,
    ]);
    const prob = await runOnce(det, detInput);
    const [, , mapHeight = 0, mapWidth = 0] = prob.dims;
    const boxes = boxesFromProbMap(prob.data, mapWidth, mapHeight, image.width, image.height);

    const lines: (LineImage & ReadBox)[] = [];
    for (const box of boxes) {
      const plan = cropPlan(box.corners);
      if (plan.width < 1 || plan.height < 1) continue;
      const width = scaledWidth(plan.width, plan.height, MAX_LINE_WIDTH);
      const transform = cropTransform(plan.corners, width, REC_HEIGHT);
      if (transform === null) continue;
      const rgba = this.#deps.raster.line(image, transform, width, REC_HEIGHT);
      lines.push({ corners: box.corners, text: '', width, rgba });
    }

    for (const batch of planBatches(
      lines.map((line) => line.width),
      BATCH_SIZE[backend],
    )) {
      await nextTask();
      signal?.throwIfAborted();
      const members = batch.map((i) => lines[i] as LineImage & ReadBox);
      const widthOfBatch = batchWidth(members.map((line) => line.width));
      const input = new ort.Tensor('float32', recTensorData(members, widthOfBatch), [
        members.length,
        3,
        REC_HEIGHT,
        widthOfBatch,
      ]);
      const output = await runOnce(rec, input);
      const [n = 0, steps = 0, classes = 0] = output.dims;
      ctcDecode(output.data, n, steps, classes, dict).forEach((reading, k) => {
        (members[k] as ReadBox).text = reading.text;
      });
    }
    return rowsToText(groupRows(lines));
  }
}

/** Runs `session` on `input` and returns its first output's dims and data, freeing both tensors. */
async function runOnce(
  session: OrtSession,
  input: OrtTensor,
): Promise<{ dims: readonly number[]; data: ArrayLike<number> }> {
  try {
    const outputs = await session.run({ [session.inputNames[0] as string]: input });
    const output = outputs[session.outputNames[0] as string];
    if (output === undefined) throw new Error('the model gave no output');
    try {
      return { dims: output.dims, data: await output.getData() };
    } finally {
      output.dispose();
    }
  } finally {
    input.dispose();
  }
}
