/**
 * The demo's `fetch`: requests for `/api/*` go to the engine running in this
 * browser instead of the network, so the tabs' own code works unchanged.
 * Everything else goes to the real `fetch`.
 */
import { demoCopy } from './copy.ts';
import type { EngineRequest, EngineResponse } from './protocol.ts';

/**
 * Answers one engine request. Rejects when the engine cannot answer. `signal`
 * is the page's request signal, for work that can stop early.
 */
export type Engine = (request: EngineRequest, signal?: AbortSignal) => Promise<EngineResponse>;

/** A placeholder origin for building `Request` objects from `/api/...` paths. */
const ENGINE_ORIGIN = 'https://engine.invalid';

const JSON_TYPE = 'application/json; charset=utf-8';

/** Statuses whose responses must not have a body. */
const NULL_BODY_STATUSES = new Set([101, 103, 204, 205, 304]);

/**
 * The `/api/...` path (with its query) of a fetch target, or null when the
 * target is not this page's API: other paths and other origins go to the
 * network as usual.
 */
export function apiPathOf(input: RequestInfo | URL, pageOrigin: string): string | null {
  if (typeof input === 'string') return input.startsWith('/api/') ? input : null;
  const url = input instanceof URL ? input : new URL(input.url);
  if (url.origin !== pageOrigin || !url.pathname.startsWith('/api/')) return null;
  return `${url.pathname}${url.search}`;
}

/** Wraps `realFetch` so that `/api/*` requests are answered by `engine`. */
export function createDemoFetch(engine: Engine, realFetch: typeof fetch, pageOrigin: string): typeof fetch {
  return async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const path = apiPathOf(input, pageOrigin);
    if (path === null) return realFetch(input, init);

    const signal = init?.signal ?? (input instanceof Request ? input.signal : null);
    signal?.throwIfAborted();
    // Building a Request gives fetch's own rules for the body bytes and the
    // default Content-Type (a string body is text/plain, as fetch sends it).
    const request = input instanceof Request ? new Request(input, init) : new Request(ENGINE_ORIGIN + path, init);
    const body = new Uint8Array(await request.arrayBuffer());
    signal?.throwIfAborted();

    let answer: EngineResponse;
    try {
      answer = await untilAborted(
        engine(
          { method: request.method, path, body, contentType: request.headers.get('content-type') ?? '' },
          signal ?? undefined,
        ),
        signal,
      );
    } catch (error) {
      if (signal?.aborted) throw signal.reason;
      return jsonError(503, demoCopy.engineUnavailable(describe(error)));
    }
    return toResponse(adjustForDemo(answer));
  };
}

/**
 * Swaps engine messages that only make sense for an installed AutoETL for
 * ones that fit the demo. Today that is the HWP reader, which has no browser
 * build.
 */
export function adjustForDemo(answer: EngineResponse): EngineResponse {
  if (answer.status < 400) return answer;
  const message = errorMessageOf(answer.body);
  if (!message?.includes('rhwp')) return answer;
  return {
    status: answer.status,
    headers: [['Content-Type', JSON_TYPE]],
    body: new TextEncoder().encode(JSON.stringify({ error: demoCopy.hwpUnsupported })),
  };
}

/** `error` of a `{"error": "..."}` body, or null. */
function errorMessageOf(body: Uint8Array): string | null {
  try {
    const parsed: unknown = JSON.parse(new TextDecoder().decode(body));
    if (typeof parsed === 'object' && parsed !== null && 'error' in parsed) {
      const value = (parsed as { error: unknown }).error;
      if (typeof value === 'string') return value;
    }
  } catch {
    // Not JSON.
  }
  return null;
}

/** Turns an engine answer into a `Response`, as fetch would have given. */
export function toResponse(answer: EngineResponse): Response {
  if (answer.status < 200 || answer.status > 599) {
    return jsonError(502, demoCopy.engineUnavailable(`HTTP ${answer.status}`));
  }
  const body = NULL_BODY_STATUSES.has(answer.status) ? null : answer.body;
  return new Response(body, { status: answer.status, headers: new Headers(answer.headers) });
}

function jsonError(status: number, message: string): Response {
  return new Response(JSON.stringify({ error: message }), { status, headers: { 'Content-Type': JSON_TYPE } });
}

/** `promise`, or a rejection with the signal's reason as soon as it aborts. */
function untilAborted<T>(promise: Promise<T>, signal: AbortSignal | null): Promise<T> {
  if (signal === null) return promise;
  return new Promise<T>((resolve, reject) => {
    const onAbort = () => reject(signal.reason);
    signal.addEventListener('abort', onAbort, { once: true });
    promise.then(
      (value) => {
        signal.removeEventListener('abort', onAbort);
        resolve(value);
      },
      (error: unknown) => {
        signal.removeEventListener('abort', onAbort);
        reject(error);
      },
    );
  });
}

function describe(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}
