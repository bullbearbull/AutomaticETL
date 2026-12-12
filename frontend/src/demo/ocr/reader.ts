/**
 * Reads the chosen areas of one file, one after another: WebGPU when the
 * browser has it, the CPU when it does not or when WebGPU fails (and from
 * then on). Reports what it is doing to the status store. Files that come
 * in while one is being read wait their turn, since a model runs one input
 * at a time.
 */
import type { Backend, PageImage } from './engine.ts';
import type { OcrStatusStore } from './status.ts';
import type { ScanTarget } from './targets.ts';

/** The file the areas are on. */
export interface ScanFile {
  bytes: Uint8Array;
  isPdf: boolean;
}

/** The images of one file's areas. */
export interface ScanSource<Image extends PageImage> {
  /** The image of `target`, or null when it cannot be had (the area then stays unread). */
  image(target: ScanTarget): Promise<Image | null>;
  /** Frees what the source holds. */
  close(): void;
}

/** The engine calls the reader needs (OcrEngine has them). */
export interface TextReader<Image extends PageImage> {
  isReady(backend: Backend): boolean;
  prepare(backend: Backend): Promise<unknown>;
  read(backend: Backend, image: Image, signal?: AbortSignal): Promise<string>;
}

export interface ReaderDeps<Image extends PageImage> {
  engine: TextReader<Image>;
  webgpuAvailable(): Promise<boolean>;
  openSource(file: ScanFile): ScanSource<Image>;
  /** The first-time download for `backend`, in MB, when known. */
  downloadMegabytes(backend: Backend, isPdf: boolean): Promise<number | null>;
  status: OcrStatusStore;
}

/** Reads `targets` of `file`; returns the text of each area read, by region id. */
export type ScanReader = (
  targets: readonly ScanTarget[],
  file: ScanFile,
  signal?: AbortSignal,
) => Promise<Record<string, string>>;

export function createScanReader<Image extends PageImage>(deps: ReaderDeps<Image>): ScanReader {
  const { engine, status } = deps;
  let backend: Backend | null = null;
  let queue: Promise<unknown> = Promise.resolve();

  /** WebGPU stops being used after its first failure. */
  const dropWebgpu = (error: unknown, failed: Backend, signal?: AbortSignal) => {
    if (failed !== 'webgpu' || signal?.aborted) throw error;
    backend = 'cpu';
  };

  /** The backend to use, loaded. */
  async function ready(isPdf: boolean, signal?: AbortSignal): Promise<Backend> {
    backend ??= (await deps.webgpuAvailable()) ? 'webgpu' : 'cpu';
    const chosen: Backend = backend;
    if (engine.isReady(chosen)) return chosen;
    status.set({ state: 'preparing', backend: chosen, megabytes: await deps.downloadMegabytes(chosen, isPdf) });
    try {
      await engine.prepare(chosen);
      return chosen;
    } catch (error) {
      dropWebgpu(error, chosen, signal);
      return ready(isPdf, signal);
    }
  }

  async function readOne(image: Image, isPdf: boolean, signal?: AbortSignal): Promise<string> {
    const chosen = await ready(isPdf, signal);
    try {
      return await engine.read(chosen, image, signal);
    } catch (error) {
      dropWebgpu(error, chosen, signal);
      return engine.read(await ready(isPdf, signal), image, signal);
    }
  }

  async function readAll(targets: readonly ScanTarget[], file: ScanFile, signal?: AbortSignal) {
    const texts: Record<string, string> = {};
    const source = deps.openSource(file);
    try {
      for (const [done, target] of targets.entries()) {
        signal?.throwIfAborted();
        const chosen = await ready(file.isPdf, signal);
        status.set({ state: 'reading', backend: chosen, done, total: targets.length });
        const image = await source.image(target);
        if (image === null) continue;
        try {
          texts[target.regionId] = await readOne(image, file.isPdf, signal);
        } finally {
          image.close?.();
        }
      }
    } finally {
      source.close();
      status.set({ state: 'idle' });
    }
    return texts;
  }

  return (targets, file, signal) => {
    const run = queue.then(() => readAll(targets, file, signal));
    queue = run.catch(() => undefined);
    return run;
  };
}
