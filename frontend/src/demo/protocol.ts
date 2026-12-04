/** Messages between the demo page and its engine worker. */

/** One `/api/*` request for the engine. */
export interface EngineRequest {
  method: string;
  /** `/api/...`, with the query string. */
  path: string;
  body: Uint8Array<ArrayBuffer>;
  contentType: string;
}

/** What the engine's request handler answered. */
export interface EngineResponse {
  status: number;
  headers: Array<[string, string]>;
  body: Uint8Array<ArrayBuffer>;
}

/** Page → worker: load Pyodide, the packages and the wheels. Sent once. */
export interface InitMessage {
  type: 'init';
  /** Pyodide's folder, ending in `/`. */
  indexUrl: string;
  /** Pyodide package names. */
  packages: readonly string[];
  /** Absolute wheel URLs. */
  wheelUrls: readonly string[];
}

/** Page → worker: answer one request. The body's buffer is transferred. */
export interface RequestMessage {
  type: 'request';
  id: number;
  method: string;
  path: string;
  body: ArrayBuffer;
  contentType: string;
}

export type ToWorkerMessage = InitMessage | RequestMessage;

/** Where loading has got to. */
export type LoadPhase = 'runtime' | 'packages' | 'engine';

export type FromWorkerMessage =
  | { type: 'progress'; phase: LoadPhase }
  | { type: 'ready' }
  /** Loading failed, or the engine stopped and cannot answer again. */
  | { type: 'failed'; message: string }
  | { type: 'response'; id: number; status: number; headers: Array<[string, string]>; body: ArrayBuffer }
  /** This request got no answer. */
  | { type: 'requestFailed'; id: number; message: string };
