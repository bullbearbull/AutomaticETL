/**
 * Scan reading for the demo's `POST /api/parse`. The engine marks scanned
 * pages and images to OCR but has no OCR in the browser, so after it answers,
 * the demo reads those areas itself (src/demo/ocr/) and asks the engine
 * again with the text in `options.vision_texts`. The engine then puts the
 * text where an installed AutoETL's OCR would, so the screen, the Markdown
 * and the ZIP need nothing new. Files without such areas are answered once,
 * as before, and download nothing more.
 */
import type { Engine } from './bridge.ts';
import { demoCopy } from './copy.ts';
import type { ScanReader } from './ocr/reader.ts';
import { scanTargets, MAX_SCAN_REGIONS, type ScanPlan } from './ocr/targets.ts';
import type { EngineRequest, EngineResponse } from './protocol.ts';

/** The reader's name in the result (`<!-- p001_v01: scanned_page via ... -->`). */
export const SCAN_TEXT_SOURCE = 'pp-ocrv5-browser';

const PARSE_PATH = '/api/parse';

const isObject = (value: unknown): value is Record<string, unknown> => typeof value === 'object' && value !== null;

function readJson(bytes: Uint8Array): unknown {
  try {
    return JSON.parse(new TextDecoder().decode(bytes));
  } catch {
    return null;
  }
}

const encodeJson = (value: unknown) => new TextEncoder().encode(JSON.stringify(value));

/** `answer` with `messages` added to its `warnings`, or `answer` itself when there are none. */
export function withWarnings(
  answer: EngineResponse,
  result: Record<string, unknown>,
  messages: readonly string[],
): EngineResponse {
  if (messages.length === 0) return answer;
  const warnings = Array.isArray(result.warnings) ? result.warnings : [];
  return { ...answer, body: encodeJson({ ...result, warnings: [...warnings, ...messages] }) };
}

/** Notes on the areas left without text: those past the limit, and those whose image could not be opened. */
function unreadNotes(plan: ScanPlan, texts: Record<string, string>): string[] {
  const notes: string[] = [];
  if (plan.skipped > 0) notes.push(demoCopy.ocr.tooMany(MAX_SCAN_REGIONS, plan.skipped));
  const unopened = plan.unreadable + plan.targets.length - Object.keys(texts).length;
  if (unopened > 0) notes.push(demoCopy.ocr.unread(unopened));
  return notes;
}

/** The bytes of a base64 string. */
function fromBase64(text: string): Uint8Array {
  return Uint8Array.from(atob(text), (c) => c.codePointAt(0) ?? 0);
}

/** Wraps `engine` so parse answers carry the text of their scanned areas, read by `readScans`. */
export function withScanReading(engine: Engine, readScans: ScanReader): Engine {
  return async (request: EngineRequest, signal?: AbortSignal): Promise<EngineResponse> => {
    const first = await engine(request, signal);
    if (request.method !== 'POST' || request.path !== PARSE_PATH || first.status !== 200) return first;
    const result = readJson(first.body);
    const asked = readJson(request.body);
    if (!isObject(result) || !isObject(asked) || typeof asked.content_base64 !== 'string') return first;
    const plan = scanTargets(result);
    if (plan.targets.length === 0) return withWarnings(first, result, unreadNotes(plan, {}));

    let texts: Record<string, string>;
    try {
      texts = await readScans(plan.targets, { bytes: fromBase64(asked.content_base64), isPdf: plan.isPdf }, signal);
    } catch (error) {
      if (signal?.aborted) throw error;
      console.warn('Scan reading failed:', error);
      return withWarnings(first, result, [demoCopy.ocr.failed]);
    }
    if (Object.keys(texts).length === 0) return withWarnings(first, result, unreadNotes(plan, texts));

    // The second answer takes the first one's place, so the engine can drop the first one's ZIP.
    const replaces = typeof result.bundle_id === 'string' ? { replaces_bundle_id: result.bundle_id } : {};
    const options = isObject(asked.options) ? asked.options : {};
    const second = await engine(
      {
        ...request,
        body: encodeJson({
          ...asked,
          options: { ...options, vision_texts: texts, vision_source: SCAN_TEXT_SOURCE, ...replaces },
        }),
      },
      signal,
    );
    const secondResult = readJson(second.body);
    if (second.status !== 200 || !isObject(secondResult)) return withWarnings(first, result, [demoCopy.ocr.failed]);
    return withWarnings(second, secondResult, unreadNotes(plan, texts));
  };
}
